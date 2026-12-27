//! The verification of the store: what `state.validate` of the IPC answers and `coordinator.py
//! ledger validate [--full]` shows (ADR 0020, section 4).
//!
//! An ordinary check verifies the audit records after the checkpoint, as every command does. The
//! full check starts from nothing: it recomputes the whole audit chain from its genesis and
//! compares it with the import anchor, checks the human approval of the cutover that the anchor
//! names against `AUTHORITY.json`, recomputes the manifest of the legacy audit from its rows,
//! checks every legacy audit record and generation byte against its hash, runs SQLite's own
//! integrity and foreign-key checks, and compares every row that a command wrote with the last
//! audit record of its path. It detects a deleted, an inserted and a reordered record, and a row
//! that changed outside the runtime. It never uses the checkpoint, and a failure writes nothing.
//! A success rebuilds the checkpoint in a short transaction, so a deleted or damaged checkpoint
//! is no error.

use std::collections::BTreeMap;
use std::path::Path;
use std::time::Duration;

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use rusqlite::{Connection, OptionalExtension};
use serde_json::{Value, json};

use crate::approval::{self, Approval};
use crate::audit::{self, Broken, Verified};
use crate::authority::{Authority, Epoch, STORE_NAME, epoch};
use crate::canonical::sha256_hex;
use crate::closed_batch::{LiveDispatch, Scope, live_dispatches};
use crate::import::manifest_of;
use crate::open::{Access, BUSY, store_open};
use crate::write::row_sha;

fn broken(check: &'static str, detail: impl Into<String>) -> Broken {
    Broken::new(None, check, detail)
}

fn not_attached(reason: &str) -> ErrorBody {
    ErrorBody::new(
        ErrorCode::NotFound,
        FailureDomain::Policy,
        false,
        format!("the runtime store is not the authority of this repository: {reason}"),
        "run `harness-runtime migrate --repo <repo>`, or use the installation that matches the state",
    )
}

fn meta(connection: &Connection, key: &str) -> Result<Option<String>, Broken> {
    Ok(connection
        .query_row(
            "SELECT value FROM store_meta WHERE key = ?1",
            [key],
            |row| row.get(0),
        )
        .optional()?)
}

/// The `legacy-import` record that anchors the chain: its details.
pub(crate) fn anchor_details(connection: &Connection) -> Result<Value, Broken> {
    let text: Option<String> = connection
        .query_row(
            "SELECT details_json FROM audit WHERE seq = 1 AND action = 'legacy-import'",
            [],
            |row| row.get(0),
        )
        .optional()?;
    text.and_then(|text| serde_json::from_str(&text).ok())
        .ok_or_else(|| {
            broken(
                "audit_anchor",
                "the chain has no legacy-import record at seq 1",
            )
        })
}

fn check_manifest(connection: &Connection, authority: &Authority) -> Result<(), Broken> {
    let anchor = anchor_details(connection)?;
    let anchored = anchor["manifest_sha256"].as_str().unwrap_or_default();
    let stored = meta(connection, "manifest_sha256")?.unwrap_or_default();
    if anchored != stored || anchored != authority.manifest_sha256 {
        return Err(broken(
            "import_anchor",
            "the manifest of the legacy-import record, of store_meta and of AUTHORITY.json differ",
        ));
    }
    let mut statement =
        connection.prepare("SELECT path, sha256 FROM import_manifest ORDER BY path")?;
    let entries: Vec<(String, String)> = statement
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?
        .collect::<Result<_, _>>()?;
    if manifest_of(&entries).1 != anchored {
        return Err(broken(
            "import_manifest",
            "the rows of import_manifest are not the manifest the import anchored",
        ));
    }
    Ok(())
}

/// The anchor names the human approval of the cutover, and `AUTHORITY.json` names the same one.
fn check_approval(connection: &Connection, authority: &Authority) -> Result<(), Broken> {
    let anchor = anchor_details(connection)?;
    let text = |key: &str| anchor[key].as_str().unwrap_or_default().to_owned();
    let anchored = Approval {
        approved_by: text("approved_by"),
        approved_at: text("approved_at"),
        reason: text("reason"),
    };
    if approval::check(&anchored, "migration").is_err() {
        return Err(broken(
            "import_approval",
            "the legacy-import record names no human approval",
        ));
    }
    if anchored != authority.approval {
        return Err(broken(
            "import_approval",
            "the approval of the legacy-import record and of AUTHORITY.json differ",
        ));
    }
    Ok(())
}

fn check_legacy(connection: &Connection) -> Result<(), Broken> {
    let mut manifest: BTreeMap<String, String> = BTreeMap::new();
    let mut statement = connection.prepare("SELECT path, sha256 FROM import_manifest")?;
    for row in statement.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))? {
        let (path, sha256) = row?;
        manifest.insert(path, sha256);
    }
    let mut statement = connection.prepare("SELECT path, bytes, sha256 FROM legacy_audit")?;
    let mut rows = statement.query([])?;
    let mut seen = 0;
    while let Some(row) = rows.next()? {
        let path: String = row.get(0)?;
        let bytes: Vec<u8> = row.get(1)?;
        let column: String = row.get(2)?;
        let actual = sha256_hex(&bytes);
        if actual != column || manifest.get(&path) != Some(&actual) {
            return Err(broken(
                "legacy_audit",
                format!("the legacy audit record {path} is not the one the import stored"),
            ));
        }
        seen += 1;
    }
    if seen != manifest.len() {
        return Err(broken(
            "legacy_audit",
            "legacy_audit and import_manifest hold different records",
        ));
    }
    let mut statement =
        connection.prepare("SELECT generation, path, bytes, sha256 FROM legacy_generation")?;
    let mut rows = statement.query([])?;
    while let Some(row) = rows.next()? {
        let (generation, path): (String, String) = (row.get(0)?, row.get(1)?);
        let bytes: Vec<u8> = row.get(2)?;
        let column: String = row.get(3)?;
        if sha256_hex(&bytes) != column {
            return Err(broken(
                "legacy_generation",
                format!(
                    "the file {path} of the generation {generation} is not the one the import stored"
                ),
            ));
        }
    }
    Ok(())
}

fn check_sqlite(connection: &Connection) -> Result<(), Broken> {
    let mut statement = connection.prepare("PRAGMA integrity_check")?;
    let answers: Vec<String> = statement
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    if answers != ["ok"] {
        return Err(broken(
            "integrity_check",
            answers.into_iter().take(3).collect::<Vec<_>>().join("; "),
        ));
    }
    let mut statement = connection.prepare("PRAGMA foreign_key_check")?;
    let mut rows = statement.query([])?;
    if let Some(row) = rows.next()? {
        let table: String = row.get(0)?;
        return Err(broken(
            "foreign_key_check",
            format!("a row of {table} names a row that does not exist"),
        ));
    }
    Ok(())
}

/// The path, the hash before and the hash after of an audit record that names a row.
struct Touch {
    seq: i64,
    action: String,
    path: String,
    before: Option<String>,
    after: Option<String>,
}

fn touches(connection: &Connection) -> Result<Vec<Touch>, Broken> {
    let anchor = anchor_details(connection)?;
    let generation = anchor["generation"].as_str().ok_or_else(|| {
        broken(
            "audit_anchor",
            "the legacy-import record names no selected generation",
        )
    })?;
    let import_prefix = format!("generations/{generation}/");
    let mut statement = connection
        .prepare("SELECT seq, action, details_json FROM audit WHERE seq > 1 ORDER BY seq")?;
    let mut rows = statement.query([])?;
    let mut found = Vec::new();
    while let Some(row) = rows.next()? {
        let seq: i64 = row.get(0)?;
        let action: String = row.get(1)?;
        let details: Value = serde_json::from_str(&row.get::<_, String>(2)?).unwrap_or(Value::Null);
        let Some(path) = details["path"].as_str() else {
            continue;
        };
        // Migration records keep their original state-root paths. Later writes address the
        // selected generation's live projection; both records must track the same row.
        let path = if action == "migration-repair" {
            path.strip_prefix(&import_prefix)
                .filter(|path| !path.is_empty())
                .ok_or_else(|| {
                    Broken::new(
                        Some(seq),
                        "migration_repair",
                        "the repair path is outside the imported generation",
                    )
                })?
        } else {
            path
        };
        let text = |key: &str| details[key].as_str().map(str::to_owned);
        let (before, after) = match action.as_str() {
            "migration-repair" => (text("before_sha256"), text("after_sha256")),
            "transition" => (text("before_sha256"), text("sha256")),
            "deletion" => (text("sha256"), None),
            _ => (None, text("sha256")),
        };
        found.push(Touch {
            seq,
            action,
            path: path.to_owned(),
            before,
            after,
        });
    }
    Ok(found)
}

/// Every row a command wrote is what its last audit record says, and the records of one path link:
/// each transition starts from the hash the record before it ended with.
fn check_rows(connection: &Connection) -> Result<(), Broken> {
    let mut last: BTreeMap<String, (i64, Option<String>)> = BTreeMap::new();
    for touch in touches(connection)? {
        if let Some((previous_seq, previous)) = last.get(&touch.path) {
            let expected = match touch.action.as_str() {
                "migration-repair" | "transition" | "deletion" => touch.before.as_ref(),
                _ => None,
            };
            if let Some(expected) = expected
                && previous.as_ref() != Some(expected)
            {
                return Err(Broken::new(
                    Some(touch.seq),
                    "audit_link",
                    format!(
                        "{} does not continue the record {previous_seq} of {}",
                        touch.action, touch.path
                    ),
                ));
            }
        }
        last.insert(touch.path, (touch.seq, touch.after));
    }
    for (path, (seq, expected)) in last {
        let actual = row_sha(connection, &path)
            .map_err(|error| Broken::new(Some(seq), "row", format!("{path}: {}", error.message)))?;
        if actual != expected {
            return Err(Broken::new(
                Some(seq),
                "row",
                format!(
                    "{path} is not what its last audit record says: expected {}, found {}",
                    expected.as_deref().unwrap_or("no row"),
                    actual.as_deref().unwrap_or("no row")
                ),
            ));
        }
    }
    Ok(())
}

/// Verify everything except approval, so repair cannot bless damaged evidence.
pub(crate) fn check_content(
    connection: &Connection,
    authority: &Authority,
) -> Result<Verified, Broken> {
    let verified = audit::verify(connection, None)?;
    if verified.last.is_none() {
        return Err(broken("audit_anchor", "the audit chain is empty"));
    }
    check_manifest(connection, authority)?;
    check_legacy(connection)?;
    check_sqlite(connection)?;
    check_rows(connection)?;
    Ok(verified)
}

pub(crate) fn full_check(
    connection: &Connection,
    authority: &Authority,
    state: &Path,
) -> Result<Verified, Broken> {
    let verified = check_content(connection, authority)?;
    let marker = std::fs::read(state.join(crate::authority::AUTHORITY_NAME))
        .ok()
        .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
        .unwrap_or(Value::Null);
    if crate::import_approval::absent(&anchor_details(connection)?)
        && crate::import_approval::absent(&marker)
    {
        return Err(broken(
            "import_approval_missing",
            "this pre-#826 store has no import approval",
        ));
    }
    check_approval(connection, authority)?;
    Ok(verified)
}

/// Rebuild the checkpoint after a check that passed. A busy or failing store leaves it as it
/// is: the check itself succeeded, and the next write moves the checkpoint anyway.
fn rebuild_checkpoint(state: &Path, last: &(i64, String)) {
    let Ok(connection) = store_open(
        &state.join(STORE_NAME),
        Access::Raw,
        Some(Duration::from_millis(500)),
    ) else {
        return;
    };
    // Only a store of the current schema gets the checkpoint: an older one is upgraded by the next
    // write, and a newer one belongs to a newer runtime, which this one never writes.
    let version: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .unwrap_or(0);
    if version != crate::schema::SCHEMA_VERSION {
        return;
    }
    let _ = audit::move_checkpoint(&connection, last.0, &last.1);
}

/// Verify the store of `state`: the whole chain and everything it anchors when `full`, else the
/// records after the checkpoint.
///
/// # Errors
/// `not_found` when the store is not the authority; `invariant_violation` naming the first check
/// that failed; `store_busy` when another process holds a lock past the limit, and `internal`
/// when the store cannot be read for another reason (see [`Broken::to_error`]).
pub fn validate(state: &Path, full: bool) -> Result<Value, ErrorBody> {
    let authority = match epoch(state) {
        Epoch::Store(authority) => authority,
        Epoch::FileLedger => {
            return Err(not_attached(
                "the file ledger is the authority of this repository",
            ));
        }
        Epoch::Inconsistent(reason) => return Err(not_attached(&reason)),
    };
    // SQLite's own integrity check does not look at the CHECK constraints through a connection
    // that was opened read-only, so the file is opened for writing and `query_only` keeps the
    // check from changing anything.
    let connection = store_open(&state.join(STORE_NAME), Access::Raw, Some(BUSY))
        .map_err(|err| Broken::from(err).to_error())?;
    connection
        .execute_batch("PRAGMA query_only = ON;")
        .map_err(|err| Broken::from(err).to_error())?;
    let result = (|| -> Result<(Verified, Vec<LiveDispatch>), Broken> {
        connection.execute_batch("BEGIN")?;
        let verified = if full {
            full_check(&connection, &authority, state)
        } else {
            audit::verify_tail(&connection)
        };
        // Invariant I2 (ADR 0048): a closed batch an older runtime left with a live dispatch is
        // reported, not refused; the store stays valid.
        let live = verified
            .is_ok()
            .then(|| live_dispatches(&connection, &Scope::Closed))
            .transpose();
        let _ = connection.execute_batch("COMMIT");
        Ok((verified?, live?.unwrap_or_default()))
    })();
    let (verified, live) = result.map_err(|broken: Broken| broken.to_error())?;
    let warnings: Vec<Value> = live
        .into_iter()
        .map(|item| {
            json!({
                "check": "closed_batch_live_dispatch",
                "batch_id": item.batch_id,
                "batch_state": item.batch_state,
                "dispatch_id": item.dispatch_id,
                "dispatch_status": item.status,
            })
        })
        .collect();
    if let Some(last) = &verified.last {
        rebuild_checkpoint(state, last);
    }
    Ok(json!({
        "valid": true,
        "mode": if full { "full" } else { "incremental" },
        "audit_records": verified.last.as_ref().map_or(0, |(seq, _)| *seq),
        "checked": verified.checked,
        "warnings": warnings,
    }))
}

/// Validate a parsed `.harness/orchestration.json` document against the mirrored contract
/// without touching `policy.rs` (`ledger validate`) or SQLite.
///
/// # Errors
/// Returns `invariant_violation` listing every rejected field and expected type or value.
pub fn validate_orchestration_config(
    value: &Value,
) -> Result<crate::orchestration_config::OrchestrationConfig, ErrorBody> {
    crate::orchestration_config::parse_orchestration_config(value).map_err(|problems| {
        ErrorBody::new(
            ErrorCode::InvariantViolation,
            FailureDomain::Tooling,
            false,
            problems.join("; "),
            "fix the invalid fields in .harness/orchestration.json",
        )
    })
}
