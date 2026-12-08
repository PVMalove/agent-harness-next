//! The purge of one batch marked `deleting` (ADR 0048): every row of the batch goes in one
//! `state.write` request, children before parents. The background loop of the runtime calls
//! [`purge_batch`] for each batch it finds in `deleting`; the store decides whether a row may go.

use std::path::Path;
use std::time::Duration;

use contracts::{ErrorBody, ErrorCode, FailureDomain, PROTOCOL_VERSION, Request};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::{Value, json};

use crate::authority::STORE_NAME;
use crate::executions;
use crate::write::{Written, failure, sqlite, write};

/// The reason every deletion record of a purge names.
pub const PURGE_REASON: &str = "batch purge (ADR 0048)";

/// The ids and revisions that `sql`, with the batch id as its only parameter, selects.
fn rows(
    connection: &Connection,
    sql: &str,
    batch_id: &str,
) -> Result<Vec<(String, i64)>, ErrorBody> {
    let mut statement = sqlite(connection.prepare(sql))?;
    let found = sqlite(statement.query_map([batch_id], |row| Ok((row.get(0)?, row.get(1)?))))?;
    sqlite(found.collect())
}

fn delete(path: String, revision: Option<i64>) -> Value {
    json!({"op": "delete", "path": path, "reason": PURGE_REASON, "expected_revision": revision})
}

/// The batches marked `deleting` in the store of `state`, by id; empty when the runtime store is
/// not the authority of `state` (the file-ledger epoch has nothing to purge). The store is opened
/// read-only, so a pass that finds nothing writes nothing.
///
/// # Errors
/// The store cannot be opened or read.
pub fn deleting_batches(state: &Path) -> Result<Vec<String>, ErrorBody> {
    if crate::read::store_id(state).is_none() {
        return Ok(Vec::new());
    }
    let connection = sqlite(Connection::open_with_flags(
        state.join(STORE_NAME),
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    ))?;
    sqlite(connection.busy_timeout(Duration::from_secs(5)))?;
    let mut statement =
        sqlite(connection.prepare("SELECT id FROM batch WHERE state = 'deleting' ORDER BY id"))?;
    let found = sqlite(statement.query_map([], |row| row.get(0)))?;
    sqlite(found.collect())
}

/// Delete every row of `batch_id` from the store of `state`: its dispatch statuses, its
/// dispatches with their finished executions, its plan and the batch, in one request whose
/// operation id names the revision of the batch.
///
/// # Errors
/// `not_found` when the store holds no such batch; the refusal of the store when the batch is
/// not marked `deleting` or one of its executions may still run; any other `state.write` error.
pub fn purge_batch(state: &Path, batch_id: &str) -> Result<Written, ErrorBody> {
    let connection = executions::connect(state)?;
    let revision: Option<i64> = sqlite(
        connection
            .query_row(
                "SELECT revision FROM batch WHERE id = ?1",
                [batch_id],
                |row| row.get(0),
            )
            .optional(),
    )?;
    let Some(revision) = revision else {
        return Err(failure(
            ErrorCode::NotFound,
            FailureDomain::Tooling,
            false,
            format!("the store has no batch {batch_id}"),
            "list the batches again; a purged batch is gone",
        )
        .with_fact("batch_id", batch_id));
    };
    let statuses = rows(
        &connection,
        "SELECT status.id, status.revision FROM dispatch_status AS status
         JOIN dispatch ON dispatch.id = status.id
         WHERE dispatch.batch_id = ?1 ORDER BY status.id",
        batch_id,
    )?;
    let dispatches = rows(
        &connection,
        "SELECT id, revision FROM dispatch WHERE batch_id = ?1 ORDER BY id",
        batch_id,
    )?;
    let plan = sqlite(
        connection
            .query_row("SELECT 1 FROM plan WHERE id = ?1", [batch_id], |row| {
                row.get::<_, i64>(0)
            })
            .optional(),
    )?;
    drop(connection);
    let mut mutations: Vec<Value> = statuses
        .into_iter()
        .map(|(id, revision)| delete(format!("dispatch-status/{id}.json"), Some(revision)))
        .collect();
    mutations.extend(
        dispatches
            .into_iter()
            .map(|(id, revision)| delete(format!("dispatches/{id}.json"), Some(revision))),
    );
    if plan.is_some() {
        mutations.push(delete(format!("plans/{batch_id}.json"), None));
    }
    mutations.push(delete(format!("batches/{batch_id}.json"), Some(revision)));
    let request = Request {
        protocol_version: PROTOCOL_VERSION,
        operation_id: format!("batch-purge-{batch_id}-{revision}"),
        operation: "state.write".to_owned(),
        request_deadline: u64::MAX,
        batch_id: Some(batch_id.to_owned()),
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: u64::try_from(revision).ok(),
        fencing_token: None,
        payload: Some(json!({"mutations": mutations})),
    };
    write(state, &request)
}
