//! The Windows named pipe server: the pipe carries a DACL for the current user only and refuses
//! remote clients, the token file is private to the user, and the peer check compares the user
//! SID of the client process with the runtime's own (ADR 0021, section 2). A lock file in the
//! runtime directory makes the start of two runtimes for one repository exclusive.

use std::fmt;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use platform_ffi::{
    PipeConnection, PipeListener, create_private_file, current_user_sid, process_user_sid,
};
use state::mutex::lock_unpoisoned;

use crate::lifetime::Lifetime;
use crate::paths::RuntimePaths;
use crate::peer::{PeerId, same_user};
use crate::server::{
    ACCEPT_POLL, Limits, PURGE_INTERVAL, Purge, ServeLog, StartError, io_context,
    remove_if_present, serve_connection, spawn_connection, take_lock,
};
use crate::session::Shared;
use crate::token::generate_token;

/// A bound runtime: its pipe is listening and its token is written.
pub struct Server {
    listener: Mutex<PipeListener>,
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
    /// Holds the exclusive lock of this repository's runtime until the server is dropped.
    _lock: File,
}

/// `PipeListener` has no `Debug`; the token in `shared` is redacted.
impl fmt::Debug for Server {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Server")
            .field("paths", &self.paths)
            .field("shared", &self.shared)
            .finish_non_exhaustive()
    }
}

impl Server {
    /// Take the lock, write the private token, then create the pipe. The lock holder is the only
    /// runtime of the repository, so it alone touches the token file.
    pub fn bind(paths: RuntimePaths) -> Result<Self, StartError> {
        Self::bind_serving(paths, None)
    }

    /// Like [`Server::bind`], and the runtime answers `state.read` from the runtime store of
    /// `state_dir` once that store is the authority of the repository (ADR 0020, section 1).
    pub fn bind_serving(
        paths: RuntimePaths,
        state_dir: Option<std::path::PathBuf>,
    ) -> Result<Self, StartError> {
        fs::create_dir_all(&paths.dir)
            .map_err(io_context(format!("cannot create {}", paths.dir.display())))?;
        let lock = take_lock(&paths)?;
        let sid =
            current_user_sid().map_err(io_context("cannot read the SID of the current user"))?;
        let token = generate_token().map_err(io_context("cannot read the random source"))?;
        write_token(&paths.token, token.expose(), &sid)?;
        let pipe = paths.socket.to_string_lossy().into_owned();
        let listener = PipeListener::bind(&pipe, &sid).map_err(|err| {
            if err.kind() == io::ErrorKind::AddrInUse {
                StartError::AlreadyRunning(paths.socket.clone())
            } else {
                io_context(format!("cannot create the pipe {pipe}"))(err)
            }
        })?;
        let shared = Arc::new(Shared {
            token,
            repo_id: paths.repo_id.clone(),
            server_version: env!("CARGO_PKG_VERSION").to_owned(),
            supervisor: Arc::new(crate::server::supervisor_of(&paths, state_dir.as_deref())),
            state_dir: state_dir.clone(),
            snapshots: Arc::default(),
            // A Windows runtime is started by hand (ADR 0031): it never stops by itself.
            lifetime: Arc::new(Lifetime::manual()),
            autopilot: Arc::new(crate::autopilot::AutopilotController::new(state_dir, None)),
        });
        Ok(Self {
            listener: Mutex::new(listener),
            paths,
            shared,
            shutdown: Arc::default(),
            purge_interval: PURGE_INTERVAL,
            log: ServeLog::stderr(),
            limits: Limits::default(),
            _lock: lock,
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

    /// Serve at most `max` connections at once instead of 64.
    #[must_use]
    pub fn with_max_connections(mut self, max: usize) -> Self {
        self.limits.max_connections = max;
        self
    }

    pub fn paths(&self) -> &RuntimePaths {
        &self.paths
    }

    /// The owners and the open connections of this runtime (ADR 0031).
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

    /// Serve connections until `stop` is set or a client sends `shutdown`. A connection runs on
    /// its own thread.
    pub fn serve_until(&self, stop: &AtomicBool) -> io::Result<()> {
        let own = current_user_sid()?;
        self.serve_until_as(stop, own)
    }

    /// Like [`Server::serve_until`], but a client must run as the user with SID `expected`.
    /// Tests use another SID to see the refusal of a foreign peer on a real pipe.
    pub fn serve_until_as(&self, stop: &AtomicBool, expected: PeerId) -> io::Result<()> {
        let mut purge = Purge::new(
            self.shared.state_dir.as_deref(),
            self.purge_interval,
            &self.log,
            Instant::now(),
        );
        while !stop.load(Ordering::Relaxed) && !self.shutdown.load(Ordering::Relaxed) {
            let accepted = lock_unpoisoned(&self.listener).accept(ACCEPT_POLL)?;
            if let Some(mut connection) = accepted {
                // The timeout bounds both the reads and the writes of the pipe.
                connection.set_timeout(Some(self.limits.io_timeout));
                let expected = expected.clone();
                spawn_connection(
                    connection,
                    &self.limits,
                    &self.shared,
                    &self.shutdown,
                    &self.log,
                    move |connection, shared, shutdown| {
                        serve_pipe(connection, &expected, shared, shutdown)
                    },
                );
            } else {
                purge.tick(Instant::now());
            }
        }
        Ok(())
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.paths.token);
    }
}

/// Write the token to a new file that only the user can access from its creation.
fn write_token(path: &Path, token: &str, sid: &str) -> Result<(), StartError> {
    remove_if_present(path, "cannot replace")?;
    let mut file = create_private_file(path, sid)
        .map_err(io_context(format!("cannot create {}", path.display())))?;
    file.write_all(token.as_bytes())
        .map_err(io_context(format!("cannot write {}", path.display())))
}

/// Check the peer of an accepted pipe connection and serve it. Dropping the connection closes the
/// pipe handle; the client still reads what the server wrote before.
fn serve_pipe(
    mut connection: PipeConnection,
    expected: &str,
    shared: &Shared,
    shutdown: &AtomicBool,
) -> Result<(), contracts::FrameError> {
    let pid = connection.client_process_id().ok().filter(|pid| *pid > 0);
    let permitted = pid
        .ok_or_else(|| std::io::Error::other("no client process id"))
        .and_then(process_user_sid)
        .is_ok_and(|sid| same_user(&sid, expected));
    serve_connection(&mut connection, permitted, pid, shared, shutdown)
}
