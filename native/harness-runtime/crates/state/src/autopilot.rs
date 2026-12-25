//! Core `auto_pilot` daemon state machine, singleton lock, profile guards, saga driver,
//! circuit breakers, and stage-strip helper (ADR 0054, ADR 0055).
//!
//! Routine step transitions are journaled exclusively in `saga_steps` and structured `tracing`
//! (`target: "harness.runtime.autopilot"`). Only crossing a pivot step (`saga-pivot`), stopping
//! autopilot (`autopilot-stop`), and tripping a breaker (`autopilot-breaker`) are sealed into the
//! hash-chained `audit` table (without a top-level `"path"` key).

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use rusqlite::Connection;
use serde_json::{Value, json};

use crate::audit;
use crate::orchestration_config::AutopilotPolicyConfig;
use crate::saga::{self, BeginOutcome, BeginStep, SagaContour, SagaStep, StepState};
use crate::time;
use crate::write::failure;

/// File name of the OS-enforced singleton lock inside the runtime state directory.
pub const AUTOPILOT_LOCK_FILE: &str = "autopilot.lock";
/// Structured tracing target for autopilot telemetry events.
pub const AUTOPILOT_LOG_TARGET: &str = "harness.runtime.autopilot";
/// Prefix required for ticket auto-merge target branches.
pub const INTEGRATION_BRANCH_PREFIX: &str = "integration/";
/// Critical risk trigger disallowed for auto-acceptance outside `dev`.
pub const CRITICAL_SECURITY_TRIGGER: &str = "authorization-security";
/// Non-critical risk triggers strictly disallowed from implicit auto-acceptance in `prod`.
const PROD_BLOCKED_RISK_TRIGGERS: [&str; 4] = [
    "authorization-security",
    "data-migration",
    "schema-change",
    "transactions",
];
/// Trusted GitHub/GitLab comment author associations for fix-forward triggers.
const TRUSTED_ASSOCIATIONS: [&str; 3] = ["OWNER", "MEMBER", "COLLABORATOR"];

/// Exclusive OS file lock ensuring at most one `auto_pilot` daemon runs per repository.
///
/// The kernel releases the lock automatically when the handle is dropped or the process exits.
#[derive(Debug)]
pub struct AutopilotLock {
    path: PathBuf,
    _file: File,
}

impl Drop for AutopilotLock {
    fn drop(&mut self) {
        // Explicit LOCK_UN releases the lock immediately even if a concurrently forked child
        // process has not yet reached exec() to close CLOEXEC descriptors.
        let _ = self._file.unlock();
    }
}

impl AutopilotLock {
    /// Attempt to acquire `<state_dir>/autopilot.lock` without blocking.
    ///
    /// # Errors
    /// Returns `ErrorCode::LeaseHeld` when another daemon instance holds the lock, or
    /// `ErrorCode::Internal` when the lock file cannot be opened or updated.
    pub fn acquire(state_dir: &Path) -> Result<Self, ErrorBody> {
        fs::create_dir_all(state_dir).map_err(|err| {
            failure(
                ErrorCode::Internal,
                FailureDomain::Infrastructure,
                false,
                format!(
                    "cannot create autopilot state directory {}: {err}",
                    state_dir.display()
                ),
                "ensure the runtime state directory is writable, then retry",
            )
        })?;
        let path = state_dir.join(AUTOPILOT_LOCK_FILE);
        let mut file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&path)
            .map_err(|err| {
                failure(
                    ErrorCode::Internal,
                    FailureDomain::Infrastructure,
                    false,
                    format!("cannot open autopilot lock {}: {err}", path.display()),
                    "ensure the runtime state directory supports file creation, then retry",
                )
            })?;
        match file.try_lock() {
            Ok(()) => {}
            Err(TryLockError::WouldBlock) => {
                tracing::warn!(
                    target: AUTOPILOT_LOG_TARGET,
                    lock_file = %path.display(),
                    "refusing to start second auto_pilot daemon: singleton lock is already held"
                );
                return Err(failure(
                    ErrorCode::LeaseHeld,
                    FailureDomain::Policy,
                    false,
                    format!(
                        "auto_pilot singleton lock {} is already held by another instance",
                        path.display()
                    ),
                    "stop the existing auto_pilot daemon before starting a new instance",
                ));
            }
            Err(TryLockError::Error(err)) => {
                return Err(failure(
                    ErrorCode::Internal,
                    FailureDomain::Infrastructure,
                    false,
                    format!("cannot lock {}: {err}", path.display()),
                    "ensure the filesystem supports OS file locks, then retry",
                ));
            }
        }
        let meta = format!("pid={}\n", std::process::id());
        if let Err(err) = file
            .set_len(0)
            .and_then(|()| file.seek(SeekFrom::Start(0)))
            .and_then(|_| file.write_all(meta.as_bytes()))
            .and_then(|()| file.sync_data())
        {
            return Err(failure(
                ErrorCode::Internal,
                FailureDomain::Infrastructure,
                false,
                format!("cannot write autopilot lock metadata: {err}"),
                "ensure the runtime state directory is writable, then retry",
            ));
        }
        tracing::info!(
            target: AUTOPILOT_LOG_TARGET,
            lock_file = %path.display(),
            pid = std::process::id(),
            "acquired auto_pilot singleton lock"
        );
        Ok(Self { path, _file: file })
    }

    #[must_use]
    pub fn path(&self) -> &Path {
        &self.path
    }
}

/// Deployment profile controlling `auto_pilot` risk acceptance and failure handling.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum AutopilotProfile {
    Dev,
    Stage,
    Prod,
}

impl AutopilotProfile {
    #[must_use]
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "dev" => Some(Self::Dev),
            "stage" => Some(Self::Stage),
            "prod" => Some(Self::Prod),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Dev => "dev",
            Self::Stage => "stage",
            Self::Prod => "prod",
        }
    }

    /// Whether `trigger` may be auto-accepted under this profile given `configured` triggers.
    #[must_use]
    pub fn allows_risk_trigger(self, trigger: &str, configured: &[String]) -> bool {
        if !configured.iter().any(|item| item == trigger) {
            return false;
        }
        match self {
            Self::Dev => true,
            Self::Stage => trigger != CRITICAL_SECURITY_TRIGGER,
            Self::Prod => !PROD_BLOCKED_RISK_TRIGGERS.contains(&trigger),
        }
    }

    /// Effective ticket-failure policy for this profile (`stop` | `defer` | `skip`).
    #[must_use]
    pub fn effective_failure_action(self, requested: &str, critical: bool) -> &'static str {
        match self {
            Self::Dev => match requested {
                "defer" => "defer",
                "skip" => "skip",
                _ => "stop",
            },
            Self::Stage => match requested {
                "defer" if !critical => "defer",
                _ => "stop",
            },
            Self::Prod => {
                if critical {
                    "stop"
                } else if requested == "defer" {
                    "defer"
                } else {
                    "stop"
                }
            }
        }
    }
}

/// Execution mode for processing queued epic tickets.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ExecutionMode {
    Sequential,
}

impl ExecutionMode {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Sequential => "sequential",
        }
    }
}

/// High-level lifecycle state of the `auto_pilot` engine.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum AutopilotState {
    Idle,
    Running,
    AwaitingHumanMerge,
    Stopped,
}

impl AutopilotState {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::Running => "running",
            Self::AwaitingHumanMerge => "awaiting_human_merge",
            Self::Stopped => "stopped",
        }
    }
}

/// Queued ticket descriptor supplied to [`AutopilotEngine::run_epic`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct QueuedTicket {
    pub ticket_id: String,
    pub depends_on: Vec<String>,
    pub branch: String,
    pub pr_number: Option<u64>,
    pub head_sha: String,
}

/// Outcome of executing a single ticket batch.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TicketRunOutcome {
    ReadyToMerge {
        pr_number: u64,
        head_sha: String,
    },
    Failed {
        reason: String,
        critical: bool,
        infrastructure: bool,
    },
}

/// Outcome of a head-pinned merge attempt into an `integration/*` branch.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum MergeOutcome {
    Merged { merge_commit: String },
    HeadShaMismatch { expected: String, actual: String },
}

/// Status of an epic ticket PR observed during `epic_reconcile`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PrStatus {
    Merged,
    OpenClean,
    InFlight,
    HardVeto { reason: String },
}

/// Snapshot of a PR belonging to an epic during `epic_reconcile`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EpicPrSnapshot {
    pub ticket_id: String,
    pub pr_number: u64,
    pub status: PrStatus,
}

/// Outcome of reconciling an epic's PRs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ReconcileOutcome {
    Clear,
    SoftDefer { in_flight_prs: Vec<u64> },
    HardVeto { reason: String, veto_count: u64 },
    BreakerTripped { reason: String, veto_count: u64 },
}

/// Request to open the final epic PR from `integration/*` into `base_branch`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FinalPrRequest {
    pub epic_id: String,
    pub integration_branch: String,
    pub base_branch: String,
    pub draft: bool,
    pub auto_merge: bool,
}

/// Result of opening the final integration PR.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FinalPrOpened {
    pub pr_number: u64,
    pub url: String,
    pub draft: bool,
    pub auto_merge: bool,
}

/// Infrastructure failure observation fed into the cross-batch platform breaker.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PlatformFailureEvent {
    pub batch_id: String,
    pub ticket_id: String,
    pub reason: String,
    pub is_infrastructure: bool,
    pub timestamp_secs: i64,
}

/// Fix-forward comment metadata validated by [`verify_trusted_fix_source`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TrustedFixComment {
    pub author: String,
    pub author_association: String,
    pub body: String,
}

/// Summary of an `auto_pilot` epic execution run.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AutopilotRunReport {
    pub saga_id: String,
    pub correlation_id: String,
    pub profile: AutopilotProfile,
    pub execution_mode: ExecutionMode,
    pub state: AutopilotState,
    pub merged_prs: Vec<u64>,
    pub skipped_prs: Vec<u64>,
    pub final_pr: Option<FinalPrOpened>,
    pub stop_reason: Option<String>,
    pub breaker: Option<String>,
}

/// Port over tracker/Git operations so `AutopilotEngine` can be tested cleanly without network I/O.
pub trait AutopilotTracker {
    /// Execute a queued ticket batch and report whether its PR is ready to merge.
    ///
    /// # Errors
    /// Returns a typed error when the tracker cannot start or query the ticket run.
    fn run_ticket(
        &mut self,
        ticket: &QueuedTicket,
        integration_branch: &str,
    ) -> Result<TicketRunOutcome, ErrorBody>;

    /// Attempt a head-pinned merge of `pr_number` into `target_branch`.
    ///
    /// # Errors
    /// Returns a typed error for transport or policy refusals; SHA drift is returned as
    /// [`MergeOutcome::HeadShaMismatch`].
    fn merge_ticket_pr(
        &mut self,
        pr_number: u64,
        expected_head_sha: &str,
        target_branch: &str,
    ) -> Result<MergeOutcome, ErrorBody>;

    /// Inspect PRs attached to `epic_id` for `epic_reconcile`.
    ///
    /// # Errors
    /// Returns a typed error if the tracker cannot list PRs.
    fn inspect_epic_prs(
        &mut self,
        epic_id: &str,
        integration_branch: &str,
    ) -> Result<Vec<EpicPrSnapshot>, ErrorBody>;

    /// Open the final integration PR targeting `base_branch` with `auto_merge == false`.
    ///
    /// # Errors
    /// Returns a typed error if the tracker cannot open the PR.
    fn open_final_pr(&mut self, request: &FinalPrRequest) -> Result<FinalPrOpened, ErrorBody>;
}

/// Hard guard forbidding auto-merge into `base_branch` or any branch outside `integration/*`.
///
/// # Errors
/// Returns `ErrorCode::InvariantViolation` when `target_branch` equals `base_branch` or does not
/// start with `"integration/"`.
pub fn guard_merge_target(target_branch: &str, base_branch: &str) -> Result<(), ErrorBody> {
    if target_branch == base_branch || !target_branch.starts_with(INTEGRATION_BRANCH_PREFIX) {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            target_branch,
            base_branch,
            "auto_pilot refused auto-merge into forbidden target branch"
        );
        return Err(failure(
            ErrorCode::InvariantViolation,
            FailureDomain::Policy,
            false,
            format!(
                "auto_pilot forbids auto-merge into {target_branch:?} (base_branch={base_branch:?}); \
                 only {INTEGRATION_BRANCH_PREFIX}* targets may be auto-merged"
            ),
            "target the epic integration/* branch for ticket merges and leave the final PR for human merge",
        )
        .with_fact("target_branch", target_branch)
        .with_fact("base_branch", base_branch));
    }
    Ok(())
}

/// Verify that a comment requesting a fix-forward comes from a trusted actor and association.
///
/// Rejections are ALWAYS logged at `Warning` level (never `Debug`) for audit visibility.
#[must_use]
pub fn verify_trusted_fix_source(comment: &TrustedFixComment, trusted_actors: &[&str]) -> bool {
    let assoc_ok = TRUSTED_ASSOCIATIONS
        .iter()
        .any(|allowed| allowed.eq_ignore_ascii_case(&comment.author_association));
    let actor_ok = trusted_actors.contains(&comment.author.as_str());
    if !assoc_ok || !actor_ok {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            author = %comment.author,
            author_association = %comment.author_association,
            "untrusted fix-forward source rejected"
        );
        return false;
    }
    true
}

/// Topologically sort queued tickets for deterministic sequential execution.
///
/// # Errors
/// Returns `ErrorCode::InvariantViolation` when a dependency is unknown or a cycle exists.
pub fn sort_tickets_sequential(tickets: &[QueuedTicket]) -> Result<Vec<QueuedTicket>, ErrorBody> {
    let by_id: BTreeMap<&str, &QueuedTicket> =
        tickets.iter().map(|t| (t.ticket_id.as_str(), t)).collect();
    let mut indegree: BTreeMap<&str, usize> = BTreeMap::new();
    let mut dependents: BTreeMap<&str, Vec<&str>> = BTreeMap::new();

    for ticket in tickets {
        indegree.entry(ticket.ticket_id.as_str()).or_insert(0);
        let mut seen = BTreeSet::new();
        for dep in &ticket.depends_on {
            if !by_id.contains_key(dep.as_str()) {
                return Err(failure(
                    ErrorCode::InvariantViolation,
                    FailureDomain::Policy,
                    false,
                    format!(
                        "ticket {} depends on unknown ticket {dep}",
                        ticket.ticket_id
                    ),
                    "include the dependency ticket in the epic queue or fix its dependency list",
                ));
            }
            if seen.insert(dep.as_str()) {
                *indegree.entry(ticket.ticket_id.as_str()).or_insert(0) += 1;
                dependents
                    .entry(dep.as_str())
                    .or_default()
                    .push(ticket.ticket_id.as_str());
            }
        }
    }

    let mut ready: VecDeque<&str> = indegree
        .iter()
        .filter_map(|(&id, &deg)| (deg == 0).then_some(id))
        .collect();
    let mut ordered = Vec::with_capacity(tickets.len());

    while let Some(id) = ready.pop_front() {
        ordered.push(by_id[id].clone());
        if let Some(children) = dependents.get(id) {
            for &child in children {
                let deg = indegree.get_mut(child).expect("child exists in indegree");
                *deg -= 1;
                if *deg == 0 {
                    ready.push_back(child);
                }
            }
        }
    }

    if ordered.len() != tickets.len() {
        return Err(failure(
            ErrorCode::InvariantViolation,
            FailureDomain::Policy,
            false,
            "dependency cycle detected in auto_pilot ticket queue",
            "break the cyclic dependency before starting auto_pilot",
        ));
    }
    Ok(ordered)
}

/// Build the compact stage strip for `saga_id` from `saga_steps`.
///
/// Returns `{"known": false, "stages": [], "reason": "no_stage_events"}` when the saga has no
/// recorded step rows.
///
/// # Errors
/// Returns a store error if `saga_steps` cannot be queried.
pub fn stage_strip_for_saga(conn: &Connection, saga_id: &str) -> Result<Value, ErrorBody> {
    let replay = match saga::replay_saga(conn, saga_id) {
        Ok(replay) => replay,
        Err(err) if err.code == ErrorCode::NotFound => {
            return Ok(json!({
                "known": false,
                "stages": [],
                "reason": "no_stage_events",
            }));
        }
        Err(err) => return Err(err),
    };
    if replay.steps.is_empty() {
        return Ok(json!({
            "known": false,
            "stages": [],
            "reason": "no_stage_events",
        }));
    }
    let mut buckets: BTreeMap<String, (String, u64, String)> = BTreeMap::new();
    for step in replay.steps {
        let rank = |state: &str| match state {
            "failed" => 4,
            "compensating" | "compensated" => 3,
            "completed" | "skipped" => 2,
            "running" | "pending" => 1,
            _ => 0,
        };
        let state = step.state.as_str().to_owned();
        buckets
            .entry(step.step_name)
            .and_modify(|entry| {
                if rank(&state) > rank(&entry.0) {
                    entry.0 = state.clone();
                }
                entry.1 += 1;
                entry.2 = step.updated_at.clone();
            })
            .or_insert((state, 1, step.updated_at));
    }
    let stages: Vec<Value> = buckets
        .into_iter()
        .map(|(stage, (status, count, last_timestamp))| {
            json!({
                "stage": stage,
                "status": status,
                "count": count,
                "last_timestamp": last_timestamp,
            })
        })
        .collect();
    Ok(json!({
        "known": true,
        "stages": stages,
    }))
}

/// Stateful `auto_pilot` engine executing the `epic_autopilot` saga contour.
#[derive(Debug)]
pub struct AutopilotEngine {
    policy: AutopilotPolicyConfig,
    profile: AutopilotProfile,
    execution_mode: ExecutionMode,
    state: AutopilotState,
    veto_count: u64,
    platform_failures: Vec<PlatformFailureEvent>,
}

impl AutopilotEngine {
    /// Create a new engine validated against `policy`.
    ///
    /// # Errors
    /// Returns `ErrorCode::InvariantViolation` if `policy.profile` is unknown.
    pub fn new(policy: AutopilotPolicyConfig) -> Result<Self, ErrorBody> {
        let profile = AutopilotProfile::parse(&policy.profile).ok_or_else(|| {
            failure(
                ErrorCode::InvariantViolation,
                FailureDomain::Policy,
                false,
                format!("unknown auto_pilot profile {:?}", policy.profile),
                "configure autopilot_policy.profile as dev, stage, or prod",
            )
        })?;
        Ok(Self {
            policy,
            profile,
            execution_mode: ExecutionMode::Sequential,
            state: AutopilotState::Idle,
            veto_count: 0,
            platform_failures: Vec::new(),
        })
    }

    #[must_use]
    pub const fn profile(&self) -> AutopilotProfile {
        self.profile
    }

    #[must_use]
    pub const fn execution_mode(&self) -> ExecutionMode {
        self.execution_mode
    }

    #[must_use]
    pub const fn state(&self) -> AutopilotState {
        self.state
    }

    #[must_use]
    pub const fn veto_count(&self) -> u64 {
        self.veto_count
    }

    #[must_use]
    pub fn allows_risk_trigger(&self, trigger: &str) -> bool {
        self.profile
            .allows_risk_trigger(trigger, &self.policy.auto_accept_risk_triggers)
    }

    #[must_use]
    pub fn effective_failure_action(&self, critical: bool) -> &'static str {
        self.profile
            .effective_failure_action(&self.policy.on_ticket_failure, critical)
    }

    /// Record a sealed `autopilot-stop` event (without top-level `"path"`) and enter `Stopped`.
    ///
    /// # Errors
    /// Returns an audit/store error if the record cannot be sealed.
    pub fn record_stop(
        &mut self,
        conn: &Connection,
        at: &str,
        saga_id: &str,
        correlation_id: &str,
        reason: &str,
        epic_id: &str,
    ) -> Result<i64, ErrorBody> {
        self.state = AutopilotState::Stopped;
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            saga_id,
            correlation_id,
            epic_id,
            reason,
            "auto_pilot stopped"
        );
        audit::append_autopilot_stop(
            conn,
            at,
            &json!({
                "saga_id": saga_id,
                "correlation_id": correlation_id,
                "epic_id": epic_id,
                "reason": reason,
                "profile": self.profile.as_str(),
            }),
        )
    }

    /// Record a sealed `autopilot-breaker` + `autopilot-stop` pair and enter `Stopped`.
    ///
    /// # Errors
    /// Returns an audit/store error if either record cannot be sealed.
    #[allow(clippy::too_many_arguments)]
    pub fn trip_breaker(
        &mut self,
        conn: &Connection,
        at: &str,
        saga_id: &str,
        correlation_id: &str,
        breaker: &str,
        reason: &str,
        threshold: u64,
        count: u64,
        epic_id: &str,
    ) -> Result<(), ErrorBody> {
        self.state = AutopilotState::Stopped;
        let details = json!({
            "saga_id": saga_id,
            "correlation_id": correlation_id,
            "breaker": breaker,
            "reason": reason,
            "threshold": threshold,
            "count": count,
            "epic_id": epic_id,
            "profile": self.profile.as_str(),
        });
        tracing::error!(
            target: AUTOPILOT_LOG_TARGET,
            saga_id,
            correlation_id,
            epic_id,
            breaker,
            reason,
            threshold,
            count,
            "auto_pilot circuit breaker tripped"
        );
        audit::append_autopilot_breaker(conn, at, &details)?;
        audit::append_autopilot_stop(conn, at, &details)?;
        Ok(())
    }

    /// Reconcile an epic's PR snapshot.
    ///
    /// `InFlight` PRs produce [`ReconcileOutcome::SoftDefer`] and do NOT increment `veto_count`.
    /// Hard vetoes increment `veto_count`; reaching `veto_breaker_threshold` trips `veto_breaker`
    /// and seals both `autopilot-breaker` and `autopilot-stop` in `audit`.
    ///
    /// # Errors
    /// Returns an audit/store error if breaker events cannot be sealed.
    pub fn reconcile_prs(
        &mut self,
        conn: &Connection,
        at: &str,
        saga_id: &str,
        correlation_id: &str,
        epic_id: &str,
        prs: &[EpicPrSnapshot],
    ) -> Result<ReconcileOutcome, ErrorBody> {
        let mut in_flight = Vec::new();
        let mut hard_veto: Option<String> = None;

        for pr in prs {
            match &pr.status {
                PrStatus::InFlight => in_flight.push(pr.pr_number),
                PrStatus::HardVeto { reason } => {
                    if hard_veto.is_none() {
                        hard_veto = Some(reason.clone());
                    }
                }
                PrStatus::Merged | PrStatus::OpenClean => {}
            }
        }

        if let Some(reason) = hard_veto {
            self.veto_count += 1;
            if self.veto_count >= self.policy.veto_breaker_threshold {
                self.trip_breaker(
                    conn,
                    at,
                    saga_id,
                    correlation_id,
                    "veto_breaker",
                    &reason,
                    self.policy.veto_breaker_threshold,
                    self.veto_count,
                    epic_id,
                )?;
                return Ok(ReconcileOutcome::BreakerTripped {
                    reason,
                    veto_count: self.veto_count,
                });
            }
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                correlation_id,
                epic_id,
                veto_count = self.veto_count,
                threshold = self.policy.veto_breaker_threshold,
                reason = %reason,
                "epic_reconcile recorded hard veto"
            );
            return Ok(ReconcileOutcome::HardVeto {
                reason,
                veto_count: self.veto_count,
            });
        }

        if !in_flight.is_empty() {
            tracing::info!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                correlation_id,
                epic_id,
                in_flight_count = in_flight.len(),
                veto_count = self.veto_count,
                "epic_reconcile soft-deferred in-flight PRs without consuming veto_breaker"
            );
            return Ok(ReconcileOutcome::SoftDefer {
                in_flight_prs: in_flight,
            });
        }

        Ok(ReconcileOutcome::Clear)
    }

    /// Observe a failure for the cross-batch `platform_breaker`.
    ///
    /// Code defects (`is_infrastructure == false`) are ignored. When distinct failing batches
    /// within `window_seconds` reach `failure_threshold`, the breaker trips and stops `auto_pilot`.
    /// Returns `Ok(true)` when the breaker tripped on this observation.
    ///
    /// # Errors
    /// Returns an audit/store error if breaker events cannot be sealed.
    pub fn observe_platform_failure(
        &mut self,
        conn: &Connection,
        at: &str,
        saga_id: &str,
        correlation_id: &str,
        epic_id: &str,
        event: PlatformFailureEvent,
    ) -> Result<bool, ErrorBody> {
        if !self.policy.platform_breaker.enabled || !event.is_infrastructure {
            return Ok(false);
        }
        let window_start = event.timestamp_secs.saturating_sub(
            i64::try_from(self.policy.platform_breaker.window_seconds).unwrap_or(i64::MAX),
        );
        self.platform_failures
            .retain(|item| item.timestamp_secs >= window_start);
        self.platform_failures.push(event.clone());

        let distinct_batches: BTreeSet<&str> = self
            .platform_failures
            .iter()
            .map(|item| item.batch_id.as_str())
            .collect();
        let count = u64::try_from(distinct_batches.len()).unwrap_or(u64::MAX);
        if count >= self.policy.platform_breaker.failure_threshold {
            self.trip_breaker(
                conn,
                at,
                saga_id,
                correlation_id,
                "platform_breaker",
                &event.reason,
                self.policy.platform_breaker.failure_threshold,
                count,
                epic_id,
            )?;
            return Ok(true);
        }
        Ok(false)
    }

    /// Enforce `max_fix_chain_steps` before starting another fix-forward step.
    ///
    /// Returns `Ok(true)` when allowed, or `Ok(false)` after recording `autopilot-stop`.
    ///
    /// # Errors
    /// Returns an audit/store error if the stop event cannot be sealed.
    pub fn check_fix_chain_limit(
        &mut self,
        conn: &Connection,
        at: &str,
        saga_id: &str,
        correlation_id: &str,
        epic_id: &str,
        steps_taken: u64,
    ) -> Result<bool, ErrorBody> {
        if steps_taken > self.policy.max_fix_chain_steps {
            self.record_stop(
                conn,
                at,
                saga_id,
                correlation_id,
                &format!(
                    "max_fix_chain_steps exceeded ({steps_taken} > {})",
                    self.policy.max_fix_chain_steps
                ),
                epic_id,
            )?;
            return Ok(false);
        }
        Ok(true)
    }

    /// Drive a full sequential `epic_autopilot` cycle against `tracker`.
    ///
    /// Merges queued ticket PRs only into `integration_branch` (never `base_branch`), reconciles
    /// epic PRs, opens the final PR into `base_branch` with `auto_merge: false`, journals
    /// `await_human_merge`, and transitions to [`AutopilotState::AwaitingHumanMerge`].
    ///
    /// # Errors
    /// Returns an error if a saga transition, audit write, or hard merge-target guard fails.
    #[allow(clippy::too_many_arguments, clippy::too_many_lines)]
    pub fn run_epic(
        &mut self,
        conn: &Connection,
        tracker: &mut impl AutopilotTracker,
        epic_id: &str,
        saga_id: &str,
        correlation_id: &str,
        integration_branch: &str,
        base_branch: &str,
        tickets: &[QueuedTicket],
        at: &str,
    ) -> Result<AutopilotRunReport, ErrorBody> {
        self.state = AutopilotState::Running;
        let mut merged_prs = Vec::new();
        let mut skipped_prs = Vec::new();

        // Guard ticket merge target up front so no ticket PR can ever target base_branch.
        guard_merge_target(integration_branch, base_branch)?;

        run_step(
            conn,
            saga_id,
            &format!("{saga_id}:intake"),
            "intake",
            &format!("{saga_id}:intake"),
            &json!({
                "epic_id": epic_id,
                "correlation_id": correlation_id,
                "profile": self.profile.as_str(),
                "mode": self.execution_mode.as_str(),
                "ticket_count": tickets.len(),
            }),
            at,
            || Ok(json!({ "accepted": true })),
        )?;

        let ordered = match sort_tickets_sequential(tickets) {
            Ok(ordered) => ordered,
            Err(err) => {
                let reason = err.message.clone();
                self.record_stop(conn, at, saga_id, correlation_id, &reason, epic_id)?;
                return Ok(AutopilotRunReport {
                    saga_id: saga_id.to_owned(),
                    correlation_id: correlation_id.to_owned(),
                    profile: self.profile,
                    execution_mode: self.execution_mode,
                    state: self.state,
                    merged_prs,
                    skipped_prs,
                    final_pr: None,
                    stop_reason: Some(reason),
                    breaker: None,
                });
            }
        };

        run_step(
            conn,
            saga_id,
            &format!("{saga_id}:sort_deps"),
            "sort_deps",
            &format!("{saga_id}:sort_deps"),
            &json!({ "order": ordered.iter().map(|t| &t.ticket_id).collect::<Vec<_>>() }),
            at,
            || Ok(json!({ "sorted": true })),
        )?;

        for ticket in &ordered {
            let run_step_id = format!("{saga_id}:run:{}", ticket.ticket_id);
            let run_result = start_step(
                conn,
                saga_id,
                &run_step_id,
                "run_ticket",
                &run_step_id,
                &json!({ "ticket_id": ticket.ticket_id, "branch": ticket.branch }),
                at,
            )?;
            let outcome = tracker.run_ticket(ticket, integration_branch)?;
            match outcome {
                TicketRunOutcome::ReadyToMerge {
                    pr_number,
                    head_sha,
                } => {
                    saga::complete_step(
                        conn,
                        &run_result,
                        &json!({ "pr_number": pr_number, "head_sha": head_sha }),
                        at,
                    )?;
                    let merge_step_id = format!("{saga_id}:merge:{}", ticket.ticket_id);
                    let merge_step = start_step(
                        conn,
                        saga_id,
                        &merge_step_id,
                        "merge_ticket_pr",
                        &merge_step_id,
                        &json!({
                            "pr_number": pr_number,
                            "expected_head_sha": head_sha,
                            "target_branch": integration_branch,
                        }),
                        at,
                    )?;
                    guard_merge_target(integration_branch, base_branch)?;
                    match tracker.merge_ticket_pr(pr_number, &head_sha, integration_branch)? {
                        MergeOutcome::Merged { merge_commit } => {
                            saga::complete_step(
                                conn,
                                &merge_step,
                                &json!({ "pr_number": pr_number, "merge_commit": merge_commit }),
                                at,
                            )?;
                            merged_prs.push(pr_number);
                        }
                        MergeOutcome::HeadShaMismatch { expected, actual } => {
                            tracing::warn!(
                                target: AUTOPILOT_LOG_TARGET,
                                saga_id,
                                correlation_id,
                                pr_number,
                                expected_head_sha = %expected,
                                actual_head_sha = %actual,
                                "head_sha drift (409): skipping ticket merge without crossing pivot"
                            );
                            saga::fail_step(
                                conn,
                                &merge_step,
                                &json!({
                                    "reason": "head-sha-drift",
                                    "http_status": 409,
                                    "expected": expected,
                                    "actual": actual,
                                }),
                                at,
                            )?;
                            skipped_prs.push(pr_number);
                        }
                    }
                }
                TicketRunOutcome::Failed {
                    reason,
                    critical,
                    infrastructure,
                } => {
                    saga::fail_step(
                        conn,
                        &run_result,
                        &json!({ "reason": reason, "critical": critical }),
                        at,
                    )?;
                    if infrastructure
                        && self.observe_platform_failure(
                            conn,
                            at,
                            saga_id,
                            correlation_id,
                            epic_id,
                            PlatformFailureEvent {
                                batch_id: format!("batch:{}", ticket.ticket_id),
                                ticket_id: ticket.ticket_id.clone(),
                                reason: reason.clone(),
                                is_infrastructure: true,
                                timestamp_secs: time::parse_rfc3339(at)
                                    .unwrap_or_else(time::now_micros)
                                    .div_euclid(1_000_000),
                            },
                        )?
                    {
                        return Ok(AutopilotRunReport {
                            saga_id: saga_id.to_owned(),
                            correlation_id: correlation_id.to_owned(),
                            profile: self.profile,
                            execution_mode: self.execution_mode,
                            state: self.state,
                            merged_prs,
                            skipped_prs,
                            final_pr: None,
                            stop_reason: Some(reason),
                            breaker: Some("platform_breaker".to_owned()),
                        });
                    }
                    let action = self.effective_failure_action(critical);
                    if action == "stop" {
                        self.record_stop(conn, at, saga_id, correlation_id, &reason, epic_id)?;
                        return Ok(AutopilotRunReport {
                            saga_id: saga_id.to_owned(),
                            correlation_id: correlation_id.to_owned(),
                            profile: self.profile,
                            execution_mode: self.execution_mode,
                            state: self.state,
                            merged_prs,
                            skipped_prs,
                            final_pr: None,
                            stop_reason: Some(reason),
                            breaker: None,
                        });
                    }
                }
            }
        }

        let snapshots = tracker.inspect_epic_prs(epic_id, integration_branch)?;
        let reconcile_step_id = format!("{saga_id}:epic_reconcile");
        let reconcile_step = start_step(
            conn,
            saga_id,
            &reconcile_step_id,
            "epic_reconcile",
            &reconcile_step_id,
            &json!({ "epic_id": epic_id, "pr_count": snapshots.len() }),
            at,
        )?;
        match self.reconcile_prs(conn, at, saga_id, correlation_id, epic_id, &snapshots)? {
            ReconcileOutcome::BreakerTripped { reason, veto_count } => {
                saga::fail_step(
                    conn,
                    &reconcile_step,
                    &json!({ "reason": reason, "veto_count": veto_count }),
                    at,
                )?;
                return Ok(AutopilotRunReport {
                    saga_id: saga_id.to_owned(),
                    correlation_id: correlation_id.to_owned(),
                    profile: self.profile,
                    execution_mode: self.execution_mode,
                    state: self.state,
                    merged_prs,
                    skipped_prs,
                    final_pr: None,
                    stop_reason: Some(reason),
                    breaker: Some("veto_breaker".to_owned()),
                });
            }
            ReconcileOutcome::HardVeto { reason, veto_count } => {
                saga::fail_step(
                    conn,
                    &reconcile_step,
                    &json!({ "outcome": "hard_veto", "reason": reason, "veto_count": veto_count }),
                    at,
                )?;
                self.state = AutopilotState::Idle;
                return Ok(AutopilotRunReport {
                    saga_id: saga_id.to_owned(),
                    correlation_id: correlation_id.to_owned(),
                    profile: self.profile,
                    execution_mode: self.execution_mode,
                    state: self.state,
                    merged_prs,
                    skipped_prs,
                    final_pr: None,
                    stop_reason: Some(reason),
                    breaker: None,
                });
            }
            ReconcileOutcome::SoftDefer { in_flight_prs } => {
                saga::complete_step(
                    conn,
                    &reconcile_step,
                    &json!({ "outcome": "soft_defer", "in_flight_prs": in_flight_prs }),
                    at,
                )?;
                self.state = AutopilotState::Idle;
                return Ok(AutopilotRunReport {
                    saga_id: saga_id.to_owned(),
                    correlation_id: correlation_id.to_owned(),
                    profile: self.profile,
                    execution_mode: self.execution_mode,
                    state: self.state,
                    merged_prs,
                    skipped_prs,
                    final_pr: None,
                    stop_reason: None,
                    breaker: None,
                });
            }
            ReconcileOutcome::Clear => {
                saga::complete_step(conn, &reconcile_step, &json!({ "outcome": "clear" }), at)?;
            }
        }

        let request = FinalPrRequest {
            epic_id: epic_id.to_owned(),
            integration_branch: integration_branch.to_owned(),
            base_branch: base_branch.to_owned(),
            draft: self.policy.final_pr_mode == "draft",
            auto_merge: false,
        };
        let open_step_id = format!("{saga_id}:open_integration_pr");
        let open_step = start_step(
            conn,
            saga_id,
            &open_step_id,
            "open_integration_pr",
            &open_step_id,
            &json!({
                "integration_branch": integration_branch,
                "base_branch": base_branch,
                "draft": request.draft,
                "auto_merge": false,
            }),
            at,
        )?;
        let opened = tracker.open_final_pr(&request)?;
        if opened.auto_merge {
            return Err(failure(
                ErrorCode::InvariantViolation,
                FailureDomain::Policy,
                false,
                format!(
                    "tracker returned auto_merge=true for final PR #{} into {base_branch}",
                    opened.pr_number
                ),
                "auto-merge of the final integration PR into base_branch is forbidden",
            ));
        }
        saga::complete_step(
            conn,
            &open_step,
            &json!({
                "pr_number": opened.pr_number,
                "url": opened.url,
                "draft": opened.draft,
                "auto_merge": false,
            }),
            at,
        )?;

        run_step(
            conn,
            saga_id,
            &format!("{saga_id}:await_human_merge"),
            "await_human_merge",
            &format!("{saga_id}:await_human_merge"),
            &json!({ "pr_number": opened.pr_number, "base_branch": base_branch }),
            at,
            || Ok(json!({ "status": "awaiting_human_merge" })),
        )?;
        self.state = AutopilotState::AwaitingHumanMerge;
        tracing::info!(
            target: AUTOPILOT_LOG_TARGET,
            saga_id,
            correlation_id,
            epic_id,
            pr_number = opened.pr_number,
            base_branch,
            "final integration PR opened with auto_merge=false; awaiting human merge"
        );
        Ok(AutopilotRunReport {
            saga_id: saga_id.to_owned(),
            correlation_id: correlation_id.to_owned(),
            profile: self.profile,
            execution_mode: self.execution_mode,
            state: self.state,
            merged_prs,
            skipped_prs,
            final_pr: Some(opened),
            stop_reason: None,
            breaker: None,
        })
    }
}

fn start_step(
    conn: &Connection,
    saga_id: &str,
    step_id: &str,
    step_name: &str,
    idempotency_key: &str,
    payload: &Value,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    let spec = BeginStep {
        step_id,
        saga_id,
        contour: SagaContour::EpicAutopilot,
        step_name,
        idempotency_key,
        payload,
    };
    match saga::begin_step(conn, &spec, at)? {
        BeginOutcome::Started(step) | BeginOutcome::InProgress(step) => {
            if step.state == StepState::Failed {
                saga::retry_forward(conn, &step, at)
            } else if step.state == StepState::Pending {
                saga::mark_running(conn, &step, None, at)
            } else {
                Ok(step)
            }
        }
        BeginOutcome::AlreadyDone(step) => Ok(step),
    }
}

#[allow(clippy::too_many_arguments)]
fn run_step(
    conn: &Connection,
    saga_id: &str,
    step_id: &str,
    step_name: &str,
    idempotency_key: &str,
    payload: &Value,
    at: &str,
    work: impl FnOnce() -> Result<Value, ErrorBody>,
) -> Result<SagaStep, ErrorBody> {
    let step = start_step(
        conn,
        saga_id,
        step_id,
        step_name,
        idempotency_key,
        payload,
        at,
    )?;
    if step.state == StepState::Completed {
        return Ok(step);
    }
    let result = work()?;
    saga::complete_step(conn, &step, &result, at)
}
