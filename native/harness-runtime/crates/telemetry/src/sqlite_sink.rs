//! Bounded SQLite ring-buffer sink writing `telemetry_logs` in a dedicated
//! `.harness/.sandboxes/logs/runtime/telemetry.sqlite3` database (never `runtime.db` or `audit`).

use std::io;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rusqlite::{Connection, OpenFlags, params};
use state::orchestration_config::SqliteSinkConfig;
use state::time::now_micros;

use crate::event::{TelemetryEvent, format_utc_rfc3339};
use crate::file_sink::{
    ClockFn, ensure_private_dir, is_safe_regular_target, open_secure_file,
    properties_to_json_string,
};

pub const SQLITE_FILENAME: &str = "telemetry.sqlite3";
const BUSY_TIMEOUT: Duration = Duration::from_secs(5);
const PRUNE_INTERVAL: u64 = 100;
const MICROS_PER_DAY: i64 = 86_400_000_000;

/// Error returned when writing or pruning the SQLite telemetry ring-buffer fails.
#[derive(Debug)]
pub enum SqliteSinkError {
    Io(io::Error),
    Sqlite(rusqlite::Error),
    UnsafePath(&'static str),
}

impl std::fmt::Display for SqliteSinkError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(err) => write!(f, "telemetry sqlite I/O error: {err}"),
            Self::Sqlite(err) => write!(f, "telemetry sqlite error: {err}"),
            Self::UnsafePath(msg) => write!(f, "telemetry sqlite unsafe path: {msg}"),
        }
    }
}

impl std::error::Error for SqliteSinkError {}

impl From<io::Error> for SqliteSinkError {
    fn from(value: io::Error) -> Self {
        Self::Io(value)
    }
}

impl From<rusqlite::Error> for SqliteSinkError {
    fn from(value: rusqlite::Error) -> Self {
        Self::Sqlite(value)
    }
}

struct DbState {
    conn: Connection,
    approx_rows: u64,
    writes_since_prune: u64,
}

/// Thread-safe bounded SQLite ring-buffer sink for `telemetry_logs`.
pub struct SqliteTelemetrySink {
    dir: PathBuf,
    path: PathBuf,
    config: SqliteSinkConfig,
    clock: ClockFn,
    state: Mutex<Option<DbState>>,
}

impl SqliteTelemetrySink {
    /// Create a new SQLite sink storing `telemetry.sqlite3` inside `dir`.
    #[must_use]
    pub fn new(dir: PathBuf, config: SqliteSinkConfig) -> Self {
        let path = dir.join(SQLITE_FILENAME);
        Self {
            dir,
            path,
            config,
            clock: Arc::new(now_micros),
            state: Mutex::new(None),
        }
    }

    /// Override the UTC clock used for `retention_days` pruning (for tests).
    #[must_use]
    pub fn with_clock(mut self, clock: ClockFn) -> Self {
        self.clock = clock;
        self
    }

    /// Path to the dedicated `telemetry.sqlite3` database file.
    #[must_use]
    pub fn db_path(&self) -> &std::path::Path {
        &self.path
    }

    /// Insert one already-redacted [`TelemetryEvent`] into `telemetry_logs` and evict expired or
    /// excess rows when needed.
    ///
    /// # Errors
    /// Returns [`SqliteSinkError`] if the database cannot be opened, written, or pruned.
    pub fn write(&self, event: &TelemetryEvent) -> Result<(), SqliteSinkError> {
        let props_json = properties_to_json_string(&event.properties);
        let mut guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);

        if guard.is_none() {
            *guard = Some(self.open_and_init()?);
        }
        let Some(db) = guard.as_mut() else {
            return Err(SqliteSinkError::UnsafePath("database handle unavailable"));
        };

        db.conn.execute(
            "INSERT INTO telemetry_logs (
                timestamp, level, source_context, message, source,
                correlation_id, saga_id, step_id, epic_id,
                batch_id, dispatch_id, ticket, properties_json
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
            params![
                event.timestamp,
                event.level.as_str(),
                event.source_context,
                event.message,
                event.source,
                event.correlation_id,
                event.saga_id,
                event.step_id,
                event.epic_id,
                event.batch_id,
                event.dispatch_id,
                event.ticket,
                props_json,
            ],
        )?;
        db.approx_rows = db.approx_rows.saturating_add(1);
        db.writes_since_prune = db.writes_since_prune.saturating_add(1);

        if db.approx_rows > self.config.max_rows || db.writes_since_prune >= PRUNE_INTERVAL {
            self.prune_locked(db)?;
        }
        Ok(())
    }

    /// Force retention and `max_rows` eviction immediately.
    ///
    /// # Errors
    /// Returns [`SqliteSinkError`] if opening or pruning fails.
    pub fn prune(&self) -> Result<(), SqliteSinkError> {
        let mut guard = self
            .state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if guard.is_none() {
            *guard = Some(self.open_and_init()?);
        }
        if let Some(db) = guard.as_mut() {
            self.prune_locked(db)?;
        }
        Ok(())
    }

    fn open_and_init(&self) -> Result<DbState, SqliteSinkError> {
        if !ensure_private_dir(&self.dir)? {
            return Err(SqliteSinkError::UnsafePath(
                "telemetry log directory is unsafe",
            ));
        }
        if !is_safe_regular_target(&self.path)? {
            return Err(SqliteSinkError::UnsafePath(
                "telemetry.sqlite3 path is unsafe",
            ));
        }
        if !self.path.exists() {
            let _ = open_secure_file(&self.path, true, false)?;
        } else {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ =
                    std::fs::set_permissions(&self.path, std::fs::Permissions::from_mode(0o600));
            }
        }

        let conn = Connection::open_with_flags(
            &self.path,
            OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.busy_timeout(BUSY_TIMEOUT)?;
        conn.execute_batch(
            "PRAGMA journal_mode = WAL;
             PRAGMA synchronous = NORMAL;
             CREATE TABLE IF NOT EXISTS telemetry_logs (
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 timestamp TEXT NOT NULL,
                 level TEXT NOT NULL,
                 source_context TEXT NOT NULL,
                 message TEXT NOT NULL,
                 source TEXT NOT NULL DEFAULT 'runtime',
                 correlation_id TEXT,
                 saga_id TEXT,
                 step_id TEXT,
                 epic_id TEXT,
                 batch_id TEXT,
                 dispatch_id TEXT,
                 ticket TEXT,
                 properties_json TEXT
             );
             CREATE INDEX IF NOT EXISTS idx_telemetry_logs_ts ON telemetry_logs(timestamp);
             CREATE INDEX IF NOT EXISTS idx_telemetry_logs_corr ON telemetry_logs(correlation_id);",
        )?;

        let count: i64 =
            conn.query_row("SELECT COUNT(*) FROM telemetry_logs", [], |row| row.get(0))?;
        Ok(DbState {
            conn,
            approx_rows: u64::try_from(count).unwrap_or(0),
            writes_since_prune: 0,
        })
    }

    fn prune_locked(&self, db: &mut DbState) -> Result<(), SqliteSinkError> {
        let now = (self.clock)();
        let retention_days = i64::try_from(self.config.retention_days).unwrap_or(i64::MAX);
        let age_micros = retention_days.saturating_mul(MICROS_PER_DAY);
        let cutoff = format_utc_rfc3339(now.saturating_sub(age_micros));
        let max_rows = i64::try_from(self.config.max_rows).unwrap_or(i64::MAX);

        db.conn
            .execute("DELETE FROM telemetry_logs WHERE timestamp < ?1", [cutoff])?;
        db.conn.execute(
            "DELETE FROM telemetry_logs
             WHERE id NOT IN (
                 SELECT id FROM telemetry_logs ORDER BY id DESC LIMIT ?1
             )",
            [max_rows],
        )?;
        let count: i64 = db
            .conn
            .query_row("SELECT COUNT(*) FROM telemetry_logs", [], |row| row.get(0))?;
        db.approx_rows = u64::try_from(count).unwrap_or(0);
        db.writes_since_prune = 0;
        Ok(())
    }
}
