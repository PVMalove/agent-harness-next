//! `harness-runtime ensure` and `harness-runtime release` (ADR 0031, section 4): the commands the
//! autostart hook runs. `ensure` attaches an owner to the runtime of a repository and starts an
//! owned runtime when none answers; `release` removes the owner. Neither ever signals a process.

use std::ffi::OsString;
use std::fs::{self, File, TryLockError};
use std::io::Write;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use ipc::{Client, ClientError, Environment, RuntimePaths, resolve_paths};
use serde_json::{Value, json};

use contracts::ErrorCode;

use crate::{AutostartCmd, Report};

/// How long `ensure` waits for a runtime it started to answer.
const READY_TIMEOUT: Duration = Duration::from_secs(40);
/// How often `ensure` looks at the runtime while it waits.
const POLL: Duration = Duration::from_millis(100);

pub const EXIT_OK: u8 = 0;
pub const EXIT_FAILED: u8 = 1;
pub const EXIT_REFUSED: u8 = 2;
pub const EXIT_NOT_RUNNING: u8 = 3;

pub const USAGE: &str = "usage: harness-runtime ensure --repo <path> --session <id> [--agent <id>] \
    [--owner-pid <pid>] [--owner-ttl-seconds <n>] [--attach-only] | harness-runtime release \
    --repo <path> --session <id> [--agent <id>]";

/// What `ensure` or `release` is asked to do.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Args {
    pub repo: PathBuf,
    pub session: String,
    pub agent: Option<String>,
    pub owner_pid: Option<i64>,
    pub ttl_seconds: Option<u64>,
    pub attach_only: bool,
}

impl Args {
    /// The owner key: `<session>` or `<session>/<agent>`.
    pub fn key(&self) -> String {
        match &self.agent {
            Some(agent) => format!("{}/{agent}", self.session),
            None => self.session.clone(),
        }
    }
}

fn positive<T: std::str::FromStr + PartialOrd + Default>(
    value: &str,
    flag: &str,
) -> Result<T, String> {
    value
        .parse::<T>()
        .ok()
        .filter(|number| *number > T::default())
        .ok_or_else(|| format!("{flag} needs a positive number; {USAGE}"))
}

/// Parse the flags of `ensure` or `release`.
pub fn parse(
    args: impl IntoIterator<Item = OsString>,
    command: AutostartCmd,
) -> Result<Args, String> {
    let ensure = command == AutostartCmd::Ensure;
    let mut parsed = Args::default();
    let mut repo = None;
    let mut session = None;
    let mut args = args.into_iter();
    while let Some(flag) = args.next() {
        let flag = flag.to_string_lossy().into_owned();
        if ensure && flag == "--attach-only" {
            parsed.attach_only = true;
            continue;
        }
        let known = matches!(flag.as_str(), "--repo" | "--session" | "--agent")
            || (ensure && matches!(flag.as_str(), "--owner-pid" | "--owner-ttl-seconds"));
        if !known {
            return Err(format!("unknown argument {flag:?}; {USAGE}"));
        }
        let value = args
            .next()
            .ok_or_else(|| format!("{flag} needs a value; {USAGE}"))?;
        if flag == "--repo" {
            repo = Some(PathBuf::from(value));
            continue;
        }
        let value = value
            .into_string()
            .map_err(|value| format!("{value:?} is not UTF-8; {USAGE}"))?;
        match flag.as_str() {
            "--session" => session = Some(value),
            "--agent" => parsed.agent = Some(value),
            "--owner-pid" => parsed.owner_pid = Some(positive(&value, &flag)?),
            _ => parsed.ttl_seconds = Some(positive(&value, &flag)?),
        }
    }
    parsed.repo = repo.ok_or_else(|| format!("--repo is missing; {USAGE}"))?;
    parsed.session = session.ok_or_else(|| format!("--session is missing; {USAGE}"))?;
    if parsed
        .agent
        .as_deref()
        .is_some_and(|agent| agent.contains('/'))
        || !ipc::valid_key(&parsed.key())
    {
        return Err(format!(
            "--session and --agent need 1 to {} characters of [A-Za-z0-9._:-] together; {USAGE}",
            ipc::MAX_KEY_LEN
        ));
    }
    Ok(parsed)
}

/// What a command prints and how it exits. A failure carries the report of its `ERROR:` and
/// `REMEDY:` lines; an answer of `EXIT_OK` or `EXIT_NOT_RUNNING` carries none.
pub struct Outcome {
    pub answer: Value,
    pub exit: u8,
    pub report: Option<Report>,
}

impl Outcome {
    /// An answer without a failure.
    fn ok(answer: Value, exit: u8) -> Self {
        Self {
            answer,
            exit,
            report: None,
        }
    }

    /// A failure with `status`: the answer names the error and the remedy of `report`, the
    /// remedy with its code first (ADR 0021, section 8), and the keys of `extra`.
    fn failure(status: &str, report: Report, exit: u8, extra: Value) -> Self {
        let mut answer = json!({
            "status": status,
            "error": report.message,
            "remedy": format!("[{}] {}", report.code.as_str(), report.remedy),
        });
        if let Value::Object(extra) = extra {
            for (key, value) in extra {
                answer[key] = value;
            }
        }
        Self {
            answer,
            exit,
            report: Some(report),
        }
    }
}

fn failed(report: Report) -> Outcome {
    Outcome::failure("failed", report, EXIT_FAILED, json!({}))
}

/// The start of a runtime was refused: by the runtime directory, or by the runtime itself with
/// its exit code and journal.
fn refused_to_start(report: Report, exit_code: Option<i32>, log: Option<&Path>) -> Outcome {
    Outcome::failure(
        "refused",
        report,
        EXIT_REFUSED,
        json!({"exit_code": exit_code, "log": log}),
    )
}

/// No runtime answered within `READY_TIMEOUT`.
fn timed_out(log: Option<&Path>) -> Outcome {
    let remedy = match log {
        Some(log) => format!("read the journal {}, then repeat ensure", log.display()),
        None => "read the journal of the runtime directory, then repeat ensure".to_owned(),
    };
    Outcome::failure(
        "timeout",
        Report::new(
            ErrorCode::DeadlineExceeded,
            format!(
                "the runtime did not answer within {} s",
                READY_TIMEOUT.as_secs()
            ),
            remedy,
        ),
        EXIT_REFUSED,
        json!({"log": log, "seconds": READY_TIMEOUT.as_secs()}),
    )
}

/// The failure a refused or broken request stands for.
fn client_failed(error: ClientError, command: &str) -> Outcome {
    match error {
        ClientError::Refused(error) => failed(Report::new(error.code, error.message, error.remedy)),
        ClientError::NotRunning(reason) | ClientError::Failed(reason) => failed(Report::new(
            ErrorCode::RuntimeUnavailable,
            reason,
            format!("check the runtime directory, then repeat {command}"),
        )),
    }
}

/// The repository and the paths of its runtime.
fn locate(repo: &Path) -> Result<(PathBuf, RuntimePaths), Outcome> {
    let paths = resolve_paths(repo, &Environment::of_process())
        .map_err(|err| failed(Report::new(err.code(), &err, err.remedy())))?;
    let root = fs::canonicalize(repo).map_err(|err| {
        failed(Report::new(
            ErrorCode::NotFound,
            format!("cannot resolve --repo {}: {err}", repo.display()),
            "pass an existing --repo",
        ))
    })?;
    Ok((root, paths))
}

/// Attach `args` to the runtime that answers: its answer and the `pid` of the runtime, with
/// `attached: false` for a runtime that does not know `runtime.attach`.
fn attach(paths: &RuntimePaths, root: &Path, args: &Args) -> Result<Value, ClientError> {
    let mut client = Client::connect(paths, root)?;
    let mut answer = if client.serves("runtime.attach") {
        let mut payload = json!({"key": args.key()});
        if let Some(pid) = args.owner_pid {
            payload["owner_pid"] = json!(pid);
        }
        client.call("runtime.attach", Some(payload))?
    } else {
        json!({"owned": false, "attached": false})
    };
    answer["pid"] = client.call("status", None)?["pid"].clone();
    Ok(answer)
}

/// The journal of a runtime this `ensure` started: its path and where the lines of this start
/// begin. The journal is appended to, never emptied (another runtime may write it).
struct Journal {
    path: PathBuf,
    start: u64,
}

impl Journal {
    /// The lines the journal got since this start.
    fn window(&self) -> String {
        let bytes = fs::read(&self.path).unwrap_or_default();
        let from = usize::try_from(self.start).map_or(bytes.len(), |start| start.min(bytes.len()));
        String::from_utf8_lossy(&bytes[from..]).into_owned()
    }
}

/// The journal of the runtime directory opened, or the refusal of that directory with
/// `exit_code` `EXIT_REFUSED`, as `refused` always carried it (ADR 0031, section 4).
fn open_journal(paths: &RuntimePaths) -> Result<(PathBuf, File), Outcome> {
    ipc::open_serve_log(paths).map_err(|err| {
        refused_to_start(
            Report::new(err.code(), &err, err.remedy()),
            Some(i32::from(EXIT_REFUSED)),
            None,
        )
    })
}

/// An error of the runtime directory or of the process start.
fn internal(err: impl std::fmt::Display, remedy: &str) -> Outcome {
    failed(Report::new(ErrorCode::Internal, err, remedy))
}

/// The launch lock: an advisory lock on a descriptor of the journal of its own, so that the
/// runtimes that concurrent `ensure` commands start never write the journal at the same time.
/// `Ok(None)` while another `ensure` holds it. The descriptor is opened close-on-exec, so a
/// started runtime never inherits the lock.
fn try_launch_lock(paths: &RuntimePaths) -> Result<Option<File>, Outcome> {
    let (_, file) = open_journal(paths)?;
    match file.try_lock() {
        Ok(()) => Ok(Some(file)),
        Err(TryLockError::WouldBlock) => Ok(None),
        Err(TryLockError::Error(err)) => Err(internal(
            err,
            "check the runtime directory, then repeat ensure",
        )),
    }
}

/// The report of the runtime that this start launched: the last `ERROR:` line with the
/// `REMEDY:` line right after it whose code is not `lease_held`. A `[lease_held]` refusal means
/// a lost start race, and another writer of the journal may add one at any time, so it never
/// counts. A remedy without a known code becomes `internal` with the whole remedy text.
fn own_report(window: &str) -> Option<Report> {
    let lines: Vec<&str> = window.lines().collect();
    lines.windows(2).rev().find_map(|pair| {
        let message = pair[0].strip_prefix("ERROR:")?.trim();
        let remedy = pair[1].strip_prefix("REMEDY:")?.trim();
        let known = remedy
            .strip_prefix('[')
            .and_then(|rest| rest.split_once("] "))
            .and_then(|(code, rest)| {
                serde_json::from_value::<ErrorCode>(Value::String(code.to_owned()))
                    .ok()
                    .map(|code| (code, rest))
            });
        match known {
            Some((ErrorCode::LeaseHeld, _)) => None,
            Some((code, rest)) => Some(Report::new(code, message, rest)),
            None => Some(Report::new(ErrorCode::Internal, message, remedy)),
        }
    })
}

/// Start an owned runtime for `args`, its output appended to the journal of the runtime
/// directory after a start marker.
fn spawn(root: &Path, paths: &RuntimePaths, args: &Args) -> Result<(Child, Journal), Outcome> {
    let (log, mut file) = open_journal(paths)?;
    let start = writeln!(
        file,
        "--- harness-runtime ensure {}: starting serve",
        std::process::id()
    )
    .and_then(|()| file.metadata())
    .map_err(|err| internal(err, "check the runtime directory, then repeat ensure"))?
    .len();
    let stderr = file
        .try_clone()
        .map_err(|err| internal(err, "check the runtime directory, then repeat ensure"))?;
    let program = std::env::current_exe()
        .map_err(|err| internal(err, "run ensure from an installed harness-runtime"))?;
    let mut command = Command::new(program);
    command
        .arg("serve")
        .arg("--repo")
        .arg(root)
        .arg("--owner-session")
        .arg(args.key());
    if let Some(pid) = args.owner_pid {
        command.arg("--owner-pid").arg(pid.to_string());
    }
    if let Some(ttl) = args.ttl_seconds {
        command.arg("--owner-ttl-seconds").arg(ttl.to_string());
    }
    // Its own process group: a signal to the group of the hook never reaches the runtime.
    command
        .stdin(Stdio::null())
        .stdout(file)
        .stderr(stderr)
        .process_group(0);
    let child = command.spawn().map_err(|err| {
        internal(
            err,
            "check that harness-runtime may run, then repeat ensure",
        )
    })?;
    Ok((child, Journal { path: log, start }))
}

/// `ensure`: attach to the runtime that answers, or start an owned one and attach to it.
pub fn ensure(args: &Args) -> Outcome {
    let (root, paths) = match locate(&args.repo) {
        Ok(found) => found,
        Err(outcome) => return outcome,
    };
    let deadline = Instant::now() + READY_TIMEOUT;
    let mut started: Option<(Child, Journal)> = None;
    // Held from the first start of this `ensure` until it returns.
    let mut launch: Option<File> = None;
    loop {
        match attach(&paths, &root, args) {
            Ok(answer) if answer["exiting"] == true => {
                // The runtime decided to stop: wait until its socket is gone, then start one.
                while fs::exists(&paths.socket).unwrap_or(false) && Instant::now() < deadline {
                    thread::sleep(POLL);
                }
            }
            Ok(mut answer) => {
                // The runtime this `ensure` started, or one that another `ensure` started first.
                let own = started
                    .as_ref()
                    .filter(|(child, _)| answer["pid"] == json!(child.id()));
                answer["status"] = json!(if own.is_some() { "started" } else { "reused" });
                if let Some((_, journal)) = own {
                    answer["log"] = json!(journal.path);
                }
                answer["socket"] = json!(paths.socket);
                return Outcome::ok(answer, EXIT_OK);
            }
            Err(ClientError::NotRunning(_)) if args.attach_only => {
                return Outcome::ok(json!({"status": "not_running"}), EXIT_NOT_RUNNING);
            }
            Err(ClientError::NotRunning(_)) if launch.is_none() => {
                match try_launch_lock(&paths) {
                    // Another `ensure` may have started a runtime meanwhile: attach again first.
                    Ok(Some(lock)) => {
                        launch = Some(lock);
                        continue;
                    }
                    Ok(None) => {}
                    Err(outcome) => return outcome,
                }
            }
            Err(ClientError::NotRunning(_)) => match started.as_mut() {
                None => match spawn(&root, &paths, args) {
                    Ok(child) => started = Some(child),
                    Err(outcome) => return outcome,
                },
                Some((child, journal)) => match child.try_wait() {
                    Ok(None) => {}
                    Ok(Some(status)) => {
                        let refused = status.code() == Some(i32::from(EXIT_REFUSED));
                        match own_report(&journal.window()) {
                            Some(report) => {
                                return refused_to_start(
                                    report,
                                    status.code(),
                                    Some(&journal.path),
                                );
                            }
                            // A runtime that another process started holds the lock: attach.
                            None if refused => started = None,
                            None => {
                                return refused_to_start(
                                    Report::new(
                                        ErrorCode::Internal,
                                        format!(
                                            "the runtime exited with {status} before it answered"
                                        ),
                                        format!(
                                            "read the journal {}, then repeat ensure",
                                            journal.path.display()
                                        ),
                                    ),
                                    status.code(),
                                    Some(&journal.path),
                                );
                            }
                        }
                    }
                    Err(err) => return internal(err, "repeat ensure"),
                },
            },
            Err(error) => return client_failed(error, "ensure"),
        }
        if Instant::now() >= deadline {
            return timed_out(started.as_ref().map(|(_, journal)| journal.path.as_path()));
        }
        thread::sleep(POLL);
    }
}

/// `release`: remove the owner from the runtime that answers. It never signals the runtime.
pub fn release(args: &Args) -> Outcome {
    let (root, paths) = match locate(&args.repo) {
        Ok(found) => found,
        Err(outcome) => return outcome,
    };
    let released = Client::connect(&paths, &root).and_then(|mut client| {
        if !client.serves("runtime.release") {
            return Ok(json!({"released": false}));
        }
        client.call("runtime.release", Some(json!({"key": args.key()})))
    });
    match released {
        Ok(mut answer) => {
            let status = if answer["released"] == true {
                "released"
            } else {
                "not_attached"
            };
            answer["status"] = json!(status);
            Outcome::ok(answer, EXIT_OK)
        }
        Err(ClientError::NotRunning(_)) => Outcome::ok(json!({"status": "not_running"}), EXIT_OK),
        Err(error) => client_failed(error, "release"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(items: &[&str]) -> Vec<OsString> {
        items.iter().map(OsString::from).collect()
    }

    #[test]
    fn ensure_takes_the_owner_from_its_flags() {
        let args = parse(
            words(&[
                "--repo",
                "/r",
                "--session",
                "s1",
                "--agent",
                "a1",
                "--owner-pid",
                "42",
                "--owner-ttl-seconds",
                "9",
                "--attach-only",
            ]),
            AutostartCmd::Ensure,
        )
        .unwrap();

        assert_eq!(args.repo, PathBuf::from("/r"));
        assert_eq!(args.key(), "s1/a1");
        assert_eq!(args.owner_pid, Some(42));
        assert_eq!(args.ttl_seconds, Some(9));
        assert!(args.attach_only);
    }

    #[test]
    fn release_takes_only_the_repository_and_the_owner() {
        let args = parse(
            words(&["--repo", "/r", "--session", "s1"]),
            AutostartCmd::Release,
        )
        .unwrap();

        assert_eq!(args.key(), "s1");
        for refused in [
            &["--repo", "/r", "--session", "s1", "--attach-only"][..],
            &["--repo", "/r", "--session", "s1", "--owner-pid", "1"],
        ] {
            assert!(
                parse(words(refused), AutostartCmd::Release).is_err(),
                "{refused:?}"
            );
        }
    }

    #[test]
    fn a_missing_or_malformed_owner_is_refused() {
        for refused in [
            &["--repo", "/r"][..],
            &["--session", "s"],
            &["--repo", "/r", "--session", "a b"],
            &["--repo", "/r", "--session", "s", "--agent", "a/b"],
            &["--repo", "/r", "--session", "s", "--owner-pid", "0"],
            &[
                "--repo",
                "/r",
                "--session",
                "s",
                "--owner-ttl-seconds",
                "-1",
            ],
            &["--repo", "/r", "--session"],
            &["--repo", "/r", "--session", "s", "--signal"],
        ] {
            assert!(
                parse(words(refused), AutostartCmd::Ensure).is_err(),
                "{refused:?}"
            );
        }
    }

    #[test]
    fn the_report_of_a_start_ignores_the_lines_of_an_earlier_start() {
        let path = std::env::temp_dir().join(format!(
            "hr-autostart-journal-{}.serve.log",
            std::process::id()
        ));
        let stale = "ERROR: stale\nREMEDY: [internal] stale\n--- harness-runtime ensure 1: starting serve\n";
        fs::write(&path, stale).unwrap();
        let journal = Journal {
            path: path.clone(),
            start: u64::try_from(stale.len()).unwrap(),
        };
        let mut file = fs::OpenOptions::new().append(true).open(&path).unwrap();
        writeln!(file, "ERROR: fresh").unwrap();

        let report = own_report(&journal.window());
        let _ = fs::remove_file(&path);

        assert!(report.is_none(), "{report:?}");
    }

    #[test]
    fn the_own_report_skips_a_foreign_lease_held_after_it() {
        let window = "ERROR: own\nREMEDY: [protocol_unsupported] upgrade the runtime\n\
                      ERROR: foreign\nREMEDY: [lease_held] foreign\n";

        let report = own_report(window).unwrap();

        assert_eq!(report.code, ErrorCode::ProtocolUnsupported);
        assert_eq!(report.message, "own");
        assert_eq!(report.remedy, "upgrade the runtime");
        assert!(own_report("ERROR: foreign\nREMEDY: [lease_held] foreign\n").is_none());
    }

    #[test]
    fn an_unknown_code_in_the_journal_is_internal_with_the_whole_remedy() {
        let report = own_report("ERROR: odd\nREMEDY: [no_such_code] do this\n").unwrap();

        assert_eq!(report.code, ErrorCode::Internal);
        assert_eq!(report.message, "odd");
        assert_eq!(report.remedy, "[no_such_code] do this");
    }

    #[test]
    fn a_timeout_reports_deadline_exceeded_with_an_error_and_a_remedy() {
        let outcome = timed_out(Some(Path::new("/run/r.serve.log")));

        let report = outcome.report.as_ref().unwrap();
        assert_eq!(report.code, ErrorCode::DeadlineExceeded);
        assert!(!report.message.is_empty());
        assert!(report.remedy.contains("/run/r.serve.log"), "{report:?}");
        assert_eq!(outcome.exit, EXIT_REFUSED);
        assert_eq!(outcome.answer["status"], "timeout");
        assert_eq!(outcome.answer["seconds"], READY_TIMEOUT.as_secs());
        assert_eq!(outcome.answer["log"], "/run/r.serve.log");
        assert!(
            outcome.answer["remedy"]
                .as_str()
                .unwrap()
                .starts_with("[deadline_exceeded] ")
        );
    }
}
