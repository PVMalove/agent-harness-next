// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Entry point of the `harness-runtime` process (ADR 0021, section 8).
//!
//! `harness-runtime migrate [--repo <path>] --approved-by <human> --approved-at <RFC 3339 time>
//! --reason <text>` cuts the state of a repository over from the file ledger to the runtime store
//! with a human approval (ADR 0020, section 5). It prints one JSON line and exits with 0 (done, or
//! already done), 2 (the approval or a precondition refused it, nothing changed), 3 (it failed
//! after it began; the file ledger is still the authority) or 4 (an invariant broke; an operator
//! must look). `harness-runtime migrate --check [--repo <path>]` runs only the preconditions,
//! without an approval and without a write (#814): `{"ready": true, ...}` and 0, `ready: false,
//! already_cut_over: true` and 0 after the cutover, or the refusal of `migrate` and 2.
//!
//! `harness-runtime rollback --to-legacy [--repo <path>] --approved-by <human> --approved-at <RFC
//! 3339 time> --reason <text>` exports the runtime store into a new generation of the file ledger
//! and returns the authority to it (ADR 0020, section 5). It holds the instance lock of `serve`
//! for its whole run, so a running `serve` refuses it, prints one JSON line and uses the exit codes
//! of `migrate`.
//!
//! `harness-runtime serve [--repo <path>]` serves the local IPC of one repository until it gets
//! SIGINT or SIGTERM (on Windows, Ctrl+C or Ctrl+Break). Before it reports ready it reconciles the
//! executions of the store, and a stop never signals an execution: they outlive the runtime. On
//! Windows the `socket` key of the readiness line holds the name of the named pipe. ADR 0021,
//! section 8 defines exit code 0 (a normal stop) and 2 (a refusal to start). The ADR leaves a
//! failure of a server that is already ready undefined, so this implementation picks 1 for it. A
//! supervisor learns that the start worked from the readiness line, so a failure to write that
//! line is a refusal to start (2), not a failure of a running server.
//!
//! `harness-runtime stop [--repo <path>]` stops the runtime of a repository the same way as
//! SIGTERM: it sends `shutdown` over the runtime's own IPC with the runtime token, then waits until
//! the instance lock is free. It prints one JSON line and exits with 0 (`{"status":"stopped",
//! "pid":<pid>}`, or `{"status":"not_running"}` when no runtime serves the repository, so a repeat
//! is harmless), 2 (refused: the arguments, the repository or the IPC refused it; nothing stopped)
//! or 1 (failed: the runtime did not answer, or it did not let the lock go in time).
//!
//! `harness-runtime restart [--repo <path>]` is `stop`, then `serve` in the same process: it prints
//! the readiness line of `serve` and uses its exit codes; a failed stop exits with the code of
//! `stop`. The connections of the old runtime close with it.
//!
//! `harness-runtime ctrl-break --job <name> --group <pgid> --pid <pid> --created <time>` is the
//! ctrl-break helper of a Windows deadline stop (ADR 0022, section 3): the runtime starts it
//! without a console, and it sends `CTRL_BREAK` to the process group on the console of a live
//! member of the job object (`supervisor::ctrl_break`). It exits with 0 (delivered), 3 (the job
//! has no live member) or 1 (not delivered; the reason on stderr). Other platforms refuse it with
//! 2.

mod autopilot;
#[cfg(unix)]
mod autostart;

use std::env;
use std::ffi::{OsStr, OsString};
use std::fmt::Display;
use std::fs::File;
use std::io::{self, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use contracts::{ErrorBody, ErrorCode};
use ipc::{Client, ClientError, Environment, RuntimePaths, Server, StartError, resolve_paths};
use serde_json::json;

const EXIT_FAILED: u8 = 1;
const EXIT_REFUSED: u8 = 2;
/// How long `stop` waits for a runtime to answer or to let the instance lock go.
const STOP_WAIT: Duration = Duration::from_secs(30);
/// How often `stop` looks at the instance lock again.
const LOCK_POLL: Duration = Duration::from_millis(25);
const USAGE: &str = "usage: harness-runtime serve [--repo <path>] [--owner-session <key> \
    [--owner-pid <pid>] [--owner-ttl-seconds <n>]] | harness-runtime stop [--repo <path>] | \
    harness-runtime restart [--repo <path>] | harness-runtime migrate \
    [--check] [--repo <path>] --approved-by <human> --approved-at <time> --reason <text> | harness-runtime \
    init [--repo <path>] --approved-by <human> --approved-at <time> --reason <text> | harness-runtime \
    rollback --to-legacy [--repo <path>] --approved-by <human> --approved-at <time> --reason <text> | \
    harness-runtime repair-import-approval [--check] [--repo <path>] \
    --approved-by <human> --approved-at <time> --reason <text>";

/// What the first word of the command line asked for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CliCommand {
    Serve,
    Stop,
    Restart,
    Migrate,
    Init,
    Rollback,
    RepairImportApproval,
    CtrlBreak,
    Autostart(AutostartCmd),
}

/// The two commands of the autostart hook (ADR 0031, section 4).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum AutostartCmd {
    Ensure,
    Release,
}

impl AutostartCmd {
    /// The word of the command line that names the command.
    fn word(self) -> &'static str {
        match self {
            Self::Ensure => "ensure",
            Self::Release => "release",
        }
    }
}

impl CliCommand {
    /// The command a first word names, or `None` for a word that names none.
    fn from_word(word: &OsStr) -> Option<Self> {
        Some(match word.to_str()? {
            "serve" => Self::Serve,
            "stop" => Self::Stop,
            "restart" => Self::Restart,
            "migrate" => Self::Migrate,
            "init" => Self::Init,
            "rollback" => Self::Rollback,
            "repair-import-approval" => Self::RepairImportApproval,
            "ctrl-break" => Self::CtrlBreak,
            "ensure" => Self::Autostart(AutostartCmd::Ensure),
            "release" => Self::Autostart(AutostartCmd::Release),
            _ => return None,
        })
    }
}

/// The command and the repository it works on.
#[derive(Debug, PartialEq, Eq)]
struct Args {
    command: CliCommand,
    repo: PathBuf,
    /// The approval of `migrate` and `rollback`; a missing flag leaves its field blank, and the
    /// command itself refuses a blank field.
    approval: state::approval::Approval,
    check: bool,
    /// The owner of a runtime the autostart hook starts (`serve --owner-session`, Unix only).
    owner: Owner,
}

/// The first owner of `serve --owner-session <key> [--owner-pid <pid>] [--owner-ttl-seconds
/// <n>]` (ADR 0031, section 2). Without a key the runtime is manual and never stops by itself.
#[derive(Debug, Default, PartialEq, Eq)]
struct Owner {
    session: Option<String>,
    pid: Option<i64>,
    ttl_seconds: Option<u64>,
}

/// Parse the flags of `command`, one of the commands that take a repository.
fn parse_args(
    command: CliCommand,
    args: impl IntoIterator<Item = OsString>,
) -> Result<Args, String> {
    if matches!(command, CliCommand::CtrlBreak | CliCommand::Autostart(_)) {
        return Err(USAGE.to_owned());
    }
    let mut args = args.into_iter();
    let mut repo = None;
    let mut to_legacy = false;
    let mut check = false;
    let mut approval = state::approval::Approval::default();
    let mut owner = Owner::default();
    while let Some(flag) = args.next() {
        let rollback = command == CliCommand::Rollback;
        let approved = !matches!(
            command,
            CliCommand::Serve | CliCommand::Stop | CliCommand::Restart
        );
        let owned = cfg!(unix) && command == CliCommand::Serve;
        let field = match flag.to_str() {
            Some("--repo") => None,
            Some(name @ ("--owner-session" | "--owner-pid" | "--owner-ttl-seconds")) if owned => {
                let value = args
                    .next()
                    .and_then(|value| value.into_string().ok())
                    .ok_or_else(|| format!("{name} needs a value; {USAGE}"))?;
                parse_owner_flag(&mut owner, name, &value)?;
                continue;
            }
            Some("--check")
                if matches!(
                    command,
                    CliCommand::RepairImportApproval | CliCommand::Migrate
                ) =>
            {
                check = true;
                continue;
            }
            Some("--to-legacy") if rollback => {
                to_legacy = true;
                continue;
            }
            Some("--approved-by") if approved => Some(&mut approval.approved_by),
            Some("--approved-at") if approved => Some(&mut approval.approved_at),
            Some("--reason") if approved => Some(&mut approval.reason),
            _ => return Err(format!("unknown argument {flag:?}; {USAGE}")),
        };
        let what = if field.is_none() { "a path" } else { "a value" };
        let value = args
            .next()
            .ok_or_else(|| format!("{} needs {what}; {USAGE}", flag.display()))?;
        match field {
            None => repo = Some(PathBuf::from(value)),
            Some(field) => {
                *field = value
                    .into_string()
                    .map_err(|value| format!("{value:?} is not UTF-8; {USAGE}"))?;
            }
        }
    }
    if owner.session.is_none() && (owner.pid.is_some() || owner.ttl_seconds.is_some()) {
        return Err(format!(
            "--owner-pid and --owner-ttl-seconds need --owner-session; {USAGE}"
        ));
    }
    if command == CliCommand::Rollback && !to_legacy {
        return Err(format!("rollback needs --to-legacy; {USAGE}"));
    }
    let repo = match repo {
        Some(repo) => repo,
        None => {
            env::current_dir().map_err(|err| format!("cannot read the working directory: {err}"))?
        }
    };
    Ok(Args {
        command,
        repo,
        approval,
        check,
        owner,
    })
}

/// Read one owner flag of `serve` into `owner`.
fn parse_owner_flag(owner: &mut Owner, name: &str, value: &str) -> Result<(), String> {
    match name {
        "--owner-session" if ipc::valid_key(value) => owner.session = Some(value.to_owned()),
        "--owner-session" => {
            return Err(format!(
                "--owner-session needs 1 to {} characters of [A-Za-z0-9._:/-]; {USAGE}",
                ipc::MAX_KEY_LEN
            ));
        }
        "--owner-pid" => {
            owner.pid = Some(
                value
                    .parse::<i64>()
                    .ok()
                    .filter(|pid| *pid > 0)
                    .ok_or_else(|| format!("--owner-pid needs a positive number; {USAGE}"))?,
            );
        }
        _ => {
            owner.ttl_seconds = Some(
                value
                    .parse::<u64>()
                    .ok()
                    .filter(|seconds| *seconds > 0)
                    .ok_or_else(|| {
                        format!("--owner-ttl-seconds needs a positive number; {USAGE}")
                    })?,
            );
        }
    }
    Ok(())
}

/// The lifetime `serve` starts with: owned by its first owner, or manual.
#[cfg(unix)]
fn lifetime_of(owner: &Owner) -> ipc::Lifetime {
    let Some(session) = owner.session.as_deref() else {
        return ipc::Lifetime::manual();
    };
    let ttl = owner
        .ttl_seconds
        .map_or(ipc::DEFAULT_OWNER_TTL, std::time::Duration::from_secs);
    let lifetime = ipc::Lifetime::owned(ttl);
    let identity = owner
        .pid
        .and_then(|pid| state::identity::observe(pid, &state::identity::observer()));
    lifetime.attach(session, identity, std::time::Instant::now());
    lifetime
}

/// A debug build asks whether an owned runtime is still needed every
/// `HARNESS_RUNTIME_TEST_LIFETIME_CHECK_MS` milliseconds, so that the tests of an owned runtime
/// need not wait for the default interval. A release build never reads the variable.
#[cfg(unix)]
fn with_test_lifetime_check(server: Server) -> Server {
    #[cfg(debug_assertions)]
    if let Ok(ms) = env::var("HARNESS_RUNTIME_TEST_LIFETIME_CHECK_MS")
        && let Ok(ms) = ms.parse::<u64>()
        && ms > 0
    {
        return server.with_lifetime_check(Duration::from_millis(ms));
    }
    server
}

/// What the ctrl-break helper is asked to do.
#[derive(Debug, PartialEq, Eq)]
struct CtrlBreakArgs {
    job: String,
    group: u32,
    pid: u32,
    created: String,
}

const CTRL_BREAK_USAGE: &str =
    "usage: harness-runtime ctrl-break --job <name> --group <pgid> --pid <pid> --created <time>";

fn parse_ctrl_break(args: impl IntoIterator<Item = OsString>) -> Result<CtrlBreakArgs, String> {
    let (mut job, mut group, mut pid, mut created) = (None, None, None, None);
    let mut args = args.into_iter();
    while let Some(flag) = args.next() {
        let field = match flag.to_str() {
            Some("--job") => &mut job,
            Some("--group") => &mut group,
            Some("--pid") => &mut pid,
            Some("--created") => &mut created,
            _ => return Err(format!("unknown argument {flag:?}; {CTRL_BREAK_USAGE}")),
        };
        let value = args
            .next()
            .and_then(|value| value.into_string().ok())
            .ok_or_else(|| format!("{} needs a value; {CTRL_BREAK_USAGE}", flag.display()))?;
        *field = Some(value);
    }
    let number = |value: Option<String>, name: &str| {
        value
            .and_then(|value| value.parse::<u32>().ok())
            .filter(|number| *number > 0)
            .ok_or_else(|| format!("{name} needs a positive number; {CTRL_BREAK_USAGE}"))
    };
    Ok(CtrlBreakArgs {
        job: job.ok_or_else(|| format!("--job is missing; {CTRL_BREAK_USAGE}"))?,
        group: number(group, "--group")?,
        pid: number(pid, "--pid")?,
        created: created.ok_or_else(|| format!("--created is missing; {CTRL_BREAK_USAGE}"))?,
    })
}

/// Run the ctrl-break helper and turn its outcome into the exit code.
fn ctrl_break(args: impl IntoIterator<Item = OsString>) -> ExitCode {
    let request = match parse_ctrl_break(args) {
        Ok(request) => request,
        Err(message) => {
            return Report::new(
                ErrorCode::MalformedRequest,
                message,
                "the runtime starts the ctrl-break helper itself; pass every flag of the usage",
            )
            .print(EXIT_REFUSED);
        }
    };
    #[cfg(windows)]
    {
        match supervisor::ctrl_break(&request.job, request.group, request.pid, &request.created) {
            supervisor::CtrlBreak::Delivered => ExitCode::SUCCESS,
            supervisor::CtrlBreak::NoMember => ExitCode::from(supervisor::CTRL_BREAK_NO_MEMBER),
            supervisor::CtrlBreak::Failed(reason) => {
                eprintln!("ERROR: {reason}");
                ExitCode::from(EXIT_FAILED)
            }
        }
    }
    #[cfg(not(windows))]
    {
        Report::new(
            ErrorCode::UnknownOperation,
            format!(
                "the ctrl-break helper serves only Windows, not the job {}",
                request.job
            ),
            "a stop on this platform signals the process group itself",
        )
        .print(EXIT_REFUSED)
    }
}

/// `ensure` or `release` (ADR 0031, section 4): one JSON line on stdout, and on a failure the
/// `ERROR:` and `REMEDY:` lines on stderr.
#[cfg(unix)]
fn owner_command(command: AutostartCmd, args: impl IntoIterator<Item = OsString>) -> ExitCode {
    let args = match autostart::parse(args, command) {
        Ok(args) => args,
        Err(message) => {
            return Report::new(
                ErrorCode::MalformedRequest,
                message,
                "pass --repo and --session as the usage says",
            )
            .print(EXIT_REFUSED);
        }
    };
    let outcome = match command {
        AutostartCmd::Ensure => autostart::ensure(&args),
        AutostartCmd::Release => autostart::release(&args),
    };
    // A failure keeps its own report and exit code when the answer cannot be written: it says
    // more than the closed standard output does.
    if let Err(err) = write_stdout_line(&outcome.answer)
        && outcome.report.is_none()
    {
        return Report::new(
            ErrorCode::Internal,
            format!("the answer of {} cannot be written: {err}", command.word()),
            format!(
                "keep the standard output open, then repeat {}",
                command.word()
            ),
        )
        .print(EXIT_FAILED);
    }
    outcome
        .report
        .map_or(ExitCode::from(outcome.exit), |report| {
            report.print(outcome.exit)
        })
}

/// `ensure` and `release` serve the autostart hook of Claude Code on Unix only (ADR 0031,
/// section 6).
#[cfg(not(unix))]
fn owner_command(command: AutostartCmd, _args: impl IntoIterator<Item = OsString>) -> ExitCode {
    Report::new(
        ErrorCode::MalformedRequest,
        format!(
            "harness-runtime {} serves only Unix; {USAGE}",
            command.word()
        ),
        "start `harness-runtime serve --repo <repo>` by hand outside the agent sandbox",
    )
    .print(EXIT_REFUSED)
}

/// Write one line to the standard output and flush it. A closed standard output gives an error
/// (`EPIPE`, since Rust ignores SIGPIPE), never the panic of `println!`.
fn write_stdout_line(line: impl Display) -> io::Result<()> {
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{line}")?;
    stdout.flush()
}

/// What an error line and its `REMEDY:` line say. The remedy line starts with the protocol error
/// code in brackets (ADR 0021, section 8).
#[derive(Debug)]
struct Report {
    code: ErrorCode,
    message: String,
    remedy: String,
}

impl Report {
    fn new(code: ErrorCode, message: impl ToString, remedy: impl ToString) -> Self {
        Self {
            code,
            message: message.to_string(),
            remedy: remedy.to_string(),
        }
    }

    /// The `ERROR:` line and its `REMEDY:` line.
    fn lines(&self) -> (String, String) {
        (
            format!("ERROR: {}", self.message),
            format!("REMEDY: [{}] {}", self.code.as_str(), self.remedy),
        )
    }

    /// Print the `ERROR:` line and its `REMEDY:` line, and give back the exit code. Both lines go
    /// out in one write: the stderr of an autostarted runtime is the shared journal, and a line of
    /// another writer never falls between them.
    fn print(&self, exit: u8) -> ExitCode {
        let (error, remedy) = self.lines();
        // A closed standard error leaves nothing to report the failure to.
        let _ = io::stderr().write_all(format!("{error}\n{remedy}\n").as_bytes());
        ExitCode::from(exit)
    }
}

/// The instance lock of `serve`, held by an offline command (`rollback`,
/// `repair-import-approval`) so that no runtime serves the store while it runs. A running
/// runtime gets a remedy that names `command`; any other refusal keeps its own remedy.
fn hold_offline_lock(paths: &RuntimePaths, command: &str) -> Result<File, Report> {
    ipc::hold_instance_lock(paths).map_err(|err| {
        let remedy = match err {
            StartError::AlreadyRunning(_) => format!(
                "stop `harness-runtime serve` of this repository first, then repeat {command}"
            ),
            _ => err.remedy().to_owned(),
        };
        Report::new(err.code(), &err, remedy)
    })
}

/// Why a command ended with an error: it was refused before it changed anything (`serve` never
/// reported ready, `stop` stopped nothing), or it failed after it began.
#[derive(Debug)]
enum Failure {
    Refused(Report),
    Failed(Report),
}

impl Failure {
    /// Print the report and give back the exit code of its kind.
    fn print(&self) -> ExitCode {
        match self {
            Self::Refused(report) => {
                tracing::warn!(
                    target: "harness.runtime.cli",
                    event = "cli.refused",
                    code = report.code.as_str(),
                    detail = %report.message,
                    "harness-runtime command refused"
                );
                report.print(EXIT_REFUSED)
            }
            Self::Failed(report) => {
                tracing::error!(
                    target: "harness.runtime.cli",
                    event = "cli.failed",
                    code = report.code.as_str(),
                    detail = %report.message,
                    "harness-runtime command failed"
                );
                report.print(EXIT_FAILED)
            }
        }
    }
}

/// Load `logging` from `<repo>/.harness/orchestration.json`, falling back to defaults when the
/// file is missing, unreadable, or invalid without changing command behavior or exit codes.
fn load_logging_config(repo: &std::path::Path) -> state::orchestration_config::LoggingConfig {
    let path = repo.join(".harness").join("orchestration.json");
    let Ok(text) = std::fs::read_to_string(path) else {
        return state::orchestration_config::LoggingConfig::default();
    };
    let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) else {
        return state::orchestration_config::LoggingConfig::default();
    };
    state::orchestration_config::parse_orchestration_config(&value).map_or_else(
        |_| state::orchestration_config::LoggingConfig::default(),
        |cfg| cfg.logging,
    )
}

fn cli_command_name(command: CliCommand) -> &'static str {
    match command {
        CliCommand::Serve => "serve",
        CliCommand::Stop => "stop",
        CliCommand::Restart => "restart",
        CliCommand::Migrate => "migrate",
        CliCommand::Init => "init",
        CliCommand::Rollback => "rollback",
        CliCommand::RepairImportApproval => "repair-import-approval",
        CliCommand::CtrlBreak => "ctrl-break",
        CliCommand::Autostart(AutostartCmd::Ensure) => "ensure",
        CliCommand::Autostart(AutostartCmd::Release) => "release",
    }
}

/// Initialize the global telemetry subscriber only when `<repo>/.harness` already exists, so
/// invalid `--repo` arguments never create directories.
fn init_telemetry(repo: &std::path::Path) -> Option<telemetry::TelemetryHandle> {
    if !repo.join(".harness").is_dir() {
        return None;
    }
    telemetry::init_global(repo, load_logging_config(repo))
}

fn serve(args: &Args) -> Result<(), Failure> {
    // The environment is read once: the runtime directory never moves while the runtime serves.
    let paths = resolve_paths(&args.repo, &Environment::of_process())
        .map_err(|err| Failure::Refused(Report::new(err.code(), &err, err.remedy())))?;
    // The handler comes before the bind: a signal then never kills a bound server without
    // `Drop` removing its socket and token.
    let stop = Arc::new(AtomicBool::new(false));
    let signalled = Arc::clone(&stop);
    ctrlc::set_handler(move || signalled.store(true, Ordering::Relaxed)).map_err(|err| {
        Failure::Refused(Report::new(
            ErrorCode::Internal,
            format!("cannot install the signal handler: {err}"),
            "run the runtime in a process that may handle SIGINT and SIGTERM",
        ))
    })?;
    let state_dir = args.repo.join(state::migrate::STATE_REL);
    // A store that an older release wrote is brought to this schema before the first request; a
    // store of a newer schema is refused, and nothing is written.
    #[cfg(unix)]
    let bound =
        Server::bind_with_lifetime(paths, Some(state_dir.clone()), lifetime_of(&args.owner));
    #[cfg(not(unix))]
    let bound = Server::bind_serving(paths, Some(state_dir.clone()));
    let server =
        bound.map_err(|err| Failure::Refused(Report::new(err.code(), &err, err.remedy())))?;
    #[cfg(unix)]
    let server = with_test_lifetime_check(server);
    state::import_approval::ensure_no_pending(&state_dir)
        .and_then(|()| state::schema::upgrade_store(&state_dir))
        .map_err(|err| Failure::Refused(Report::new(err.code(), &err, err.remedy())))?;
    // With the instance lock held, the executions and incomplete container_launch saga_steps
    // a dead runtime left are adopted, torn down, or recorded lost before the first request
    // (ADR 0022, section 2; ADR 0054); then the periodic reconcile starts.
    server.supervisor().reconcile_all();
    tracing::info!(
        target: "harness.runtime.serve",
        "startup reconciliation of executions and saga_steps completed"
    );
    server.supervisor().start(Arc::clone(&stop));
    let mut autopilot_daemon =
        autopilot::AutopilotDaemon::maybe_start(&args.repo, &state_dir, Arc::clone(&stop))
            .map_err(|err| {
                stop.store(true, Ordering::Relaxed);
                Failure::Refused(Report::new(err.code, err.message, err.remedy))
            })?;
    let ready = json!({
        "status": "ready",
        "socket": server.paths().socket,
        "token_file": server.paths().token,
        "repo_id": server.paths().repo_id,
    });
    write_stdout_line(ready).map_err(|err| {
        stop.store(true, Ordering::Relaxed);
        if let Some(daemon) = autopilot_daemon.as_mut() {
            daemon.join();
        }
        Failure::Refused(Report::new(
            ErrorCode::Internal,
            format!("cannot report readiness: {err}"),
            "keep the standard output of the runtime open, then repeat the command",
        ))
    })?;
    let served = server.serve_until(&stop);
    // The periodic reconcile and autopilot daemon end with the accept loop, also when a `shutdown`
    // or the lifetime of an owned runtime ended it without the signal.
    stop.store(true, Ordering::Relaxed);
    if let Some(daemon) = autopilot_daemon.as_mut() {
        daemon.join();
    }
    served.map_err(|err| {
        Failure::Failed(Report::new(
            ErrorCode::Internal,
            format!("the accept loop failed: {err}"),
            "start `harness-runtime serve --repo <repo>` again",
        ))
    })?;
    #[cfg(unix)]
    if server.lifetime().is_exiting() {
        tracing::info!(
            target: "harness.runtime.serve",
            "no owner is left and the store is idle; the runtime started by the autostart hook stops"
        );
    }
    Ok(())
}

/// What `stop` found: no runtime, or the pid of the runtime it stopped.
#[derive(Debug)]
enum Stopped {
    NotRunning,
    Stopped(u64),
}

/// A refusal the runtime answered, with its own code and remedy.
fn refused_by_runtime(error: &ErrorBody) -> Failure {
    Failure::Refused(Report::new(error.code, &error.message, &error.remedy))
}

/// The runtime holds the lock but does not answer: it is starting, stopping or hung.
fn unavailable(detail: impl std::fmt::Display) -> Failure {
    Failure::Failed(Report::new(
        ErrorCode::RuntimeUnavailable,
        format!("the runtime of this repository holds its lock but does not answer: {detail}"),
        "repeat `harness-runtime stop --repo <repo>`; if it fails again, stop the process of \
         `harness-runtime serve` with SIGTERM",
    ))
}

/// The failure a client error stands for. A runtime that does not know `shutdown` predates
/// `harness-runtime stop`: only a signal stops it.
fn client_failure(error: ClientError) -> Failure {
    match error {
        ClientError::Refused(error) if error.code == ErrorCode::UnknownOperation => {
            Failure::Refused(Report::new(
                error.code,
                "the runtime of this repository is older than `harness-runtime stop` and does \
                 not serve shutdown",
                "stop the process of `harness-runtime serve` with SIGTERM (Ctrl+Break on \
                 Windows) once, then start the runtime again",
            ))
        }
        ClientError::Refused(error) => refused_by_runtime(&error),
        ClientError::NotRunning(reason) | ClientError::Failed(reason) => unavailable(reason),
    }
}

/// Stop the runtime of `args.repo` through its IPC, then wait until its instance lock is free.
fn stop(args: &Args) -> Result<Stopped, Failure> {
    let refused = |err: StartError| Failure::Refused(Report::new(err.code(), &err, err.remedy()));
    let paths = resolve_paths(&args.repo, &Environment::of_process())
        .map_err(|err| Failure::Refused(Report::new(err.code(), &err, err.remedy())))?;
    // The runtime compares the repository of `hello` with its own from its own working directory,
    // so it gets the canonical root, not a path relative to this process.
    let repo = std::fs::canonicalize(&args.repo).unwrap_or_else(|_| args.repo.clone());
    let deadline = Instant::now() + STOP_WAIT;
    // A runtime that is starting or stopping holds the lock without its socket or its token: a
    // repeated stop waits for either the lock to go or the runtime to answer.
    let mut client = loop {
        match ipc::hold_instance_lock(&paths) {
            Ok(_free) => return Ok(Stopped::NotRunning),
            Err(StartError::AlreadyRunning(_)) => {}
            Err(err) => return Err(refused(err)),
        }
        match Client::connect(&paths, &repo) {
            Ok(client) => break client,
            Err(ClientError::NotRunning(_)) if Instant::now() < deadline => {
                tracing::debug!(
                    target: "harness.runtime.poll.stop",
                    event = "cli.stop_connect_poll",
                    "waiting for runtime IPC during stop"
                );
                std::thread::sleep(LOCK_POLL);
            }
            Err(err) => return Err(client_failure(err)),
        }
    };
    let pid = client.call("shutdown", None).map_err(client_failure)?["pid"]
        .as_u64()
        .ok_or_else(|| unavailable("the answer to shutdown names no pid"))?;
    wait_until_free(&paths)?;
    Ok(Stopped::Stopped(pid))
}

/// Wait until the stopped runtime lets the instance lock go.
fn wait_until_free(paths: &RuntimePaths) -> Result<(), Failure> {
    let deadline = Instant::now() + STOP_WAIT;
    loop {
        match ipc::hold_instance_lock(paths) {
            Ok(_free) => return Ok(()),
            Err(StartError::AlreadyRunning(_)) if Instant::now() < deadline => {
                tracing::debug!(
                    target: "harness.runtime.poll.stop",
                    event = "cli.stop_lock_poll",
                    "waiting for runtime instance lock release"
                );
                std::thread::sleep(LOCK_POLL);
            }
            Err(StartError::AlreadyRunning(_)) => {
                return Err(Failure::Failed(Report::new(
                    ErrorCode::DeadlineExceeded,
                    format!(
                        "the runtime accepted shutdown but still holds its lock after {} s",
                        STOP_WAIT.as_secs()
                    ),
                    "repeat `harness-runtime stop --repo <repo>`; if it fails again, stop the \
                     process of `harness-runtime serve` with SIGTERM",
                )));
            }
            Err(err) => return Err(Failure::Failed(Report::new(err.code(), &err, err.remedy()))),
        }
    }
}

/// Print the outcome of `stop` as one JSON line.
fn print_stopped(stopped: &Stopped) -> ExitCode {
    let line = match stopped {
        Stopped::NotRunning => json!({"status": "not_running"}),
        Stopped::Stopped(pid) => json!({"status": "stopped", "pid": pid}),
    };
    match write_stdout_line(line) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => Report::new(
            ErrorCode::Internal,
            format!("the runtime is stopped but the result cannot be written: {err}"),
            "repeat `harness-runtime stop --repo <repo>`: a repeat answers not_running",
        )
        .print(EXIT_FAILED),
    }
}

/// Run the migration and print its outcome as one JSON line.
fn migrate(args: &Args) -> ExitCode {
    if args.check {
        return match state::migrate::check(&args.repo) {
            Ok(answer) => match write_stdout_line(answer) {
                Ok(()) => ExitCode::SUCCESS,
                Err(err) => Report::new(
                    ErrorCode::Internal,
                    format!("the check is done but its result cannot be written: {err}"),
                    "keep the standard output open, then repeat \
                     `harness-runtime migrate --check --repo <repo>`: the check writes nothing",
                )
                .print(EXIT_FAILED),
            },
            Err(error) => {
                Report::new(error.code(), &error, error.remedy()).print(error.exit_code())
            }
        };
    }
    match state::migrate::run(&args.repo, &args.approval) {
        Ok(outcome) => match write_stdout_line(outcome.to_json()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => Report::new(
                ErrorCode::Internal,
                format!("the migration is done but its result cannot be written: {err}"),
                "repeat `harness-runtime migrate --repo <repo>`: a repeat after the commit \
                     point answers already_cut_over",
            )
            .print(EXIT_FAILED),
        },
        Err(error) => Report::new(error.code(), &error, error.remedy()).print(error.exit_code()),
    }
}

/// Create the store of a repository without orchestration state and print its outcome as one
/// JSON line.
fn init(args: &Args) -> ExitCode {
    match state::init::run(&args.repo, &args.approval) {
        Ok(outcome) => match write_stdout_line(outcome.to_json()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => Report::new(
                ErrorCode::Internal,
                format!("the store is created but the result cannot be written: {err}"),
                "repeat `harness-runtime init --repo <repo>`: a repeat after the commit \
                     point answers already_initialized",
            )
            .print(EXIT_FAILED),
        },
        Err(error) => Report::new(error.code(), &error, error.remedy()).print(error.exit_code()),
    }
}

/// A compatibility repair is offline and requires the same exclusion as rollback.
fn repair_import_approval(args: &Args) -> ExitCode {
    let result = (|| {
        if args.check {
            return state::import_approval::check(&args.repo);
        }
        state::approval::check(&args.approval, "import approval repair")?;
        let paths = resolve_paths(&args.repo, &Environment::of_process())
            .map_err(|err| state::Error::refused(err.code(), err.to_string(), err.remedy()))?;
        let _instance = hold_offline_lock(&paths, "repair-import-approval")
            .map_err(|report| state::Error::refused(report.code, report.message, report.remedy))?;
        state::import_approval::run(&args.repo, &args.approval)
    })();
    match result {
        Ok(value) => match write_stdout_line(value) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => Report::new(
                ErrorCode::Internal,
                format!(
                    "the import approval repair is done but its result cannot be written: {err}"
                ),
                "keep the standard output open, then repeat \
                 `harness-runtime repair-import-approval --check --repo <repo>` to see the state",
            )
            .print(EXIT_FAILED),
        },
        Err(error) => {
            let remedy = match &error {
                state::Error::Refused { remedy, .. } => remedy.as_str(),
                _ => state::import_approval::REMEDY,
            };
            Report::new(error.code(), &error, remedy).print(error.exit_code())
        }
    }
}

/// Print what a rollback did as one JSON line, or the failure with the remedy of the rollback.
fn rollback(args: &Args) -> ExitCode {
    let refuse = |code: ErrorCode, message: String, remedy: &str| {
        Report::new(code, message, remedy).print(EXIT_REFUSED)
    };
    if let Err(error) = state::rollback::check_approval(&args.approval) {
        return refuse(
            error.code(),
            error.to_string(),
            state::rollback::remedy(&error),
        );
    }
    let paths = match resolve_paths(&args.repo, &Environment::of_process()) {
        Ok(paths) => paths,
        Err(err) => return refuse(err.code(), err.to_string(), err.remedy()),
    };
    // The instance lock of `serve`: no runtime serves the store while the rollback exports it.
    let _instance = match hold_offline_lock(&paths, "the rollback") {
        Ok(lock) => lock,
        Err(report) => return report.print(EXIT_REFUSED),
    };
    match state::rollback::run(&args.repo, &args.approval) {
        Ok(outcome) => match write_stdout_line(outcome.to_json()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => Report::new(
                ErrorCode::Internal,
                format!("the rollback is done but its result cannot be written: {err}"),
                "repeat the rollback: a repeat after the commit point answers \
                     already_rolled_back",
            )
            .print(EXIT_FAILED),
        },
        Err(error) => Report::new(error.code(), &error, state::rollback::remedy(&error))
            .print(error.exit_code()),
    }
}

fn main() -> ExitCode {
    let mut words = env::args_os().skip(1);
    let parsed = match words.next().as_deref().and_then(CliCommand::from_word) {
        Some(CliCommand::CtrlBreak) => return ctrl_break(words),
        Some(CliCommand::Autostart(command)) => return owner_command(command, words),
        Some(command) => parse_args(command, words),
        None => Err(USAGE.to_owned()),
    };
    let args = match parsed {
        Ok(args) => args,
        Err(message) => {
            return Report::new(
                ErrorCode::MalformedRequest,
                message,
                "pass `serve`, `stop` or `restart` with an optional `--repo <path>`, `migrate` \
                 or `init` with `--approved-by`, \
                 `--approved-at` and `--reason`, or `rollback --to-legacy` with the same three",
            )
            .print(EXIT_REFUSED);
        }
    };
    let _telemetry = init_telemetry(&args.repo);
    let correlation_id = format!("cli-{}-{}", std::process::id(), state::time::now_millis());
    let _cli_span = tracing::info_span!(
        target: "harness.runtime.cli",
        "cli_command",
        command = cli_command_name(args.command),
        correlation_id = %correlation_id,
    )
    .entered();
    match args.command {
        CliCommand::Stop => {
            return stop(&args).map_or_else(|failure| failure.print(), |s| print_stopped(&s));
        }
        CliCommand::Restart => {
            if let Err(failure) = stop(&args) {
                return failure.print();
            }
        }
        CliCommand::Migrate => {
            return migrate(&args);
        }
        CliCommand::Init => {
            return init(&args);
        }
        CliCommand::Rollback => {
            return rollback(&args);
        }
        CliCommand::RepairImportApproval => {
            return repair_import_approval(&args);
        }
        CliCommand::Serve | CliCommand::CtrlBreak | CliCommand::Autostart(_) => {}
    }
    serve(&args).map_or_else(|failure| failure.print(), |()| ExitCode::SUCCESS)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(words: &[&str]) -> Result<Args, String> {
        let mut words = words.iter().map(OsString::from);
        let command = words
            .next()
            .as_deref()
            .and_then(CliCommand::from_word)
            .ok_or_else(|| USAGE.to_owned())?;
        parse_args(command, words)
    }

    #[test]
    fn serve_takes_the_repository_from_the_flag() {
        assert_eq!(
            parse(&["serve", "--repo", "/r"]).unwrap().repo,
            PathBuf::from("/r")
        );
    }

    #[test]
    fn migrate_takes_the_repository_from_the_flag() {
        let args = parse(&["migrate", "--repo", "/r"]).unwrap();

        assert_eq!(args.command, CliCommand::Migrate);
        assert_eq!(args.repo, PathBuf::from("/r"));
    }

    #[test]
    fn migrate_takes_the_approval_from_its_flags() {
        let args = parse(&[
            "migrate",
            "--approved-by",
            "human:a",
            "--approved-at",
            "2026-10-27T10:00:00+00:00",
            "--reason",
            "cut over",
            "--repo",
            "/r",
        ])
        .unwrap();

        assert_eq!(args.command, CliCommand::Migrate);
        assert_eq!(args.repo, PathBuf::from("/r"));
        assert_eq!(args.approval.approved_by, "human:a");
        assert_eq!(args.approval.approved_at, "2026-10-27T10:00:00+00:00");
        assert_eq!(args.approval.reason, "cut over");
    }

    #[test]
    fn init_takes_the_approval_from_its_flags() {
        let args = parse(&[
            "init",
            "--repo",
            "/r",
            "--approved-by",
            "human:a",
            "--approved-at",
            "2026-10-27T10:00:00+00:00",
            "--reason",
            "new project",
        ])
        .unwrap();

        assert_eq!(args.command, CliCommand::Init);
        assert_eq!(args.repo, PathBuf::from("/r"));
        assert_eq!(args.approval.approved_by, "human:a");
        assert_eq!(args.approval.reason, "new project");
    }

    #[test]
    fn rollback_takes_the_approval_from_its_flags() {
        let args = parse(&[
            "rollback",
            "--to-legacy",
            "--repo",
            "/r",
            "--approved-by",
            "human:a",
            "--approved-at",
            "2026-10-27T10:00:00+00:00",
            "--reason",
            "back to 1.x",
        ])
        .unwrap();

        assert_eq!(args.command, CliCommand::Rollback);
        assert_eq!(args.repo, PathBuf::from("/r"));
        assert_eq!(args.approval.approved_by, "human:a");
        assert_eq!(args.approval.approved_at, "2026-10-27T10:00:00+00:00");
        assert_eq!(args.approval.reason, "back to 1.x");
    }

    #[test]
    fn stop_and_restart_take_only_the_repository() {
        assert_eq!(
            parse(&["stop", "--repo", "/r"]).unwrap().command,
            CliCommand::Stop
        );
        assert_eq!(
            parse(&["restart", "--repo", "/r"]).unwrap().repo,
            PathBuf::from("/r")
        );
        assert!(
            parse(&["stop", "--approved-by", "human:a"])
                .unwrap_err()
                .contains("unknown argument")
        );
    }

    #[test]
    fn a_report_puts_its_code_first_in_the_remedy_line() {
        let report = Report::new(ErrorCode::DeadlineExceeded, "too late", "repeat it");

        assert_eq!(
            report.lines(),
            (
                "ERROR: too late".to_owned(),
                "REMEDY: [deadline_exceeded] repeat it".to_owned()
            )
        );
    }

    #[test]
    fn serve_defaults_to_the_working_directory() {
        assert_eq!(parse(&["serve"]).unwrap().repo, env::current_dir().unwrap());
    }

    #[test]
    fn ctrl_break_takes_the_job_the_group_the_leader_and_its_creation_time() {
        let words = [
            "--job",
            r"Global\harness-runtime-execution-ab",
            "--group",
            "4242",
            "--pid",
            "4242",
            "--created",
            "133000000000000000",
        ];

        let args = parse_ctrl_break(words.iter().map(OsString::from)).unwrap();

        assert_eq!(
            args,
            CtrlBreakArgs {
                job: r"Global\harness-runtime-execution-ab".to_owned(),
                group: 4242,
                pid: 4242,
                created: "133000000000000000".to_owned(),
            }
        );
    }

    #[test]
    fn ctrl_break_refuses_a_missing_flag_and_a_group_of_zero() {
        let parse = |words: &[&str]| parse_ctrl_break(words.iter().map(OsString::from));

        assert!(
            parse(&["--job", "j", "--group", "1", "--pid", "1"])
                .unwrap_err()
                .contains("--created")
        );
        assert!(
            parse(&["--job", "j", "--group", "0", "--pid", "1", "--created", "1"])
                .unwrap_err()
                .contains("--group")
        );
        assert!(
            parse(&["--signal", "x"])
                .unwrap_err()
                .contains("unknown argument")
        );
        assert!(parse(&["--job"]).unwrap_err().contains("needs a value"));
    }

    #[cfg(unix)]
    #[test]
    fn serve_takes_its_first_owner_from_the_owner_flags() {
        let args = parse(&[
            "serve",
            "--owner-session",
            "s/agent-1",
            "--owner-pid",
            "42",
            "--owner-ttl-seconds",
            "5",
        ])
        .unwrap();

        assert_eq!(
            args.owner,
            Owner {
                session: Some("s/agent-1".to_owned()),
                pid: Some(42),
                ttl_seconds: Some(5),
            }
        );
        assert_eq!(parse(&["serve"]).unwrap().owner, Owner::default());
    }

    #[cfg(unix)]
    #[test]
    fn owner_flags_are_refused_when_malformed_or_without_a_session() {
        for words in [
            &["serve", "--owner-session", "a b"][..],
            &["serve", "--owner-session", ""],
            &["serve", "--owner-session", "s", "--owner-pid", "0"],
            &["serve", "--owner-session", "s", "--owner-ttl-seconds", "x"],
            &["serve", "--owner-pid", "42"],
            &["serve", "--owner-session"],
            &["migrate", "--owner-session", "s"],
            &["init", "--owner-session", "s"],
            &["init", "--to-legacy"],
        ] {
            assert!(parse(words).is_err(), "{words:?}");
        }
    }

    #[test]
    fn anything_else_is_refused_with_the_usage() {
        assert!(parse(&[]).unwrap_err().contains("usage"));
        assert!(parse(&["rewind"]).unwrap_err().contains("usage"));
        assert!(parse(&["rollback"]).unwrap_err().contains("--to-legacy"));
        assert!(
            parse(&["serve", "--reason", "x"])
                .unwrap_err()
                .contains("unknown argument")
        );
        assert!(
            parse(&["migrate", "--to-legacy"])
                .unwrap_err()
                .contains("unknown argument")
        );
        assert!(
            parse(&["serve", "--socket", "x"])
                .unwrap_err()
                .contains("unknown argument")
        );
        assert!(
            parse(&["serve", "--repo"])
                .unwrap_err()
                .contains("needs a path")
        );
    }
}
