// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Real GitHub CLI (`gh`) tracker adapter implementing [`AutopilotTracker`] with head-pinned
//! merges, `MergeRebase` saga journaling, secret redaction, and safe scratch-file handling.

use std::fs;
use std::mem::DropGuard;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::{Value, json};
use state::autopilot::{
    AUTOPILOT_LOG_TARGET, AutopilotTracker, EpicPrSnapshot, FinalPrOpened, FinalPrRequest,
    MergeOutcome, PrStatus, QueuedTicket, TicketRunOutcome, guard_merge_target,
};
use state::executions;
use state::saga::{self, BeginStep, SagaContour};
use state::time::iso_now;

use super::{
    CommandRunner, sanitize_stderr, validate_branch_name, validate_identifier,
    validate_worker_command,
};

/// Real [`AutopilotTracker`] driving GitHub CLI (`gh`) and an optional allowlisted worker command.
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
    ) -> Result<(), ErrorBody> {
        let Some(ref state_dir) = self.state_dir else {
            return Ok(());
        };
        let mut conn = executions::connect(state_dir).inspect_err(|err| {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "connect",
                error = %err.message,
                "failed to connect to store while recording merge_rebase step"
            );
        })?;
        let tx = saga::begin(&mut conn).inspect_err(|err| {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "begin",
                error = %err.message,
                "failed to open transaction while recording merge_rebase step"
            );
        })?;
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
        let step = saga::begin_or_resume(&tx, &spec, &at).inspect_err(|err| {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "begin_step",
                error = %err.message,
                "failed to begin merge_rebase saga step"
            );
        })?;
        if let (Some(existing), Some(result)) = (step, outcome) {
            match result {
                Ok(val) => {
                    saga::complete_step(&tx, &existing, val, &at).inspect_err(|err| {
                        tracing::warn!(
                            target: AUTOPILOT_LOG_TARGET,
                            saga_id,
                            step_name,
                            stage = "complete_step",
                            error = %err.message,
                            "failed to complete merge_rebase saga step"
                        );
                    })?;
                }
                Err(err_val) => {
                    saga::fail_step(&tx, &existing, err_val, &at).inspect_err(|err| {
                        tracing::warn!(
                            target: AUTOPILOT_LOG_TARGET,
                            saga_id,
                            step_name,
                            stage = "fail_step",
                            error = %err.message,
                            "failed to fail merge_rebase saga step"
                        );
                    })?;
                }
            }
        }
        tx.commit().map_err(|err| {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "commit",
                error = %err,
                "failed to commit merge_rebase saga step"
            );
            ErrorBody::new(
                ErrorCode::StoreBusy,
                FailureDomain::Infrastructure,
                true,
                format!("failed to commit merge_rebase step {step_name}: {err}"),
                "retry once SQLite store lock clears",
            )
        })
    }

    fn find_open_pr(
        &self,
        branch: &str,
        integration_branch: &str,
    ) -> Result<Option<(u64, String)>, ErrorBody> {
        validate_branch_name("ticket.branch", branch)?;
        validate_branch_name("integration_branch", integration_branch)?;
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
        let out = self.runner.run(&self.repo_root, "gh", &args, &self.stop)?;
        if !out.success() {
            let safe_err = sanitize_stderr(&out.stderr);
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr list` failed: {safe_err}"),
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
        validate_identifier("ticket.ticket_id", &ticket.ticket_id)?;
        validate_branch_name("ticket.branch", &ticket.branch)?;
        validate_branch_name("integration_branch", integration_branch)?;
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
        if let Some(ref cmd) = self.worker_command {
            validate_worker_command(cmd)?;
            if let Some((program, rest)) = cmd.split_first() {
                let mut args: Vec<String> = rest.to_vec();
                args.push(ticket.ticket_id.clone());
                args.push(ticket.branch.clone());
                args.push(integration_branch.to_owned());
                let out = self
                    .runner
                    .run(&self.repo_root, program, &args, &self.stop)?;
                if !out.success() {
                    let safe_err = sanitize_stderr(&out.stderr);
                    return Ok(TicketRunOutcome::Failed {
                        reason: format!(
                            "worker `{program}` exited with {:?}: {safe_err}",
                            out.status_code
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
        validate_branch_name("target_branch", target_branch)?;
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
        )?;
        let view_out = self
            .runner
            .run(&self.repo_root, "gh", &view_args, &self.stop)?;
        if !view_out.success() {
            let safe_err = sanitize_stderr(&view_out.stderr);
            let err_val = json!({"stderr": safe_err});
            let _ = self.record_merge_step(
                &merge_saga_id,
                "fetch_tip",
                &json!({}),
                Some(Err(&err_val)),
            );
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr view {pr_number}` failed: {safe_err}"),
                "verify GitHub CLI access and PR number, then retry",
            ));
        }
        let view_json: Value = match serde_json::from_str(&view_out.stdout) {
            Ok(parsed) => parsed,
            Err(err) => {
                let err_val = json!({"reason": "invalid_json", "detail": err.to_string()});
                let _ = self.record_merge_step(
                    &merge_saga_id,
                    "fetch_tip",
                    &json!({}),
                    Some(Err(&err_val)),
                );
                return Err(ErrorBody::new(
                    ErrorCode::EngineUnavailable,
                    FailureDomain::Infrastructure,
                    true,
                    format!("invalid JSON from `gh pr view {pr_number}`: {err}"),
                    "update GitHub CLI (`gh`) and retry",
                ));
            }
        };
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
        )?;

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
            )?;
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
            let err_val = json!({
                "reason": "head-sha-drift",
                "expected": expected_head_sha,
                "actual": actual_sha,
            });
            self.record_merge_step(
                &merge_saga_id,
                "delta_check",
                &delta_payload,
                Some(Err(&err_val)),
            )?;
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
        )?;

        let merge_payload = json!({
            "pr_number": pr_number,
            "expected_head_sha": expected_head_sha,
            "target_branch": target_branch,
        });
        self.record_merge_step(&merge_saga_id, "merge_if_sha_matches", &merge_payload, None)?;
        let merge_args = vec![
            "pr".to_owned(),
            "merge".to_owned(),
            pr_number.to_string(),
            "--squash".to_owned(),
            "--match-head-commit".to_owned(),
            expected_head_sha.to_owned(),
        ];
        let merge_out = self
            .runner
            .run(&self.repo_root, "gh", &merge_args, &self.stop)?;
        if !merge_out.success() {
            let safe_err = sanitize_stderr(&merge_out.stderr);
            if safe_err.contains("does not match")
                || safe_err.contains("409")
                || safe_err.contains("out of date")
            {
                let err_val = json!({"reason": "head-sha-drift", "stderr": safe_err});
                self.record_merge_step(
                    &merge_saga_id,
                    "merge_if_sha_matches",
                    &merge_payload,
                    Some(Err(&err_val)),
                )?;
                return Ok(MergeOutcome::HeadShaMismatch {
                    expected: expected_head_sha.to_owned(),
                    actual: "changed".to_owned(),
                });
            }
            let err_val = json!({"stderr": safe_err});
            let _ = self.record_merge_step(
                &merge_saga_id,
                "merge_if_sha_matches",
                &merge_payload,
                Some(Err(&err_val)),
            );
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr merge {pr_number}` failed: {safe_err}"),
                "inspect PR mergeability and checks, then retry",
            ));
        }

        let verify_args = vec![
            "pr".to_owned(),
            "view".to_owned(),
            pr_number.to_string(),
            "--json".to_owned(),
            "headRefOid,state,baseRefName,mergeCommit".to_owned(),
        ];
        let verify_out = self
            .runner
            .run(&self.repo_root, "gh", &verify_args, &self.stop)?;
        let verify_json = verify_out
            .success()
            .then(|| serde_json::from_str::<Value>(&verify_out.stdout).ok())
            .flatten();
        let merged_state = verify_json
            .as_ref()
            .and_then(|v| v.get("state"))
            .and_then(Value::as_str)
            == Some("MERGED");
        let merge_commit = verify_json
            .as_ref()
            .and_then(|v| v.get("mergeCommit"))
            .and_then(|mc| mc.get("oid"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .map_or_else(|| expected_head_sha.to_owned(), str::to_owned);

        // Pivot crossing: fail loudly if SQLite refuses to persist the pivot record.
        self.record_merge_step(
            &merge_saga_id,
            "merge_if_sha_matches",
            &merge_payload,
            Some(Ok(&json!({
                "pr_number": pr_number,
                "merge_commit": merge_commit,
                "duration_ms": merge_out.duration_ms,
            }))),
        )?;

        if merged_state {
            self.record_merge_step(
                &merge_saga_id,
                "verify_closed",
                &json!({"pr_number": pr_number}),
                Some(Ok(&json!({"merged": true, "merge_commit": merge_commit}))),
            )?;
        } else {
            let safe_err = sanitize_stderr(&verify_out.stderr);
            let err_val = json!({
                "merged": false,
                "verify_ok": verify_out.success(),
                "stderr": safe_err,
            });
            self.record_merge_step(
                &merge_saga_id,
                "verify_closed",
                &json!({"pr_number": pr_number}),
                Some(Err(&err_val)),
            )?;
        }

        Ok(MergeOutcome::Merged { merge_commit })
    }

    fn inspect_epic_prs(
        &mut self,
        _epic_id: &str,
        integration_branch: &str,
    ) -> Result<Vec<EpicPrSnapshot>, ErrorBody> {
        validate_branch_name("integration_branch", integration_branch)?;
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
            "number,title,state,headRefName,reviewDecision,statusCheckRollup".to_owned(),
        ];
        let out = self.runner.run(&self.repo_root, "gh", &args, &self.stop)?;
        if !out.success() {
            let safe_err = sanitize_stderr(&out.stderr);
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr list` failed during reconcile: {safe_err}"),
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
            // Skip superseded/abandoned CLOSED (unmerged) PRs so they never trigger false vetoes.
            if state == "CLOSED" {
                continue;
            }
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
            let ticket_id = item
                .get("headRefName")
                .and_then(Value::as_str)
                .and_then(extract_issue_id)
                .unwrap_or_else(|| number.to_string());
            snapshots.push(EpicPrSnapshot {
                ticket_id,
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
        validate_identifier("epic_id", &request.epic_id)?;
        validate_branch_name("base_branch", &request.base_branch)?;
        validate_branch_name("integration_branch", &request.integration_branch)?;

        let body_dir = self
            .repo_root
            .join(".harness")
            .join(".sandboxes")
            .join("pr_body");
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
        // Ensure scratch body file is removed even when `gh pr create` fails.
        let _cleanup = DropGuard::new(body_path.clone(), |path| {
            let _ = fs::remove_file(path);
        });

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
        let out = self.runner.run(&self.repo_root, "gh", &args, &self.stop)?;
        if !out.success() {
            let safe_err = sanitize_stderr(&out.stderr);
            return Err(ErrorBody::new(
                ErrorCode::EngineUnavailable,
                FailureDomain::Infrastructure,
                true,
                format!("`gh pr create` failed: {safe_err}"),
                "verify GitHub CLI access and branch state, then retry",
            ));
        }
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

fn extract_issue_id(branch: &str) -> Option<String> {
    let idx = branch.find("issue-")?;
    let rest = &branch[idx + "issue-".len()..];
    let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
    (!digits.is_empty()).then_some(digits)
}
