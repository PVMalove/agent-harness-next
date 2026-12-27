//! The schema of the store, version 10: what `create` writes, what its CHECKs refuse, and how a
//! store of version 1 to 9 is brought forward (ADR 0020, sections 3, 4 and 7; ADR 0021, sections
//! 4 and 6; ADR 0054).

use std::collections::BTreeMap;

use contracts::{ExecutionState, OperationState};
use rusqlite::Connection;
use state::schema::{SCHEMA, SCHEMA_VERSION, create, upgrade};

const SCHEMA_V1: &str = include_str!("fixtures/schema_v1.sql");
const SCHEMA_V2: &str = include_str!("fixtures/schema_v2.sql");
/// The schema text of every older version, by version.
const OLDER_SCHEMAS: [(i64, &str); 9] = [
    (1, SCHEMA_V1),
    (2, SCHEMA_V2),
    (3, include_str!("fixtures/schema_v3.sql")),
    (4, include_str!("fixtures/schema_v4.sql")),
    (5, include_str!("fixtures/schema_v5.sql")),
    (6, include_str!("fixtures/schema_v6.sql")),
    (7, include_str!("fixtures/schema_v7.sql")),
    (8, include_str!("fixtures/schema_v8.sql")),
    (9, include_str!("fixtures/schema_v9.sql")),
];

fn version(connection: &Connection) -> i64 {
    connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .unwrap()
}

/// Every table and its columns with their types, NOT NULL flags and defaults.
fn columns(connection: &Connection) -> BTreeMap<String, Vec<String>> {
    let mut tables = BTreeMap::new();
    let mut names = connection
        .prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
        .unwrap();
    let names: Vec<String> = names
        .query_map([], |row| row.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    for name in names {
        let mut info = connection
            .prepare(&format!(
                "SELECT name, type, \"notnull\", dflt_value, pk FROM pragma_table_info('{name}')"
            ))
            .unwrap();
        let mut found: Vec<String> = info
            .query_map([], |row| {
                Ok(format!(
                    "{}:{}:{}:{:?}:{}",
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, i64>(2)?,
                    row.get::<_, Option<String>>(3)?,
                    row.get::<_, i64>(4)?
                ))
            })
            .unwrap()
            .map(Result::unwrap)
            .collect();
        found.sort();
        tables.insert(name, found);
    }
    tables
}

fn fresh() -> Connection {
    let directory = tempdir("fresh");
    create(&directory.join("runtime.db")).unwrap()
}

fn tempdir(name: &str) -> std::path::PathBuf {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!("hr-schema-{name}-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    std::fs::create_dir_all(&path).unwrap();
    path
}

fn insert_dispatch(connection: &Connection) {
    connection
        .execute_batch(
            "INSERT INTO batch (id, state, body_json) VALUES ('b', 'active', '{}');
             INSERT INTO dispatch (id, batch_id, state, body_json) VALUES ('d', 'b', 'working', '{}');
             INSERT INTO dispatch_status (id, state, body_json) VALUES ('d', 'working', '{}');",
        )
        .unwrap();
}

fn is_check_violation(error: &rusqlite::Error) -> bool {
    matches!(
        error,
        rusqlite::Error::SqliteFailure(failure, _)
            if failure.extended_code == rusqlite::ffi::SQLITE_CONSTRAINT_CHECK
    )
}

#[test]
fn a_new_store_has_the_schema_version_ten_and_its_generation_row() {
    let connection = fresh();

    assert_eq!(SCHEMA_VERSION, 10);
    assert_eq!(version(&connection), 10);
    assert_eq!(
        indexes(&connection, "saga_steps"),
        ["saga_steps_contour_state", "saga_steps_saga_seq"]
    );
    let generation: i64 = connection
        .query_row("SELECT revision FROM generation WHERE id = 1", [], |row| {
            row.get(0)
        })
        .unwrap();
    assert_eq!(generation, 1);
}

/// The named indexes of one table (the implicit primary-key indexes are not named by the schema).
fn indexes(connection: &Connection, table: &str) -> Vec<String> {
    let mut statement = connection
        .prepare(&format!(
            "SELECT name FROM pragma_index_list('{table}') ORDER BY name"
        ))
        .unwrap();
    statement
        .query_map([], |row| row.get(0))
        .unwrap()
        .map(Result::unwrap)
        .filter(|name: &String| !name.starts_with("sqlite_autoindex_"))
        .collect()
}

#[test]
fn a_new_store_indexes_the_batch_of_a_dispatch() {
    let connection = fresh();

    assert_eq!(indexes(&connection, "dispatch"), ["dispatch_batch_id"]);
}

#[test]
fn a_new_store_indexes_the_collection_of_a_record() {
    let connection = fresh();

    assert_eq!(indexes(&connection, "record"), ["record_collection"]);
}

#[test]
fn the_owner_columns_of_the_qa_lane_are_all_set_or_all_null() {
    let connection = fresh();
    for broken in [
        "INSERT INTO qa_lane (id, body_json, owner_id) VALUES (1, '{}', 'd')",
        "INSERT INTO qa_lane (id, body_json, owner_kind, owner_id, acquired_at, expires_at)
         VALUES (1, '{}', 'dispatch', 'd', 't', 't')",
        "INSERT INTO qa_lane (id, body_json, host, pid, start_time) VALUES (1, '{}', 'h', 1, 's')",
        "INSERT INTO qa_lane (id, body_json, owner_kind, owner_id, acquired_at, expires_at,
                              heartbeat_at, host, pid)
         VALUES (1, '{}', 'dispatch', 'd', 't', 't', 't', 'h', 1)",
    ] {
        let error = connection.execute(broken, []).unwrap_err();
        assert!(is_check_violation(&error), "{broken}: {error}");
    }
    connection
        .execute(
            "INSERT INTO qa_lane (id, body_json, owner_kind, owner_id, acquired_at, expires_at,
                                  heartbeat_at, host, pid, start_time)
             VALUES (1, '{}', 'dispatch', 'd', 't', 't', 't', 'h', 1, 's')",
            [],
        )
        .unwrap();
}

#[test]
fn the_rows_a_command_changes_carry_a_revision_that_starts_at_one() {
    let connection = fresh();
    insert_dispatch(&connection);
    connection
        .execute_batch(
            "INSERT INTO qa_queue (id, body_json) VALUES ('q', '{}');
             INSERT INTO record (path, collection, body_json) VALUES ('qa-lane/x.json', 'qa-lane', '{}');",
        )
        .unwrap();

    for (table, key) in [
        ("batch", "id"),
        ("dispatch", "id"),
        ("dispatch_status", "id"),
        ("qa_queue", "id"),
        ("record", "path"),
    ] {
        let revision: i64 = connection
            .query_row(
                &format!("SELECT revision FROM {table} LIMIT 1"),
                [],
                |row| row.get(0),
            )
            .unwrap_or_else(|err| panic!("{table}.{key}: {err}"));
        assert_eq!(revision, 1, "{table}");
    }
}

#[test]
fn a_terminal_dispatch_state_while_the_execution_may_run_is_refused() {
    let connection = fresh();
    insert_dispatch(&connection);
    for execution in ["unknown", "launching", "running"] {
        connection
            .execute(
                "UPDATE dispatch_status SET execution_state = ?1, state = 'working' WHERE id = 'd'",
                [execution],
            )
            .unwrap();
        for terminal in ["reported", "failed", "blocked", "cancelled", "abandoned"] {
            let error = connection
                .execute(
                    "UPDATE dispatch_status SET state = ?1 WHERE id = 'd'",
                    [terminal],
                )
                .unwrap_err();
            assert!(
                is_check_violation(&error),
                "{execution} {terminal}: {error}"
            );
        }
    }
}

#[test]
fn a_terminal_state_is_allowed_once_the_execution_has_ended_and_a_live_state_always() {
    let connection = fresh();
    insert_dispatch(&connection);
    for ended in ["exited", "lost", "stopping"] {
        connection
            .execute(
                "UPDATE dispatch_status SET execution_state = ?1, state = 'reported' WHERE id = 'd'",
                [ended],
            )
            .unwrap();
    }
    connection
        .execute(
            "UPDATE dispatch_status SET execution_state = NULL, state = 'reported' WHERE id = 'd'",
            [],
        )
        .unwrap();
    connection
        .execute(
            "UPDATE dispatch_status SET execution_state = 'running', state = 'working' WHERE id = 'd'",
            [],
        )
        .unwrap();
}

#[test]
fn an_execution_state_outside_the_vocabulary_is_refused() {
    let connection = fresh();
    insert_dispatch(&connection);

    let error = connection
        .execute(
            "UPDATE dispatch_status SET execution_state = 'Running' WHERE id = 'd'",
            [],
        )
        .unwrap_err();

    assert!(is_check_violation(&error), "{error}");
}

#[test]
fn an_operation_state_outside_the_vocabulary_is_refused() {
    let connection = fresh();
    for accepted in ["intent", "committed", "failed"] {
        connection
            .execute(
                "INSERT INTO operations (operation_id, operation, request_digest, state, created_at)
                 VALUES (?1, 'state.write', 'd', ?1, 't')",
                [accepted],
            )
            .unwrap();
    }

    let error = connection
        .execute(
            "INSERT INTO operations (operation_id, operation, request_digest, state, created_at)
             VALUES ('x', 'state.write', 'd', 'done', 't')",
            [],
        )
        .unwrap_err();

    assert!(is_check_violation(&error), "{error}");
}

#[test]
fn the_audit_checkpoint_is_one_row() {
    let connection = fresh();
    connection
        .execute(
            "INSERT INTO audit_checkpoint (id, seq, chain_sha256) VALUES (1, 1, 'c')",
            [],
        )
        .unwrap();

    let error = connection
        .execute(
            "INSERT INTO audit_checkpoint (id, seq, chain_sha256) VALUES (2, 2, 'c')",
            [],
        )
        .unwrap_err();

    assert!(is_check_violation(&error), "{error}");
}

#[test]
fn the_check_lists_of_the_schema_are_the_closed_vocabularies() {
    for state in OperationState::ALL {
        assert!(
            SCHEMA.contains(&format!("'{}'", state.as_str())),
            "{state:?}"
        );
    }
    for state in ExecutionState::ALL {
        assert!(
            SCHEMA.contains(&format!("'{}'", state.as_str())),
            "{state:?}"
        );
    }
}

fn store_of_version_one() -> (Connection, std::path::PathBuf) {
    let path = tempdir("v1").join("runtime.db");
    let connection = Connection::open(&path).unwrap();
    connection
        .execute_batch("PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;")
        .unwrap();
    connection.execute_batch(SCHEMA_V1).unwrap();
    connection.pragma_update(None, "user_version", 1).unwrap();
    connection
        .execute_batch(
            "INSERT INTO batch (id, state, body_json) VALUES ('b', 'active', '{\"a\":1}');
             INSERT INTO dispatch (id, batch_id, state, body_json) VALUES ('d', 'b', 'working', '{}');
             INSERT INTO dispatch_status (id, state, body_json) VALUES ('d', 'working', '{\"s\":1}');
             INSERT INTO qa_queue (id, body_json) VALUES ('q', '{}');
             INSERT INTO record (path, collection, body_json) VALUES ('reports/r.json', 'reports', '{}');",
        )
        .unwrap();
    state::audit::append(
        &connection,
        "2026-10-01T00:00:00+00:00",
        "legacy-import",
        &serde_json::json!({}),
    )
    .unwrap();
    (connection, path)
}

#[test]
fn a_store_of_version_one_is_upgraded_to_the_schema_a_new_store_has() {
    let (mut old, _) = store_of_version_one();

    let changed = upgrade(&mut old).unwrap();

    assert!(changed);
    assert_eq!(version(&old), SCHEMA_VERSION);
    assert_eq!(columns(&old), columns(&fresh()));
}

#[test]
fn the_upgrade_keeps_every_row_and_appends_one_audit_record() {
    let (mut old, _) = store_of_version_one();

    upgrade(&mut old).unwrap();

    let body: String = old
        .query_row(
            "SELECT body_json FROM dispatch_status WHERE id = 'd'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(body, "{\"s\":1}");
    let revision: i64 = old
        .query_row(
            "SELECT revision FROM record WHERE path = 'reports/r.json'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(revision, 1);
    let last: (i64, String, String) = old
        .query_row(
            "SELECT seq, action, details_json FROM audit ORDER BY seq DESC LIMIT 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .unwrap();
    assert_eq!(last.0, 2);
    assert_eq!(last.1, "schema-migrate");
    assert_eq!(
        serde_json::from_str::<serde_json::Value>(&last.2).unwrap(),
        serde_json::json!({"from": 1, "to": SCHEMA_VERSION})
    );
}

/// A store of version 2, with a held QA lease when `lease` names its body.
fn store_of_version_two(lease: Option<&str>) -> Connection {
    let path = tempdir("v2").join("runtime.db");
    let connection = Connection::open(&path).unwrap();
    connection
        .execute_batch("PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;")
        .unwrap();
    connection.execute_batch(SCHEMA_V2).unwrap();
    connection.pragma_update(None, "user_version", 2).unwrap();
    insert_dispatch(&connection);
    if let Some(body) = lease {
        connection
            .execute(
                "INSERT INTO qa_lane (id, revision, fencing_token, body_json) VALUES (1, 3, 0, ?1)",
                [body],
            )
            .unwrap();
    }
    state::audit::append(
        &connection,
        "2026-10-01T00:00:00+00:00",
        "legacy-import",
        &serde_json::json!({}),
    )
    .unwrap();
    connection
}

/// A store built from the schema text of `version`, with one dispatch, one record and one audit
/// record.
fn store_of_version(version: i64, schema: &str) -> Connection {
    let path = tempdir(&format!("v{version}")).join("runtime.db");
    let connection = Connection::open(&path).unwrap();
    connection
        .execute_batch("PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;")
        .unwrap();
    connection.execute_batch(schema).unwrap();
    connection
        .pragma_update(None, "user_version", version)
        .unwrap();
    insert_dispatch(&connection);
    connection
        .execute(
            "INSERT INTO record (path, collection, body_json) VALUES ('reports/r.json', 'reports', '{}')",
            [],
        )
        .unwrap();
    state::audit::append(
        &connection,
        "2026-10-01T00:00:00+00:00",
        "legacy-import",
        &serde_json::json!({}),
    )
    .unwrap();
    connection
}

#[test]
fn a_store_of_every_older_version_is_upgraded_to_the_schema_a_new_store_has() {
    for (from, schema) in OLDER_SCHEMAS {
        let mut old = store_of_version(from, schema);

        assert!(upgrade(&mut old).unwrap(), "v{from}");

        assert_eq!(version(&old), SCHEMA_VERSION, "v{from}");
        assert_eq!(columns(&old), columns(&fresh()), "v{from}");
        assert_eq!(indexes(&old, "dispatch"), ["dispatch_batch_id"], "v{from}");
        assert_eq!(indexes(&old, "record"), ["record_collection"], "v{from}");
        assert_eq!(
            indexes(&old, "saga_steps"),
            ["saga_steps_contour_state", "saga_steps_saga_seq"],
            "v{from}"
        );
        let migrations: Vec<String> = old
            .prepare("SELECT details_json FROM audit WHERE action = 'schema-migrate'")
            .unwrap()
            .query_map([], |row| row.get(0))
            .unwrap()
            .map(Result::unwrap)
            .collect();
        assert_eq!(migrations.len(), 1, "v{from}");
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&migrations[0]).unwrap(),
            serde_json::json!({"from": from, "to": SCHEMA_VERSION}),
            "v{from}"
        );
        let body: String = old
            .query_row("SELECT body_json FROM dispatch WHERE id = 'd'", [], |row| {
                row.get(0)
            })
            .unwrap();
        assert_eq!(body, "{}", "v{from}");
    }
}

#[test]
fn a_store_of_version_two_is_upgraded_to_the_schema_a_new_store_has() {
    let mut old = store_of_version_two(None);

    assert!(upgrade(&mut old).unwrap());

    assert_eq!(version(&old), SCHEMA_VERSION);
    assert_eq!(columns(&old), columns(&fresh()));
    let generation: i64 = old
        .query_row("SELECT revision FROM generation WHERE id = 1", [], |row| {
            row.get(0)
        })
        .unwrap();
    assert_eq!(generation, 1);
    let (action, details): (String, String) = old
        .query_row(
            "SELECT action, details_json FROM audit ORDER BY seq DESC LIMIT 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .unwrap();
    assert_eq!(action, "schema-migrate");
    assert_eq!(
        serde_json::from_str::<serde_json::Value>(&details).unwrap(),
        serde_json::json!({"from": 2, "to": SCHEMA_VERSION})
    );
}

#[test]
fn a_lease_of_version_two_keeps_its_body_owner_and_expiry_and_has_no_identity() {
    let body = r#"{"acquired_at":"2026-10-01T00:00:00+00:00","dispatch_id":"d","expires_at":"2026-10-01T00:30:00+00:00","host":"h","pid":7}"#;
    let mut old = store_of_version_two(Some(body));

    upgrade(&mut old).unwrap();

    type Lane = (
        i64,
        String,
        String,
        String,
        String,
        String,
        String,
        Option<i64>,
    );
    let lane: Lane = old
        .query_row(
            "SELECT revision, body_json, owner_kind, owner_id, acquired_at, expires_at,
                    heartbeat_at, pid
             FROM qa_lane WHERE id = 1",
            [],
            |row| {
                Ok((
                    row.get(0)?,
                    row.get(1)?,
                    row.get(2)?,
                    row.get(3)?,
                    row.get(4)?,
                    row.get(5)?,
                    row.get(6)?,
                    row.get(7)?,
                ))
            },
        )
        .unwrap();
    assert_eq!(
        lane,
        (
            3,
            body.to_owned(),
            "dispatch".to_owned(),
            "d".to_owned(),
            "2026-10-01T00:00:00+00:00".to_owned(),
            "2026-10-01T00:30:00+00:00".to_owned(),
            "2026-10-01T00:00:00+00:00".to_owned(),
            None,
        )
    );
}

#[test]
fn a_store_that_is_current_is_left_alone() {
    let mut current = fresh();

    assert!(!upgrade(&mut current).unwrap());

    let records: i64 = current
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .unwrap();
    assert_eq!(records, 0);
}

#[test]
fn a_store_of_a_newer_version_is_refused_without_a_write() {
    let (mut newer, path) = store_of_version_one();
    newer
        .pragma_update(None, "user_version", SCHEMA_VERSION + 1)
        .unwrap();
    let before = std::fs::read(&path).unwrap();

    let error = upgrade(&mut newer).unwrap_err();

    assert_eq!(error.exit_code(), 2);
    assert_eq!(error.code(), contracts::ErrorCode::ProtocolUnsupported);
    assert_eq!(version(&newer), SCHEMA_VERSION + 1);
    let records: i64 = newer
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .unwrap();
    assert_eq!(records, 1);
    assert_eq!(std::fs::read(&path).unwrap(), before);
}

/// The migrations recorded by the audit chain of `connection`.
fn migrations(connection: &Connection) -> Vec<serde_json::Value> {
    connection
        .prepare("SELECT details_json FROM audit WHERE action = 'schema-migrate' ORDER BY seq")
        .unwrap()
        .query_map([], |row| row.get::<_, String>(0))
        .unwrap()
        .map(|details| serde_json::from_str(&details.unwrap()).unwrap())
        .collect()
}

fn has_column(connection: &Connection, table: &str, column: &str) -> bool {
    columns(connection)[table]
        .iter()
        .any(|found| found.starts_with(&format!("{column}:")))
}

#[test]
fn a_failed_upgrade_of_version_eight_leaves_the_store_unchanged_and_a_retry_reaches_nine_once() {
    let mut old = store_of_version(8, include_str!("fixtures/schema_v8.sql"));
    // A column the second statement of the upgrade adds already exists, so that statement fails.
    old.execute_batch("ALTER TABLE batch ADD COLUMN bugfix_stage TEXT")
        .unwrap();

    upgrade(&mut old).unwrap_err();

    assert_eq!(version(&old), 8);
    assert!(!has_column(&old, "batch", "kind"));
    assert!(migrations(&old).is_empty());

    old.execute_batch("ALTER TABLE batch DROP COLUMN bugfix_stage")
        .unwrap();
    assert!(upgrade(&mut old).unwrap());

    assert_eq!(version(&old), SCHEMA_VERSION);
    assert_eq!(columns(&old), columns(&fresh()));
    assert_eq!(
        migrations(&old),
        [serde_json::json!({"from": 8, "to": SCHEMA_VERSION})]
    );
    assert!(!upgrade(&mut old).unwrap());
    assert_eq!(migrations(&old).len(), 1);
}

#[test]
fn the_bugfix_columns_of_a_batch_hold_only_the_closed_vocabularies_together() {
    let connection = fresh();
    for broken in [
        "INSERT INTO batch (id, state, body_json, kind, bugfix_stage) VALUES ('b', 'active', '{}', 'other', 'diagnose')",
        "INSERT INTO batch (id, state, body_json, kind, bugfix_stage) VALUES ('b', 'active', '{}', 'bugfix', 'nope')",
        "INSERT INTO batch (id, state, body_json, kind) VALUES ('b', 'active', '{}', 'bugfix')",
        "INSERT INTO batch (id, state, body_json, bugfix_stage) VALUES ('b', 'active', '{}', 'diagnose')",
    ] {
        let error = connection.execute(broken, []).unwrap_err();
        assert!(is_check_violation(&error), "{broken}: {error}");
    }
    for (n, stage) in state::vocabulary::BUGFIX_STAGES.iter().enumerate() {
        connection
            .execute(
                "INSERT INTO batch (id, state, body_json, kind, bugfix_stage) VALUES (?1, 'active', '{}', 'bugfix', ?2)",
                rusqlite::params![format!("b{n}"), stage],
            )
            .unwrap();
    }
    connection
        .execute(
            "INSERT INTO batch (id, state, body_json) VALUES ('plain', 'active', '{}')",
            [],
        )
        .unwrap();
    // A resolver batch shares `kind` and has no bugfix stage.
    connection
        .execute(
            "INSERT INTO batch (id, state, body_json, kind) VALUES ('resolver', 'active', '{}', 'resolver')",
            [],
        )
        .unwrap();
}

#[test]
fn saga_steps_enforces_checks_and_post_pivot_rollback_triggers() {
    let connection = fresh();
    let bad_contour = connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s1', 'sg', 'unknown', 'x', 'reversible', 'k1', 'pending', 't', 't')",
            [],
        )
        .unwrap_err();
    assert!(is_check_violation(&bad_contour), "{bad_contour}");

    let pivot_comp = connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s2', 'sg', 'ticket_batch', 'push', 'pivot', 'k2', 'compensating', 't', 't')",
            [],
        )
        .unwrap_err();
    assert!(
        is_check_violation(&pivot_comp)
            || pivot_comp
                .to_string()
                .contains("rollback after a completed pivot"),
        "{pivot_comp}"
    );

    let completed_no_ts = connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s3', 'sg', 'ticket_batch', 'plan', 'reversible', 'k3', 'completed', 't', 't')",
            [],
        )
        .unwrap_err();
    assert!(is_check_violation(&completed_no_ts), "{completed_no_ts}");

    let compensated_no_ts = connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s4', 'sg', 'ticket_batch', 'worktree', 'compensatable', 'k4', 'compensated', 't', 't')",
            [],
        )
        .unwrap_err();
    assert!(
        is_check_violation(&compensated_no_ts),
        "{compensated_no_ts}"
    );

    connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at, completed_at)
             VALUES ('s-wt', 'sg', 'ticket_batch', 'worktree', 'compensatable', 'k-wt', 'completed', 't', 't', 't')",
            [],
        )
        .unwrap();
    connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at, completed_at)
             VALUES ('s-push', 'sg', 'ticket_batch', 'push', 'pivot', 'k-push', 'completed', 't', 't', 't')",
            [],
        )
        .unwrap();

    // Post-pivot UPDATE to compensating is blocked by trigger.
    let post_pivot_update = connection
        .execute(
            "UPDATE saga_steps SET state = 'compensating', updated_at = 't2' WHERE step_id = 's-wt'",
            [],
        )
        .unwrap_err();
    assert!(
        post_pivot_update.to_string().contains("post_pivot")
            || post_pivot_update
                .to_string()
                .contains("rollback after a completed pivot"),
        "{post_pivot_update}"
    );

    // Post-pivot INSERT directly into compensating is blocked by trigger.
    let post_pivot_insert = connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s-impl', 'sg', 'ticket_batch', 'implement', 'compensatable', 'k-impl', 'compensating', 't', 't')",
            [],
        )
        .unwrap_err();
    assert!(
        post_pivot_insert
            .to_string()
            .contains("rollback after a completed pivot"),
        "{post_pivot_insert}"
    );

    // Terminal state (`skipped`) cannot change again.
    connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s-skip', 'sg2', 'ticket_batch', 'plan', 'reversible', 'k-skip', 'skipped', 't', 't')",
            [],
        )
        .unwrap();
    let terminal_err = connection
        .execute(
            "UPDATE saga_steps SET updated_at = 't2' WHERE step_id = 's-skip'",
            [],
        )
        .unwrap_err();
    assert!(
        terminal_err.to_string().contains("terminal"),
        "{terminal_err}"
    );
    let terminal_state_err = connection
        .execute(
            "UPDATE saga_steps SET state = 'running', updated_at = 't2' WHERE step_id = 's-skip'",
            [],
        )
        .unwrap_err();
    assert!(
        terminal_state_err.to_string().contains("terminal")
            || terminal_state_err
                .to_string()
                .contains("does not allow this transition"),
        "{terminal_state_err}"
    );

    // Invalid state transition (`pending` -> `compensated`) is blocked.
    connection
        .execute(
            "INSERT INTO saga_steps (step_id, saga_id, contour, step_name, step_kind, idempotency_key, state, created_at, updated_at)
             VALUES ('s-pend', 'sg2', 'ticket_batch', 'worktree', 'compensatable', 'k-pend', 'pending', 't', 't')",
            [],
        )
        .unwrap();
    let invalid_tx = connection
        .execute(
            "UPDATE saga_steps SET state = 'compensated', compensated_at = 't2', updated_at = 't2' WHERE step_id = 's-pend'",
            [],
        )
        .unwrap_err();
    assert!(
        invalid_tx
            .to_string()
            .contains("does not allow this transition"),
        "{invalid_tx}"
    );
}
