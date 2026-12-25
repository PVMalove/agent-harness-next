//! The IPC server shared by every platform: connection handling, the start errors and the lock.
//! The transport is `server_unix` (Unix domain socket) or `server_windows` (named pipe); both
//! check the peer and serve one thread per connection (ADR 0021, section 2). A lock file in the
//! runtime directory makes the start of two runtimes for one repository exclusive.

use std::collections::BTreeMap;
use std::fmt;
use std::fs::{File, OpenOptions, TryLockError};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use contracts::{
    ErrorBody, ErrorCode, FailureDomain, FrameError, Response, encode, read_frame, write_frame,
};

use crate::paths::{PathError, RuntimePaths};
use crate::session::{Session, Shared};

/// How long the accept loop waits between checks of the stop flag.
pub(crate) const ACCEPT_POLL: Duration = Duration::from_millis(25);
/// A connection that sends nothing, or reads no answer, for this long is closed.
pub(crate) const IDLE_TIMEOUT: Duration = Duration::from_secs(30);
/// The most connections a runtime serves at once; one more gets a retryable `store_busy`.
pub(crate) const MAX_CONNECTIONS: usize = 64;

/// The bounds of the connections of one server.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Limits {
    /// The read and the write timeout of every connection.
    pub(crate) io_timeout: Duration,
    pub(crate) max_connections: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            io_timeout: IDLE_TIMEOUT,
            max_connections: MAX_CONNECTIONS,
        }
    }
}

/// Why the server refused to start. `harness-runtime serve` exits with code 2 for each.
#[derive(Debug)]
pub enum StartError {
    Paths(PathError),
    /// Another runtime already answers on the socket.
    AlreadyRunning(PathBuf),
    /// The runtime directory belongs to another user.
    ForeignDirectory(PathBuf),
    /// The runtime directory, or its parent, would let another user replace the runtime: a
    /// symlink, not a directory, group or other permission bits, or a parent that others may
    /// write without the sticky bit.
    UnsafeDirectory {
        dir: PathBuf,
        reason: &'static str,
        remedy: &'static str,
    },
    Io {
        context: String,
        source: io::Error,
    },
}

impl fmt::Display for StartError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Paths(err) => err.fmt(f),
            Self::AlreadyRunning(socket) => {
                write!(f, "another runtime already serves {}", socket.display())
            }
            Self::ForeignDirectory(dir) => {
                write!(
                    f,
                    "the runtime directory {} belongs to another user",
                    dir.display()
                )
            }
            Self::UnsafeDirectory { dir, reason, .. } => {
                write!(f, "the runtime directory {} {reason}", dir.display())
            }
            Self::Io { context, source } => write!(f, "{context}: {source}"),
        }
    }
}

impl std::error::Error for StartError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Paths(err) => Some(err),
            Self::Io { source, .. } => Some(source),
            Self::AlreadyRunning(_) | Self::ForeignDirectory(_) | Self::UnsafeDirectory { .. } => {
                None
            }
        }
    }
}

impl StartError {
    /// The protocol error code that the first `REMEDY:` line of `harness-runtime serve` shows.
    pub const fn code(&self) -> ErrorCode {
        match self {
            Self::Paths(err) => err.code(),
            Self::AlreadyRunning(_) => ErrorCode::LeaseHeld,
            Self::ForeignDirectory(_) | Self::UnsafeDirectory { .. } => ErrorCode::UnauthorizedPeer,
            Self::Io { .. } => ErrorCode::Internal,
        }
    }

    /// What the operator does next.
    pub const fn remedy(&self) -> &'static str {
        match self {
            Self::Paths(err) => err.remedy(),
            Self::AlreadyRunning(_) => {
                "use the runtime that already serves the repository, or stop it first"
            }
            Self::ForeignDirectory(_) => FOREIGN_REMEDY,
            Self::UnsafeDirectory { remedy, .. } => remedy,
            Self::Io { .. } => {
                "check the permissions of the runtime directory, then repeat the command"
            }
        }
    }
}

impl From<PathError> for StartError {
    fn from(err: PathError) -> Self {
        Self::Paths(err)
    }
}

const FOREIGN_REMEDY: &str = "remove the runtime directory, or set XDG_RUNTIME_DIR to a private directory of this user, then repeat the command";

/// Remove the file at `path` when it exists; `failed` starts the message of a refusal, such as
/// `cannot replace`.
pub(crate) fn remove_if_present(path: &Path, failed: &str) -> Result<(), StartError> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(err) => Err(io_context(format!("{failed} {}", path.display()))(err)),
    }
}

pub(crate) fn io_context(context: impl Into<String>) -> impl FnOnce(io::Error) -> StartError {
    let context = context.into();
    move |source| StartError::Io { context, source }
}

/// The supervisor of a serving runtime: the repository is the Git common directory of the
/// checkout that holds `state_dir`, and the runtime's own directory, socket, token and lock are
/// protected from every container mount (ADR 0022, section 4).
pub(crate) fn supervisor_of(
    paths: &RuntimePaths,
    state_dir: Option<&std::path::Path>,
) -> supervisor::Supervisor {
    let depth = std::path::Path::new(state::migrate::STATE_REL)
        .components()
        .count();
    let repository = state_dir
        .and_then(|dir| dir.ancestors().nth(depth))
        .and_then(|root| crate::paths::git_common_dir(root).ok());
    supervisor::Supervisor::new(state_dir.map(std::path::Path::to_path_buf)).with_runtime(
        repository,
        vec![
            paths.dir.clone(),
            paths.socket.clone(),
            paths.token.clone(),
            paths.lock.clone(),
        ],
    )
}

/// Take the exclusive lock of the repository's runtime. It is held while the server lives, and
/// the kernel drops it when the process dies, so a crash never leaves the repository locked.
pub(crate) fn take_lock(paths: &RuntimePaths) -> Result<File, StartError> {
    let path = &paths.lock;
    let mut options = OpenOptions::new();
    options.write(true).create(true).truncate(false);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let file = options
        .open(path)
        .map_err(io_context(format!("cannot open {}", path.display())))?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(TryLockError::WouldBlock) => Err(StartError::AlreadyRunning(paths.socket.clone())),
        Err(TryLockError::Error(source)) => Err(io_context(format!(
            "cannot lock {}",
            path.display()
        ))(source)),
    }
}

/// Hold the instance lock of the repository's runtime without serving. An operation that must not
/// run while `serve` runs (`harness-runtime rollback --to-legacy`) keeps the returned file open for
/// its whole run; a `serve` that starts meanwhile is refused, and the kernel drops the lock when
/// the process dies.
///
/// # Errors
/// `StartError::AlreadyRunning` when a runtime serves the repository; `StartError::Io` when the
/// runtime directory or the lock file cannot be created; `StartError::ForeignDirectory` or
/// `StartError::UnsafeDirectory` for a runtime directory that is not private to this user.
#[must_use = "the instance lock is released when the returned file is dropped"]
pub fn hold_instance_lock(paths: &RuntimePaths) -> Result<File, StartError> {
    secure_directory(&paths.dir, crate::paths::process_uid())?;
    take_lock(paths)
}

/// The journal of a runtime the autostart hook started: `<runtime dir>/<repo-id>.serve.log`
/// (ADR 0031, section 4).
pub fn serve_log_path(paths: &RuntimePaths) -> PathBuf {
    paths.dir.join(format!("{}.serve.log", paths.repo_id))
}

/// Open the journal of an autostarted runtime `0600` and for appending, after the same check of
/// the runtime directory as `serve` makes. It is never emptied: an `ensure` that loses the start
/// race keeps the lines of the runtime that serves, and several writers never leave a hole in it.
///
/// # Errors
/// A runtime directory that is not private to this user, or a journal that cannot be opened.
pub fn open_serve_log(paths: &RuntimePaths) -> Result<(PathBuf, File), StartError> {
    secure_directory(&paths.dir, crate::paths::process_uid())?;
    let path = serve_log_path(paths);
    let mut options = OpenOptions::new();
    options.append(true).create(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let file = options
        .open(&path)
        .map_err(io_context(format!("cannot open {}", path.display())))?;
    Ok((path, file))
}

/// Create the runtime directory `0700` when it is missing, then refuse it unless it is private to
/// `owner`: a symlink, not a directory, another owner, any group or other permission bit, or a
/// parent that the group or others may write without the sticky bit. Nothing is repaired: in a
/// shared `/tmp` another user's files may have appeared while the rights were wider. The parent's
/// owner is not checked, because `/tmp` belongs to `nobody` in a user namespace.
#[cfg(unix)]
pub(crate) fn secure_directory(dir: &std::path::Path, owner: u32) -> Result<(), StartError> {
    use std::os::unix::fs::{DirBuilderExt, MetadataExt};

    const REMOVE: &str = "remove the runtime directory, or set XDG_RUNTIME_DIR to a private directory of this user, then repeat the command";
    let unsafe_dir = |reason, remedy| StartError::UnsafeDirectory {
        dir: dir.to_path_buf(),
        reason,
        remedy,
    };
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(dir)
        .map_err(io_context(format!("cannot create {}", dir.display())))?;
    let metadata = std::fs::symlink_metadata(dir)
        .map_err(io_context(format!("cannot read {}", dir.display())))?;
    if metadata.file_type().is_symlink() {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.runtime_dir_unsafe",
            reason = "symlink",
            "runtime directory is a symbolic link"
        );
        return Err(unsafe_dir("is a symbolic link", REMOVE));
    }
    if !metadata.is_dir() {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.runtime_dir_unsafe",
            reason = "not_a_directory",
            "runtime directory is not a directory"
        );
        return Err(unsafe_dir("is not a directory", REMOVE));
    }
    if metadata.uid() != owner {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.runtime_dir_foreign_owner",
            "runtime directory belongs to another user"
        );
        return Err(StartError::ForeignDirectory(dir.to_path_buf()));
    }
    if metadata.mode() & 0o077 != 0 {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.runtime_dir_unsafe",
            reason = "open_permissions",
            "runtime directory is open to group or others"
        );
        return Err(unsafe_dir(
            "is open to the group or to others",
            "restrict the runtime directory to its owner (chmod 700), or remove it, then repeat the command",
        ));
    }
    let parent = dir
        .parent()
        .map(std::fs::canonicalize)
        .transpose()
        .map_err(io_context(format!(
            "cannot resolve the parent of {}",
            dir.display()
        )))?;
    if let Some(parent) = parent {
        let mode = std::fs::metadata(&parent)
            .map_err(io_context(format!("cannot read {}", parent.display())))?
            .mode();
        if mode & 0o022 != 0 && mode & 0o1000 == 0 {
            tracing::warn!(
                target: "harness.runtime.ipc.server",
                event = "ipc.runtime_dir_unsafe",
                reason = "parent_missing_sticky_bit",
                "runtime directory parent is writable without sticky bit"
            );
            return Err(unsafe_dir(
                "lies in a directory that others may write and that has no sticky bit",
                REMOVE,
            ));
        }
    }
    Ok(())
}

/// Create the runtime directory; on Windows the token and the pipe are closed to other users by
/// their DACL.
#[cfg(not(unix))]
pub(crate) fn secure_directory(dir: &std::path::Path, _owner: u32) -> Result<(), StartError> {
    std::fs::create_dir_all(dir).map_err(io_context(format!("cannot create {}", dir.display())))
}

/// How often a serving runtime purges the batches marked `deleting` (ADR 0048).
pub(crate) const PURGE_INTERVAL: Duration = Duration::from_secs(60);

/// The journal of a serving runtime: stderr, which the autostart hook sends to
/// `<runtime dir>/<repo-id>.serve.log`, unless a test gives another writer.
pub(crate) struct ServeLog(Mutex<Box<dyn Write + Send>>);

impl ServeLog {
    pub(crate) fn stderr() -> Self {
        Self::to(Box::new(io::stderr()))
    }

    pub(crate) fn to(writer: Box<dyn Write + Send>) -> Self {
        Self(Mutex::new(writer))
    }

    /// Write `text` as one line. A journal that cannot be written never stops the runtime.
    pub(crate) fn line(&self, text: &str) {
        let mut writer = state::mutex::lock_unpoisoned(&self.0);
        let _ = writeln!(writer, "{text}");
        let _ = writer.flush();
    }
}

impl fmt::Debug for ServeLog {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ServeLog")
    }
}

/// The background purge of the accept loop (ADR 0048): every `interval` it deletes each batch
/// marked `deleting` from the store. A refusal is written to the journal once while it stays the
/// same, and it never stops the purge of the other batches.
pub(crate) struct Purge<'a> {
    state: Option<&'a Path>,
    interval: Duration,
    last: Instant,
    /// The last journal line of each batch whose purge was refused; the key `""` holds the
    /// failure to list the batches.
    refused: BTreeMap<String, String>,
    log: &'a ServeLog,
}

impl<'a> Purge<'a> {
    pub(crate) fn new(
        state: Option<&'a Path>,
        interval: Duration,
        log: &'a ServeLog,
        now: Instant,
    ) -> Self {
        Self {
            state,
            interval,
            last: now,
            refused: BTreeMap::new(),
            log,
        }
    }

    /// Purge the batches marked `deleting` once `interval` has passed since the last pass.
    pub(crate) fn tick(&mut self, now: Instant) {
        let Some(state) = self.state else {
            return;
        };
        if now.saturating_duration_since(self.last) < self.interval {
            return;
        }
        self.last = now;
        let batches = match state::purge::deleting_batches(state) {
            Ok(batches) => batches,
            Err(err) => {
                self.refuse(
                    "",
                    format!(
                        "harness-runtime: cannot list the batches marked deleting: [{}] {}",
                        err.code.as_str(),
                        err.message
                    ),
                );
                return;
            }
        };
        self.refused
            .retain(|id, _| batches.iter().any(|batch| batch == id));
        for batch in &batches {
            match state::purge::purge_batch(state, batch) {
                Ok(_) => {
                    self.refused.remove(batch);
                    self.log
                        .line(&format!("harness-runtime: purged batch {batch} (ADR 0048)"));
                }
                // `batch purge` deleted it meanwhile.
                Err(err) if err.code == ErrorCode::NotFound => {}
                Err(err) => self.refuse(
                    batch,
                    format!(
                        "harness-runtime: cannot purge batch {batch}: [{}] {}",
                        err.code.as_str(),
                        err.message
                    ),
                ),
            }
        }
    }

    /// Journal `line` for `key` unless it is the line already written for it.
    fn refuse(&mut self, key: &str, line: String) {
        if self.refused.get(key) != Some(&line) {
            self.log.line(&line);
            self.refused.insert(key.to_owned(), line);
        }
    }
}

pub(crate) fn now_ms() -> u64 {
    state::time::now_millis()
}

fn send(stream: &mut impl Write, response: &Response) -> Result<(), FrameError> {
    let body = encode(response).map_err(|err| FrameError::Io(io::Error::other(err)))?;
    write_frame(stream, &body)
}

pub(crate) fn refusal(
    code: ErrorCode,
    domain: FailureDomain,
    message: &str,
    remedy: &str,
) -> Response {
    Response::error("", ErrorBody::new(code, domain, false, message, remedy))
}

/// The refusal of a connection over `max_connections`. `store_busy` is retryable, so the client
/// repeats the command instead of starting another runtime.
fn connection_limit(max_connections: usize) -> Response {
    Response::error(
        "",
        ErrorBody::new(
            ErrorCode::StoreBusy,
            FailureDomain::Infrastructure,
            true,
            "the runtime serves the most connections it accepts",
            "repeat the command",
        )
        .with_fact("reason", "connection_limit")
        .with_fact("max_connections", max_connections),
    )
}

/// Serve an accepted, prepared connection on its own thread, counted by the lifetime until the
/// thread ends. The accept thread alone counts up, so the check of the limit and the count never
/// race. A connection over the limit gets `store_busy` and is closed; a thread the system refuses
/// to start is journaled and its connection closed, and the accept loop goes on.
pub(crate) fn spawn_connection<S, F>(
    mut stream: S,
    limits: &Limits,
    shared: &Arc<Shared>,
    shutdown: &Arc<AtomicBool>,
    log: &ServeLog,
    serve: F,
) where
    S: Read + Write + Send + 'static,
    F: FnOnce(S, &Shared, &AtomicBool) -> Result<(), FrameError> + Send + 'static,
{
    if shared.lifetime.open_connections() >= limits.max_connections {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.connection_limit",
            max_connections = limits.max_connections,
            "IPC connection limit reached"
        );
        // A fresh socket takes the short frame without blocking; the write timeout bounds it.
        let _ = send(&mut stream, &connection_limit(limits.max_connections));
        return;
    }
    let counted = shared.lifetime.connection();
    let shared = Arc::clone(shared);
    let shutdown = Arc::clone(shutdown);
    let started = thread::Builder::new()
        .name("ipc-connection".to_owned())
        .spawn(move || {
            let _counted = counted;
            // A broken connection ends its own thread, never the server.
            let _ = serve(stream, &shared, &shutdown);
        });
    if let Err(err) = started {
        tracing::error!(
            target: "harness.runtime.ipc.server",
            event = "ipc.thread_spawn_failed",
            error = %err,
            "cannot start IPC connection thread"
        );
        log.line(&format!(
            "harness-runtime: cannot start a connection thread: {err}"
        ));
    }
}

/// Serve one connection of any byte stream. A peer that is not `permitted` gets
/// `unauthorized_peer` and the connection ends before the client has sent anything.
/// Test hook of a debug build (`HARNESS_RUNTIME_TEST_FAIL_AT=<operation>:respond`, such as
/// `state.write:respond` or `execution.launch:respond`): once, the runtime closes the connection
/// after the operation succeeded and before it answers, so a test can lose the response of a
/// committed write or launch; the runtime prints `INJECTED:<operation>:respond` to stderr then.
/// A release build never drops a response.
#[cfg(debug_assertions)]
fn drops_the_response(body: &[u8], reply: &crate::session::Reply) -> bool {
    use contracts::{Status, decode};

    reply.response.status == Status::Ok
        && decode::<serde_json::Value>(body).is_ok_and(|request| {
            request["operation"]
                .as_str()
                .is_some_and(|operation| state::hooks::fail_once(&format!("{operation}:respond")))
        })
}

#[cfg(not(debug_assertions))]
fn drops_the_response(_body: &[u8], _reply: &crate::session::Reply) -> bool {
    false
}

/// Serve one connection. A `shutdown` it answers sets `shutdown` once the answer is written, so
/// the accept loop ends the same way as on SIGTERM.
pub(crate) fn serve_connection<S: Read + Write>(
    stream: &mut S,
    permitted: bool,
    peer_pid: Option<u32>,
    shared: &Shared,
    shutdown: &AtomicBool,
) -> Result<(), FrameError> {
    if !permitted {
        tracing::warn!(
            target: "harness.runtime.ipc.server",
            event = "ipc.unauthorized_peer",
            peer_pid = ?peer_pid,
            "IPC connection rejected: unauthorized peer"
        );
        return send(
            stream,
            &refusal(
                ErrorCode::UnauthorizedPeer,
                FailureDomain::Policy,
                "the client does not run as the user of the runtime",
                "run the client as the user that started harness-runtime",
            ),
        );
    }
    let mut session = Session::for_peer(peer_pid);
    loop {
        let body = match read_frame(stream) {
            Ok(body) => body,
            Err(FrameError::TooLarge(len)) => {
                tracing::warn!(
                    target: "harness.runtime.ipc.server",
                    event = "ipc.frame_too_large",
                    frame_len = len,
                    "IPC frame exceeds maximum allowed size"
                );
                // The body was not read, so the stream cannot be resynchronised.
                return send(
                    stream,
                    &refusal(
                        ErrorCode::MalformedRequest,
                        FailureDomain::Tooling,
                        &format!("the frame of {len} bytes exceeds the limit"),
                        "send frames of at most 16 MiB",
                    ),
                );
            }
            Err(FrameError::Closed) => return Ok(()),
            Err(err) => return Err(err),
        };
        let reply = session.handle(shared, &body, now_ms());
        if drops_the_response(&body, &reply) {
            return Ok(());
        }
        send(stream, &reply.response)?;
        if session.stop_requested() {
            shutdown.store(true, Ordering::Relaxed);
        }
        if reply.close {
            return Ok(());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    use contracts::{MAX_FRAME_LEN, Status, decode};

    /// An in-memory connection: what the client sent, and what the server wrote back.
    struct Duplex {
        input: Cursor<Vec<u8>>,
        output: Vec<u8>,
    }

    impl Duplex {
        fn new(input: Vec<u8>) -> Self {
            Self {
                input: Cursor::new(input),
                output: Vec::new(),
            }
        }
    }

    impl Read for Duplex {
        fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            self.input.read(buf)
        }
    }

    impl Write for Duplex {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            self.output.write(buf)
        }

        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    fn shared() -> Shared {
        Shared {
            token: crate::token::SecretToken::new("t".repeat(64)),
            repo_id: "0123456789abcdef".to_owned(),
            server_version: "test".to_owned(),
            state_dir: None,
            snapshots: Default::default(),
            supervisor: Default::default(),
            lifetime: Default::default(),
            autopilot: Default::default(),
        }
    }

    fn first_error(output: &[u8]) -> ErrorCode {
        let body = read_frame(&mut Cursor::new(output)).unwrap();
        let response: Response = decode(&body).unwrap();
        assert_eq!(response.status, Status::Error);
        response.error.unwrap().code
    }

    #[cfg(unix)]
    #[test]
    fn a_new_journal_never_empties_the_one_a_running_serve_writes() {
        // A private parent: the runtime directory refuses one that others may write.
        let base = crate::test_runtime_dir::RuntimeDir::new("log");
        let dir = base.path().join("harness");
        let paths = RuntimePaths {
            repo_id: "0123456789abcdef".to_owned(),
            socket: dir.join("s.sock"),
            token: dir.join("t.token"),
            lock: dir.join("l.lock"),
            dir,
        };
        let (path, mut running) = open_serve_log(&paths).unwrap();
        running.write_all(b"ready\n").unwrap();

        let (_, mut loser) = open_serve_log(&paths).unwrap();
        loser.write_all(b"lease_held\n").unwrap();
        running.write_all(b"served\n").unwrap();

        let text = std::fs::read_to_string(&path).unwrap();
        assert_eq!(text, "ready\nlease_held\nserved\n");
    }

    #[test]
    fn a_start_error_names_its_cause_without_changing_its_text() {
        use std::error::Error;

        let io = io_context("cannot lock /l")(io::Error::from(io::ErrorKind::WouldBlock));
        let paths = StartError::from(PathError::NoRuntimeDirectory);
        let running = StartError::AlreadyRunning(PathBuf::from("/s"));

        assert!(io.source().is_some());
        assert_eq!(io.to_string(), "cannot lock /l: operation would block");
        assert_eq!(
            paths.source().map(ToString::to_string),
            Some(PathError::NoRuntimeDirectory.to_string())
        );
        assert_eq!(paths.to_string(), PathError::NoRuntimeDirectory.to_string());
        assert!(running.source().is_none());
    }

    #[test]
    fn a_refused_peer_gets_unauthorized_peer_before_anything_is_read() {
        let mut stream = Duplex::new(vec![0xff; 16]);

        serve_connection(&mut stream, false, None, &shared(), &AtomicBool::new(false)).unwrap();

        assert_eq!(first_error(&stream.output), ErrorCode::UnauthorizedPeer);
        assert_eq!(stream.input.position(), 0);
    }

    #[test]
    fn a_permitted_peer_is_served_over_any_byte_stream() {
        let mut stream = Duplex::new((MAX_FRAME_LEN + 1).to_be_bytes().to_vec());

        serve_connection(&mut stream, true, None, &shared(), &AtomicBool::new(false)).unwrap();

        assert_eq!(first_error(&stream.output), ErrorCode::MalformedRequest);
    }
}
