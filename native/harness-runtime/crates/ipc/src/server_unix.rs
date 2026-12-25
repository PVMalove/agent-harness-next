//! The Unix domain socket server: directory, socket and token permissions, the peer check and one
//! thread per connection (ADR 0021, section 2). A lock file in the runtime directory makes the
//! start of two runtimes for one repository exclusive.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use contracts::FrameError;

use crate::lifetime::Lifetime;
use crate::paths::RuntimePaths;
use crate::peer::{PeerId, own_uid, peer_credentials, same_user};
use crate::server::{
    ACCEPT_POLL, Limits, PURGE_INTERVAL, Purge, ServeLog, StartError, io_context,
    remove_if_present, secure_directory, serve_connection, spawn_connection, take_lock,
};
use crate::session::Shared;
use crate::token::generate_token;

/// A bound runtime: its socket is listening and its token is written.
#[derive(Debug)]
pub struct Server {
    listener: UnixListener,
    paths: RuntimePaths,
    shared: Arc<Shared>,
    /// Set by a `shutdown` request; the accept loop ends as when the caller's stop flag is set.
    shutdown: Arc<AtomicBool>,
    /// How often the accept loop purges the batches marked `deleting` (ADR 0048).
    purge_interval: Duration,
    /// The journal of the background purge and of the refused connection threads.
    log: ServeLog,
    /// The timeout and the number of the connections.
    limits: Limits,
    /// How often the accept loop asks whether an owned runtime is still needed.
    lifetime_check: Duration,
    /// Holds the exclusive lock of this repository's runtime until the server is dropped.
    _lock: File,
    /// A shared lock on the runtime directory: `systemd-tmpfiles` never ages a directory that a
    /// process holds a BSD lock on, so the socket, token and lock of a live runtime stay.
    _directory: File,
}

impl Server {
    /// Check the private `0700` directory and hold a shared lock on it, take the lock, write the
    /// `0600` token, then bind the `0600` socket. The lock holder is the only runtime of the
    /// repository, so it alone touches the socket and the token files.
    pub fn bind(paths: RuntimePaths) -> Result<Self, StartError> {
        Self::bind_serving(paths, None)
    }

    /// Like [`Server::bind`], and the runtime answers `state.read` from the runtime store of
    /// `state_dir` once that store is the authority of the repository (ADR 0020, section 1).
    pub fn bind_serving(
        paths: RuntimePaths,
        state_dir: Option<std::path::PathBuf>,
    ) -> Result<Self, StartError> {
        Self::bind_with_lifetime(paths, state_dir, Lifetime::manual())
    }

    /// Like [`Server::bind_serving`] with the owners of `lifetime`: an owned lifetime stops the
    /// accept loop once no owner is left and the store is idle (ADR 0031, section 2).
    pub fn bind_with_lifetime(
        paths: RuntimePaths,
        state_dir: Option<std::path::PathBuf>,
        lifetime: Lifetime,
    ) -> Result<Self, StartError> {
        secure_directory(&paths.dir, own_uid())?;
        let directory = hold_directory(&paths.dir)?;
        let lock = take_lock(&paths)?;
        remove_stale_socket(&paths.socket)?;
        let token = generate_token().map_err(io_context("cannot read the random source"))?;
        write_token(&paths.token, token.expose())?;
        let listener = UnixListener::bind(&paths.socket).map_err(io_context(format!(
            "cannot bind {}",
            paths.socket.display()
        )))?;
        fs::set_permissions(&paths.socket, fs::Permissions::from_mode(0o600))
            .map_err(io_context("cannot restrict the socket to its owner"))?;
        listener
            .set_nonblocking(true)
            .map_err(io_context("cannot make the listener pollable"))?;
        let shared = Arc::new(Shared {
            token,
            repo_id: paths.repo_id.clone(),
            server_version: env!("CARGO_PKG_VERSION").to_owned(),
            supervisor: Arc::new(crate::server::supervisor_of(&paths, state_dir.as_deref())),
            state_dir: state_dir.clone(),
            snapshots: Arc::default(),
            lifetime: Arc::new(lifetime),
            autopilot: Arc::new(crate::autopilot::AutopilotController::new(state_dir, None)),
        });
        Ok(Self {
            listener,
            paths,
            shared,
            shutdown: Arc::default(),
            purge_interval: PURGE_INTERVAL,
            log: ServeLog::stderr(),
            limits: Limits::default(),
            lifetime_check: LIFETIME_CHECK,
            _lock: lock,
            _directory: directory,
        })
    }

    /// Purge the batches marked `deleting` every `interval` instead of once a minute.
    #[must_use]
    pub fn with_purge_interval(mut self, interval: Duration) -> Self {
        self.purge_interval = interval;
        self
    }

    /// Write the journal of the background purge to `log` instead of stderr.
    #[must_use]
    pub fn with_serve_log(mut self, log: Box<dyn Write + Send>) -> Self {
        self.log = ServeLog::to(log);
        self
    }

    /// Close a connection that sends nothing, or reads no answer, for `timeout` instead of 30 s.
    #[must_use]
    pub fn with_io_timeout(mut self, timeout: Duration) -> Self {
        self.limits.io_timeout = timeout;
        self
    }

    /// Ask whether an owned runtime is still needed every `interval` instead of once a second.
    #[must_use]
    pub fn with_lifetime_check(mut self, interval: Duration) -> Self {
        self.lifetime_check = interval;
        self
    }

    /// Serve at most `max` connections at once instead of 64.
    #[must_use]
    pub fn with_max_connections(mut self, max: usize) -> Self {
        self.limits.max_connections = max;
        self
    }

    pub fn paths(&self) -> &RuntimePaths {
        &self.paths
    }

    /// The owners of this runtime (ADR 0031).
    pub fn lifetime(&self) -> &Arc<Lifetime> {
        &self.shared.lifetime
    }

    /// The process supervisor of this server's executions (ADR 0022).
    pub fn supervisor(&self) -> &Arc<supervisor::Supervisor> {
        &self.shared.supervisor
    }

    /// Live `auto_pilot` controller and Saga inspection seam (ADR 0054).
    pub fn autopilot(&self) -> &Arc<crate::autopilot::AutopilotController> {
        &self.shared.autopilot
    }

    /// Serve connections until `stop` is set, a client sends `shutdown`, or an owned runtime
    /// decides to stop (ADR 0031, section 2): then the socket is removed before the loop returns.
    /// A connection runs on
    /// its own thread.
    pub fn serve_until(&self, stop: &AtomicBool) -> io::Result<()> {
        self.serve_until_as(stop, own_uid())
    }

    /// Like [`Server::serve_until`], but a client must run as `expected_uid`. Tests use another
    /// uid to see the refusal of a foreign peer on a real socket.
    pub fn serve_until_as(&self, stop: &AtomicBool, expected_uid: PeerId) -> io::Result<()> {
        let own = expected_uid;
        let mut checked = Instant::now();
        let mut purge = Purge::new(
            self.shared.state_dir.as_deref(),
            self.purge_interval,
            &self.log,
            checked,
        );
        while !stop.load(Ordering::Relaxed) && !self.shutdown.load(Ordering::Relaxed) {
            match self.listener.accept() {
                Ok((stream, _)) => {
                    // A socket that cannot be prepared is closed; the loop goes on.
                    if prepare(&stream, self.limits.io_timeout).is_ok() {
                        // Counted on the accept thread, so the exit decision below sees it.
                        spawn_connection(
                            stream,
                            &self.limits,
                            &self.shared,
                            &self.shutdown,
                            &self.log,
                            move |stream, shared, shutdown| {
                                serve_unix_stream(stream, own, shared, shutdown)
                            },
                        );
                    }
                }
                Err(err) if err.kind() == io::ErrorKind::WouldBlock => {
                    if checked.elapsed() >= self.lifetime_check {
                        checked = Instant::now();
                        if self.no_longer_needed(checked) {
                            let _ = fs::remove_file(&self.paths.socket);
                            return Ok(());
                        }
                    }
                    // Never after the decision to stop: the purge keeps no runtime alive.
                    purge.tick(Instant::now());
                    wait_for_a_connection(&self.listener);
                }
                Err(err) if err.kind() == io::ErrorKind::Interrupted => {}
                Err(err) => return Err(err),
            }
        }
        Ok(())
    }
}

impl Server {
    /// Whether an owned runtime stops now: no owner, no connection, no open read snapshot and an
    /// idle store (ADR 0031, section 2).
    fn no_longer_needed(&self, now: Instant) -> bool {
        let shared = &self.shared;
        shared.lifetime.should_exit(now, || {
            shared.snapshots.live() == 0
                && shared
                    .state_dir
                    .as_deref()
                    .is_none_or(|state| state::idle::busy(state).is_empty())
        })
    }
}

/// How often the accept loop asks whether an owned runtime is still needed.
const LIFETIME_CHECK: Duration = Duration::from_secs(1);

impl Drop for Server {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.paths.socket);
        let _ = fs::remove_file(&self.paths.token);
    }
}

/// A shared BSD lock on the runtime directory for the life of the server.
fn hold_directory(dir: &Path) -> Result<File, StartError> {
    let file = File::open(dir).map_err(io_context(format!("cannot open {}", dir.display())))?;
    file.lock_shared()
        .map_err(io_context(format!("cannot lock {}", dir.display())))?;
    Ok(file)
}

/// With the lock held, a socket file in the way is left by a runtime that died.
fn remove_stale_socket(socket: &Path) -> Result<(), StartError> {
    remove_if_present(socket, "cannot remove the stale socket")
}

/// Write the token to a new file that is `0600` from its creation.
fn write_token(path: &Path, token: &str) -> Result<(), StartError> {
    remove_if_present(path, "cannot replace")?;
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
        .map_err(io_context(format!("cannot create {}", path.display())))?;
    file.write_all(token.as_bytes())
        .map_err(io_context(format!("cannot write {}", path.display())))
}

/// Make an accepted Unix socket block, whatever the listener's mode was, and bound its reads and
/// writes by `timeout`: a client that never reads its answers cannot hold a thread.
fn prepare(stream: &UnixStream, timeout: Duration) -> io::Result<()> {
    stream.set_nonblocking(false)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))
}

/// Check the peer of a prepared Unix socket and serve it.
fn serve_unix_stream(
    mut stream: UnixStream,
    own: PeerId,
    shared: &Shared,
    shutdown: &AtomicBool,
) -> Result<(), FrameError> {
    let credentials = peer_credentials(&stream);
    let permitted = credentials
        .as_ref()
        .is_ok_and(|credentials| same_user(credentials.uid, own));
    let pid = credentials.ok().and_then(|credentials| credentials.pid);
    serve_connection(&mut stream, permitted, pid, shared, shutdown)
}

/// Wait until a client connects or `ACCEPT_POLL` passes, whichever comes first: the loop sees the
/// stop flag at least that often, and a connection is accepted as soon as it arrives instead of at
/// the next tick.
fn wait_for_a_connection(listener: &UnixListener) {
    use nix::poll::{PollFd, PollFlags, PollTimeout, poll};
    use std::os::fd::AsFd;

    let timeout = PollTimeout::try_from(ACCEPT_POLL).unwrap_or(PollTimeout::MAX);
    let mut fds = [PollFd::new(listener.as_fd(), PollFlags::POLLIN)];
    if poll(&mut fds, timeout).is_err() {
        // EINTR or a failed poll: fall back to the old tick, so the loop never spins.
        thread::sleep(ACCEPT_POLL);
    }
}

#[cfg(test)]
mod tests {
    use std::os::unix::fs::{MetadataExt, symlink};

    use super::*;

    fn scratch(name: &str) -> crate::test_scratch::TempDir {
        let dir = crate::test_scratch::scratch(&format!("hr-dir-{name}"));
        fs::set_permissions(&*dir, fs::Permissions::from_mode(0o700)).unwrap();
        dir
    }

    fn mode(path: &Path) -> u32 {
        fs::symlink_metadata(path).unwrap().mode() & 0o7777
    }

    #[test]
    fn a_missing_directory_is_created_private_to_its_owner() {
        let base = scratch("fresh");
        let dir = base.join("harness");

        secure_directory(&dir, own_uid()).unwrap();

        assert_eq!(mode(&dir), 0o700);
    }

    #[test]
    fn a_directory_owned_by_another_user_is_refused_before_it_is_touched() {
        let base = scratch("foreign");
        let dir = base.join("harness");
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();

        let outcome = secure_directory(&dir, own_uid().wrapping_add(1));

        assert!(matches!(outcome, Err(StartError::ForeignDirectory(_))));
        assert_eq!(mode(&dir), 0o700);
    }

    #[test]
    fn a_directory_open_to_others_is_refused_and_never_repaired() {
        let base = scratch("open");
        let dir = base.join("harness");
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();

        let outcome = secure_directory(&dir, own_uid());

        let Err(refused @ StartError::UnsafeDirectory { .. }) = outcome else {
            panic!("{outcome:?}");
        };
        assert_eq!(refused.code(), contracts::ErrorCode::UnauthorizedPeer);
        assert!(refused.remedy().contains("chmod 700"));
        assert_eq!(mode(&dir), 0o755);
    }

    #[test]
    fn a_symlink_to_a_private_directory_is_refused() {
        let base = scratch("link");
        let target = base.join("target");
        fs::create_dir(&target).unwrap();
        fs::set_permissions(&target, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = base.join("harness");
        symlink(&target, &dir).unwrap();

        let outcome = secure_directory(&dir, own_uid());

        assert!(
            matches!(&outcome, Err(StartError::UnsafeDirectory { reason, .. }) if reason.contains("symbolic link")),
            "{outcome:?}"
        );
    }

    #[test]
    fn a_parent_that_others_may_write_needs_the_sticky_bit() {
        let base = scratch("parent");
        let dir = base.join("harness");
        fs::set_permissions(&*base, fs::Permissions::from_mode(0o777)).unwrap();

        let outcome = secure_directory(&dir, own_uid());

        assert!(
            matches!(&outcome, Err(StartError::UnsafeDirectory { reason, .. }) if reason.contains("sticky")),
            "{outcome:?}"
        );
        fs::set_permissions(&*base, fs::Permissions::from_mode(0o1777)).unwrap();
        secure_directory(&dir, own_uid()).unwrap();
        fs::set_permissions(&*base, fs::Permissions::from_mode(0o700)).unwrap();
    }
}
