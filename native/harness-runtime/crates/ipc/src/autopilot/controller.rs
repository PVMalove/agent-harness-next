// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Shared `AutopilotController` managing the singleton `autopilot.lock`, background
//! `epic_autopilot` runner threads, `Recovery` contour transitions, and `saga.status` projections.

use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::{Value, json};
use state::autopilot::{
    AUTOPILOT_LOG_TARGET, AutopilotEngine, AutopilotLock, AutopilotRunReport, AutopilotState,
    AutopilotTracker, QueuedTicket, guard_merge_target,
};
use state::executions;
use state::orchestration_config::parse_orchestration_config;
use state::saga::{self, SagaContour};
use state::time::{iso_now, now_micros};

use super::tracker::CliAutopilotTracker;
use super::{
    ProcessCommandRunner, record_recovery_step, repo_root_from_state_dir, sanitize_stderr,
    validate_branch_name, validate_identifier, validate_worker_command,
};

/// Polling cadence while the embedded singleton daemon thread waits for shutdown.
const DAEMON_POLL: Duration = Duration::from_millis(25);

/// Validated input specification for one `epic_autopilot` run.
#[derive(Clone, Debug)]
pub struct EpicRunSpec {
    pub epic_id: String,
    pub integration_branch: String,
    pub base_branch: String,
    pub tickets: Vec<QueuedTicket>,
    pub correlation_id: String,
}

struct ActiveRun {
    epic_id: String,
    saga_id: String,
    correlation_id: String,
    integration_branch: String,
    base_branch: String,
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

#[derive(Default)]
struct ControllerState {
    repo_root: Option<PathBuf>,
    daemon_handle: Option<JoinHandle<()>>,
    daemon_stop: Option<Arc<AtomicBool>>,
    active: Option<ActiveRun>,
    last_report: Option<AutopilotRunReport>,
    last_stopped_saga_id: Option<String>,
    last_error: Option<String>,
    run_seq: u64,
}

/// Shared runtime controller owning the singleton `auto_pilot` lock, embedded daemon thread,
/// active epic runner, and read-only `saga_steps` inspection seam.
pub struct AutopilotController {
    state_dir: Option<PathBuf>,
    state: Arc<Mutex<ControllerState>>,
}

impl fmt::Debug for AutopilotController {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("AutopilotController")
            .field("state_dir", &self.state_dir)
            .finish()
    }
}

impl Default for AutopilotController {
    fn default() -> Self {
        Self::none()
    }
}

impl AutopilotController {
    #[must_use]
    pub fn new(state_dir: Option<PathBuf>, repo_root: Option<PathBuf>) -> Self {
        let derived_root =
            repo_root.or_else(|| state_dir.as_deref().and_then(repo_root_from_state_dir));
        Self {
            state_dir,
            state: Arc::new(Mutex::new(ControllerState {
                repo_root: derived_root,
                ..ControllerState::default()
            })),
        }
    }

    #[must_use]
    pub fn none() -> Self {
        Self::new(None, None)
    }

    /// Record the repository root served by this runtime instance.
    pub fn set_repo_root(&self, repo_root: &Path) {
        let mut guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.repo_root = Some(repo_root.to_path_buf());
    }

    fn require_state_dir(&self, op: &str) -> Result<PathBuf, ErrorBody> {
        self.state_dir.clone().ok_or_else(|| {
            ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                format!("{op} requires a runtime serving a store"),
                "start harness-runtime serve on a repository with an initialized runtime store",
            )
        })
    }

    fn load_policy(repo: &Path) -> Option<state::orchestration_config::OrchestrationConfig> {
        let path = repo.join(".harness").join("orchestration.json");
        let text = fs::read_to_string(path).ok()?;
        let value = serde_json::from_str::<Value>(&text).ok()?;
        parse_orchestration_config(&value).ok()
    }

    fn load_project_base_branch(repo: &Path) -> String {
        let path = repo.join(".harness").join("project.json");
        fs::read_to_string(path)
            .ok()
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
            .and_then(|v| {
                v.get("base_branch")
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
            })
            .unwrap_or_else(|| "master".to_owned())
    }

    /// Start the embedded singleton daemon lock holder when `<repo>/.harness/orchestration.json`
    /// selects `approval_policy == "auto_pilot"`. Returns `Ok(false)` for all other policies.
    ///
    /// # Errors
    /// Returns `ErrorCode::LeaseHeld` if another daemon instance already holds `autopilot.lock`.
    pub fn maybe_start_daemon(
        &self,
        repo: &Path,
        stop: Arc<AtomicBool>,
    ) -> Result<bool, ErrorBody> {
        self.set_repo_root(repo);
        let Some(ref state_dir) = self.state_dir else {
            return Ok(false);
        };
        let Some(config) = Self::load_policy(repo) else {
            return Ok(false);
        };
        if config.approval_policy != "auto_pilot" {
            return Ok(false);
        }
        let lock = AutopilotLock::acquire(state_dir)?;
        let profile = config.autopilot_policy.profile;
        let stop_flag = Arc::clone(&stop);
        let handle = thread::Builder::new()
            .name("harness-autopilot".to_owned())
            .spawn(move || {
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    profile = %profile,
                    lock_file = %lock.path().display(),
                    "auto_pilot daemon started"
                );
                while !stop_flag.load(Ordering::Relaxed) {
                    thread::sleep(DAEMON_POLL);
                }
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    profile = %profile,
                    "auto_pilot daemon stopping"
                );
                drop(lock);
            })
            .map_err(|err| {
                ErrorBody::new(
                    ErrorCode::Internal,
                    FailureDomain::Infrastructure,
                    false,
                    format!("cannot spawn harness-autopilot thread: {err}"),
                    "retry starting harness-runtime serve",
                )
            })?;
        let mut guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.daemon_handle = Some(handle);
        guard.daemon_stop = Some(stop);
        Ok(true)
    }

    /// Start an `epic_autopilot` run in the background using [`CliAutopilotTracker`].
    ///
    /// # Errors
    /// Returns typed errors on policy refusal, missing state/repo, invalid payload, disallowed
    /// `worker_command`, or when another epic run or lock holder is already active.
    pub fn start_epic(
        &self,
        payload: Option<&Value>,
        correlation_id: &str,
    ) -> Result<Value, ErrorBody> {
        let state_dir = self.require_state_dir("autopilot.start")?;
        let repo_root = {
            let guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            guard
                .repo_root
                .clone()
                .or_else(|| repo_root_from_state_dir(&state_dir))
        }
        .ok_or_else(|| {
            ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                "autopilot.start requires a configured repository root",
                "start harness-runtime serve --repo <repo>",
            )
        })?;
        let Some(config) = Self::load_policy(&repo_root) else {
            return Err(ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                "cannot read valid .harness/orchestration.json",
                "configure .harness/orchestration.json with approval_policy=\"auto_pilot\"",
            ));
        };
        if config.approval_policy != "auto_pilot" {
            return Err(ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                format!(
                    "autopilot.start requires approval_policy=\"auto_pilot\", found {:?}",
                    config.approval_policy
                ),
                "set approval_policy to \"auto_pilot\" in .harness/orchestration.json and restart serve",
            ));
        }
        let obj = payload.and_then(Value::as_object).ok_or_else(|| {
            ErrorBody::malformed(
                "autopilot.start requires a JSON object payload",
                "send {\"epic_id\", \"integration_branch\", \"base_branch\", \"tickets\"}",
            )
        })?;
        let epic_id = obj
            .get("epic_id")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                ErrorBody::malformed("epic_id must be a non-empty string", "pass epic_id")
            })?
            .to_owned();
        validate_identifier("epic_id", &epic_id)?;

        let integration_branch = obj
            .get("integration_branch")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                ErrorBody::malformed(
                    "integration_branch must be a non-empty integration/* branch name",
                    "pass integration_branch",
                )
            })?
            .to_owned();
        validate_branch_name("integration_branch", &integration_branch)?;

        let base_branch = obj
            .get("base_branch")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .map_or_else(|| Self::load_project_base_branch(&repo_root), str::to_owned);
        validate_branch_name("base_branch", &base_branch)?;
        guard_merge_target(&integration_branch, &base_branch)?;

        let mut tickets = Vec::new();
        if let Some(arr) = obj.get("tickets").and_then(Value::as_array) {
            for item in arr {
                let ticket_id = item
                    .get("ticket_id")
                    .and_then(Value::as_str)
                    .ok_or_else(|| {
                        ErrorBody::malformed(
                            "each ticket must contain a non-empty ticket_id",
                            "pass valid ticket descriptors",
                        )
                    })?
                    .to_owned();
                validate_identifier("ticket_id", &ticket_id)?;

                let branch = item
                    .get("branch")
                    .and_then(Value::as_str)
                    .ok_or_else(|| {
                        ErrorBody::malformed(
                            "each ticket must contain a non-empty branch",
                            "pass valid ticket descriptors",
                        )
                    })?
                    .to_owned();
                validate_branch_name("ticket.branch", &branch)?;

                let depends_on = item
                    .get("depends_on")
                    .and_then(Value::as_array)
                    .map(|deps| {
                        deps.iter()
                            .filter_map(Value::as_str)
                            .map(str::to_owned)
                            .collect()
                    })
                    .unwrap_or_default();
                let pr_number = item.get("pr_number").and_then(Value::as_u64);
                let head_sha = item
                    .get("head_sha")
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_owned();
                tickets.push(QueuedTicket {
                    ticket_id,
                    depends_on,
                    branch,
                    pr_number,
                    head_sha,
                });
            }
        }
        let worker_command: Option<Vec<String>> = match obj.get("worker_command") {
            None | Some(Value::Null) => None,
            Some(Value::Array(arr)) => {
                let parsed: Vec<String> = arr
                    .iter()
                    .map(|v| {
                        v.as_str().map(str::to_owned).ok_or_else(|| {
                            ErrorBody::malformed(
                                "worker_command must be an array of strings",
                                "pass literal string arguments in worker_command",
                            )
                        })
                    })
                    .collect::<Result<_, _>>()?;
                if parsed.is_empty() {
                    None
                } else {
                    validate_worker_command(&parsed)?;
                    Some(parsed)
                }
            }
            Some(_) => {
                return Err(ErrorBody::malformed(
                    "worker_command must be an array of strings",
                    "pass literal string arguments in worker_command",
                ));
            }
        };

        let policy = config.autopilot_policy;
        let engine = AutopilotEngine::new(policy)?;
        let runner = ProcessCommandRunner::default();
        let spec = EpicRunSpec {
            epic_id,
            integration_branch,
            base_branch,
            tickets,
            correlation_id: correlation_id.to_owned(),
        };
        self.start_epic_with_tracker(spec, engine, move |saga_id, base, stop| {
            CliAutopilotTracker::new(
                runner,
                repo_root.clone(),
                Some(state_dir.clone()),
                saga_id,
                base,
                worker_command.clone(),
                stop,
            )
        })
    }

    /// Spawn a background `epic_autopilot` run with a caller-supplied [`AutopilotTracker`] factory.
    ///
    /// Guarantees `autopilot.lock` is held (either by the embedded daemon thread or acquired for
    /// this run), generates a restart-unique `saga_id`, propagates the tracing correlation span
    /// into the worker thread, and records `Recovery` contour transitions outside the state mutex.
    ///
    /// # Errors
    /// Returns `ErrorCode::LeaseHeld` if another epic run or external process holds `autopilot.lock`.
    pub fn start_epic_with_tracker<T, F>(
        &self,
        spec: EpicRunSpec,
        mut engine: AutopilotEngine,
        tracker_factory: F,
    ) -> Result<Value, ErrorBody>
    where
        T: AutopilotTracker + Send + 'static,
        F: FnOnce(String, String, Arc<AtomicBool>) -> T + Send + 'static,
    {
        let state_dir = self.require_state_dir("autopilot.start")?;
        validate_identifier("epic_id", &spec.epic_id)?;
        validate_branch_name("integration_branch", &spec.integration_branch)?;
        validate_branch_name("base_branch", &spec.base_branch)?;
        guard_merge_target(&spec.integration_branch, &spec.base_branch)?;

        let (prev_stopped_saga, run_lock, saga_id, stop) = {
            let mut guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            if let Some(ref active) = guard.active
                && active.handle.as_ref().is_some_and(|h| !h.is_finished())
            {
                return Err(ErrorBody::new(
                    ErrorCode::LeaseHeld,
                    FailureDomain::Infrastructure,
                    true,
                    format!(
                        "autopilot is already running epic #{} ({})",
                        active.epic_id, active.saga_id
                    ),
                    "wait for the active epic run to finish or call autopilot.stop first",
                ));
            }
            if let Some(mut finished) = guard.active.take()
                && let Some(h) = finished.handle.take()
            {
                let _ = h.join();
            }
            let daemon_holds_lock = guard
                .daemon_handle
                .as_ref()
                .is_some_and(|h| !h.is_finished());
            let run_lock = if daemon_holds_lock {
                None
            } else {
                Some(AutopilotLock::acquire(&state_dir)?)
            };
            guard.run_seq += 1;
            let saga_id = format!("epic-{}-{}-{}", spec.epic_id, now_micros(), guard.run_seq);
            let prev = guard.last_stopped_saga_id.take();
            let stop = Arc::new(AtomicBool::new(false));
            (prev, run_lock, saga_id, stop)
        };

        // Record Recovery::resumed_auto outside the controller mutex when resuming after a stop.
        if let Some(prev_saga_id) = prev_stopped_saga {
            record_recovery_step(
                &state_dir,
                &prev_saga_id,
                "resumed_auto",
                &json!({
                    "epic_id": spec.epic_id,
                    "new_saga_id": saga_id,
                    "correlation_id": spec.correlation_id,
                }),
            );
        }

        let stop_for_thread = Arc::clone(&stop);
        let state_arc = Arc::clone(&self.state);
        let epic_for_thread = spec.epic_id.clone();
        let saga_for_thread = saga_id.clone();
        let corr_for_thread = spec.correlation_id.clone();
        let int_for_thread = spec.integration_branch.clone();
        let base_for_thread = spec.base_branch.clone();
        let tickets = spec.tickets;
        let recovery_dir = state_dir.clone();

        let handle = thread::Builder::new()
            .name(format!("autopilot-epic-{}", spec.epic_id))
            .spawn(move || {
                // Hold the per-run singleton lock for the entire lifetime of the thread when the
                // embedded daemon thread is not already holding it.
                let _held_lock = run_lock;
                let started = Instant::now();
                // Tracing spans do not cross thread::spawn; re-enter with enrich fields (C09/A30).
                let _span = tracing::info_span!(
                    target: AUTOPILOT_LOG_TARGET,
                    "autopilot_epic",
                    correlation_id = %corr_for_thread,
                    saga_id = %saga_for_thread,
                    epic_id = %epic_for_thread,
                )
                .entered();
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    event = "autopilot.epic_started",
                    integration_branch = %int_for_thread,
                    base_branch = %base_for_thread,
                    ticket_count = tickets.len(),
                    "epic_autopilot background run started"
                );
                let mut tracker = tracker_factory(
                    saga_for_thread.clone(),
                    base_for_thread.clone(),
                    Arc::clone(&stop_for_thread),
                );
                let result = executions::connect(&state_dir).and_then(|conn| {
                    engine.run_epic(
                        &conn,
                        &mut tracker,
                        &epic_for_thread,
                        &saga_for_thread,
                        &corr_for_thread,
                        &int_for_thread,
                        &base_for_thread,
                        &tickets,
                        &iso_now(),
                    )
                });
                let duration_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);

                // Perform Recovery SQLite writes BEFORE locking `state_arc`.
                let mut stopped_saga_to_record: Option<String> = None;
                match &result {
                    Ok(report)
                        if report.breaker.is_some() || report.state == AutopilotState::Stopped =>
                    {
                        let pause_payload = json!({
                            "epic_id": epic_for_thread,
                            "correlation_id": corr_for_thread,
                            "reason": report.stop_reason,
                            "breaker": report.breaker,
                        });
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "paused",
                            &pause_payload,
                        );
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "diagnosing",
                            &pause_payload,
                        );
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "manual_hold",
                            &json!({"epic_id": epic_for_thread, "correlation_id": corr_for_thread}),
                        );
                        stopped_saga_to_record = Some(saga_for_thread.clone());
                    }
                    Err(err) => {
                        let safe_err = sanitize_stderr(&err.message);
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "paused",
                            &json!({
                                "epic_id": epic_for_thread,
                                "correlation_id": corr_for_thread,
                                "reason": safe_err,
                            }),
                        );
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "diagnosing",
                            &json!({"epic_id": epic_for_thread, "error": safe_err}),
                        );
                        record_recovery_step(
                            &recovery_dir,
                            &saga_for_thread,
                            "manual_hold",
                            &json!({"epic_id": epic_for_thread}),
                        );
                        stopped_saga_to_record = Some(saga_for_thread.clone());
                    }
                    Ok(_) => {}
                }

                let mut st = state_arc
                    .lock()
                    .unwrap_or_else(std::sync::PoisonError::into_inner);
                match result {
                    Ok(report) => {
                        tracing::info!(
                            target: AUTOPILOT_LOG_TARGET,
                            event = "autopilot.epic_finished",
                            state = report.state.as_str(),
                            merged_count = report.merged_prs.len(),
                            skipped_count = report.skipped_prs.len(),
                            duration_ms,
                            "epic_autopilot background run finished"
                        );
                        st.last_error = None;
                        st.last_stopped_saga_id = stopped_saga_to_record;
                        st.last_report = Some(report);
                    }
                    Err(err) => {
                        let safe_err = sanitize_stderr(&err.message);
                        tracing::error!(
                            target: AUTOPILOT_LOG_TARGET,
                            event = "autopilot.epic_failed",
                            correlation_id = %corr_for_thread,
                            saga_id = %saga_for_thread,
                            epic_id = %epic_for_thread,
                            duration_ms,
                            error = %safe_err,
                            "epic_autopilot execution failed"
                        );
                        st.last_stopped_saga_id = stopped_saga_to_record;
                        st.last_error = Some(safe_err);
                    }
                }
            })
            .map_err(|err| {
                ErrorBody::new(
                    ErrorCode::Internal,
                    FailureDomain::Infrastructure,
                    false,
                    format!("cannot spawn autopilot epic thread: {err}"),
                    "retry autopilot.start",
                )
            })?;

        let mut guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        guard.last_error = None;
        guard.active = Some(ActiveRun {
            epic_id: spec.epic_id.clone(),
            saga_id: saga_id.clone(),
            correlation_id: spec.correlation_id.clone(),
            integration_branch: spec.integration_branch.clone(),
            base_branch: spec.base_branch.clone(),
            stop,
            handle: Some(handle),
        });
        Ok(json!({
            "started": true,
            "epic_id": spec.epic_id,
            "saga_id": saga_id,
            "correlation_id": spec.correlation_id,
            "integration_branch": spec.integration_branch,
            "base_branch": spec.base_branch,
            "state": AutopilotState::Running.as_str(),
        }))
    }

    /// Return current/last autopilot status snapshot.
    ///
    /// # Errors
    /// Returns `ErrorCode::PolicyDenied` if this runtime serves no store.
    pub fn status(&self) -> Result<Value, ErrorBody> {
        let _ = self.require_state_dir("autopilot.status")?;
        let guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        let running = guard
            .active
            .as_ref()
            .is_some_and(|a| a.handle.as_ref().is_some_and(|h| !h.is_finished()));
        let active_json = guard.active.as_ref().map(|a| {
            json!({
                "epic_id": a.epic_id,
                "saga_id": a.saga_id,
                "correlation_id": a.correlation_id,
                "integration_branch": a.integration_branch,
                "base_branch": a.base_branch,
                "running": running,
            })
        });
        let report_json = guard.last_report.as_ref().map(|r| {
            json!({
                "saga_id": r.saga_id,
                "correlation_id": r.correlation_id,
                "profile": r.profile.as_str(),
                "execution_mode": r.execution_mode.as_str(),
                "state": r.state.as_str(),
                "merged_prs": r.merged_prs,
                "skipped_prs": r.skipped_prs,
                "final_pr": r.final_pr.as_ref().map(|p| json!({
                    "pr_number": p.pr_number,
                    "url": p.url,
                    "draft": p.draft,
                    "auto_merge": p.auto_merge,
                })),
                "stop_reason": r.stop_reason,
                "breaker": r.breaker,
            })
        });
        let daemon_running = guard
            .daemon_handle
            .as_ref()
            .is_some_and(|h| !h.is_finished());
        let last_error = guard.last_error.clone();
        drop(guard);
        Ok(json!({
            "daemon_running": daemon_running,
            "running": running,
            "active": active_json,
            "last_report": report_json,
            "last_error": last_error,
        }))
    }

    /// Request graceful stop of the active epic run and wait for its thread to exit.
    ///
    /// Records `Recovery` (`paused` + `manual_hold`) only if a run was actually interrupted and
    /// did not finish in `AwaitingHumanMerge`.
    ///
    /// # Errors
    /// Returns `ErrorCode::PolicyDenied` if this runtime serves no store.
    pub fn stop(&self) -> Result<Value, ErrorBody> {
        let state_dir = self.require_state_dir("autopilot.stop")?;
        let (handle, was_running, saga_id, epic_id) = {
            let mut guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            if let Some(ref mut active) = guard.active {
                let live = active.handle.as_ref().is_some_and(|h| !h.is_finished());
                active.stop.store(true, Ordering::Relaxed);
                (
                    active.handle.take(),
                    live,
                    Some(active.saga_id.clone()),
                    Some(active.epic_id.clone()),
                )
            } else {
                (None, false, None, None)
            }
        };
        if let Some(h) = handle {
            let _ = h.join();
        }
        if was_running && let (Some(saga_id), Some(epic_id)) = (saga_id, epic_id) {
            let finished_cleanly = {
                let guard = self
                    .state
                    .lock()
                    .unwrap_or_else(std::sync::PoisonError::into_inner);
                guard.last_report.as_ref().is_some_and(|r| {
                    r.saga_id == saga_id && r.state == AutopilotState::AwaitingHumanMerge
                })
            };
            if !finished_cleanly {
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    event = "autopilot.stop_requested",
                    saga_id = %saga_id,
                    epic_id = %epic_id,
                    "autopilot run stopped by operator request"
                );
                let payload = json!({"epic_id": epic_id, "reason": "autopilot.stop"});
                record_recovery_step(&state_dir, &saga_id, "paused", &payload);
                record_recovery_step(&state_dir, &saga_id, "manual_hold", &payload);
                let mut guard = self
                    .state
                    .lock()
                    .unwrap_or_else(std::sync::PoisonError::into_inner);
                guard.last_stopped_saga_id = Some(saga_id);
            }
        }
        self.status()
    }

    /// Read-only inspection of `saga_steps` across all seven contours (`saga.status`).
    ///
    /// # Errors
    /// Returns a typed error on malformed payload or unavailable runtime store.
    pub fn saga_status(&self, payload: Option<&Value>) -> Result<Value, ErrorBody> {
        let state_dir = self.require_state_dir("saga.status")?;
        let conn = executions::connect(&state_dir)?;
        if let Some(saga_id) = payload
            .and_then(Value::as_object)
            .and_then(|o| o.get("saga_id"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
        {
            let replay = saga::replay_saga(&conn, saga_id)?;
            let plan = if replay.pivot_crossed {
                Vec::new()
            } else {
                saga::rollback_plan(&conn, saga_id)?
            };
            return Ok(json!({
                "saga_id": replay.saga_id,
                "pivot_crossed": replay.pivot_crossed,
                "steps": replay.steps.iter().map(step_json).collect::<Vec<_>>(),
                "rollback_plan": plan.iter().map(step_json).collect::<Vec<_>>(),
            }));
        }
        let contour = match payload
            .and_then(Value::as_object)
            .and_then(|o| o.get("contour"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
        {
            Some(name) => Some(SagaContour::parse(name).ok_or_else(|| {
                ErrorBody::malformed(
                    format!("unknown saga contour {name:?}"),
                    "use one of: epic_autopilot, ticket_batch, container_launch, merge_rebase, qa_run, release_cut, recovery",
                )
            })?),
            None => None,
        };
        let incomplete = saga::incomplete_sagas(&conn, contour)?;
        Ok(json!({
            "incomplete_sagas": incomplete.iter().map(replay_json).collect::<Vec<_>>(),
        }))
    }

    /// Stop and join both the active epic thread and embedded daemon thread.
    pub fn shutdown(&self) {
        let (daemon_handle, active_handle) = {
            let mut guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            if let Some(ref stop) = guard.daemon_stop {
                stop.store(true, Ordering::Relaxed);
            }
            if let Some(ref active) = guard.active {
                active.stop.store(true, Ordering::Relaxed);
            }
            (
                guard.daemon_handle.take(),
                guard.active.as_mut().and_then(|a| a.handle.take()),
            )
        };
        if let Some(h) = active_handle {
            let _ = h.join();
        }
        if let Some(h) = daemon_handle {
            let _ = h.join();
        }
    }
}

fn replay_json(replay: &saga::SagaReplay) -> Value {
    json!({
        "saga_id": replay.saga_id,
        "contour": replay.contour.as_str(),
        "pivot_crossed": replay.pivot_crossed,
        "steps": replay.steps.iter().map(step_json).collect::<Vec<_>>(),
    })
}

fn step_json(step: &saga::SagaStep) -> Value {
    json!({
        "step_id": step.step_id,
        "saga_id": step.saga_id,
        "contour": step.contour.as_str(),
        "step_name": step.step_name,
        "kind": step.step_kind.as_str(),
        "state": step.state.as_str(),
        "attempts": step.attempt,
        "payload": step.payload,
        "result": step.result,
        "error": step.error,
        "updated_at": step.updated_at,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;

    use state::autopilot::{
        EpicPrSnapshot, FinalPrOpened, FinalPrRequest, MergeOutcome, PrStatus, TicketRunOutcome,
    };
    use state::orchestration_config::AutopilotPolicyConfig;

    use crate::autopilot::{CommandOutput, CommandRunner};

    type CallLog = Arc<Mutex<Vec<(String, Vec<String>)>>>;

    #[derive(Clone, Default)]
    struct ScriptRunner {
        calls: CallLog,
        replies: Arc<Mutex<VecDeque<CommandOutput>>>,
    }

    impl ScriptRunner {
        fn with_replies(replies: Vec<CommandOutput>) -> Self {
            Self {
                calls: Arc::new(Mutex::new(Vec::new())),
                replies: Arc::new(Mutex::new(replies.into())),
            }
        }

        fn calls(&self) -> Vec<(String, Vec<String>)> {
            self.calls.lock().unwrap().clone()
        }
    }

    impl CommandRunner for ScriptRunner {
        fn run(
            &self,
            _cwd: &Path,
            program: &str,
            args: &[String],
            _stop: &AtomicBool,
        ) -> Result<CommandOutput, ErrorBody> {
            self.calls
                .lock()
                .unwrap()
                .push((program.to_owned(), args.to_vec()));
            Ok(self
                .replies
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(CommandOutput {
                    status_code: Some(1),
                    stdout: String::new(),
                    stderr: "no scripted reply".to_owned(),
                    duration_ms: 1,
                }))
        }
    }

    fn ok_out(stdout: &str) -> CommandOutput {
        CommandOutput {
            status_code: Some(0),
            stdout: stdout.to_owned(),
            stderr: String::new(),
            duration_ms: 5,
        }
    }

    fn err_out(stderr: &str) -> CommandOutput {
        CommandOutput {
            status_code: Some(1),
            stdout: String::new(),
            stderr: stderr.to_owned(),
            duration_ms: 5,
        }
    }

    fn temp_repo_state(label: &str) -> (crate::test_scratch::TempDir, PathBuf, PathBuf) {
        let dir = crate::test_scratch::scratch(label);
        let repo = dir.as_path().join("repo");
        fs::create_dir_all(repo.join(".harness/orchestration")).unwrap();
        let approval = state::approval::Approval {
            approved_by: "human:operator".to_owned(),
            approved_at: "2026-10-27T09:00:00+00:00".to_owned(),
            reason: "initialize runtime store for autopilot unit test".to_owned(),
        };
        let _ = state::init::run(&repo, &approval).unwrap();
        let state_dir = repo.join(".harness/orchestration/state");
        (dir, repo, state_dir)
    }

    fn write_autopilot_config(repo: &Path, policy: &str) {
        let cfg = json!({
            "approval_policy": policy,
            "human_approval_gate": "trusted",
            "worker_attestation_required": true,
            "autopilot_policy": {
                "profile": "dev"
            }
        });
        fs::write(
            repo.join(".harness").join("orchestration.json"),
            serde_json::to_string_pretty(&cfg).unwrap(),
        )
        .unwrap();
    }

    #[test]
    fn start_epic_rejects_path_traversal_option_injection_and_disallowed_worker() {
        let (_dir, repo, state_dir) = temp_repo_state("pilot-security");
        write_autopilot_config(&repo, "auto_pilot");
        let controller = AutopilotController::new(Some(state_dir), None);

        let traversal = controller
            .start_epic(
                Some(&json!({
                    "epic_id": "../../escape",
                    "integration_branch": "integration/demo",
                    "base_branch": "master",
                    "tickets": [],
                })),
                "corr-sec-1",
            )
            .unwrap_err();
        assert_eq!(traversal.code, ErrorCode::MalformedRequest);

        let flag_injection = controller
            .start_epic(
                Some(&json!({
                    "epic_id": "1590",
                    "integration_branch": "integration/demo",
                    "base_branch": "--help",
                    "tickets": [],
                })),
                "corr-sec-2",
            )
            .unwrap_err();
        assert_eq!(flag_injection.code, ErrorCode::MalformedRequest);

        let disallowed_worker = controller
            .start_epic(
                Some(&json!({
                    "epic_id": "1590",
                    "integration_branch": "integration/demo",
                    "base_branch": "master",
                    "tickets": [],
                    "worker_command": ["sh", "-c", "id"],
                })),
                "corr-sec-3",
            )
            .unwrap_err();
        assert_eq!(disallowed_worker.code, ErrorCode::PolicyDenied);
    }

    #[test]
    fn start_epic_rejects_non_autopilot_policy() {
        let (_dir, repo, state_dir) = temp_repo_state("pilot-policy-deny");
        write_autopilot_config(&repo, "manual_all");
        let controller = AutopilotController::new(Some(state_dir), None);
        let err = controller
            .start_epic(
                Some(&json!({
                    "epic_id": "1590",
                    "integration_branch": "integration/demo",
                    "base_branch": "master",
                    "tickets": [],
                })),
                "corr-pol",
            )
            .unwrap_err();
        assert_eq!(err.code, ErrorCode::PolicyDenied);
    }

    #[test]
    fn cli_tracker_refuses_auto_merge_into_base_branch() {
        let runner = ScriptRunner::default();
        let mut tracker = CliAutopilotTracker::new(
            runner.clone(),
            PathBuf::from("."),
            None,
            "epic-1".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );
        let err = tracker
            .merge_ticket_pr(42, "abc123", "master")
            .expect_err("must forbid base_branch merge");
        assert_eq!(err.code, ErrorCode::InvariantViolation);
        assert!(runner.calls().is_empty());
    }

    #[test]
    fn cli_tracker_redacts_secrets_in_stderr_and_fails_fetch_tip_on_bad_json() {
        let (_dir, _repo, state_dir) = temp_repo_state("pilot-redact");
        let secret = "ghp_secretTokenValue1234567890abcd";
        let runner = ScriptRunner::with_replies(vec![
            err_out(&format!(
                "fatal: https://x-access-token:{secret}@github.com/org/repo.git failed"
            )),
            ok_out("{not-valid-json"),
        ]);
        let mut tracker = CliAutopilotTracker::new(
            runner,
            PathBuf::from("."),
            Some(state_dir.clone()),
            "epic-redact".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );

        let err = tracker
            .merge_ticket_pr(55, "sha-1", "integration/demo")
            .unwrap_err();
        assert!(
            !err.message.contains(secret),
            "secret leaked: {}",
            err.message
        );
        let conn = executions::connect(&state_dir).unwrap();
        let replay = saga::replay_saga(&conn, "epic-redact:merge:55").unwrap();
        let err_json = serde_json::to_string(&replay.steps[0].error).unwrap();
        assert!(
            !err_json.contains(secret),
            "secret leaked in saga_steps: {err_json}"
        );

        let _ = tracker
            .merge_ticket_pr(56, "sha-1", "integration/demo")
            .unwrap_err();
        let replay_bad = saga::replay_saga(&conn, "epic-redact:merge:56").unwrap();
        assert_eq!(replay_bad.steps[0].state, state::saga::StepState::Failed);
    }

    #[test]
    fn cli_tracker_skips_merge_on_head_sha_drift_without_pivot() {
        let (_dir, _repo, state_dir) = temp_repo_state("pilot-drift");
        let runner = ScriptRunner::with_replies(vec![ok_out(
            r#"{"headRefOid":"actual-sha","state":"OPEN","baseRefName":"integration/demo"}"#,
        )]);
        let mut tracker = CliAutopilotTracker::new(
            runner.clone(),
            PathBuf::from("."),
            Some(state_dir.clone()),
            "epic-10".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );
        let outcome = tracker
            .merge_ticket_pr(77, "expected-sha", "integration/demo")
            .expect("drift is returned cleanly");
        assert_eq!(
            outcome,
            MergeOutcome::HeadShaMismatch {
                expected: "expected-sha".to_owned(),
                actual: "actual-sha".to_owned(),
            }
        );
        assert_eq!(runner.calls().len(), 1);
        let conn = executions::connect(&state_dir).unwrap();
        assert!(!saga::is_pivot_crossed(&conn, "epic-10:merge:77").unwrap());
    }

    #[test]
    fn cli_tracker_merges_head_pinned_pr_and_verifies_merge_commit() {
        let (_dir, _repo, state_dir) = temp_repo_state("pilot-merge");
        let runner = ScriptRunner::with_replies(vec![
            ok_out(r#"{"headRefOid":"sha-1","state":"OPEN","baseRefName":"integration/demo"}"#),
            ok_out("merged"),
            ok_out(
                r#"{"headRefOid":"sha-1","state":"MERGED","baseRefName":"integration/demo","mergeCommit":{"oid":"merge-oid"}}"#,
            ),
        ]);
        let mut tracker = CliAutopilotTracker::new(
            runner.clone(),
            PathBuf::from("."),
            Some(state_dir.clone()),
            "epic-11".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );
        let outcome = tracker
            .merge_ticket_pr(88, "sha-1", "integration/demo")
            .expect("head-pinned merge succeeds");
        assert_eq!(
            outcome,
            MergeOutcome::Merged {
                merge_commit: "merge-oid".to_owned(),
            }
        );
        let calls = runner.calls();
        assert_eq!(calls.len(), 3);
        assert!(calls[1].1.contains(&"--match-head-commit".to_owned()));
        assert!(calls[1].1.contains(&"sha-1".to_owned()));
        assert!(
            calls[2].1.iter().any(|a| a.contains("mergeCommit")),
            "verify call must request mergeCommit: {:?}",
            calls[2].1
        );
        let conn = executions::connect(&state_dir).unwrap();
        assert!(saga::is_pivot_crossed(&conn, "epic-11:merge:88").unwrap());
        let replay = saga::replay_saga(&conn, "epic-11:merge:88").unwrap();
        let verify_step = replay
            .steps
            .iter()
            .find(|s| s.step_name == "verify_closed")
            .unwrap();
        assert_eq!(verify_step.state, state::saga::StepState::Completed);
    }

    #[test]
    fn cli_tracker_marks_verify_closed_failed_when_pr_not_merged() {
        let (_dir, _repo, state_dir) = temp_repo_state("pilot-verify-fail");
        let runner = ScriptRunner::with_replies(vec![
            ok_out(r#"{"headRefOid":"sha-1","state":"OPEN","baseRefName":"integration/demo"}"#),
            ok_out("merged"),
            ok_out(r#"{"headRefOid":"sha-1","state":"OPEN","baseRefName":"integration/demo"}"#),
        ]);
        let mut tracker = CliAutopilotTracker::new(
            runner,
            PathBuf::from("."),
            Some(state_dir.clone()),
            "epic-12".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );
        let _ = tracker
            .merge_ticket_pr(89, "sha-1", "integration/demo")
            .unwrap();
        let conn = executions::connect(&state_dir).unwrap();
        let replay = saga::replay_saga(&conn, "epic-12:merge:89").unwrap();
        let verify_step = replay
            .steps
            .iter()
            .find(|s| s.step_name == "verify_closed")
            .unwrap();
        assert_eq!(verify_step.state, state::saga::StepState::Failed);
    }

    #[test]
    fn cli_tracker_inspect_epic_prs_skips_closed_unmerged_prs() {
        let runner = ScriptRunner::with_replies(vec![ok_out(
            r#"[
                {"number": 1, "title": "old", "state": "CLOSED", "headRefName": "feature/issue-1-old", "reviewDecision": "CHANGES_REQUESTED", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}]},
                {"number": 2, "title": "good", "state": "MERGED", "headRefName": "feature/issue-2-good", "reviewDecision": "APPROVED", "statusCheckRollup": []}
            ]"#,
        )]);
        let mut tracker = CliAutopilotTracker::new(
            runner,
            PathBuf::from("."),
            None,
            "epic-13".to_owned(),
            "master".to_owned(),
            None,
            Arc::new(AtomicBool::new(false)),
        );
        let snaps = tracker.inspect_epic_prs("13", "integration/demo").unwrap();
        assert_eq!(snaps.len(), 1);
        assert_eq!(snaps[0].pr_number, 2);
        assert_eq!(snaps[0].ticket_id, "2");
        assert_eq!(snaps[0].status, PrStatus::Merged);
    }

    #[test]
    fn controller_enforces_lock_generates_unique_saga_ids_and_records_recovery_lifecycle() {
        struct FakeTracker {
            fail_ticket: bool,
        }
        impl AutopilotTracker for FakeTracker {
            fn run_ticket(
                &mut self,
                _ticket: &QueuedTicket,
                _integration_branch: &str,
            ) -> Result<TicketRunOutcome, ErrorBody> {
                if self.fail_ticket {
                    return Ok(TicketRunOutcome::Failed {
                        reason: "critical defect".to_owned(),
                        critical: true,
                        infrastructure: false,
                    });
                }
                Ok(TicketRunOutcome::ReadyToMerge {
                    pr_number: 10,
                    head_sha: "abc".to_owned(),
                })
            }
            fn merge_ticket_pr(
                &mut self,
                _pr_number: u64,
                _expected_head_sha: &str,
                _target_branch: &str,
            ) -> Result<MergeOutcome, ErrorBody> {
                Ok(MergeOutcome::Merged {
                    merge_commit: "def".to_owned(),
                })
            }
            fn inspect_epic_prs(
                &mut self,
                _epic_id: &str,
                _integration_branch: &str,
            ) -> Result<Vec<EpicPrSnapshot>, ErrorBody> {
                Ok(vec![EpicPrSnapshot {
                    ticket_id: "1".to_owned(),
                    pr_number: 10,
                    status: PrStatus::Merged,
                }])
            }
            fn open_final_pr(
                &mut self,
                request: &FinalPrRequest,
            ) -> Result<FinalPrOpened, ErrorBody> {
                Ok(FinalPrOpened {
                    pr_number: 99,
                    url: "https://example.test/pr/99".to_owned(),
                    draft: request.draft,
                    auto_merge: false,
                })
            }
        }

        let (_dir, _repo, state_dir) = temp_repo_state("pilot-controller");
        // 1. External autopilot.lock refuses start_epic_with_tracker with LeaseHeld.
        let held = AutopilotLock::acquire(&state_dir).unwrap();
        let controller = AutopilotController::new(Some(state_dir.clone()), None);
        let spec = EpicRunSpec {
            epic_id: "1590".to_owned(),
            integration_branch: "integration/demo".to_owned(),
            base_branch: "master".to_owned(),
            tickets: vec![QueuedTicket {
                ticket_id: "1".to_owned(),
                depends_on: Vec::new(),
                branch: "feature/issue-1-demo".to_owned(),
                pr_number: Some(10),
                head_sha: "abc".to_owned(),
            }],
            correlation_id: "corr-1".to_owned(),
        };
        let lock_err = controller
            .start_epic_with_tracker(
                spec.clone(),
                AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap(),
                |_, _, _| FakeTracker { fail_ticket: false },
            )
            .unwrap_err();
        assert_eq!(lock_err.code, ErrorCode::LeaseHeld);
        drop(held);

        // 2. Failing run records Recovery::paused (pivot), diagnosing, manual_hold.
        let started_fail = controller
            .start_epic_with_tracker(
                spec.clone(),
                AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap(),
                |_, _, _| FakeTracker { fail_ticket: true },
            )
            .unwrap();
        let fail_saga_id = started_fail["saga_id"].as_str().unwrap().to_owned();
        let _ = controller.stop().unwrap();
        let rec_replay = controller
            .saga_status(Some(
                &json!({"saga_id": format!("{fail_saga_id}:recovery")}),
            ))
            .unwrap();
        assert_eq!(rec_replay["pivot_crossed"], true);
        let rec_names: Vec<&str> = rec_replay["steps"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["step_name"].as_str().unwrap())
            .collect();
        assert!(rec_names.contains(&"paused"));
        assert!(rec_names.contains(&"diagnosing"));
        assert!(rec_names.contains(&"manual_hold"));

        // 3. Subsequent successful run records resumed_auto on previous recovery saga and does NOT
        // write spurious manual_hold on stop() after AwaitingHumanMerge.
        let started_ok = controller
            .start_epic_with_tracker(
                spec.clone(),
                AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap(),
                |_, _, _| FakeTracker { fail_ticket: false },
            )
            .unwrap();
        let ok_saga_id = started_ok["saga_id"].as_str().unwrap().to_owned();
        assert_ne!(fail_saga_id, ok_saga_id);

        // Wait for clean completion before calling stop().
        for _ in 0..200 {
            let st = controller.status().unwrap();
            if !st["running"].as_bool().unwrap() {
                break;
            }
            thread::sleep(Duration::from_millis(10));
        }
        let status = controller.stop().unwrap();
        assert_eq!(status["last_report"]["state"], "awaiting_human_merge");
        assert_eq!(status["last_report"]["final_pr"]["auto_merge"], false);

        let rec_after = controller
            .saga_status(Some(
                &json!({"saga_id": format!("{fail_saga_id}:recovery")}),
            ))
            .unwrap();
        assert!(
            rec_after["steps"]
                .as_array()
                .unwrap()
                .iter()
                .any(|s| s["step_name"] == "resumed_auto"),
            "expected resumed_auto step on previous recovery saga"
        );
        let ok_rec =
            controller.saga_status(Some(&json!({"saga_id": format!("{ok_saga_id}:recovery")})));
        assert_eq!(
            ok_rec.unwrap_err().code,
            ErrorCode::NotFound,
            "cleanly finished run must not get spurious manual_hold"
        );

        // 4. Separate controller instance after simulated restart gets a distinct saga_id.
        let controller2 = AutopilotController::new(Some(state_dir), None);
        let started_after_restart = controller2
            .start_epic_with_tracker(
                spec,
                AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap(),
                |_, _, _| FakeTracker { fail_ticket: false },
            )
            .unwrap();
        let saga3 = started_after_restart["saga_id"]
            .as_str()
            .unwrap()
            .to_owned();
        assert_ne!(ok_saga_id, saga3);
        let _ = controller2.stop().unwrap();
    }
}
