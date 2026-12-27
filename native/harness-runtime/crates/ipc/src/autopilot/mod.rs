// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Live `auto_pilot` controller, CLI tracker adapter (`gh`), validation helpers, and Saga
//! inspection seams hosted inside `harness-runtime` (ADR 0054, ADR 0055).

mod controller;
mod tracker;

use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::Value;
use state::autopilot::AUTOPILOT_LOG_TARGET;
use state::executions;
use state::saga::{self, BeginStep, SagaContour};
use state::time::iso_now;

pub use controller::{AutopilotController, EpicRunSpec};
pub use tracker::CliAutopilotTracker;

/// Maximum stderr length stored in `saga_steps`, `last_error`, and IPC `ErrorBody`.
pub const MAX_STDERR_CHARS: usize = 2000;
/// Default wall-clock timeout for a single CLI subprocess (`gh` or allowlisted worker).
pub const DEFAULT_COMMAND_TIMEOUT: Duration = Duration::from_secs(300);
/// Polling cadence while waiting for a subprocess to exit or observing the stop flag.
const SUBPROCESS_POLL: Duration = Duration::from_millis(25);
/// Strict allowlist of bare executable names permitted for `worker_command` over IPC.
const ALLOWED_WORKER_BINARIES: [&str; 3] = ["claude", "codex", "harness"];

/// Redact secrets and bound length of subprocess stderr before persisting or returning it.
#[must_use]
pub fn sanitize_stderr(raw: &str) -> String {
    let redacted = telemetry::redact_text(raw.trim(), &[]);
    telemetry::truncate_chars(&redacted, MAX_STDERR_CHARS)
}

/// Validate an epic or ticket identifier (safe filename segment, no path traversal or flags).
///
/// # Errors
/// Returns `ErrorCode::MalformedRequest` when the identifier is empty, too long, starts with a
/// non-alphanumeric character (such as `-` or `.`), or contains path separators / `..` / control
/// characters.
pub fn validate_identifier(field: &str, value: &str) -> Result<(), ErrorBody> {
    let bytes = value.as_bytes();
    let valid_start = bytes.first().is_some_and(u8::is_ascii_alphanumeric);
    let valid_chars = bytes
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'));
    if bytes.is_empty() || bytes.len() > 64 || !valid_start || !valid_chars || value.contains("..")
    {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            field,
            "rejected unsafe autopilot identifier"
        );
        return Err(ErrorBody::malformed(
            format!(
                "{field} must be 1..=64 ASCII characters starting with alphanumeric [A-Za-z0-9._-] without '..'"
            ),
            format!("pass a valid literal {field} without path separators or leading '-'"),
        ));
    }
    Ok(())
}

/// Validate a Git branch name against option injection, traversal, whitespace, and control chars.
///
/// # Errors
/// Returns `ErrorCode::MalformedRequest` when `value` violates branch safety rules.
pub fn validate_branch_name(field: &str, value: &str) -> Result<(), ErrorBody> {
    let bytes = value.as_bytes();
    let has_bad_char = bytes.iter().any(|b| {
        !b.is_ascii_graphic() || matches!(b, b'\\' | b'~' | b'^' | b':' | b'?' | b'*' | b'[')
    });
    if bytes.is_empty()
        || bytes.len() > 255
        || value.starts_with('-')
        || value.starts_with('/')
        || value.ends_with('/')
        || value.ends_with('.')
        || value.contains("..")
        || value.contains("//")
        || has_bad_char
    {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            field,
            "rejected unsafe branch name"
        );
        return Err(ErrorBody::malformed(
            format!("{field} is not a safe literal Git branch name"),
            "pass a literal branch name without leading '-', '..', or control characters",
        ));
    }
    Ok(())
}

/// Validate an optional `worker_command` passed via IPC against a strict binary allowlist.
///
/// # Errors
/// Returns `ErrorCode::PolicyDenied` if the program is not in [`ALLOWED_WORKER_BINARIES`] or
/// contains path separators, and `ErrorCode::MalformedRequest` for control characters in args.
pub fn validate_worker_command(cmd: &[String]) -> Result<(), ErrorBody> {
    let Some((program, args)) = cmd.split_first() else {
        return Ok(());
    };
    if !ALLOWED_WORKER_BINARIES.contains(&program.as_str()) {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            program = %program,
            "refused disallowed worker_command binary over IPC"
        );
        return Err(ErrorBody::new(
            ErrorCode::PolicyDenied,
            FailureDomain::Policy,
            false,
            format!(
                "worker_command binary {program:?} is not in the allowed worker allowlist ({})",
                ALLOWED_WORKER_BINARIES.join(", ")
            ),
            "configure an allowlisted worker binary (claude, codex, harness) without path separators",
        ));
    }
    for arg in args {
        if arg.bytes().any(|b| b == 0 || (b < 0x20 && b != b'\t')) {
            return Err(ErrorBody::malformed(
                "worker_command arguments must not contain NUL or control characters",
                "pass clean literal arguments to worker_command",
            ));
        }
    }
    Ok(())
}

/// Derive repository root from `<repo>/.harness/orchestration/state` (`state::migrate::STATE_REL`).
#[must_use]
pub(crate) fn repo_root_from_state_dir(state_dir: &Path) -> Option<PathBuf> {
    let depth = Path::new(state::migrate::STATE_REL).components().count();
    state_dir.ancestors().nth(depth).map(Path::to_path_buf)
}

/// Output captured from a single literal-argv subprocess execution.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommandOutput {
    pub status_code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
    pub duration_ms: u64,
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
    /// Run `program` with `args` inside `cwd` (never through a shell), observing `stop`.
    ///
    /// # Errors
    /// Returns a typed error when spawning fails, times out, or is cancelled via `stop`.
    fn run(
        &self,
        cwd: &Path,
        program: &str,
        args: &[String],
        stop: &AtomicBool,
    ) -> Result<CommandOutput, ErrorBody>;
}

/// Production [`CommandRunner`] executing commands directly via `std::process::Command` with
/// `Stdio::null()` stdin, bounded wall-clock timeout, and cooperative cancellation.
#[derive(Clone, Copy, Debug)]
pub struct ProcessCommandRunner {
    timeout: Duration,
}

impl Default for ProcessCommandRunner {
    fn default() -> Self {
        Self {
            timeout: DEFAULT_COMMAND_TIMEOUT,
        }
    }
}

impl ProcessCommandRunner {
    #[must_use]
    pub const fn with_timeout(timeout: Duration) -> Self {
        Self { timeout }
    }
}

impl CommandRunner for ProcessCommandRunner {
    fn run(
        &self,
        cwd: &Path,
        program: &str,
        args: &[String],
        stop: &AtomicBool,
    ) -> Result<CommandOutput, ErrorBody> {
        let started = Instant::now();
        let mut child = Command::new(program)
            .args(args)
            .current_dir(cwd)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|err| {
                tracing::warn!(
                    target: AUTOPILOT_LOG_TARGET,
                    program,
                    error = %err,
                    "failed to spawn external CLI command"
                );
                ErrorBody::new(
                    ErrorCode::EngineUnavailable,
                    FailureDomain::Infrastructure,
                    true,
                    format!("failed to execute `{program}`: {err}"),
                    format!("ensure `{program}` is installed and available on PATH, then retry"),
                )
            })?;

        let mut stdout_pipe = child.stdout.take();
        let mut stderr_pipe = child.stderr.take();
        let out_handle = thread::spawn(move || {
            let mut buf = Vec::new();
            if let Some(ref mut pipe) = stdout_pipe {
                let _ = pipe.read_to_end(&mut buf);
            }
            buf
        });
        let err_handle = thread::spawn(move || {
            let mut buf = Vec::new();
            if let Some(ref mut pipe) = stderr_pipe {
                let _ = pipe.read_to_end(&mut buf);
            }
            buf
        });

        let status = loop {
            match child.try_wait() {
                Ok(Some(status)) => break status,
                Ok(None) if stop.load(Ordering::Relaxed) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = out_handle.join();
                    let _ = err_handle.join();
                    let duration_ms =
                        u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
                    tracing::warn!(
                        target: AUTOPILOT_LOG_TARGET,
                        program,
                        duration_ms,
                        "cancelled external CLI command due to autopilot stop"
                    );
                    return Err(ErrorBody::new(
                        ErrorCode::DeadlineExceeded,
                        FailureDomain::Infrastructure,
                        false,
                        format!("`{program}` cancelled because autopilot stop was requested"),
                        "inspect autopilot status before starting a new run",
                    ));
                }
                Ok(None) if started.elapsed() >= self.timeout => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = out_handle.join();
                    let _ = err_handle.join();
                    let duration_ms =
                        u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
                    tracing::warn!(
                        target: AUTOPILOT_LOG_TARGET,
                        program,
                        duration_ms,
                        timeout_secs = self.timeout.as_secs(),
                        "external CLI command timed out"
                    );
                    return Err(ErrorBody::new(
                        ErrorCode::DeadlineExceeded,
                        FailureDomain::Infrastructure,
                        true,
                        format!(
                            "`{program}` did not exit within {}s",
                            self.timeout.as_secs()
                        ),
                        "check network/auth availability and retry",
                    ));
                }
                Ok(None) => thread::sleep(SUBPROCESS_POLL),
                Err(err) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = out_handle.join();
                    let _ = err_handle.join();
                    return Err(ErrorBody::new(
                        ErrorCode::EngineUnavailable,
                        FailureDomain::Infrastructure,
                        true,
                        format!("failed while waiting for `{program}`: {err}"),
                        "retry the command",
                    ));
                }
            }
        };

        let stdout_bytes = out_handle.join().unwrap_or_default();
        let stderr_bytes = err_handle.join().unwrap_or_default();
        let duration_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
        tracing::debug!(
            target: AUTOPILOT_LOG_TARGET,
            program,
            status_code = ?status.code(),
            duration_ms,
            "external CLI command finished"
        );
        Ok(CommandOutput {
            status_code: status.code(),
            stdout: String::from_utf8_lossy(&stdout_bytes).into_owned(),
            stderr: String::from_utf8_lossy(&stderr_bytes).into_owned(),
            duration_ms,
        })
    }
}

/// Record one `Recovery` contour step in `saga_steps` outside any controller mutex.
///
/// Logs `tracing::warn!` on every store error rather than swallowing failures silently.
pub(crate) fn record_recovery_step(
    state_dir: &Path,
    saga_id: &str,
    step_name: &str,
    payload: &Value,
) {
    let mut conn = match executions::connect(state_dir) {
        Ok(conn) => conn,
        Err(err) => {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "connect",
                error = %err.message,
                "failed to connect to store while recording recovery saga step"
            );
            return;
        }
    };
    let tx = match saga::begin(&mut conn) {
        Ok(tx) => tx,
        Err(err) => {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id,
                step_name,
                stage = "begin",
                error = %err.message,
                "failed to open transaction while recording recovery saga step"
            );
            return;
        }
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
    match saga::begin_or_resume(&tx, &spec, &at) {
        Ok(Some(step)) => {
            if let Err(err) = saga::complete_step(&tx, &step, payload, &at) {
                tracing::warn!(
                    target: AUTOPILOT_LOG_TARGET,
                    saga_id = %recovery_saga_id,
                    step_name,
                    error = %err.message,
                    "failed to complete recovery saga step"
                );
                return;
            }
        }
        Ok(None) => return,
        Err(err) => {
            tracing::warn!(
                target: AUTOPILOT_LOG_TARGET,
                saga_id = %recovery_saga_id,
                step_name,
                error = %err.message,
                "failed to start recovery saga step"
            );
            return;
        }
    }
    if let Err(err) = tx.commit() {
        tracing::warn!(
            target: AUTOPILOT_LOG_TARGET,
            saga_id = %recovery_saga_id,
            step_name,
            error = %err,
            "failed to commit recovery saga step"
        );
    }
}
