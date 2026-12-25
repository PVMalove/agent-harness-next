//! The sequential runner of a QA run: one foreground container per command, its streams in two
//! files, the stop of a command at its deadline or on an explicit stop, and a record per command.

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use contracts::FailureDomain;
use engine::argv::{self, QaRun};
use engine::{Attached, Engine, Exit, ops};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

pub use crate::classify::StoppedBy;
use crate::classify::{Ending, classify};
use crate::plan::{Command, Group, RunPlan, RunWhen};

/// The limits of every command of a run.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// A command still running after this is stopped: its timeout.
    pub command_timeout: Duration,
    /// The grace `<engine> stop --time` gives a container before the engine kills it.
    pub stop_grace: Duration,
    /// How often the runner looks at the CLI and the stop flag.
    pub poll: Duration,
    /// How long the runner waits for the CLI to end after a stop or a kill of its container.
    pub end_wait: Duration,
}

/// Whether a command ran or the run never reached it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CommandResult {
    Ran,
    NotRun,
}

impl CommandResult {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Ran => "ran",
            Self::NotRun => "not_run",
        }
    }
}

/// One stream file of a command.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Stream {
    pub path: PathBuf,
    pub sha256: String,
    pub size: u64,
}

impl Stream {
    fn of(path: &Path) -> io::Result<Self> {
        let mut file = File::open(path)?;
        let mut hasher = Sha256::new();
        let mut buffer = [0_u8; 64 * 1024];
        let mut size = 0_u64;
        loop {
            let read = file.read(&mut buffer)?;
            if read == 0 {
                break;
            }
            hasher.update(&buffer[..read]);
            size += u64::try_from(read).unwrap_or(u64::MAX);
        }
        Ok(Self {
            path: path.to_path_buf(),
            sha256: hasher
                .finalize()
                .iter()
                .map(|byte| format!("{byte:02x}"))
                .collect(),
            size,
        })
    }

    fn to_json(&self) -> Value {
        json!({"path": self.path, "sha256": self.sha256, "size": self.size})
    }
}

/// What one command of the run did, or that it never ran.
#[derive(Clone, Debug, PartialEq)]
pub struct Record {
    pub index: usize,
    pub group: String,
    pub stage_id: String,
    pub command: Value,
    pub result: CommandResult,
    /// The real exit code; `None` for a CLI that did not start or a command never run.
    pub exit_code: Option<i32>,
    /// `None` when the code is the command's own result.
    pub domain: Option<FailureDomain>,
    pub stopped_by: Option<StoppedBy>,
    pub stdout: Option<Stream>,
    pub stderr: Option<Stream>,
    pub duration_ms: u64,
    /// What the stop and the kill of its container answered.
    pub stop: Option<Value>,
    /// Why the CLI did not start, could not be waited for, or a stream could not be read.
    pub detail: Option<String>,
    /// Where the command may write its JUnit report (`HARNESS_STAGE_JUNIT_XML`).
    pub junit: Option<PathBuf>,
}

impl Record {
    /// The record of a command the run never reached.
    pub fn not_run(index: usize, group: &Group, command: &Command) -> Self {
        Self {
            index,
            group: group.group.clone(),
            stage_id: command.stage_id.clone(),
            command: command.as_json(),
            result: CommandResult::NotRun,
            exit_code: None,
            domain: None,
            stopped_by: None,
            stdout: None,
            stderr: None,
            duration_ms: 0,
            stop: None,
            detail: None,
            junit: None,
        }
    }

    /// Whether the command ran and passed on its own.
    pub fn passed(&self) -> bool {
        self.result == CommandResult::Ran && self.domain.is_none() && self.exit_code == Some(0)
    }

    pub fn to_json(&self) -> Value {
        json!({
            "index": self.index,
            "group": self.group,
            "stage_id": self.stage_id,
            "command": self.command,
            "result": self.result.as_str(),
            "exit_code": self.exit_code,
            "domain": self.domain.map(FailureDomain::as_str),
            "stopped_by": self.stopped_by.map(StoppedBy::as_str),
            "stdout": self.stdout.as_ref().map(Stream::to_json),
            "stderr": self.stderr.as_ref().map(Stream::to_json),
            "duration_ms": self.duration_ms,
            "stop": self.stop,
            "detail": self.detail,
            "junit": self.junit,
        })
    }
}

/// What a run did: every command of its plan, in order, and who stopped it.
#[derive(Clone, Debug, PartialEq)]
pub struct Outcome {
    pub commands: Vec<Record>,
    /// `command` after an explicit stop; `deadline` when a command reached its deadline.
    pub stopped_by: Option<StoppedBy>,
}

impl Outcome {
    pub fn to_json(&self) -> Value {
        json!({
            "commands": self.commands.iter().map(Record::to_json).collect::<Vec<_>>(),
            "stopped_by": self.stopped_by.map(StoppedBy::as_str),
        })
    }
}

/// The record file of the command at `index`.
pub fn record_path(directory: &Path, index: usize) -> PathBuf {
    directory.join(format!("{index:03}.json"))
}

/// A record of a run that exists but cannot be trusted.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RecoverError {
    pub path: PathBuf,
    pub detail: String,
}

impl std::fmt::Display for RecoverError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.path.display(), self.detail)
    }
}

impl std::error::Error for RecoverError {}

/// The record of the command at `index`, `None` when it was never written.
fn recovered(path: &Path, index: usize, command: &Command) -> Result<Option<Value>, String> {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(err) => return Err(format!("cannot be read: {err}")),
    };
    let record: Value = serde_json::from_str(&text).map_err(|err| format!("is not JSON: {err}"))?;
    if !record.is_object() {
        return Err("is not a JSON object".to_owned());
    }
    let index_matches = record.get("index").and_then(Value::as_u64) == u64::try_from(index).ok();
    let stage_matches =
        record.get("stage_id").and_then(Value::as_str) == Some(command.stage_id.as_str());
    if !index_matches || !stage_matches {
        return Err(format!(
            "is not the record of command {index} ({})",
            command.stage_id
        ));
    }
    Ok(Some(record))
}

/// The commands of a run a runtime that died left behind: the record of every command that ran,
/// and `not_run` for every command without one.
///
/// # Errors
/// A record that exists but cannot be read, is not a JSON object, or belongs to another command:
/// a corrupt record is never masked as `not_run`.
pub fn recover(plan: &RunPlan, directory: &Path) -> Result<Vec<Value>, RecoverError> {
    plan.commands()
        .enumerate()
        .map(|(index, (group, command))| {
            let path = record_path(directory, index);
            match recovered(&path, index, command) {
                Ok(Some(record)) => Ok(record),
                Ok(None) => Ok(Record::not_run(index, group, command).to_json()),
                Err(detail) => {
                    tracing::error!(
                        target: "harness.runtime.qa.runner",
                        event = "qa.recover_corrupt_record",
                        stage_id = %command.stage_id,
                        index = index,
                        detail = %detail,
                        "corrupt QA command record encountered during recover"
                    );
                    Err(RecoverError { path, detail })
                }
            }
        })
        .collect()
}

/// The variable that names where a command may write its JUnit report (ADR 0023, section 4).
pub const JUNIT_ENV: &str = "HARNESS_STAGE_JUNIT_XML";

/// A runner of one QA run: its engine, the argv settings every command shares, the directory of
/// its stream files and records, its limits, and the directory of the JUnit report of each
/// command, if the run names one.
pub struct Runner<'a> {
    pub engine: &'a dyn Engine,
    pub run: &'a QaRun<'a>,
    pub directory: &'a Path,
    pub limits: Limits,
    pub junit_dir: Option<&'a Path>,
}

/// Write the record beside its place, flush it to the disk, then rename it over the place: a
/// reader sees the whole record or none, even after a crash.
fn write_record(path: &Path, record: &Value) -> io::Result<()> {
    let partial = path.with_extension("json.partial");
    let mut file = File::create(&partial)?;
    file.write_all(record.to_string().as_bytes())?;
    file.sync_all()?;
    fs::rename(&partial, path)
}

fn millis(elapsed: Duration) -> u64 {
    u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX)
}

impl Runner<'_> {
    /// Run the plan in order and call `on_command` after each command that ran; `stop` is the
    /// explicit stop of the run. A command is never repeated.
    pub fn run(
        &self,
        plan: &RunPlan,
        stop: &AtomicBool,
        mut on_command: impl FnMut(&Record),
    ) -> Outcome {
        let mut commands = Vec::new();
        let mut failed = false;
        let mut halted = false;
        let mut deadline = false;
        let mut index = 0;
        for group in &plan.groups {
            let runs = match group.run_when {
                RunWhen::Always => true,
                RunWhen::AfterFailure => failed,
                RunWhen::AfterSuccess => !failed,
            };
            let mut group_stopped = false;
            for command in &group.commands {
                halted |= stop.load(Ordering::SeqCst);
                if halted || !runs || group_stopped {
                    commands.push(Record::not_run(index, group, command));
                    index += 1;
                    continue;
                }
                let record = self.execute(index, group, command, stop);
                on_command(&record);
                if !record.passed() {
                    failed = true;
                    group_stopped = group.stop_on_failure;
                }
                halted |= record.stopped_by == Some(StoppedBy::Command);
                deadline |= record.stopped_by == Some(StoppedBy::Deadline);
                commands.push(record);
                index += 1;
            }
        }
        let stopped_by = if halted {
            Some(StoppedBy::Command)
        } else {
            deadline.then_some(StoppedBy::Deadline)
        };
        Outcome {
            commands,
            stopped_by,
        }
    }

    /// The CLI's end within `end_wait`, or `None`.
    fn wait_end(&self, attached: &mut dyn Attached) -> Option<Exit> {
        let started = Instant::now();
        loop {
            match attached.try_wait() {
                Ok(Some(exit)) => return Some(exit),
                Err(_) => return None,
                Ok(None) if started.elapsed() >= self.limits.end_wait => return None,
                Ok(None) => {
                    tracing::debug!(
                        target: "harness.runtime.poll.qa",
                        event = "qa.wait_end_poll",
                        "waiting for QA engine CLI to exit"
                    );
                    thread::sleep(self.limits.poll);
                }
            }
        }
    }

    /// Stop the container with its grace, then kill it, then kill the CLI itself; never leave the
    /// CLI unreaped.
    fn stop_container(&self, name: &str, attached: &mut dyn Attached) -> (Value, Exit) {
        let (stopped, detail) = ops::stop(self.engine, name, self.limits.stop_grace);
        let mut evidence = json!({"stop": {"ok": stopped, "detail": detail}});
        if let Some(exit) = self.wait_end(attached) {
            return (evidence, exit);
        }
        let (killed, detail) = ops::kill(self.engine, name);
        evidence["kill"] = json!({"ok": killed, "detail": detail});
        if let Some(exit) = self.wait_end(attached) {
            return (evidence, exit);
        }
        attached.kill();
        evidence["cli_killed"] = json!(true);
        let exit = attached
            .try_wait()
            .ok()
            .flatten()
            .unwrap_or(Exit { code: None });
        (evidence, exit)
    }

    fn execute(&self, index: usize, group: &Group, command: &Command, stop: &AtomicBool) -> Record {
        let mut record = Record {
            result: CommandResult::Ran,
            ..Record::not_run(index, group, command)
        };
        let name = format!("{}-{}", self.run.base, command.stage_id);
        let out = self
            .directory
            .join(format!("{}.stdout.log", command.stage_id));
        let err = self
            .directory
            .join(format!("{}.stderr.log", command.stage_id));
        // Each command gets its own JUnit report path; its failed nodeids become stage evidence.
        let junit = self
            .junit_dir
            .map(|dir| dir.join(format!("stage-{}.junit.xml", command.stage_id)));
        let settings: Vec<(String, String)> = self
            .run
            .settings
            .iter()
            .cloned()
            .chain(
                junit
                    .iter()
                    .map(|path| (JUNIT_ENV.to_owned(), path.to_string_lossy().into_owned())),
            )
            .collect();
        let run = QaRun {
            settings: &settings,
            ..*self.run
        };
        tracing::debug!(
            target: "harness.runtime.qa.runner",
            event = "qa.command_started",
            stage_id = %command.stage_id,
            group = %group.group,
            index = index,
            "starting QA command"
        );
        let started = Instant::now();
        let files = fs::create_dir_all(self.directory)
            .and_then(|()| File::create(&out))
            .and_then(|stdout| File::create(&err).map(|stderr| (stdout, stderr)));
        let spawned = files
            .map_err(|err| err.to_string())
            .and_then(|(stdout, stderr)| {
                let argv = argv::qa_run_argv(&run, &command.stage_id, &command.command)?;
                self.engine.spawn(&argv, stdout, stderr)
            });
        if spawned.is_ok() {
            record.junit = junit;
        }
        let mut ending = Ending {
            code: None,
            stopped_by: None,
        };
        match spawned {
            Err(detail) => {
                tracing::error!(
                    target: "harness.runtime.qa.runner",
                    event = "qa.command_spawn_failed",
                    stage_id = %command.stage_id,
                    group = %group.group,
                    index = index,
                    detail = %detail,
                    "failed to spawn QA command"
                );
                record.detail = Some(detail);
            }
            Ok(mut attached) => loop {
                match attached.try_wait() {
                    Ok(Some(exit)) => {
                        ending.code = exit.code;
                        break;
                    }
                    Ok(None) => {}
                    Err(err) => {
                        tracing::error!(
                            target: "harness.runtime.qa.runner",
                            event = "qa.command_wait_failed",
                            stage_id = %command.stage_id,
                            group = %group.group,
                            index = index,
                            error = %err,
                            "cannot wait for QA engine CLI"
                        );
                        record.detail = Some(format!("the engine CLI cannot be waited for: {err}"));
                        attached.kill();
                        break;
                    }
                }
                let by = if stop.load(Ordering::SeqCst) {
                    Some(StoppedBy::Command)
                } else {
                    (started.elapsed() >= self.limits.command_timeout)
                        .then_some(StoppedBy::Deadline)
                };
                if let Some(by) = by {
                    tracing::warn!(
                        target: "harness.runtime.qa.runner",
                        event = "qa.command_stopped",
                        stage_id = %command.stage_id,
                        group = %group.group,
                        index = index,
                        stopped_by = by.as_str(),
                        "stopping QA command"
                    );
                    let (evidence, exit) = self.stop_container(&name, attached.as_mut());
                    record.stop = Some(evidence);
                    record.stopped_by = Some(by);
                    ending.code = exit.code;
                    ending.stopped_by = Some(by);
                    break;
                }
                tracing::debug!(
                    target: "harness.runtime.poll.qa",
                    event = "qa.command_poll",
                    stage_id = %command.stage_id,
                    index = index,
                    "polling QA command status"
                );
                thread::sleep(self.limits.poll);
            },
        }
        record.duration_ms = millis(started.elapsed());
        record.exit_code = ending.code;
        record.domain = classify(ending);
        let mut evidence_lost = false;
        for (path, slot) in [(&out, &mut record.stdout), (&err, &mut record.stderr)] {
            match Stream::of(path) {
                Ok(stream) => *slot = Some(stream),
                Err(error) => {
                    evidence_lost = true;
                    tracing::error!(
                        target: "harness.runtime.qa.runner",
                        event = "qa.stream_lost",
                        stage_id = %command.stage_id,
                        group = %group.group,
                        index = index,
                        error = %error,
                        "QA command stream file is missing or unreadable"
                    );
                    if record.detail.is_none() {
                        record.detail = Some(format!("{}: {error}", path.display()));
                    }
                }
            }
        }
        // A command whose stream is lost has no evidence of passing: the record on disk says so.
        if evidence_lost {
            record.domain.get_or_insert(FailureDomain::Infrastructure);
        }
        if let Err(error) = write_record(&record_path(self.directory, index), &record.to_json()) {
            tracing::error!(
                target: "harness.runtime.qa.runner",
                event = "qa.record_write_failed",
                stage_id = %command.stage_id,
                group = %group.group,
                index = index,
                error = %error,
                "failed to write QA command record"
            );
            let detail = format!("the record of the command was not written: {error}");
            record.detail = Some(
                record
                    .detail
                    .map_or(detail.clone(), |old| format!("{old}; {detail}")),
            );
            record.domain.get_or_insert(FailureDomain::Infrastructure);
        }
        if record.passed() {
            tracing::debug!(
                target: "harness.runtime.qa.runner",
                event = "qa.command_passed",
                stage_id = %command.stage_id,
                group = %group.group,
                index = index,
                duration_ms = record.duration_ms,
                "QA command passed"
            );
        } else {
            tracing::warn!(
                target: "harness.runtime.qa.runner",
                event = "qa.command_failed",
                stage_id = %command.stage_id,
                group = %group.group,
                index = index,
                exit_code = ?record.exit_code,
                stopped_by = ?record.stopped_by.map(StoppedBy::as_str),
                duration_ms = record.duration_ms,
                "QA command failed"
            );
        }
        record
    }
}
