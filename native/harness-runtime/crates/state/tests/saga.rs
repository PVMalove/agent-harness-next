//! Unified `state::saga` state machine tests across all 7 operational contours (ADR 0054):
//! idempotency, conflict detection, pre-pivot reverse compensation, post-pivot rollback rejection,
//! forward-recovery by idempotency key, replay, incomplete_sagas, and sealed `saga-pivot` audit.

use contracts::ErrorCode;
use rusqlite::Connection;
use serde_json::json;
use state::audit;
use state::saga::{self, BeginOutcome, BeginStep, SagaContour, StepKind, StepState};
use state::schema::create;

fn tempdir(name: &str) -> std::path::PathBuf {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!("hr-saga-{name}-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    std::fs::create_dir_all(&path).unwrap();
    path
}

fn store(name: &str) -> Connection {
    let conn = create(&tempdir(name).join("runtime.db")).unwrap();
    audit::append(
        &conn,
        "2026-10-01T00:00:00+00:00",
        "legacy-import",
        &json!({}),
    )
    .unwrap();
    let (seq, chain) = audit::tail(&conn).unwrap().unwrap();
    audit::move_checkpoint(&conn, seq, &chain).unwrap();
    conn
}

fn audit_actions(conn: &Connection) -> Vec<String> {
    conn.prepare("SELECT action FROM audit ORDER BY seq")
        .unwrap()
        .query_map([], |row| row.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect()
}

fn contour_steps(contour: SagaContour) -> &'static [(&'static str, StepKind)] {
    match contour {
        SagaContour::EpicAutopilot => &[
            ("intake", StepKind::Reversible),
            ("sort_deps", StepKind::Reversible),
            ("run_ticket", StepKind::Compensatable),
            ("merge_ticket_pr", StepKind::Pivot),
            ("epic_reconcile", StepKind::Reversible),
            ("open_integration_pr", StepKind::Compensatable),
            ("await_human_merge", StepKind::Reversible),
        ],
        SagaContour::TicketBatch => &[
            ("plan", StepKind::Reversible),
            ("worktree", StepKind::Compensatable),
            ("implement", StepKind::Compensatable),
            ("review", StepKind::Reversible),
            ("qa", StepKind::Reversible),
            ("push", StepKind::Pivot),
            ("open_pr", StepKind::Pivot),
            ("merge_ticket_pr", StepKind::Reversible),
            ("close_ticket", StepKind::Reversible),
        ],
        SagaContour::ContainerLaunch => &[
            ("create_network", StepKind::Compensatable),
            ("start_sidecar", StepKind::Compensatable),
            ("start_worker", StepKind::Compensatable),
            ("attach", StepKind::Compensatable),
            ("teardown", StepKind::Compensatable),
        ],
        SagaContour::MergeRebase => &[
            ("fetch_tip", StepKind::Reversible),
            ("rebase", StepKind::Compensatable),
            ("delta_check", StepKind::Reversible),
            ("push_with_lease", StepKind::Compensatable),
            ("merge_if_sha_matches", StepKind::Pivot),
            ("verify_closed", StepKind::Reversible),
        ],
        SagaContour::QaRun => &[
            ("prepare_env", StepKind::Compensatable),
            ("build_bundle", StepKind::Compensatable),
            ("run_stages", StepKind::Compensatable),
            ("collect_evidence", StepKind::Compensatable),
            ("cleanup", StepKind::Compensatable),
        ],
        SagaContour::ReleaseCut => &[
            ("collect_fragments", StepKind::Reversible),
            ("bump_version", StepKind::Compensatable),
            ("full_qa", StepKind::Reversible),
            ("release_pr", StepKind::Compensatable),
            ("tag", StepKind::Pivot),
            ("sync_prs", StepKind::Reversible),
        ],
        SagaContour::Recovery => &[
            ("paused", StepKind::Pivot),
            ("diagnosing", StepKind::Reversible),
            ("compensating", StepKind::Compensatable),
            ("rewound", StepKind::Reversible),
            ("resumed_auto", StepKind::Reversible),
            ("manual_hold", StepKind::Reversible),
        ],
    }
}

#[test]
fn all_seven_contours_match_adr_0054_catalog_and_enforce_idempotency() {
    let conn = store("all-seven");
    assert_eq!(SagaContour::ALL.len(), 7);
    let initial_audit = audit_actions(&conn).len();
    let mut expected_pivots = 0usize;

    for contour in SagaContour::ALL {
        let saga_id = format!("saga:{}", contour.as_str());
        assert_eq!(SagaContour::parse(contour.as_str()), Some(contour));

        for (step_name, expected_kind) in contour_steps(contour) {
            assert_eq!(
                contour.step_kind(step_name),
                Some(*expected_kind),
                "{}::{step_name}",
                contour.as_str()
            );
            let key = format!("{saga_id}:{step_name}");
            let step_id = format!("step:{}:{step_name}", contour.as_str());
            let spec = BeginStep {
                step_id: &step_id,
                saga_id: &saga_id,
                contour,
                step_name,
                idempotency_key: &key,
                payload: &json!({"contour": contour.as_str()}),
            };

            let started = match saga::begin_step(&conn, &spec, "2026-10-01T00:00:01+00:00").unwrap()
            {
                BeginOutcome::Started(step) => step,
                other => panic!("expected Started for {key}, got {other:?}"),
            };
            assert_eq!(started.state, StepState::Running);
            assert_eq!(started.step_kind, *expected_kind);

            // Repeat while in progress returns InProgress without duplicating.
            let repeat_live = saga::begin_step(&conn, &spec, "2026-10-01T00:00:02+00:00").unwrap();
            assert!(
                matches!(repeat_live, BeginOutcome::InProgress(ref s) if s.step_id == started.step_id)
            );

            // Parameter mismatch on the same idempotency_key fails with IdempotencyConflict.
            let conflict_spec = BeginStep {
                step_id: "step:other",
                saga_id: "saga:other",
                contour,
                step_name,
                idempotency_key: &key,
                payload: &json!({}),
            };
            let conflict =
                saga::begin_step(&conn, &conflict_spec, "2026-10-01T00:00:02+00:00").unwrap_err();
            assert_eq!(conflict.code, ErrorCode::IdempotencyConflict);

            let completed = saga::complete_step(
                &conn,
                &started,
                &json!({"ok": true}),
                "2026-10-01T00:00:03+00:00",
            )
            .unwrap();
            assert_eq!(completed.state, StepState::Completed);
            if *expected_kind == StepKind::Pivot {
                expected_pivots += 1;
            }

            // Repeat after completion returns AlreadyDone without duplicating.
            let repeat_done = saga::begin_step(&conn, &spec, "2026-10-01T00:00:04+00:00").unwrap();
            assert!(
                matches!(repeat_done, BeginOutcome::AlreadyDone(ref s) if s.step_id == started.step_id)
            );
        }

        let replay = saga::replay_saga(&conn, &saga_id).unwrap();
        assert_eq!(replay.contour, contour);
        assert_eq!(replay.steps.len(), contour_steps(contour).len());
        assert_eq!(
            replay.pivot_crossed,
            contour_steps(contour)
                .iter()
                .any(|(_, kind)| *kind == StepKind::Pivot)
        );
    }

    let actions = audit_actions(&conn);
    assert_eq!(actions.len(), initial_audit + expected_pivots);
    assert_eq!(
        actions
            .iter()
            .filter(|a| a.as_str() == audit::ACTION_SAGA_PIVOT)
            .count(),
        expected_pivots
    );
    audit::verify_tail(&conn).unwrap();
}

#[test]
fn pre_pivot_compensation_runs_in_reverse_seq_order() {
    let conn = store("pre-pivot-comp");
    let saga_id = "saga:ticket:1";

    let plan = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "s1",
            saga_id,
            contour: SagaContour::TicketBatch,
            step_name: "plan",
            idempotency_key: "t1:plan",
            payload: &json!({}),
        },
        "2026-10-01T00:00:01+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    saga::complete_step(&conn, &plan, &json!({}), "2026-10-01T00:00:02+00:00").unwrap();

    let worktree = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "s2",
            saga_id,
            contour: SagaContour::TicketBatch,
            step_name: "worktree",
            idempotency_key: "t1:worktree",
            payload: &json!({}),
        },
        "2026-10-01T00:00:03+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    saga::complete_step(&conn, &worktree, &json!({}), "2026-10-01T00:00:04+00:00").unwrap();

    let implement = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "s3",
            saga_id,
            contour: SagaContour::TicketBatch,
            step_name: "implement",
            idempotency_key: "t1:implement",
            payload: &json!({}),
        },
        "2026-10-01T00:00:05+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    saga::fail_step(
        &conn,
        &implement,
        &json!({"err": "boom"}),
        "2026-10-01T00:00:06+00:00",
    )
    .unwrap();

    let plan_steps = saga::rollback_plan(&conn, saga_id).unwrap();
    let names: Vec<&str> = plan_steps.iter().map(|s| s.step_name.as_str()).collect();
    assert_eq!(names, ["implement", "worktree"]);

    for step in plan_steps {
        let comp = saga::begin_compensation(&conn, &step, "2026-10-01T00:00:07+00:00").unwrap();
        assert_eq!(comp.state, StepState::Compensating);
        let done = saga::complete_compensation(
            &conn,
            &comp,
            &json!({"undone": step.step_name}),
            "2026-10-01T00:00:08+00:00",
        )
        .unwrap();
        assert_eq!(done.state, StepState::Compensated);
    }

    assert_eq!(
        audit_actions(&conn),
        ["legacy-import"],
        "no ordinary saga step writes to audit"
    );
}

#[test]
fn post_pivot_rejects_rollback_and_allows_only_forward_recovery() {
    let conn = store("post-pivot");
    let saga_id = "saga:release:1";

    let bump = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "r1",
            saga_id,
            contour: SagaContour::ReleaseCut,
            step_name: "bump_version",
            idempotency_key: "r1:bump",
            payload: &json!({}),
        },
        "2026-10-01T00:00:01+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    let bump = saga::complete_step(&conn, &bump, &json!({}), "2026-10-01T00:00:02+00:00").unwrap();

    let tag = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "r2",
            saga_id,
            contour: SagaContour::ReleaseCut,
            step_name: "tag",
            idempotency_key: "r1:tag",
            payload: &json!({}),
        },
        "2026-10-01T00:00:03+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    let tag = saga::complete_step(
        &conn,
        &tag,
        &json!({"tag": "v1.0.0"}),
        "2026-10-01T00:00:04+00:00",
    )
    .unwrap();
    assert_eq!(tag.step_kind, StepKind::Pivot);

    // Rollback plan and compensation of earlier or pivot steps are rejected.
    let err_plan = saga::rollback_plan(&conn, saga_id).unwrap_err();
    assert_eq!(err_plan.code, ErrorCode::InvariantViolation);
    assert_eq!(err_plan.facts["reason"], "post_pivot_rollback_forbidden");

    let err_comp = saga::begin_compensation(&conn, &bump, "2026-10-01T00:00:05+00:00").unwrap_err();
    assert_eq!(err_comp.code, ErrorCode::InvariantViolation);
    assert_eq!(err_comp.facts["reason"], "post_pivot_rollback_forbidden");

    // Subsequent step fails and recovers forward with the same idempotency_key.
    let sync = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "r3",
            saga_id,
            contour: SagaContour::ReleaseCut,
            step_name: "sync_prs",
            idempotency_key: "r1:sync",
            payload: &json!({}),
        },
        "2026-10-01T00:00:06+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    let failed = saga::fail_step(
        &conn,
        &sync,
        &json!({"err": "network"}),
        "2026-10-01T00:00:07+00:00",
    )
    .unwrap();
    let retried = saga::retry_forward(&conn, &failed, "2026-10-01T00:00:08+00:00").unwrap();
    assert_eq!(retried.attempt, 2);
    assert_eq!(retried.state, StepState::Running);
    let done = saga::complete_step(
        &conn,
        &retried,
        &json!({"synced": 3}),
        "2026-10-01T00:00:09+00:00",
    )
    .unwrap();
    assert_eq!(done.state, StepState::Completed);

    assert_eq!(
        audit_actions(&conn),
        ["legacy-import", audit::ACTION_SAGA_PIVOT]
    );
    audit::verify_tail(&conn).unwrap();
}

#[test]
fn incomplete_sagas_detects_in_progress_and_half_launched_container_sagas() {
    let conn = store("incomplete");

    // Half-launched container saga: create_network completed, no attach/teardown yet.
    let net = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "c1-net",
            saga_id: "execution:c1",
            contour: SagaContour::ContainerLaunch,
            step_name: "create_network",
            idempotency_key: "execution:c1:net",
            payload: &json!({"engine": "podman", "object_kind": "network", "object_name": "n1"}),
        },
        "2026-10-01T00:00:01+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    saga::complete_step(&conn, &net, &json!({}), "2026-10-01T00:00:02+00:00").unwrap();

    // Attached running container saga: complete from launch perspective.
    let att = match saga::begin_step(
        &conn,
        &BeginStep {
            step_id: "c2-attach",
            saga_id: "execution:c2",
            contour: SagaContour::ContainerLaunch,
            step_name: "attach",
            idempotency_key: "execution:c2:attach",
            payload: &json!({}),
        },
        "2026-10-01T00:00:01+00:00",
    )
    .unwrap()
    {
        BeginOutcome::Started(s) => s,
        _ => panic!(),
    };
    saga::complete_step(&conn, &att, &json!({}), "2026-10-01T00:00:02+00:00").unwrap();

    let incomplete = saga::incomplete_sagas(&conn, Some(SagaContour::ContainerLaunch)).unwrap();
    let ids: Vec<&str> = incomplete.iter().map(|s| s.saga_id.as_str()).collect();
    assert_eq!(ids, ["execution:c1"]);
}
