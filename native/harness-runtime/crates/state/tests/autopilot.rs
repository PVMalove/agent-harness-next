//! Integration tests for `state::autopilot` (ADR 0054, ADR 0055):
//! sequential epic cycles across dev/stage/prod profiles, hard auto-merge ban into base_branch,
//! head-SHA drift (409), epic_reconcile soft defer vs veto_breaker, cross-batch platform_breaker,
//! max_fix_chain_steps, Warning-level trustedFixSource rejection, singleton lock, audit sealing,
//! and explicit `known: false` stage_strip when stage events are absent.

use std::sync::{Arc, Mutex};

use contracts::ErrorCode;
use rusqlite::Connection;
use serde_json::json;
use state::audit;
use state::autopilot::{
    AUTOPILOT_LOG_TARGET, AutopilotEngine, AutopilotLock, AutopilotProfile, AutopilotState,
    AutopilotTracker, EpicPrSnapshot, ExecutionMode, FinalPrOpened, FinalPrRequest, MergeOutcome,
    PlatformFailureEvent, PrStatus, QueuedTicket, ReconcileOutcome, TicketRunOutcome,
    TrustedFixComment, guard_merge_target, stage_strip_for_saga, verify_trusted_fix_source,
};
use state::orchestration_config::AutopilotPolicyConfig;
use state::saga;
use state::schema::create;
use tracing::Level;
use tracing::subscriber::Subscriber;

fn tempdir(name: &str) -> std::path::PathBuf {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!("hr-autopilot-{name}-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    std::fs::create_dir_all(&path).unwrap();
    path
}

fn store(name: &str) -> Connection {
    let conn = create(&tempdir(name).join("runtime.db")).unwrap();
    audit::append(
        &conn,
        "2026-12-01T00:00:00+00:00",
        "legacy-import",
        &json!({}),
    )
    .unwrap();
    let (seq, chain) = audit::tail(&conn).unwrap().unwrap();
    audit::move_checkpoint(&conn, seq, &chain).unwrap();
    conn
}

fn audit_rows(conn: &Connection) -> Vec<(String, serde_json::Value)> {
    conn.prepare("SELECT action, details_json FROM audit ORDER BY seq")
        .unwrap()
        .query_map([], |row| {
            let action: String = row.get(0)?;
            let details: String = row.get(1)?;
            Ok((action, serde_json::from_str(&details).unwrap()))
        })
        .unwrap()
        .map(Result::unwrap)
        .collect()
}

struct MockTracker {
    merge_targets: Vec<String>,
    merge_outcomes: Vec<MergeOutcome>,
    snapshots: Vec<EpicPrSnapshot>,
    opened_final: Option<FinalPrRequest>,
    final_pr_auto_merge: bool,
    ticket_outcomes: Vec<TicketRunOutcome>,
}

impl MockTracker {
    fn happy() -> Self {
        Self {
            merge_targets: Vec::new(),
            merge_outcomes: Vec::new(),
            snapshots: vec![
                EpicPrSnapshot {
                    ticket_id: "#1".to_owned(),
                    pr_number: 101,
                    status: PrStatus::Merged,
                },
                EpicPrSnapshot {
                    ticket_id: "#2".to_owned(),
                    pr_number: 102,
                    status: PrStatus::Merged,
                },
            ],
            opened_final: None,
            final_pr_auto_merge: false,
            ticket_outcomes: Vec::new(),
        }
    }
}

impl AutopilotTracker for MockTracker {
    fn run_ticket(
        &mut self,
        ticket: &QueuedTicket,
        _integration_branch: &str,
    ) -> Result<TicketRunOutcome, contracts::ErrorBody> {
        if !self.ticket_outcomes.is_empty() {
            return Ok(self.ticket_outcomes.remove(0));
        }
        Ok(TicketRunOutcome::ReadyToMerge {
            pr_number: ticket.pr_number.unwrap_or(100),
            head_sha: ticket.head_sha.clone(),
        })
    }

    fn merge_ticket_pr(
        &mut self,
        pr_number: u64,
        _expected_head_sha: &str,
        target_branch: &str,
    ) -> Result<MergeOutcome, contracts::ErrorBody> {
        self.merge_targets.push(target_branch.to_owned());
        if !self.merge_outcomes.is_empty() {
            return Ok(self.merge_outcomes.remove(0));
        }
        Ok(MergeOutcome::Merged {
            merge_commit: format!("merge-{pr_number}"),
        })
    }

    fn inspect_epic_prs(
        &mut self,
        _epic_id: &str,
        _integration_branch: &str,
    ) -> Result<Vec<EpicPrSnapshot>, contracts::ErrorBody> {
        Ok(self.snapshots.clone())
    }

    fn open_final_pr(
        &mut self,
        request: &FinalPrRequest,
    ) -> Result<FinalPrOpened, contracts::ErrorBody> {
        self.opened_final = Some(request.clone());
        Ok(FinalPrOpened {
            pr_number: 900,
            url: "https://example.test/pr/900".to_owned(),
            draft: request.draft,
            auto_merge: self.final_pr_auto_merge,
        })
    }
}

fn queued_tickets() -> Vec<QueuedTicket> {
    vec![
        QueuedTicket {
            ticket_id: "#2".to_owned(),
            depends_on: vec!["#1".to_owned()],
            branch: "feature/issue-2".to_owned(),
            pr_number: Some(102),
            head_sha: "b".repeat(40),
        },
        QueuedTicket {
            ticket_id: "#1".to_owned(),
            depends_on: Vec::new(),
            branch: "feature/issue-1".to_owned(),
            pr_number: Some(101),
            head_sha: "a".repeat(40),
        },
    ]
}

#[test]
fn sequential_cycle_merges_into_integration_opens_final_pr_and_blocks_final_auto_merge() {
    for profile_name in ["dev", "stage", "prod"] {
        let conn = store(&format!("cycle-{profile_name}"));
        let policy = AutopilotPolicyConfig {
            profile: profile_name.to_owned(),
            auto_accept_risk_triggers: vec![
                "authorization-security".to_owned(),
                "concurrency-retry".to_owned(),
            ],
            on_ticket_failure: "skip".to_owned(),
            final_pr_mode: "draft".to_owned(),
            ..AutopilotPolicyConfig::default()
        };
        let mut engine = AutopilotEngine::new(policy).unwrap();
        assert_eq!(engine.execution_mode(), ExecutionMode::Sequential);
        assert_eq!(
            engine.profile(),
            AutopilotProfile::parse(profile_name).unwrap()
        );

        match engine.profile() {
            AutopilotProfile::Dev => {
                assert!(engine.allows_risk_trigger("authorization-security"));
                assert_eq!(engine.effective_failure_action(true), "skip");
            }
            AutopilotProfile::Stage => {
                assert!(!engine.allows_risk_trigger("authorization-security"));
                assert!(engine.allows_risk_trigger("concurrency-retry"));
                assert_eq!(engine.effective_failure_action(false), "stop");
            }
            AutopilotProfile::Prod => {
                assert!(!engine.allows_risk_trigger("authorization-security"));
                assert_eq!(engine.effective_failure_action(true), "stop");
            }
        }

        let mut tracker = MockTracker::happy();
        let report = engine
            .run_epic(
                &conn,
                &mut tracker,
                "epic-1596",
                &format!("saga:{profile_name}"),
                &format!("corr:{profile_name}"),
                "integration/epic-1596",
                "master",
                &queued_tickets(),
                "2026-12-01T00:01:00+00:00",
            )
            .unwrap();

        assert_eq!(report.state, AutopilotState::AwaitingHumanMerge);
        assert_eq!(report.merged_prs, [101, 102]);
        assert!(report.skipped_prs.is_empty());
        assert_eq!(
            tracker.merge_targets,
            ["integration/epic-1596", "integration/epic-1596"]
        );
        let final_req = tracker.opened_final.expect("final PR opened");
        assert_eq!(final_req.base_branch, "master");
        assert!(final_req.draft);
        assert!(!final_req.auto_merge);
        assert!(!report.final_pr.unwrap().auto_merge);

        // Routine steps live only in saga_steps; audit records only saga-pivot.
        let actions: Vec<String> = audit_rows(&conn).into_iter().map(|(a, _)| a).collect();
        assert_eq!(
            actions,
            [
                "legacy-import",
                audit::ACTION_SAGA_PIVOT,
                audit::ACTION_SAGA_PIVOT,
            ],
            "routine steps must not pollute hash-chained audit"
        );
        audit::verify_tail(&conn).unwrap();

        // Direct auto-merge into base_branch is always rejected.
        let err = guard_merge_target("master", "master").unwrap_err();
        assert_eq!(err.code, ErrorCode::InvariantViolation);
        let err2 = guard_merge_target("feature/x", "master").unwrap_err();
        assert_eq!(err2.code, ErrorCode::InvariantViolation);
    }
}

#[test]
fn tracker_returning_auto_merge_true_on_final_pr_is_rejected() {
    let conn = store("final-auto-merge-ban");
    let mut engine = AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap();
    let mut tracker = MockTracker::happy();
    tracker.final_pr_auto_merge = true;

    let err = engine
        .run_epic(
            &conn,
            &mut tracker,
            "epic-1596",
            "saga:ban",
            "corr:ban",
            "integration/epic-1596",
            "master",
            &queued_tickets(),
            "2026-12-01T00:01:00+00:00",
        )
        .unwrap_err();
    assert_eq!(err.code, ErrorCode::InvariantViolation);
}

#[test]
fn head_sha_mismatch_409_skips_merge_without_crossing_pivot() {
    let conn = store("head-sha-409");
    let mut engine = AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap();
    let mut tracker = MockTracker::happy();
    tracker.merge_outcomes = vec![
        MergeOutcome::HeadShaMismatch {
            expected: "a".repeat(40),
            actual: "f".repeat(40),
        },
        MergeOutcome::Merged {
            merge_commit: "merge-102".to_owned(),
        },
    ];

    let report = engine
        .run_epic(
            &conn,
            &mut tracker,
            "epic-1596",
            "saga:409",
            "corr:409",
            "integration/epic-1596",
            "master",
            &queued_tickets(),
            "2026-12-01T00:01:00+00:00",
        )
        .unwrap();

    assert_eq!(report.skipped_prs, [101]);
    assert_eq!(report.merged_prs, [102]);
    let pivot_count = audit_rows(&conn)
        .into_iter()
        .filter(|(action, _)| action == audit::ACTION_SAGA_PIVOT)
        .count();
    assert_eq!(pivot_count, 1, "skipped 409 merge must not seal saga-pivot");
    let replay = saga::replay_saga(&conn, "saga:409").unwrap();
    let failed_merge = replay
        .steps
        .iter()
        .find(|s| s.step_id == "saga:409:merge:#1")
        .unwrap();
    assert_eq!(failed_merge.error.as_ref().unwrap()["http_status"], 409);
}

#[test]
fn epic_reconcile_soft_defer_preserves_veto_breaker_until_hard_veto_threshold() {
    let conn = store("veto-breaker");
    let policy = AutopilotPolicyConfig {
        veto_breaker_threshold: 2,
        ..AutopilotPolicyConfig::default()
    };
    let mut engine = AutopilotEngine::new(policy).unwrap();

    // Soft defer does NOT consume veto_breaker.
    for _ in 0..3 {
        let out = engine
            .reconcile_prs(
                &conn,
                "2026-12-01T00:01:00+00:00",
                "saga:veto",
                "corr:veto",
                "epic-1",
                &[EpicPrSnapshot {
                    ticket_id: "#1".to_owned(),
                    pr_number: 101,
                    status: PrStatus::InFlight,
                }],
            )
            .unwrap();
        assert_eq!(
            out,
            ReconcileOutcome::SoftDefer {
                in_flight_prs: vec![101]
            }
        );
        assert_eq!(engine.veto_count(), 0);
    }

    // First hard veto increments to 1 (< threshold 2).
    let out1 = engine
        .reconcile_prs(
            &conn,
            "2026-12-01T00:02:00+00:00",
            "saga:veto",
            "corr:veto",
            "epic-1",
            &[EpicPrSnapshot {
                ticket_id: "#1".to_owned(),
                pr_number: 101,
                status: PrStatus::HardVeto {
                    reason: "policy violation".to_owned(),
                },
            }],
        )
        .unwrap();
    assert!(matches!(
        out1,
        ReconcileOutcome::HardVeto { veto_count: 1, .. }
    ));
    assert_eq!(engine.state(), AutopilotState::Idle);

    // Second hard veto trips veto_breaker and writes sealed audit records.
    let out2 = engine
        .reconcile_prs(
            &conn,
            "2026-12-01T00:03:00+00:00",
            "saga:veto",
            "corr:veto",
            "epic-1",
            &[EpicPrSnapshot {
                ticket_id: "#2".to_owned(),
                pr_number: 102,
                status: PrStatus::HardVeto {
                    reason: "repeated policy violation".to_owned(),
                },
            }],
        )
        .unwrap();
    assert!(matches!(
        out2,
        ReconcileOutcome::BreakerTripped { veto_count: 2, .. }
    ));
    assert_eq!(engine.state(), AutopilotState::Stopped);

    let rows = audit_rows(&conn);
    assert_eq!(
        rows.iter().map(|(a, _)| a.as_str()).collect::<Vec<_>>(),
        [
            "legacy-import",
            audit::ACTION_AUTOPILOT_BREAKER,
            audit::ACTION_AUTOPILOT_STOP,
        ]
    );
    assert_eq!(rows[1].1["saga_id"], "saga:veto");
    assert_eq!(rows[1].1["correlation_id"], "corr:veto");
    assert_eq!(rows[1].1["breaker"], "veto_breaker");
    assert!(rows[1].1.get("path").is_none());
    audit::verify_tail(&conn).unwrap();
}

#[test]
fn platform_breaker_correlates_cross_batch_infra_failures_and_ignores_code_defects() {
    let conn = store("platform-breaker");
    let mut policy = AutopilotPolicyConfig::default();
    policy.platform_breaker.enabled = true;
    policy.platform_breaker.failure_threshold = 2;
    policy.platform_breaker.window_seconds = 300;
    let mut engine = AutopilotEngine::new(policy).unwrap();

    // Code defects never trip platform_breaker.
    for i in 0..3 {
        let tripped = engine
            .observe_platform_failure(
                &conn,
                "2026-12-01T00:01:00+00:00",
                "saga:plat",
                "corr:plat",
                "epic-1",
                PlatformFailureEvent {
                    batch_id: format!("code-{i}"),
                    ticket_id: format!("#{i}"),
                    reason: "assertion failed".to_owned(),
                    is_infrastructure: false,
                    timestamp_secs: 100 + i,
                },
            )
            .unwrap();
        assert!(!tripped);
    }

    // Two distinct batches failing with infrastructure errors inside window trip it.
    assert!(
        !engine
            .observe_platform_failure(
                &conn,
                "2026-12-01T00:02:00+00:00",
                "saga:plat",
                "corr:plat",
                "epic-1",
                PlatformFailureEvent {
                    batch_id: "batch-1".to_owned(),
                    ticket_id: "#1".to_owned(),
                    reason: "503 service unavailable".to_owned(),
                    is_infrastructure: true,
                    timestamp_secs: 200,
                },
            )
            .unwrap()
    );
    assert!(
        engine
            .observe_platform_failure(
                &conn,
                "2026-12-01T00:02:30+00:00",
                "saga:plat",
                "corr:plat",
                "epic-1",
                PlatformFailureEvent {
                    batch_id: "batch-2".to_owned(),
                    ticket_id: "#2".to_owned(),
                    reason: "503 service unavailable".to_owned(),
                    is_infrastructure: true,
                    timestamp_secs: 230,
                },
            )
            .unwrap()
    );
    assert_eq!(engine.state(), AutopilotState::Stopped);
    let rows = audit_rows(&conn);
    assert_eq!(rows[1].0, audit::ACTION_AUTOPILOT_BREAKER);
    assert_eq!(rows[1].1["breaker"], "platform_breaker");
    assert_eq!(rows[2].0, audit::ACTION_AUTOPILOT_STOP);
}

#[derive(Clone, Default)]
struct CaptureSubscriber(Arc<Mutex<Vec<(Level, String)>>>);

impl Subscriber for CaptureSubscriber {
    fn enabled(&self, metadata: &tracing::Metadata<'_>) -> bool {
        metadata.target() == AUTOPILOT_LOG_TARGET
    }

    fn new_span(&self, _span: &tracing::span::Attributes<'_>) -> tracing::span::Id {
        tracing::span::Id::from_u64(1)
    }

    fn record(&self, _span: &tracing::span::Id, _values: &tracing::span::Record<'_>) {}

    fn record_follows_from(&self, _span: &tracing::span::Id, _follows: &tracing::span::Id) {}

    fn event(&self, event: &tracing::Event<'_>) {
        if event.metadata().target() == AUTOPILOT_LOG_TARGET {
            self.0.lock().unwrap().push((
                *event.metadata().level(),
                event.metadata().target().to_owned(),
            ));
        }
    }

    fn enter(&self, _span: &tracing::span::Id) {}

    fn exit(&self, _span: &tracing::span::Id) {}
}

#[test]
fn fix_chain_limit_and_spoofed_fix_source_logged_at_warning() {
    let captured = CaptureSubscriber::default();
    let _guard = tracing::subscriber::set_default(captured.clone());

    let spoofed = TrustedFixComment {
        author: "mallory".to_owned(),
        author_association: "NONE".to_owned(),
        body: "/fix-forward".to_owned(),
    };
    assert!(!verify_trusted_fix_source(&spoofed, &["trusted-bot"]));

    let trusted = TrustedFixComment {
        author: "trusted-bot".to_owned(),
        author_association: "COLLABORATOR".to_owned(),
        body: "/fix-forward".to_owned(),
    };
    assert!(verify_trusted_fix_source(&trusted, &["trusted-bot"]));

    {
        let events = captured.0.lock().unwrap();
        assert!(
            events.iter().any(|(level, _)| *level == Level::WARN),
            "spoofed fix source rejection must be logged at Warning level: {events:?}"
        );
    }

    let conn = store("fix-chain");
    let policy = AutopilotPolicyConfig {
        max_fix_chain_steps: 2,
        ..AutopilotPolicyConfig::default()
    };
    let mut engine = AutopilotEngine::new(policy).unwrap();
    assert!(
        engine
            .check_fix_chain_limit(
                &conn,
                "2026-12-01T00:01:00+00:00",
                "saga:fix",
                "corr:fix",
                "epic-1",
                2
            )
            .unwrap()
    );
    assert!(
        !engine
            .check_fix_chain_limit(
                &conn,
                "2026-12-01T00:02:00+00:00",
                "saga:fix",
                "corr:fix",
                "epic-1",
                3
            )
            .unwrap()
    );
    assert_eq!(engine.state(), AutopilotState::Stopped);
    let rows = audit_rows(&conn);
    assert_eq!(rows[1].0, audit::ACTION_AUTOPILOT_STOP);
    assert!(
        rows[1].1["reason"]
            .as_str()
            .unwrap()
            .contains("max_fix_chain_steps")
    );
}

#[test]
fn singleton_lock_blocks_second_instance_and_stage_strip_reports_unknown() {
    let dir = tempdir("lock");
    let first = AutopilotLock::acquire(&dir).unwrap();
    let err = AutopilotLock::acquire(&dir).unwrap_err();
    assert_eq!(err.code, ErrorCode::LeaseHeld);
    drop(first);
    let _second = AutopilotLock::acquire(&dir).unwrap();

    let conn = store("stage-strip");
    let empty = stage_strip_for_saga(&conn, "saga:missing").unwrap();
    assert_eq!(empty["known"], false);
    assert_eq!(empty["reason"], "no_stage_events");
    assert_eq!(empty["stages"], json!([]));
}

#[test]
fn stage_strip_advances_running_to_completed_and_preserves_higher_severity() {
    let conn = store("stage-strip-ranks");
    let step_running = saga::begin_step(
        &conn,
        &saga::BeginStep {
            step_id: "saga:ranks:run:1",
            saga_id: "saga:ranks",
            contour: saga::SagaContour::EpicAutopilot,
            step_name: "run_ticket",
            idempotency_key: "saga:ranks:run:1",
            payload: &json!({}),
        },
        "2026-12-01T00:01:00+00:00",
    )
    .unwrap();
    let saga::BeginOutcome::Started(step_running) = step_running else {
        panic!("expected started step");
    };
    saga::mark_running(&conn, &step_running, None, "2026-12-01T00:01:01+00:00").unwrap();

    let step_done = saga::begin_step(
        &conn,
        &saga::BeginStep {
            step_id: "saga:ranks:run:2",
            saga_id: "saga:ranks",
            contour: saga::SagaContour::EpicAutopilot,
            step_name: "run_ticket",
            idempotency_key: "saga:ranks:run:2",
            payload: &json!({}),
        },
        "2026-12-01T00:01:02+00:00",
    )
    .unwrap();
    let saga::BeginOutcome::Started(step_done) = step_done else {
        panic!("expected started step");
    };
    let step_done =
        saga::mark_running(&conn, &step_done, None, "2026-12-01T00:01:03+00:00").unwrap();
    saga::complete_step(
        &conn,
        &step_done,
        &json!({ "ok": true }),
        "2026-12-01T00:01:04+00:00",
    )
    .unwrap();

    let strip = stage_strip_for_saga(&conn, "saga:ranks").unwrap();
    assert_eq!(strip["known"], true);
    let stages = strip["stages"].as_array().unwrap();
    let run_ticket = stages
        .iter()
        .find(|item| item["stage"] == "run_ticket")
        .unwrap();
    assert_eq!(run_ticket["status"], "completed");
    assert_eq!(run_ticket["count"], 2);

    // Higher severity (failed) overrides completed.
    let step_failed = saga::begin_step(
        &conn,
        &saga::BeginStep {
            step_id: "saga:ranks:run:3",
            saga_id: "saga:ranks",
            contour: saga::SagaContour::EpicAutopilot,
            step_name: "run_ticket",
            idempotency_key: "saga:ranks:run:3",
            payload: &json!({}),
        },
        "2026-12-01T00:01:05+00:00",
    )
    .unwrap();
    let saga::BeginOutcome::Started(step_failed) = step_failed else {
        panic!("expected started step");
    };
    let step_failed =
        saga::mark_running(&conn, &step_failed, None, "2026-12-01T00:01:06+00:00").unwrap();
    saga::fail_step(
        &conn,
        &step_failed,
        &json!({ "reason": "boom" }),
        "2026-12-01T00:01:07+00:00",
    )
    .unwrap();
    let strip_after_fail = stage_strip_for_saga(&conn, "saga:ranks").unwrap();
    let run_ticket_after_fail = strip_after_fail["stages"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["stage"] == "run_ticket")
        .unwrap();
    assert_eq!(run_ticket_after_fail["status"], "failed");
    assert_eq!(run_ticket_after_fail["count"], 3);
}

#[test]
fn run_epic_uses_timestamp_from_at_for_platform_breaker_window() {
    let conn = store("platform-window-at");
    let mut policy = AutopilotPolicyConfig {
        profile: "dev".to_owned(),
        on_ticket_failure: "defer".to_owned(),
        ..AutopilotPolicyConfig::default()
    };
    policy.platform_breaker.enabled = true;
    policy.platform_breaker.failure_threshold = 2;
    policy.platform_breaker.window_seconds = 300;
    let mut engine = AutopilotEngine::new(policy).unwrap();

    let single_ticket = |id: &str| {
        vec![QueuedTicket {
            ticket_id: id.to_owned(),
            depends_on: Vec::new(),
            branch: format!("feature/{id}"),
            pr_number: Some(101),
            head_sha: "a".repeat(40),
        }]
    };

    // First infra failure at T0.
    let mut tracker1 = MockTracker::happy();
    tracker1.ticket_outcomes = vec![TicketRunOutcome::Failed {
        reason: "503 service unavailable".to_owned(),
        critical: false,
        infrastructure: true,
    }];
    let report1 = engine
        .run_epic(
            &conn,
            &mut tracker1,
            "epic-1",
            "saga:win-1",
            "corr:win-1",
            "integration/epic-1",
            "master",
            &single_ticket("#1"),
            "2026-12-01T00:00:00+00:00",
        )
        .unwrap();
    assert!(report1.breaker.is_none());

    // Second infra failure 10 minutes later (> 300s window): old event must be evicted.
    let mut tracker2 = MockTracker::happy();
    tracker2.ticket_outcomes = vec![TicketRunOutcome::Failed {
        reason: "503 service unavailable".to_owned(),
        critical: false,
        infrastructure: true,
    }];
    let report2 = engine
        .run_epic(
            &conn,
            &mut tracker2,
            "epic-1",
            "saga:win-2",
            "corr:win-2",
            "integration/epic-1",
            "master",
            &single_ticket("#2"),
            "2026-12-01T00:10:00+00:00",
        )
        .unwrap();
    assert!(
        report2.breaker.is_none(),
        "stale infra failure outside window_seconds must not trip platform_breaker"
    );

    // Third infra failure 2 minutes after the second (<= 300s window): must trip breaker.
    let mut tracker3 = MockTracker::happy();
    tracker3.ticket_outcomes = vec![TicketRunOutcome::Failed {
        reason: "503 service unavailable".to_owned(),
        critical: false,
        infrastructure: true,
    }];
    let report3 = engine
        .run_epic(
            &conn,
            &mut tracker3,
            "epic-1",
            "saga:win-3",
            "corr:win-3",
            "integration/epic-1",
            "master",
            &single_ticket("#3"),
            "2026-12-01T00:12:00+00:00",
        )
        .unwrap();
    assert_eq!(report3.breaker.as_deref(), Some("platform_breaker"));
    assert_eq!(report3.state, AutopilotState::Stopped);
}

#[test]
fn run_epic_hard_veto_below_threshold_blocks_final_pr_and_second_trips_breaker() {
    let conn = store("hard-veto-blocks-final-pr");
    let policy = AutopilotPolicyConfig {
        veto_breaker_threshold: 2,
        ..AutopilotPolicyConfig::default()
    };
    let mut engine = AutopilotEngine::new(policy).unwrap();

    // First run sees a HardVeto below threshold (1 < 2): final PR must NOT be opened.
    let mut tracker1 = MockTracker::happy();
    tracker1.snapshots = vec![EpicPrSnapshot {
        ticket_id: "#1".to_owned(),
        pr_number: 101,
        status: PrStatus::HardVeto {
            reason: "policy violation".to_owned(),
        },
    }];
    let report1 = engine
        .run_epic(
            &conn,
            &mut tracker1,
            "epic-1596",
            "saga:hv-1",
            "corr:hv-1",
            "integration/epic-1596",
            "master",
            &queued_tickets(),
            "2026-12-01T00:01:00+00:00",
        )
        .unwrap();
    assert!(report1.final_pr.is_none());
    assert!(tracker1.opened_final.is_none());
    assert_eq!(report1.state, AutopilotState::Idle);
    assert_eq!(report1.stop_reason.as_deref(), Some("policy violation"));
    assert!(report1.breaker.is_none());
    assert_eq!(engine.veto_count(), 1);
    let replay1 = saga::replay_saga(&conn, "saga:hv-1").unwrap();
    let reconcile1 = replay1
        .steps
        .iter()
        .find(|s| s.step_name == "epic_reconcile")
        .unwrap();
    assert_eq!(reconcile1.state, saga::StepState::Failed);

    // Second run with another HardVeto reaches threshold (2 >= 2) and trips veto_breaker.
    let mut tracker2 = MockTracker::happy();
    tracker2.snapshots = vec![EpicPrSnapshot {
        ticket_id: "#2".to_owned(),
        pr_number: 102,
        status: PrStatus::HardVeto {
            reason: "repeated policy violation".to_owned(),
        },
    }];
    let report2 = engine
        .run_epic(
            &conn,
            &mut tracker2,
            "epic-1596",
            "saga:hv-2",
            "corr:hv-2",
            "integration/epic-1596",
            "master",
            &queued_tickets(),
            "2026-12-01T00:02:00+00:00",
        )
        .unwrap();
    assert!(report2.final_pr.is_none());
    assert!(tracker2.opened_final.is_none());
    assert_eq!(report2.state, AutopilotState::Stopped);
    assert_eq!(report2.breaker.as_deref(), Some("veto_breaker"));
}
