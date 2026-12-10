// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! The container engines of `harness-runtime` (ADR 0022, section 4; ADR 0025).
//!
//! Every engine command of the runtime goes through the [`Engine`] trait: [`Cli`] runs the
//! Docker or Podman CLI; the scripted engine of the `test-support` feature answers by argv
//! prefix in tests. The argv builders are a
//! one-to-one port of the Python executor of ADR 0025; the only delta is the labels
//! `harness.operation` and `harness.execution` after `harness.plan_digest`. Nothing here builds or
//! pulls an image, and nothing lists or removes a volume. The one attached run is the foreground
//! `run --rm --init` of a QA command (ADR 0022, section 3): [`Engine::spawn`] writes its standard
//! output and error into two files and answers a handle the caller waits on.

pub mod argv;
pub mod facts;
pub mod ops;
pub mod plan;
pub mod policy;
#[cfg(feature = "test-support")]
mod scripted;

use std::fs::File;
use std::io::{self, Read};
use std::net::Ipv4Addr;
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

#[cfg(feature = "test-support")]
pub use scripted::{Run, Scripted};

/// One local engine query or container creation; a stuck daemon is the worst expected case.
pub const ENGINE_TIMEOUT: Duration = Duration::from_secs(30);
const POLL: Duration = Duration::from_millis(20);

/// A container engine the plan may name: exactly `access.container_engine` of `systemFields.v1`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Kind {
    Docker,
    Podman,
}

impl Kind {
    /// Every engine, in the order of the registry.
    pub const ALL: [Self; 2] = [Self::Docker, Self::Podman];

    /// The engine name, which is also its CLI binary.
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Docker => "docker",
            Self::Podman => "podman",
        }
    }

    /// The engine a name stands for.
    pub fn parse(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|kind| kind.as_str() == name)
    }

    /// The network a sidecar joins to reach the outside: the engine's default one.
    pub const fn default_network(self) -> &'static str {
        match self {
            Self::Docker => "bridge",
            Self::Podman => "podman",
        }
    }
}

/// What one engine command answered.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Answer {
    /// Whether the CLI started and ended in time: a CLI that did not never answered.
    pub answered: bool,
    /// The exit code of an answered command.
    pub code: Option<i32>,
    pub stdout: String,
    /// The standard error, or why the CLI did not answer.
    pub stderr: String,
}

impl Answer {
    /// A successful command with this standard output.
    pub fn success(stdout: impl Into<String>) -> Self {
        Self {
            answered: true,
            code: Some(0),
            stdout: stdout.into(),
            stderr: String::new(),
        }
    }

    /// A command that exited 1 with this standard error.
    pub fn failure(stderr: impl Into<String>) -> Self {
        Self {
            answered: true,
            code: Some(1),
            stdout: String::new(),
            stderr: stderr.into(),
        }
    }

    /// A CLI that could not start or did not answer in time.
    pub fn silent(detail: impl Into<String>) -> Self {
        Self {
            answered: false,
            code: None,
            stdout: String::new(),
            stderr: detail.into(),
        }
    }

    /// Whether the command succeeded.
    pub fn ok(&self) -> bool {
        self.answered && self.code == Some(0)
    }

    /// The trimmed output of a success, otherwise the failure detail.
    pub fn output(&self) -> String {
        if self.ok() {
            return self.stdout.trim().to_owned();
        }
        if !self.answered {
            return self.stderr.trim().to_owned();
        }
        let detail = if self.stderr.is_empty() {
            &self.stdout
        } else {
            &self.stderr
        }
        .trim();
        match (detail.is_empty(), self.code) {
            (false, _) => detail.to_owned(),
            (true, Some(code)) => format!("exit code {code}"),
            (true, None) => "killed by a signal".to_owned(),
        }
    }
}

/// How an attached engine CLI ended.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Exit {
    /// The exit code of the CLI; `None` when a signal ended it.
    pub code: Option<i32>,
}

/// An engine CLI that runs attached: the foreground `run --rm` of one QA command.
pub trait Attached: Send {
    /// How the CLI ended, or `None` while it runs.
    ///
    /// # Errors
    /// The CLI cannot be waited for.
    fn try_wait(&mut self) -> io::Result<Option<Exit>>;

    /// Kill the CLI itself and reap it; the container is stopped through the engine instead.
    fn kill(&mut self);
}

/// The only process boundary of a container engine.
pub trait Engine: Send + Sync {
    /// The engine this is.
    fn kind(&self) -> Kind;

    /// Run one command, `argv[0]` being the engine binary, and wait at most `timeout`.
    fn run(&self, argv: &[String], timeout: Duration) -> Answer;

    /// Start one command attached, `argv[0]` being the engine binary, with its standard output
    /// and error in the two files; the caller waits on the handle.
    ///
    /// # Errors
    /// Why the CLI could not start.
    fn spawn(
        &self,
        argv: &[String],
        stdout: File,
        stderr: File,
    ) -> Result<Box<dyn Attached>, String> {
        let _ = (argv, stdout, stderr);
        Err(format!(
            "the {} engine runs no attached command",
            self.kind().as_str()
        ))
    }

    /// The upstream proxy names the egress sidecar resolves through its hosts, each with its
    /// IPv4 address. Only [`Cli`] reads them from the runtime's own environment, so an engine of
    /// a test answers the same argv behind any proxy.
    fn upstream_proxies(&self) -> Vec<(String, Ipv4Addr)> {
        Vec::new()
    }
}

/// The CLI of an engine: it runs only the binary of its kind.
#[derive(Clone, Copy, Debug)]
pub struct Cli(pub Kind);

impl Engine for Cli {
    fn kind(&self) -> Kind {
        self.0
    }

    fn run(&self, argv: &[String], timeout: Duration) -> Answer {
        run_cli(self.0, argv, timeout)
    }

    fn spawn(
        &self,
        argv: &[String],
        stdout: File,
        stderr: File,
    ) -> Result<Box<dyn Attached>, String> {
        spawn_cli(self.0, argv, stdout, stderr)
    }

    fn upstream_proxies(&self) -> Vec<(String, Ipv4Addr)> {
        ops::host_upstream_proxies()
    }
}

/// The CLI engine of `kind`.
pub fn cli(kind: Kind) -> std::sync::Arc<dyn Engine> {
    std::sync::Arc::new(Cli(kind))
}

/// The most of one stream of an engine answer the runtime keeps: an answer is JSON or a short
/// message, and a cut answer does not parse, which reads as an engine that did not answer.
const ANSWER_LIMIT: u64 = 8 * 1024 * 1024;

/// Read a stream up to [`ANSWER_LIMIT`], then discard the rest so a full pipe never stalls the
/// CLI.
fn drain(mut stream: impl Read + Send + 'static) -> thread::JoinHandle<String> {
    thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = stream.by_ref().take(ANSWER_LIMIT).read_to_end(&mut bytes);
        let _ = io::copy(&mut stream, &mut io::sink());
        String::from_utf8_lossy_owned(bytes)
    })
}

/// The binary and arguments of an engine command, when `argv[0]` is the binary of `kind`.
fn own_binary(kind: Kind, argv: &[String]) -> Result<(&String, &[String]), String> {
    let Some((binary, args)) = argv.split_first() else {
        return Err("an engine command needs its binary".to_owned());
    };
    if binary != kind.as_str() {
        return Err(format!(
            "the {} engine runs only its own binary, not {binary}",
            kind.as_str()
        ));
    }
    Ok((binary, args))
}

/// An engine CLI the runtime started: the leader of its own process group when attached. It is
/// killed and reaped when it is dropped before it ended, so no exit path leaks the process.
struct CliRun {
    child: Child,
}

impl Attached for CliRun {
    fn try_wait(&mut self) -> io::Result<Option<Exit>> {
        match self.child.try_wait() {
            Ok(status) => Ok(status.map(|status| Exit {
                code: status.code(),
            })),
            // A CLI that cannot be waited for is never left behind.
            Err(err) => {
                self.kill();
                Err(err)
            }
        }
    }

    fn kill(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for CliRun {
    fn drop(&mut self) {
        if !matches!(self.child.try_wait(), Ok(Some(_))) {
            self.kill();
        }
    }
}

fn spawn_cli(
    kind: Kind,
    argv: &[String],
    stdout: File,
    stderr: File,
) -> Result<Box<dyn Attached>, String> {
    let (binary, args) = own_binary(kind, argv)?;
    let mut command = Command::new(binary);
    command
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    // Its own group: a signal to the runtime's group never reaches the CLI of a QA command.
    #[cfg(unix)]
    std::os::unix::process::CommandExt::process_group(&mut command, 0);
    let child = command.spawn().map_err(|err| format!("{binary}: {err}"))?;
    Ok(Box::new(CliRun { child }))
}

fn run_cli(kind: Kind, argv: &[String], timeout: Duration) -> Answer {
    let (binary, args) = match own_binary(kind, argv) {
        Ok(found) => found,
        Err(detail) => return Answer::silent(detail),
    };
    let mut child = match Command::new(binary)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
    {
        Ok(child) => child,
        Err(err) => return Answer::silent(format!("{binary}: {err}")),
    };
    // The readers run while the CLI does, so a full pipe never stalls it.
    let (Some(stdout), Some(stderr)) = (child.stdout.take(), child.stderr.take()) else {
        let _ = child.kill();
        let _ = child.wait();
        return Answer::silent(format!("{binary}: no output pipes"));
    };
    let (stdout, stderr) = (drain(stdout), drain(stderr));
    // From here every return, and a panic, reaps the CLI through the guard's `Drop`.
    let mut run = CliRun { child };
    let started = Instant::now();
    loop {
        match run.try_wait() {
            Ok(Some(exit)) => {
                return Answer {
                    answered: true,
                    code: exit.code,
                    stdout: stdout.join().unwrap_or_default(),
                    stderr: stderr.join().unwrap_or_default(),
                };
            }
            Ok(None) if started.elapsed() < timeout => thread::sleep(POLL),
            Ok(None) => {
                run.kill();
                return Answer::silent(format!(
                    "{binary} did not answer in {} seconds",
                    timeout.as_secs()
                ));
            }
            Err(err) => return Answer::silent(format!("{binary}: {err}")),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drain_keeps_at_most_the_answer_limit_and_reads_the_rest() {
        let size = ANSWER_LIMIT + 1024;

        // 0xff is never UTF-8: each kept byte becomes one replacement character.
        let text = drain(io::repeat(0xff).take(size)).join().expect("drain");

        assert_eq!(u64::try_from(text.chars().count()).ok(), Some(ANSWER_LIMIT));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_dropped_cli_run_leaves_no_process_behind() {
        let child = Command::new("sleep").arg("30").spawn().expect("sleep");
        let pid = child.id();

        drop(CliRun { child });

        assert!(
            !std::path::Path::new(&format!("/proc/{pid}")).exists(),
            "process {pid} is still there"
        );
    }
}
