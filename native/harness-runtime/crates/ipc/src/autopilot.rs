// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Live `auto_pilot` controller, CLI tracker adapter (`gh`/`git`), and Saga inspection seams
//! hosted inside `harness-runtime` (ADR 0054, ADR 0055).

use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::{Value, json};
use state::autopilot::{
    AUTOPILOT_LOG_TARGET, AutopilotEngine, AutopilotLock, AutopilotRunReport, AutopilotState,
    AutopilotTracker, EpicPrSnapshot, FinalPrOpened, FinalPrRequest, MergeOutcome, PrStatus,
    QueuedTicket, TicketRunOutcome, guard_merge_target,
};
use state::executions;
use state::orchestration_config::parse_orchestration_config;
use state::saga::{self, BeginOutcome, BeginStep, SagaContour, StepState};
use state::time::iso_now;

/// Polling cadence while the embedded singleton daemon thread waits for shutdown.
const DAEMON_POLL: Duration = Duration::from_millis(25);

/// Output captured from a single literal-argv subprocess execution.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommandOutput {
    pub status_code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
}

impl CommandOutput {
    #[must_use]
    pub fn success(&self) -> bool {
        self.status_code == Some(0)
    }
}

/// Port over literal-argv subprocess execution so [`CliAutopilotTracker`] can be tested
/// deterministically without network or external CLI calls.
pub trait CommandRunner: Send + Sync {
    /// Run `program` with `args` inside `cwd` (never through a shell).
    ///
    /// # Errors
    /// Returns a typed error when spawning the process fails.
    fn run(&self, cwd: &Path, program: &str, args: &[String]) -> Result<CommandOutput, ErrorBody>;
}

/// Production [`CommandRunner`] executing commands directly via `std::process::Command`.
#[derive(Clone, Copy, Debug, Default)]
pub struct ProcessCommandRunner;

impl CommandRunner for ProcessCommandRunner {
    fn run(&self, cwd: &Path, program: &str, args: &[String]) -> Result<CommandOutput, ErrorBody> {
        let output = Command::new(program)
            .args(args)
            .current_dir(cwd)
            .output()
            .map_err(|err| {
                ErrorBody::new(
                    ErrorCode::EngineUnavailable,
                    FailureDomain::Infrastructure,
                    true,
                    format!("failed to execute `{program}`: {err}"),
                    format!("ensure `{program}` is installed and available on PATH, then retry"),
                )
            })?;
        Ok(CommandOutput {
            status_code: output.status.code(),
            stdout: String::from_utf8_lossy(&output.stdout).into_owned(),
            stderr: String::from_utf8_lossy(&output.stderr).into_owned(),
        })
    }
}

/// Real [`AutopilotTracker`] driving GitHub CLI (`gh`) and an optional worker command.
///
/// Every ticket merge enforces [`guard_merge_target`] (`integration/*` only) and head-pinned
/// `--match-head-commit`, journaling the `merge_rebase` saga contour into `saga_steps`.
pub struct CliAutopilotTracker<R: CommandRunner> {
    runner: R,
    repo_root: PathBuf,
    state_dir: Option<PathBuf>,
    epic_saga_id: String,
    base_branch: String,
    worker_command: Option<Vec<String>>,
    stop: Arc<AtomicBool>,
}

impl<R: CommandRunner> CliAutopilotTracker<R> {
    #[must_use]
    pub fn new(
        runner: R,
        repo_root: PathBuf,
        state_dir: Option<PathBuf>,
        epic_saga_id: String,
        base_branch: String,
        worker_command: Option<Vec<String>>,
        stop: Arc<AtomicBool>,
    ) -> Self {
        Self {
            runner,
            repo_root,
            state_dir,
            epic_saga_id,
            base_branch,
            worker_command,
            stop,
        }
    }

    fn record_merge_step(
        &self,
        saga_id: &str,
        step_name: &str,
        payload: &Value,
        outcome: Option<Result<&Value, &Value>>,
    ) {
        let Some(ref state_dir) = self.state_dir else {
            return;
        };
        let Ok(mut conn) = executions::connect(state_dir) else {
            return;
        };
        let Ok(tx) = saga::begin(&mut conn) else {
            return;
        };
        let at = iso_now();
        let key = format!("{saga_id}:{step_name}");
        let spec = BeginStep {
            step_id: &key,
            saga_id,
            contour: SagaContour::MergeRebase,
            step_name,
            idempotency_key: &key,
            payload,
        };
        let step = match saga::begin_step(&tx, &spec, &at) {
            Ok(BeginOutcome::Started(step)) => {
                let _ = saga::mark_running(&tx, &step, None, &at);
                saga::load_by_key(&tx, &key).ok().flatten()
            }
            Ok(BeginOutcome::InProgress(step)) => {
                if step.state == StepState::Pending {
                    let _ = saga::mark_running(&tx, &step, None, &at);
                } else if step.state == StepState::Failed {
                    let _ = saga::retry_forward(&tx, &step, &at);
                }
                saga::load_by_key(&tx, &key).ok().flatten()
            }
            Ok(BeginOutcome::AlreadyDone(_)) | Err(_) => None,
        };
        if let (Some(existing), Some(result)) = (step, outcome) {
            match result {
                Ok(val) => {
                    let _ = saga::complete_step(&tx, &existing, val, &at);
                }
                Err(err) => {
                    let _ = saga::fail_step(&tx, &existing, err, &at);
                }
            }
        }
        let _ = tx.commit();
    }

    fn find_open_pr(
        &self,
        branch: &str,
        integration_branch: &str,
    ) -> Result<Option<(u64, String)>, ErrorBody> {
        let args = vec![
            "pr".to_owned(),
            "list".to_owned(),
            "--head".to_owned(),
            branch.to_owned(),
            "--base".to_owned(),
            integration_branch.to_owned(),
            "--state".to_owned(),
            "open".to_owned(),
            "--json".to_owned(),
            "number,headRefOid,isDraft".to_owned(),
        ];
        let out = self.runner.run(&self.repo_root, "gh", &args)?;
        if !out.success() {
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr list` failed: {}", out.stderr.trim()),
                "verify GitHub CLI auth and network access, then retry",
            ));
        }
        let parsed: Value = serde_json::from_str(&out.stdout).map_err(|err| {
            ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("invalid JSON from `gh pr list`: {err}"),
                "update GitHub CLI (`gh`) and retry",
            )
        })?;
        let Some(first) = parsed.as_array().and_then(|arr| arr.first()) else {
            return Ok(None);
        };
        if first.get("isDraft").and_then(Value::as_bool) == Some(true) {
            return Ok(None);
        }
        let Some(number) = first.get("number").and_then(Value::as_u64) else {
            return Ok(None);
        };
        let Some(head_sha) = first
            .get("headRefOid")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
        else {
            return Ok(None);
        };
        Ok(Some((number, head_sha.to_owned())))
    }
}

impl<R: CommandRunner> AutopilotTracker for CliAutopilotTracker<R> {
    fn run_ticket(
        &mut self,
        ticket: &QueuedTicket,
        integration_branch: &str,
    ) -> Result<TicketRunOutcome, ErrorBody> {
        if self.stop.load(Ordering::Relaxed) {
            return Ok(TicketRunOutcome::Failed {
                reason: "autopilot stop requested".to_owned(),
                critical: true,
                infrastructure: false,
            });
        }
        if let Some((pr_number, head_sha)) =
            self.find_open_pr(&ticket.branch, integration_branch)?
        {
            return Ok(TicketRunOutcome::ReadyToMerge {
                pr_number,
                head_sha,
            });
        }
        if let Some(ref cmd) = self.worker_command
            && let Some((program, rest)) = cmd.split_first()
        {
            let mut args: Vec<String> = rest.to_vec();
            args.push(ticket.ticket_id.clone());
            args.push(ticket.branch.clone());
            args.push(integration_branch.to_owned());
            let out = self.runner.run(&self.repo_root, program, &args)?;
            if !out.success() {
                return Ok(TicketRunOutcome::Failed {
                    reason: format!(
                        "worker `{program}` exited with {:?}: {}",
                        out.status_code,
                        out.stderr.trim()
                    ),
                    critical: false,
                    infrastructure: false,
                });
            }
            if let Some((pr_number, head_sha)) =
                self.find_open_pr(&ticket.branch, integration_branch)?
            {
                return Ok(TicketRunOutcome::ReadyToMerge {
                    pr_number,
                    head_sha,
                });
            }
        }
        Ok(TicketRunOutcome::Failed {
            reason: format!(
                "no open ready PR found for ticket #{} on branch {}",
                ticket.ticket_id, ticket.branch
            ),
            critical: false,
            infrastructure: false,
        })
    }

    fn merge_ticket_pr(
        &mut self,
        pr_number: u64,
        expected_head_sha: &str,
        target_branch: &str,
    ) -> Result<MergeOutcome, ErrorBody> {
        guard_merge_target(target_branch, &self.base_branch)?;
        let merge_saga_id = format!("{}:merge:{pr_number}", self.epic_saga_id);

        let view_args = vec![
            "pr".to_owned(),
            "view".to_owned(),
            pr_number.to_string(),
            "--json".to_owned(),
            "headRefOid,state,baseRefName".to_owned(),
        ];
        self.record_merge_step(
            &merge_saga_id,
            "fetch_tip",
            &json!({"pr_number": pr_number, "target_branch": target_branch}),
            None,
        );
        let view_out = self.runner.run(&self.repo_root, "gh", &view_args)?;
        if !view_out.success() {
            let err_val = json!({"stderr": view_out.stderr.trim()});
            self.record_merge_step(&merge_saga_id, "fetch_tip", &json!({}), Some(Err(&err_val)));
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!(
                    "`gh pr view {pr_number}` failed: {}",
                    view_out.stderr.trim()
                ),
                "verify GitHub CLI access and PR number, then retry",
            ));
        }
        let view_json: Value = serde_json::from_str(&view_out.stdout).map_err(|err| {
            ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("invalid JSON from `gh pr view {pr_number}`: {err}"),
                "update GitHub CLI (`gh`) and retry",
            )
        })?;
        let actual_sha = view_json
            .get("headRefOid")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        let actual_base = view_json
            .get("baseRefName")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        self.record_merge_step(
            &merge_saga_id,
            "fetch_tip",
            &json!({}),
            Some(Ok(
                &json!({"head_sha": actual_sha, "base_ref": actual_base}),
            )),
        );

        let delta_payload = json!({
            "expected_head_sha": expected_head_sha,
            "actual_head_sha": actual_sha,
            "expected_base": target_branch,
            "actual_base": actual_base,
        });
        if actual_base != target_branch {
            let err_val = json!({"reason": "base-branch-mismatch", "actual_base": actual_base});
            self.record_merge_step(
                &merge_saga_id,
                "delta_check",
                &delta_payload,
                Some(Err(&err_val)),
            );
            return Err(ErrorBody::new(
                ErrorCode::InvariantViolation,
                FailureDomain::Policy,
                false,
                format!(
                    "PR #{pr_number} targets {actual_base:?}, expected integration branch {target_branch:?}"
                ),
                "retarget the PR to the epic integration/* branch before auto-merge",
            ));
        }
        if actual_sha != expected_head_sha {
            let err_val = json!({"reason": "head-sha-drift", "expected": expected_head_sha, "actual": actual_sha});
            self.record_merge_step(
                &merge_saga_id,
                "delta_check",
                &delta_payload,
                Some(Err(&err_val)),
            );
            return Ok(MergeOutcome::HeadShaMismatch {
                expected: expected_head_sha.to_owned(),
                actual: actual_sha,
            });
        }
        self.record_merge_step(
            &merge_saga_id,
            "delta_check",
            &delta_payload,
            Some(Ok(&json!({"matched": true}))),
        );

        let merge_payload = json!({
            "pr_number": pr_number,
            "expected_head_sha": expected_head_sha,
            "target_branch": target_branch,
        });
        self.record_merge_step(&merge_saga_id, "merge_if_sha_matches", &merge_payload, None);
        let merge_args = vec![
            "pr".to_owned(),
            "merge".to_owned(),
            pr_number.to_string(),
            "--squash".to_owned(),
            "--match-head-commit".to_owned(),
            expected_head_sha.to_owned(),
        ];
        let merge_out = self.runner.run(&self.repo_root, "gh", &merge_args)?;
        if !merge_out.success() {
            let stderr = merge_out.stderr.trim();
            if stderr.contains("does not match")
                || stderr.contains("409")
                || stderr.contains("out of date")
            {
                let err_val = json!({"reason": "head-sha-drift", "stderr": stderr});
                self.record_merge_step(
                    &merge_saga_id,
                    "merge_if_sha_matches",
                    &merge_payload,
                    Some(Err(&err_val)),
                );
                return Ok(MergeOutcome::HeadShaMismatch {
                    expected: expected_head_sha.to_owned(),
                    actual: "changed".to_owned(),
                });
            }
            let err_val = json!({"stderr": stderr});
            self.record_merge_step(
                &merge_saga_id,
                "merge_if_sha_matches",
                &merge_payload,
                Some(Err(&err_val)),
            );
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr merge {pr_number}` failed: {stderr}"),
                "inspect PR mergeability and checks, then retry",
            ));
        }

        let verify_out = self.runner.run(&self.repo_root, "gh", &view_args)?;
        let merge_commit = serde_json::from_str::<Value>(&verify_out.stdout)
            .ok()
            .and_then(|v| {
                v.get("mergeCommit")
                    .and_then(|mc| mc.get("oid"))
                    .and_then(Value::as_str)
                    .map(str::to_owned)
            })
            .unwrap_or_else(|| expected_head_sha.to_owned());
        self.record_merge_step(
            &merge_saga_id,
            "merge_if_sha_matches",
            &merge_payload,
            Some(Ok(
                &json!({"pr_number": pr_number, "merge_commit": merge_commit}),
            )),
        );
        self.record_merge_step(
            &merge_saga_id,
            "verify_closed",
            &json!({"pr_number": pr_number}),
            Some(Ok(&json!({"merged": verify_out.success()}))),
        );
        Ok(MergeOutcome::Merged { merge_commit })
    }

    fn inspect_epic_prs(
        &mut self,
        _epic_id: &str,
        integration_branch: &str,
    ) -> Result<Vec<EpicPrSnapshot>, ErrorBody> {
        let args = vec![
            "pr".to_owned(),
            "list".to_owned(),
            "--base".to_owned(),
            integration_branch.to_owned(),
            "--state".to_owned(),
            "all".to_owned(),
            "--limit".to_owned(),
            "100".to_owned(),
            "--json".to_owned(),
            "number,title,state,reviewDecision,statusCheckRollup".to_owned(),
        ];
        let out = self.runner.run(&self.repo_root, "gh", &args)?;
        if !out.success() {
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!(
                    "`gh pr list` failed during reconcile: {}",
                    out.stderr.trim()
                ),
                "verify GitHub CLI access and retry",
            ));
        }
        let parsed: Value = serde_json::from_str(&out.stdout).map_err(|err| {
            ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("invalid JSON from `gh pr list`: {err}"),
                "update GitHub CLI (`gh`) and retry",
            )
        })?;
        let mut snapshots = Vec::new();
        for item in parsed.as_array().into_iter().flatten() {
            let Some(number) = item.get("number").and_then(Value::as_u64) else {
                continue;
            };
            let state = item
                .get("state")
                .and_then(Value::as_str)
                .unwrap_or_default();
            let review = item
                .get("reviewDecision")
                .and_then(Value::as_str)
                .unwrap_or_default();
            let status = if state == "MERGED" {
                PrStatus::Merged
            } else if review == "CHANGES_REQUESTED" {
                PrStatus::HardVeto {
                    reason: format!("PR #{number} has CHANGES_REQUESTED"),
                }
            } else {
                let mut has_failure = false;
                let mut has_pending = false;
                for check in item
                    .get("statusCheckRollup")
                    .and_then(Value::as_array)
                    .into_iter()
                    .flatten()
                {
                    let check_status = check
                        .get("status")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    let conclusion = check
                        .get("conclusion")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    if matches!(conclusion, "FAILURE" | "ERROR" | "TIMED_OUT") {
                        has_failure = true;
                    } else if check_status != "COMPLETED" {
                        has_pending = true;
                    }
                }
                if has_failure {
                    PrStatus::HardVeto {
                        reason: format!("PR #{number} has failing CI checks"),
                    }
                } else if has_pending {
                    PrStatus::InFlight
                } else {
                    PrStatus::OpenClean
                }
            };
            snapshots.push(EpicPrSnapshot {
                ticket_id: number.to_string(),
                pr_number: number,
                status,
            });
        }
        Ok(snapshots)
    }

    fn open_final_pr(&mut self, request: &FinalPrRequest) -> Result<FinalPrOpened, ErrorBody> {
        if request.auto_merge {
            return Err(ErrorBody::new(
                ErrorCode::InvariantViolation,
                FailureDomain::Policy,
                false,
                "final integration PR must never set auto_merge=true",
                "leave the final PR into base_branch for manual human merge",
            ));
        }
        let body_dir = self.repo_root.join(".harness/.sandboxes/pr_body");
        fs::create_dir_all(&body_dir).map_err(|err| {
            ErrorBody::new(
                ErrorCode::Internal,
                FailureDomain::Infrastructure,
                false,
                format!(
                    "cannot create pr_body directory {}: {err}",
                    body_dir.display()
                ),
                "ensure repository scratch directory is writable, then retry",
            )
        })?;
        let body_path = body_dir.join(format!("pr-body-{}-integration.md", request.epic_id));
        let body = format!(
            "## Итог\n\nИнтеграционный PR эпика #{} ({} -> {}), подготовленный режимом `auto_pilot`.\n\n## Проверка\n\nСтатус шагов доступен через `coordinator.py saga status` и вкладку «Логи».\n\n## Интеграция\n\nФинальный PR всегда остаётся на ручное слияние.\n\nCloses #{}\n",
            request.epic_id, request.integration_branch, request.base_branch, request.epic_id
        );
        fs::write(&body_path, body).map_err(|err| {
            ErrorBody::new(
                ErrorCode::Internal,
                FailureDomain::Infrastructure,
                false,
                format!("cannot write PR body file {}: {err}", body_path.display()),
                "ensure repository scratch directory is writable, then retry",
            )
        })?;
        let mut args = vec![
            "pr".to_owned(),
            "create".to_owned(),
            "--base".to_owned(),
            request.base_branch.clone(),
            "--head".to_owned(),
            request.integration_branch.clone(),
            "--title".to_owned(),
            format!("Интеграционный PR эпика #{}", request.epic_id),
            "--label".to_owned(),
            "pr::integration".to_owned(),
            "--body-file".to_owned(),
            body_path.to_string_lossy().into_owned(),
        ];
        if request.draft {
            args.push("--draft".to_owned());
        }
        let out = self.runner.run(&self.repo_root, "gh", &args)?;
        if !out.success() {
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr create` failed: {}", out.stderr.trim()),
                "verify GitHub CLI access and branch state, then retry",
            ));
        }
        let _ = fs::remove_file(&body_path);
        let url = out.stdout.trim().to_owned();
        let pr_number = url
            .rsplit('/')
            .next()
            .and_then(|s| s.parse::<u64>().ok())
            .unwrap_or(0);
        Ok(FinalPrOpened {
            pr_number,
            url,
            draft: request.draft,
            auto_merge: false,
        })
    }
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
        Self {
            state_dir,
            state: Arc::new(Mutex::new(ControllerState {
                repo_root,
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

    fn load_policy(repo: &Path) -> Option<state::orchestration_config::OrchestrationConfig> {
        let path = repo.join(".harness").join("orchestration.json");
        let text = fs::read_to_string(path).ok()?;
        let value = serde_json::from_str::<Value>(&text).ok()?;
        parse_orchestration_config(&value).ok()
    }

    fn record_recovery_step(&self, saga_id: &str, step_name: &str, payload: &Value) {
        let Some(ref state_dir) = self.state_dir else {
            return;
        };
        let Ok(mut conn) = executions::connect(state_dir) else {
            return;
        };
        let Ok(tx) = saga::begin(&mut conn) else {
            return;
        };
        let at = iso_now();
        let recovery_saga_id = format!("{saga_id}:recovery");
        let key = format!("{recovery_saga_id}:{step_name}");
        let spec = BeginStep {
            step_id: &key,
            saga_id: &recovery_saga_id,
            contour: SagaContour::Recovery,
            step_name,
            idempotency_key: &key,
            payload,
        };
        if let Ok(BeginOutcome::Started(step)) = saga::begin_step(&tx, &spec, &at) {
            let _ = saga::complete_step(&tx, &step, payload, &at);
        }
        let _ = tx.commit();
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
    /// Returns typed errors on policy refusal, missing state/repo, invalid payload, or when
    /// another epic run is already active.
    pub fn start_epic(
        &self,
        payload: Option<&Value>,
        correlation_id: &str,
    ) -> Result<Value, ErrorBody> {
        let state_dir = self.state_dir.clone().ok_or_else(|| {
            ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                "autopilot.start requires a runtime serving a store",
                "start harness-runtime serve on a repository with an initialized runtime store",
            )
        })?;
        let repo_root = {
            let guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            guard.repo_root.clone()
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
            .filter(|s| !s.is_empty())
            .ok_or_else(|| {
                ErrorBody::malformed("epic_id must be a non-empty string", "pass epic_id")
            })?
            .to_owned();
        let integration_branch = obj
            .get("integration_branch")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| {
                ErrorBody::malformed(
                    "integration_branch must be a non-empty integration/* branch name",
                    "pass integration_branch",
                )
            })?
            .to_owned();
        let base_branch = obj
            .get("base_branch")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .unwrap_or("master")
            .to_owned();
        guard_merge_target(&integration_branch, &base_branch)?;

        let mut tickets = Vec::new();
        if let Some(arr) = obj.get("tickets").and_then(Value::as_array) {
            for item in arr {
                let ticket_id = item
                    .get("ticket_id")
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
                    .ok_or_else(|| {
                        ErrorBody::malformed(
                            "each ticket must contain a non-empty ticket_id",
                            "pass valid ticket descriptors",
                        )
                    })?
                    .to_owned();
                let branch = item
                    .get("branch")
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
                    .ok_or_else(|| {
                        ErrorBody::malformed(
                            "each ticket must contain a non-empty branch",
                            "pass valid ticket descriptors",
                        )
                    })?
                    .to_owned();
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
        let worker_command: Option<Vec<String>> = obj
            .get("worker_command")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_owned)
                    .collect()
            })
            .filter(|cmd: &Vec<String>| !cmd.is_empty());

        let policy = config.autopilot_policy;
        let engine = AutopilotEngine::new(policy)?;
        let runner = ProcessCommandRunner;
        self.start_epic_with_tracker(
            epic_id,
            integration_branch,
            base_branch,
            tickets,
            correlation_id.to_owned(),
            engine,
            move |saga_id, base, stop| {
                CliAutopilotTracker::new(
                    runner,
                    repo_root.clone(),
                    Some(state_dir.clone()),
                    saga_id,
                    base,
                    worker_command.clone(),
                    stop,
                )
            },
        )
    }

    /// Spawn a background `epic_autopilot` run with a caller-supplied [`AutopilotTracker`] factory.
    ///
    /// # Errors
    /// Returns `ErrorCode::LeaseHeld` if another epic run is already running.
    #[allow(clippy::too_many_arguments)]
    pub fn start_epic_with_tracker<T, F>(
        &self,
        epic_id: String,
        integration_branch: String,
        base_branch: String,
        tickets: Vec<QueuedTicket>,
        correlation_id: String,
        mut engine: AutopilotEngine,
        tracker_factory: F,
    ) -> Result<Value, ErrorBody>
    where
        T: AutopilotTracker + Send + 'static,
        F: FnOnce(String, String, Arc<AtomicBool>) -> T + Send + 'static,
    {
        let state_dir = self.state_dir.clone().ok_or_else(|| {
            ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                "autopilot requires a runtime store",
                "initialize the runtime store before starting autopilot",
            )
        })?;
        guard_merge_target(&integration_branch, &base_branch)?;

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
        guard.run_seq += 1;
        let saga_id = format!("epic-{epic_id}-run-{}", guard.run_seq);
        let stop = Arc::new(AtomicBool::new(false));
        let stop_for_thread = Arc::clone(&stop);
        let state_arc = Arc::clone(&self.state);
        let epic_for_thread = epic_id.clone();
        let saga_for_thread = saga_id.clone();
        let corr_for_thread = correlation_id.clone();
        let int_for_thread = integration_branch.clone();
        let base_for_thread = base_branch.clone();
        let recovery_dir = state_dir.clone();

        let handle = thread::Builder::new()
            .name(format!("autopilot-epic-{epic_id}"))
            .spawn(move || {
                let mut tracker = tracker_factory(
                    saga_for_thread.clone(),
                    base_for_thread.clone(),
                    stop_for_thread,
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
                let mut st = state_arc
                    .lock()
                    .unwrap_or_else(std::sync::PoisonError::into_inner);
                match result {
                    Ok(report) => {
                        if report.breaker.is_some() || report.state == AutopilotState::Stopped {
                            let controller = AutopilotController::new(Some(recovery_dir), None);
                            controller.record_recovery_step(
                                &saga_for_thread,
                                "diagnosing",
                                &json!({
                                    "epic_id": epic_for_thread,
                                    "reason": report.stop_reason,
                                    "breaker": report.breaker,
                                }),
                            );
                            controller.record_recovery_step(
                                &saga_for_thread,
                                "manual_hold",
                                &json!({"epic_id": epic_for_thread}),
                            );
                        }
                        st.last_error = None;
                        st.last_report = Some(report);
                    }
                    Err(err) => {
                        tracing::error!(
                            target: AUTOPILOT_LOG_TARGET,
                            saga_id = %saga_for_thread,
                            epic_id = %epic_for_thread,
                            error = %err.message,
                            "epic_autopilot execution failed"
                        );
                        st.last_error = Some(err.message);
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

        guard.last_error = None;
        guard.active = Some(ActiveRun {
            epic_id: epic_id.clone(),
            saga_id: saga_id.clone(),
            correlation_id: correlation_id.clone(),
            integration_branch: integration_branch.clone(),
            base_branch: base_branch.clone(),
            stop,
            handle: Some(handle),
        });
        Ok(json!({
            "started": true,
            "epic_id": epic_id,
            "saga_id": saga_id,
            "correlation_id": correlation_id,
            "integration_branch": integration_branch,
            "base_branch": base_branch,
            "state": AutopilotState::Running.as_str(),
        }))
    }

    /// Return current/last autopilot status and persisted `saga_steps` when available.
    ///
    /// # Errors
    /// Returns a typed error only on store query failure.
    pub fn status(&self) -> Result<Value, ErrorBody> {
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

    /// Request graceful stop of the active epic run and wait for its thread to finish.
    ///
    /// # Errors
    /// Returns a typed error only on store failure.
    pub fn stop(&self) -> Result<Value, ErrorBody> {
        let (handle, saga_id, epic_id) = {
            let mut guard = self
                .state
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            if let Some(ref mut active) = guard.active {
                active.stop.store(true, Ordering::Relaxed);
                (
                    active.handle.take(),
                    Some(active.saga_id.clone()),
                    Some(active.epic_id.clone()),
                )
            } else {
                (None, None, None)
            }
        };
        if let Some(h) = handle {
            let _ = h.join();
        }
        if let (Some(saga_id), Some(epic_id)) = (saga_id, epic_id) {
            self.record_recovery_step(
                &saga_id,
                "manual_hold",
                &json!({"epic_id": epic_id, "reason": "autopilot.stop"}),
            );
        }
        self.status()
    }

    /// Read-only inspection of `saga_steps` across all seven contours (`saga.status`).
    ///
    /// # Errors
    /// Returns a typed error on malformed payload or unavailable runtime store.
    pub fn saga_status(&self, payload: Option<&Value>) -> Result<Value, ErrorBody> {
        let state_dir = self.state_dir.as_ref().ok_or_else(|| {
            ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                "saga.status requires a runtime serving a store",
                "start harness-runtime serve on a repository with an initialized runtime store",
            )
        })?;
        let conn = executions::connect(state_dir)?;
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
    use state::orchestration_config::AutopilotPolicyConfig;
    use std::collections::VecDeque;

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
                }))
        }
    }

    fn ok_out(stdout: &str) -> CommandOutput {
        CommandOutput {
            status_code: Some(0),
            stdout: stdout.to_owned(),
            stderr: String::new(),
        }
    }

    fn temp_state(label: &str) -> (crate::test_scratch::TempDir, PathBuf) {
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
        (dir, state_dir)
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
    fn cli_tracker_skips_merge_on_head_sha_drift_without_pivot() {
        let (_dir, state_dir) = temp_state("pilot-drift");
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
    fn cli_tracker_merges_head_pinned_pr_and_journals_merge_rebase_saga() {
        let (_dir, state_dir) = temp_state("pilot-merge");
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
        let conn = executions::connect(&state_dir).unwrap();
        assert!(saga::is_pivot_crossed(&conn, "epic-11:merge:88").unwrap());
    }

    #[test]
    fn controller_runs_epic_in_background_and_exposes_saga_status() {
        struct FakeTracker;
        impl AutopilotTracker for FakeTracker {
            fn run_ticket(
                &mut self,
                _ticket: &QueuedTicket,
                _integration_branch: &str,
            ) -> Result<TicketRunOutcome, ErrorBody> {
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

        let (_dir, state_dir) = temp_state("pilot-controller");
        let controller = AutopilotController::new(Some(state_dir), None);
        let engine = AutopilotEngine::new(AutopilotPolicyConfig::default()).unwrap();
        let started = controller
            .start_epic_with_tracker(
                "1590".to_owned(),
                "integration/demo".to_owned(),
                "master".to_owned(),
                vec![QueuedTicket {
                    ticket_id: "1".to_owned(),
                    depends_on: Vec::new(),
                    branch: "feature/issue-1-demo".to_owned(),
                    pr_number: Some(10),
                    head_sha: "abc".to_owned(),
                }],
                "corr-1".to_owned(),
                engine,
                |_, _, _| FakeTracker,
            )
            .unwrap();
        let saga_id = started["saga_id"].as_str().unwrap().to_owned();
        // Wait for background thread to finish cleanly.
        let status = controller.stop().unwrap();
        assert!(!status["running"].as_bool().unwrap());
        assert_eq!(status["last_report"]["state"], "awaiting_human_merge");
        assert_eq!(status["last_report"]["final_pr"]["auto_merge"], false);

        let replay = controller
            .saga_status(Some(&json!({"saga_id": saga_id})))
            .unwrap();
        assert_eq!(replay["pivot_crossed"], true);
        assert!(!replay["steps"].as_array().unwrap().is_empty());

        let recovery = controller
            .saga_status(Some(&json!({"saga_id": format!("{saga_id}:recovery")})))
            .unwrap();
        assert!(!recovery["steps"].as_array().unwrap().is_empty());
    }
}
