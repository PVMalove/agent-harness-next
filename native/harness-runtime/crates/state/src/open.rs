//! The one way the crate opens an existing SQLite database of the store.
//!
//! Every caller keeps its own flags, PRAGMAs and busy timeout through [`Access`] and `busy`, and
//! its own mapping of the error: the function returns the `rusqlite` error as it is.

use std::path::Path;
use std::time::Duration;

use rusqlite::{Connection, OpenFlags};

/// The busy timeout most callers wait for another connection.
pub(crate) const BUSY: Duration = Duration::from_secs(5);

/// How a connection opens the database.
#[derive(Clone, Copy, Debug)]
pub(crate) enum Access {
    /// Read-only, no PRAGMA.
    Read,
    /// Read-write with `synchronous = FULL` and `foreign_keys = ON`.
    Write,
    /// Read-write with no PRAGMA: the caller sets its own.
    Raw,
}

/// Open the database file at `path` without creating it; `busy` sets the busy timeout, and `None`
/// keeps the SQLite default.
pub(crate) fn store_open(
    path: &Path,
    access: Access,
    busy: Option<Duration>,
) -> rusqlite::Result<Connection> {
    let mode = match access {
        Access::Read => OpenFlags::SQLITE_OPEN_READ_ONLY,
        Access::Write | Access::Raw => OpenFlags::SQLITE_OPEN_READ_WRITE,
    };
    let connection = Connection::open_with_flags(path, mode | OpenFlags::SQLITE_OPEN_NO_MUTEX)?;
    if let Some(busy) = busy {
        connection.busy_timeout(busy)?;
    }
    if matches!(access, Access::Write) {
        connection.execute_batch("PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;")?;
    }
    Ok(connection)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn directory(name: &str) -> std::path::PathBuf {
        let path = std::env::temp_dir().join(format!("hr-open-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir_all(&path).unwrap();
        path
    }

    fn database(name: &str) -> std::path::PathBuf {
        let path = directory(name).join("runtime.db");
        Connection::open(&path)
            .unwrap()
            .execute_batch("CREATE TABLE t (x INTEGER);")
            .unwrap();
        path
    }

    fn pragma(connection: &Connection, name: &str) -> i64 {
        connection
            .pragma_query_value(None, name, |row| row.get(0))
            .unwrap()
    }

    #[test]
    fn a_read_connection_refuses_to_write() {
        let path = database("read");
        let connection = store_open(&path, Access::Read, Some(BUSY)).unwrap();
        let err = connection
            .execute("INSERT INTO t VALUES (1)", [])
            .unwrap_err();
        assert_eq!(err.sqlite_error_code(), Some(rusqlite::ErrorCode::ReadOnly));
    }

    #[test]
    fn a_write_connection_enforces_foreign_keys_with_full_sync() {
        let path = database("write");
        let connection = store_open(&path, Access::Write, Some(BUSY)).unwrap();
        assert_eq!(pragma(&connection, "foreign_keys"), 1);
        assert_eq!(pragma(&connection, "synchronous"), 2);
    }

    #[test]
    fn a_raw_connection_writes_and_leaves_the_pragmas_to_its_caller() {
        let path = database("raw");
        let connection = store_open(&path, Access::Raw, None).unwrap();
        connection.execute("INSERT INTO t VALUES (1)", []).unwrap();
        connection
            .pragma_update(None, "foreign_keys", false)
            .unwrap();
        assert_eq!(pragma(&connection, "foreign_keys"), 0);
    }

    #[test]
    fn a_missing_database_is_not_created() {
        let path = directory("missing").join("runtime.db");
        assert!(store_open(&path, Access::Write, None).is_err());
        assert!(!path.exists());
    }
}
