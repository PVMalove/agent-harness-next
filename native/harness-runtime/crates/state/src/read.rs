//! The read operation of the store: what `state.read` of the IPC answers (ADR 0020, section 3).
//!
//! A read opens the store read-only in one transaction, so it never sees half of a transition, and
//! answers records in the form the legacy file ledger had them: the same path (`batches/<id>.json`)
//! and the same JSON object, so the Python policy layer renders the same text from either epoch.
//! The revision of the answer is the sequence number of the last audit record: it moves with every
//! change of the store. The generation revision of the answer is the one a write expects when its
//! command decided over every batch (`expected_generation_revision`).
//!
//! A request may name a `filter` (`{"batch_id": ...}` and/or `{"dispatch_id": ...}`) beside its
//! collections: the store then selects those rows itself, so a command that reads one batch never
//! reads or validates the records of the other batches. The filter is part of the same read
//! transaction, so a filtered answer comes from the same snapshot as an unfiltered one.
//!
//! A request may also name a `page` (`{"after": <path>, "limit": <n>}`, both optional) beside its
//! collections: the answer then holds the records after `after` in path order, at most `limit` of
//! them and never more than one frame, and `next` names the path to read on from (ADR 0049). A
//! collection larger than one frame, the `audit` of a long history, is read whole in several
//! requests; the readers of one snapshot see one store, and the others compare the revisions.

use std::path::Path;

use rusqlite::{Connection, OptionalExtension};
use serde_json::{Map, Value};

use crate::authority::{Epoch, epoch, epoch_and_reader};
use crate::project::{Spec, spec_of};

/// The largest answer: a frame holds 16 MiB, and the answer keeps room for the envelope.
pub const MAX_ANSWER_BYTES: usize = 15 * 1024 * 1024;
/// The most paths a request may name.
pub const MAX_PATHS: usize = 10_000;

/// What a read can refuse with.
#[derive(Debug, PartialEq, Eq)]
pub enum ReadError {
    /// The runtime store is not the authority of this repository (or its files disagree).
    NotAttached(String),
    /// The request is not valid.
    Malformed(String),
    /// The store moved on since the revision the request expected.
    RevisionConflict { expected: u64, actual: u64 },
    /// The answer would not fit one frame.
    TooLarge,
    /// The audit chain after the checkpoint failed its verification.
    Broken(crate::audit::Broken),
    /// The store could not be read; `busy` says the reason is a lock another process holds.
    Store { message: String, busy: bool },
    /// The snapshot the request names is closed or expired, or no other snapshot may be opened
    /// (`reason` is `snapshot_expired` or `snapshot_limit`); a new snapshot answers.
    Snapshot {
        reason: &'static str,
        detail: String,
    },
}

impl From<rusqlite::Error> for ReadError {
    fn from(err: rusqlite::Error) -> Self {
        Self::Store {
            message: err.to_string(),
            busy: crate::store_error::is_busy(&err),
        }
    }
}

/// The records of one answer.
#[derive(Debug)]
pub struct Answer {
    pub revision: u64,
    /// The revision of the `generation` row in the same snapshot.
    pub generation_revision: u64,
    /// Legacy path (relative to the generation) to record.
    pub records: Map<String, Value>,
    /// The `revision` of every row that has one, by the same path: the value a write expects.
    pub revisions: Map<String, Value>,
    /// The snapshot the answer came from, when the request opened or named one.
    pub snapshot: Option<String>,
    /// Whether the request named a `page`: the answer then holds one page of its collections.
    pub paged: bool,
    /// The path the next page reads on from, when records remain after this page.
    pub next: Option<String>,
}

/// One read transaction of the store: a read-only connection inside `BEGIN`, after its first
/// `SELECT`, so every answer from it sees the store as it was at that moment (WAL), and no writer
/// waits for it.
pub struct Snapshot {
    connection: Connection,
    pub revision: u64,
    pub generation_revision: u64,
    selected: String,
}

impl std::fmt::Debug for Snapshot {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Snapshot")
            .field("revision", &self.revision)
            .field("generation_revision", &self.generation_revision)
            .finish_non_exhaustive()
    }
}

/// What a request asks a read for: collections, paths and the filter of a collection read, checked.
pub struct Wanted {
    collections: Vec<String>,
    paths: Vec<String>,
    filter: Option<Filter>,
    page: Option<Page>,
}

/// One page of a collection read: the records after `after` in path order, at most `limit` of
/// them and never more than fit one frame.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Page {
    pub after: Option<String>,
    pub limit: Option<usize>,
}

/// The store-side filter of one read: the batch and/or the dispatch a command asks for. Both
/// fields are ANDed, so the answer holds only the records that belong to that batch and dispatch.
/// The filter is only defined for the collections that carry those keys, and it never widens a
/// read.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Filter {
    pub batch_id: Option<String>,
    pub dispatch_id: Option<String>,
}

/// The collections a filter applies to: the records that name their batch or are keyed by it.
pub const FILTERED_COLLECTIONS: [&str; 4] = ["batches", "plans", "dispatches", "dispatch-status"];

/// The `store_id` of the store when it is the authority of the state directory.
pub fn store_id(state: &Path) -> Option<String> {
    match epoch(state) {
        Epoch::Store(authority) => Some(authority.store_id),
        Epoch::FileLedger | Epoch::Inconsistent(_) => None,
    }
}

fn names(payload: &Value, key: &str) -> Result<Vec<String>, ReadError> {
    match payload.get(key) {
        None => Ok(Vec::new()),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| {
                item.as_str()
                    .map(str::to_owned)
                    .ok_or_else(|| ReadError::Malformed(format!("{key} must hold strings only")))
            })
            .collect(),
        Some(_) => Err(ReadError::Malformed(format!("{key} must be a list"))),
    }
}

/// A relative path of plain names joined by `/`: no empty, `.` or `..` part, no root, no `\\` and
/// no `:`, so it names the same file under its root on every platform (no drive, no NTFS stream).
pub(crate) fn valid_path(path: &str) -> bool {
    !path.is_empty() && !path.contains(['\\', ':']) && path.split('/').all(valid_name)
}

/// One plain file name: exactly one normal component of a path, and nothing else.
pub(crate) fn valid_name(name: &str) -> bool {
    let mut parts = std::path::Path::new(name).components();
    !name.contains(['/', '\\', ':'])
        && matches!(
            (parts.next(), parts.next()),
            (Some(std::path::Component::Normal(part)), None) if part == name
        )
}

/// The legacy audit record stored at `path`: the import kept only JSON objects there.
fn legacy_audit(path: &str, text: &str) -> Result<Map<String, Value>, ReadError> {
    match serde_json::from_str::<Value>(text) {
        Ok(Value::Object(record)) => Ok(record),
        _ => Err(ReadError::Store {
            message: format!("the legacy audit record {path} is not a JSON object"),
            busy: false,
        }),
    }
}

fn parse(body: &str) -> Result<Map<String, Value>, ReadError> {
    match serde_json::from_str::<Value>(body) {
        Ok(Value::Object(record)) => Ok(record),
        _ => Err(ReadError::Store {
            message: "a stored record is not a JSON object".to_owned(),
            busy: false,
        }),
    }
}

/// The records of an answer by path, and the revision of each row that has one.
#[derive(Default)]
struct Found {
    records: Map<String, Value>,
    revisions: Map<String, Value>,
}

impl Found {
    fn add(&mut self, path: String, record: Map<String, Value>, revision: Option<i64>) {
        if let Some(revision) = revision {
            self.revisions.insert(path.clone(), Value::from(revision));
        }
        self.records.insert(path, Value::Object(record));
    }
}

fn typed_rows(
    connection: &Connection,
    spec: &Spec,
    only: Option<&str>,
    found: &mut Found,
) -> Result<(), ReadError> {
    let sql = match only {
        None => spec.select_sql(),
        Some(_) => spec
            .select_sql()
            .replace("ORDER BY id", "WHERE id = ?1 ORDER BY id"),
    };
    let mut statement = connection.prepare_cached(&sql)?;
    let mut rows = match only {
        None => statement.query([])?,
        Some(id) => statement.query([id])?,
    };
    while let Some(row) = rows.next()? {
        let (id, record) = spec.join(row)?;
        let revision = if spec.revisioned() {
            Some(row.get::<_, i64>(spec.typed.len() + 2)?)
        } else {
            None
        };
        found.add(format!("{}/{id}.json", spec.directory), record, revision);
    }
    Ok(())
}

/// The `FROM` clause, the conditions and their parameters of a filtered read of `spec`.
fn filter_query(
    spec: &Spec,
    filter: &Filter,
) -> Result<(String, Vec<String>, Vec<String>), ReadError> {
    let mut conditions = Vec::new();
    let mut parameters = Vec::new();
    let from = match spec.table {
        "dispatch" => {
            if let Some(batch_id) = &filter.batch_id {
                conditions.push("batch_id = ?".to_owned());
                parameters.push(batch_id.clone());
            }
            if let Some(dispatch_id) = &filter.dispatch_id {
                conditions.push("id = ?".to_owned());
                parameters.push(dispatch_id.clone());
            }
            "dispatch".to_owned()
        }
        // The status row names its dispatch, and the dispatch row names its batch: a status is
        // selected through the batch of its dispatch, never through a second read.
        "dispatch_status" => {
            if let Some(batch_id) = &filter.batch_id {
                conditions.push("dispatch.batch_id = ?".to_owned());
                parameters.push(batch_id.clone());
            }
            if let Some(dispatch_id) = &filter.dispatch_id {
                conditions.push("dispatch_status.id = ?".to_owned());
                parameters.push(dispatch_id.clone());
            }
            "dispatch_status JOIN dispatch ON dispatch.id = dispatch_status.id".to_owned()
        }
        "batch" | "plan" => {
            if let Some(batch_id) = &filter.batch_id {
                conditions.push("id = ?".to_owned());
                parameters.push(batch_id.clone());
            }
            if let Some(dispatch_id) = &filter.dispatch_id {
                conditions.push("id IN (SELECT batch_id FROM dispatch WHERE id = ?)".to_owned());
                parameters.push(dispatch_id.clone());
            }
            spec.table.to_owned()
        }
        other => {
            return Err(ReadError::Malformed(format!(
                "the collection {other:?} takes no filter"
            )));
        }
    };
    if conditions.is_empty() {
        return Err(ReadError::Malformed(
            "filter needs batch_id or dispatch_id".to_owned(),
        ));
    }
    Ok((from, conditions, parameters))
}

/// The rows of `spec` that `filter` selects: the store does the selecting, in the same read
/// transaction as every other read of the answer.
fn filtered_rows(
    connection: &Connection,
    spec: &Spec,
    filter: &Filter,
    found: &mut Found,
) -> Result<(), ReadError> {
    let prefix = if spec.table == "dispatch_status" {
        "dispatch_status."
    } else {
        ""
    };
    let typed: Vec<String> = spec
        .typed
        .iter()
        .map(|(name, _)| format!("{prefix}{name}"))
        .collect();
    let names = if typed.is_empty() {
        String::new()
    } else {
        format!("{}, ", typed.join(", "))
    };
    let revision = if spec.revisioned() {
        format!(", {prefix}revision")
    } else {
        String::new()
    };
    let (from, conditions, parameters) = filter_query(spec, filter)?;
    let sql = format!(
        "SELECT {prefix}id, {names}{prefix}body_json{revision} FROM {from} WHERE {} ORDER BY {prefix}id",
        conditions.join(" AND ")
    );
    let mut statement = connection.prepare(&sql)?;
    let mut rows = statement.query(rusqlite::params_from_iter(parameters.iter()))?;
    while let Some(row) = rows.next()? {
        let (id, record) = spec.join(row)?;
        let revision = if spec.revisioned() {
            Some(row.get::<_, i64>(spec.typed.len() + 2)?)
        } else {
            None
        };
        found.add(format!("{}/{id}.json", spec.directory), record, revision);
    }
    Ok(())
}

/// The rows of `sql`, each as `(path, body, revision)`: the third column is optional.
fn table_rows(
    connection: &Connection,
    sql: &str,
    argument: Option<&str>,
    mut accept: impl FnMut(String, String, Option<i64>) -> Result<(), ReadError>,
) -> Result<(), ReadError> {
    let mut statement = connection.prepare_cached(sql)?;
    let has_revision = statement.column_count() > 2;
    let mut rows = match argument {
        None => statement.query([])?,
        Some(value) => statement.query([value])?,
    };
    while let Some(row) = rows.next()? {
        let revision = if has_revision {
            Some(row.get(2)?)
        } else {
            None
        };
        accept(row.get(0)?, row.get(1)?, revision)?;
    }
    Ok(())
}

/// The audit chain in the form of the legacy audit files: `startup` and recovery look for the
/// decision of a transition in `audit/*.json`, and the chain holds it after the cutover.
fn chain_name(seq: i64) -> String {
    format!("audit-chain-{seq:012}")
}

fn chain_rows(
    connection: &Connection,
    only: Option<i64>,
    found: &mut Found,
) -> Result<(), ReadError> {
    let sql = match only {
        None => "SELECT seq, at, action, details_json, record_sha256 FROM audit ORDER BY seq",
        Some(_) => "SELECT seq, at, action, details_json, record_sha256 FROM audit WHERE seq = ?1",
    };
    let mut statement = connection.prepare_cached(sql)?;
    let mut rows = match only {
        None => statement.query([])?,
        Some(seq) => statement.query([seq])?,
    };
    while let Some(row) = rows.next()? {
        let seq: i64 = row.get(0)?;
        let details: String = row.get(3)?;
        let mut record = Map::new();
        record.insert("audit_id".to_owned(), Value::String(chain_name(seq)));
        record.insert("at".to_owned(), Value::String(row.get(1)?));
        record.insert("action".to_owned(), Value::String(row.get(2)?));
        let details = serde_json::from_str(&details).map_err(|err| ReadError::Store {
            message: format!("the details of the audit record seq {seq} are not JSON: {err}"),
            busy: false,
        })?;
        record.insert("details".to_owned(), details);
        record.insert("record_sha256".to_owned(), Value::String(row.get(4)?));
        found.add(format!("audit/{}.json", chain_name(seq)), record, None);
    }
    Ok(())
}

fn collection(
    connection: &Connection,
    name: &str,
    selected: &str,
    filter: Option<&Filter>,
    found: &mut Found,
) -> Result<(), ReadError> {
    if let Some(spec) = spec_of(name) {
        return match filter {
            None => typed_rows(connection, spec, None, found),
            Some(filter) => filtered_rows(connection, spec, filter, found),
        };
    }
    if name == "audit" {
        let prefix = format!("generations/{selected}/");
        table_rows(
            connection,
            "SELECT path, CAST(bytes AS TEXT) FROM legacy_audit ORDER BY path",
            None,
            |path, text, _| {
                if let Some(relative) = path.strip_prefix(&prefix) {
                    found.add(relative.to_owned(), legacy_audit(&path, &text)?, None);
                }
                Ok(())
            },
        )?;
        return chain_rows(connection, None, found);
    }
    if name == "qa-lane" {
        table_rows(
            connection,
            "SELECT 'qa-lane/lease.json', body_json, revision FROM qa_lane WHERE owner_id IS NOT NULL",
            None,
            |path, body, revision| {
                found.add(path, parse(&body)?, revision);
                Ok(())
            },
        )?;
        table_rows(
            connection,
            "SELECT 'qa-lane/queue/' || id || '.json', body_json, revision FROM qa_queue ORDER BY id",
            None,
            |path, body, revision| {
                found.add(path, parse(&body)?, revision);
                Ok(())
            },
        )?;
    }
    table_rows(
        connection,
        "SELECT path, body_json, revision FROM record WHERE collection = ?1 ORDER BY path",
        Some(name),
        |path, body, revision| {
            found.add(path, parse(&body)?, revision);
            Ok(())
        },
    )
}

fn one_path(
    connection: &Connection,
    path: &str,
    selected: &str,
    found: &mut Found,
) -> Result<(), ReadError> {
    let parts: Vec<&str> = path.split('/').collect();
    let stem = |name: &str| {
        name.strip_suffix(".json")
            .filter(|stem| !stem.is_empty())
            .map(str::to_owned)
    };
    match parts[..] {
        [directory, name] if spec_of(directory).is_some() => {
            if let (Some(spec), Some(id)) = (spec_of(directory), stem(name)) {
                typed_rows(connection, spec, Some(&id), found)?;
            }
            return Ok(());
        }
        ["qa-lane", "lease.json"] => {
            return table_rows(
                connection,
                "SELECT 'qa-lane/lease.json', body_json, revision FROM qa_lane WHERE owner_id IS NOT NULL",
                None,
                |path, body, revision| {
                    found.add(path, parse(&body)?, revision);
                    Ok(())
                },
            );
        }
        ["qa-lane", "queue", name] => {
            if let Some(id) = stem(name) {
                return table_rows(
                    connection,
                    "SELECT 'qa-lane/queue/' || id || '.json', body_json, revision FROM qa_queue WHERE id = ?1",
                    Some(&id),
                    |path, body, revision| {
                        found.add(path, parse(&body)?, revision);
                        Ok(())
                    },
                );
            }
        }
        ["audit", name] if name.starts_with("audit-chain-") => {
            let seq = name
                .strip_prefix("audit-chain-")
                .and_then(|rest| rest.strip_suffix(".json"))
                .and_then(|digits| digits.parse::<i64>().ok());
            if let Some(seq) = seq {
                chain_rows(connection, Some(seq), found)?;
            }
            return Ok(());
        }
        ["audit", name] if stem(name).is_some() => {
            let stored = format!("generations/{selected}/{path}");
            let text: Option<String> = connection
                .prepare_cached("SELECT CAST(bytes AS TEXT) FROM legacy_audit WHERE path = ?1")?
                .query_row([&stored], |row| row.get(0))
                .optional()?;
            if let Some(text) = text {
                found.add(path.to_owned(), legacy_audit(&stored, &text)?, None);
            }
            return Ok(());
        }
        ["qa-artifacts", name] if name.ends_with(".log") => {
            let row: Option<(Vec<u8>, String)> = connection
                .query_row(
                    "SELECT bytes, sha256 FROM artifact WHERE path = ?1",
                    [path],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
                .optional()?;
            if let Some((bytes, sha256)) = row {
                let mut map = serde_json::Map::new();
                map.insert(
                    "content".to_owned(),
                    Value::String(String::from_utf8_lossy(&bytes).into_owned()),
                );
                map.insert("sha256".to_owned(), Value::String(sha256));
                found.add(path.to_owned(), map, None);
            }
            return Ok(());
        }
        _ => {}
    }
    table_rows(
        connection,
        "SELECT path, body_json, revision FROM record WHERE path = ?1",
        Some(path),
        |path, body, revision| {
            found.add(path, parse(&body)?, revision);
            Ok(())
        },
    )
}

fn meta(connection: &Connection, key: &str) -> Result<String, ReadError> {
    connection
        .query_row(
            "SELECT value FROM store_meta WHERE key = ?1",
            [key],
            |row| row.get(0),
        )
        .map_err(ReadError::from)
}

/// The read-only connection that checked the store of `state` as the authority.
pub(crate) fn reader(state: &Path) -> Result<Connection, ReadError> {
    match epoch_and_reader(state) {
        (Epoch::Store(_), Some(connection)) => Ok(connection),
        (Epoch::FileLedger, _) => Err(ReadError::NotAttached(
            "the file ledger is the authority of this repository".to_owned(),
        )),
        (Epoch::Inconsistent(reason), _) => Err(ReadError::NotAttached(reason)),
        (Epoch::Store(_), None) => Err(ReadError::NotAttached(
            "the runtime store has no reader".to_owned(),
        )),
    }
}

/// The filter of a `state.read` payload: absent, or an object with `batch_id` and/or
/// `dispatch_id`, each a non-empty string.
fn filter_of(members: &Map<String, Value>) -> Result<Option<Filter>, ReadError> {
    let value = match members.get("filter") {
        None | Some(Value::Null) => return Ok(None),
        Some(value) => value,
    };
    let Value::Object(fields) = value else {
        return Err(ReadError::Malformed("filter must be an object".to_owned()));
    };
    if let Some(unknown) = fields
        .keys()
        .find(|key| !matches!(key.as_str(), "batch_id" | "dispatch_id"))
    {
        return Err(ReadError::Malformed(format!(
            "unknown filter field {unknown:?}"
        )));
    }
    let text = |key: &str| -> Result<Option<String>, ReadError> {
        match fields.get(key) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(text)) if !text.is_empty() => Ok(Some(text.clone())),
            Some(_) => Err(ReadError::Malformed(format!(
                "filter.{key} must be a non-empty string"
            ))),
        }
    };
    let filter = Filter {
        batch_id: text("batch_id")?,
        dispatch_id: text("dispatch_id")?,
    };
    if filter.batch_id.is_none() && filter.dispatch_id.is_none() {
        return Err(ReadError::Malformed(
            "filter needs batch_id or dispatch_id".to_owned(),
        ));
    }
    Ok(Some(filter))
}

/// The collections and paths of a `state.read` payload; `extra` names the other fields the
/// caller reads from it.
///
/// # Errors
/// `Malformed` for an unknown field, a list that holds no strings, a bad path, or a filter that
/// names a collection it does not apply to, comes with paths, or holds no key.
pub fn wanted(payload: Option<&Value>, extra: &[&str]) -> Result<Wanted, ReadError> {
    let empty = Value::Object(Map::new());
    let payload = payload.unwrap_or(&empty);
    let Value::Object(members) = payload else {
        return Err(ReadError::Malformed(
            "the payload must be an object".to_owned(),
        ));
    };
    if let Some(unknown) = members.keys().find(|key| {
        !matches!(key.as_str(), "collections" | "paths" | "filter" | "page")
            && !extra.contains(&key.as_str())
    }) {
        return Err(ReadError::Malformed(format!(
            "unknown payload field {unknown:?}"
        )));
    }
    let collections = names(payload, "collections")?;
    let paths = names(payload, "paths")?;
    if paths.len() > MAX_PATHS {
        return Err(ReadError::Malformed(format!(
            "at most {MAX_PATHS} paths per request"
        )));
    }
    if let Some(bad) = paths.iter().find(|path| !valid_path(path)) {
        return Err(ReadError::Malformed(format!(
            "{bad:?} is not a record path"
        )));
    }
    let filter = filter_of(members)?;
    if filter.is_some() {
        if !paths.is_empty() {
            return Err(ReadError::Malformed(
                "filter reads collections, not named paths".to_owned(),
            ));
        }
        if collections.is_empty() {
            return Err(ReadError::Malformed("filter needs a collection".to_owned()));
        }
        if let Some(name) = collections
            .iter()
            .find(|name| !FILTERED_COLLECTIONS.contains(&name.as_str()))
        {
            return Err(ReadError::Malformed(format!(
                "the collection {name:?} takes no filter"
            )));
        }
    }
    let page = page_of(members)?;
    if page.is_some() {
        if !paths.is_empty() {
            return Err(ReadError::Malformed(
                "page reads collections, not named paths".to_owned(),
            ));
        }
        if collections.is_empty() {
            return Err(ReadError::Malformed("page needs a collection".to_owned()));
        }
    }
    Ok(Wanted {
        collections,
        paths,
        filter,
        page,
    })
}

/// Open a read transaction of the store of `state`: a read-only connection, `BEGIN`, and the
/// first `SELECT`s (the audit tail, the revision, the generation and the selected generation).
///
/// # Errors
/// See [`ReadError`].
pub fn open(state: &Path) -> Result<Snapshot, ReadError> {
    Snapshot::begin(reader(state)?)
}

impl Snapshot {
    /// Begin the read transaction on `connection`, a read-only connection of the store: `BEGIN`
    /// and the first `SELECT`s.
    fn begin(connection: Connection) -> Result<Self, ReadError> {
        connection.execute_batch("BEGIN")?;
        // An ordinary command verifies the audit records after the checkpoint (ADR 0020, section 4).
        crate::audit::verify_tail(&connection).map_err(ReadError::Broken)?;
        let revision: i64 =
            connection.query_row("SELECT COALESCE(MAX(seq), 0) FROM audit", [], |row| {
                row.get(0)
            })?;
        let generation_revision: i64 = connection.query_row(
            "SELECT COALESCE((SELECT revision FROM generation WHERE id = 1), 0)",
            [],
            |row| row.get(0),
        )?;
        let selected = meta(&connection, "selected_generation")?;
        Ok(Self {
            connection,
            revision: u64::try_from(revision).unwrap_or(0),
            generation_revision: u64::try_from(generation_revision).unwrap_or(0),
            selected,
        })
    }

    /// The records `wanted` names, as the store was when the snapshot was opened.
    ///
    /// # Errors
    /// See [`ReadError`].
    pub fn answer(&self, wanted: &Wanted) -> Result<Answer, ReadError> {
        let answer = self.unbounded(wanted)?;
        if let Some(page) = &wanted.page {
            return paginate(answer, page, MAX_ANSWER_BYTES);
        }
        let mut size = 0;
        for (path, record) in &answer.records {
            size += path.len() + json_len(record)?;
        }
        if size > MAX_ANSWER_BYTES {
            return Err(ReadError::TooLarge);
        }
        Ok(answer)
    }

    /// The records `wanted` names, of any size: for a read whose records stay inside the runtime
    /// (a verdict over them), never for an answer that leaves it in one frame.
    ///
    /// # Errors
    /// See [`ReadError`]; never `TooLarge`.
    pub(crate) fn unbounded(&self, wanted: &Wanted) -> Result<Answer, ReadError> {
        let mut found = Found::default();
        for name in &wanted.collections {
            collection(
                &self.connection,
                name,
                &self.selected,
                wanted.filter.as_ref(),
                &mut found,
            )?;
        }
        for path in &wanted.paths {
            one_path(&self.connection, path, &self.selected, &mut found)?;
        }
        let Found { records, revisions } = found;
        Ok(Answer {
            revision: self.revision,
            generation_revision: self.generation_revision,
            records,
            revisions,
            snapshot: None,
            paged: false,
            next: None,
        })
    }

    /// The bytes of the artifact at `path` (a QA log, a stage-evidence document, an output
    /// stream), as the store was when the snapshot was opened; `None` when it holds none.
    ///
    /// # Errors
    /// The store cannot be read.
    pub fn artifact(&self, path: &str) -> Result<Option<Vec<u8>>, ReadError> {
        Ok(self
            .connection
            .query_row(
                "SELECT bytes FROM artifact WHERE path = ?1",
                [path],
                |row| row.get(0),
            )
            .optional()?)
    }

    /// End the read transaction.
    pub fn close(self) {
        let _ = self.connection.execute_batch("COMMIT");
    }
}

/// The page of a `state.read` payload: absent, or an object with an optional `after` (a record
/// path) and an optional `limit` (a positive integer).
fn page_of(members: &Map<String, Value>) -> Result<Option<Page>, ReadError> {
    let value = match members.get("page") {
        None | Some(Value::Null) => return Ok(None),
        Some(value) => value,
    };
    let Value::Object(fields) = value else {
        return Err(ReadError::Malformed("page must be an object".to_owned()));
    };
    if let Some(unknown) = fields
        .keys()
        .find(|key| !matches!(key.as_str(), "after" | "limit"))
    {
        return Err(ReadError::Malformed(format!(
            "unknown page field {unknown:?}"
        )));
    }
    let after = match fields.get("after") {
        None | Some(Value::Null) => None,
        Some(Value::String(path)) if valid_path(path) => Some(path.clone()),
        Some(_) => {
            return Err(ReadError::Malformed(
                "page.after must be a record path".to_owned(),
            ));
        }
    };
    let limit = match fields.get("limit") {
        None | Some(Value::Null) => None,
        Some(Value::Number(number)) => match number.as_u64().map(usize::try_from) {
            Some(Ok(limit)) if limit > 0 => Some(limit),
            _ => {
                return Err(ReadError::Malformed(
                    "page.limit must be a positive integer".to_owned(),
                ));
            }
        },
        Some(_) => {
            return Err(ReadError::Malformed(
                "page.limit must be a positive integer".to_owned(),
            ));
        }
    };
    Ok(Some(Page { after, limit }))
}

/// Counts the bytes written to it and keeps none.
struct ByteCount(usize);

impl std::io::Write for ByteCount {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0 += buf.len();
        Ok(buf.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// The length of the compact JSON of `value`, as `value.to_string()` writes it, without the text.
///
/// # Errors
/// `Store` when the value cannot be serialised.
fn json_len(value: &Value) -> Result<usize, ReadError> {
    let mut count = ByteCount(0);
    serde_json::to_writer(&mut count, value).map_err(|err| ReadError::Store {
        message: format!("the answer cannot be serialised: {err}"),
        busy: false,
    })?;
    Ok(count.0)
}

/// The bytes a record takes in an answer: its path, its JSON and the revision of its row.
fn answer_bytes(path: &str, record: &Value, revision: Option<&Value>) -> Result<usize, ReadError> {
    let revision = match revision {
        Some(revision) => path.len() + json_len(revision)?,
        None => 0,
    };
    Ok(path.len() + json_len(record)? + revision)
}

/// One page of `answer`: the records after `page.after` in path order, at most `page.limit` of
/// them and at most `budget` bytes, and the path the next page reads on from.
///
/// # Errors
/// `TooLarge` when the first record of the page alone exceeds `budget`.
fn paginate(answer: Answer, page: &Page, budget: usize) -> Result<Answer, ReadError> {
    let Answer {
        revision,
        generation_revision,
        records,
        mut revisions,
        snapshot,
        ..
    } = answer;
    let limit = page.limit.unwrap_or(usize::MAX);
    let mut kept = Map::new();
    let mut kept_revisions = Map::new();
    let mut size = 0;
    let mut next = None;
    // `Map` keeps its keys in order, so the records come in path order.
    for (path, record) in records {
        if page.after.as_ref().is_some_and(|after| path <= *after) {
            continue;
        }
        let row_revision = revisions.remove(&path);
        let bytes = answer_bytes(&path, &record, row_revision.as_ref())?;
        if kept.len() == limit || size + bytes > budget {
            if kept.is_empty() {
                return Err(ReadError::TooLarge);
            }
            next = kept.keys().next_back().cloned();
            break;
        }
        size += bytes;
        if let Some(row_revision) = row_revision {
            kept_revisions.insert(path.clone(), row_revision);
        }
        kept.insert(path, record);
    }
    Ok(Answer {
        revision,
        generation_revision,
        records: kept,
        revisions: kept_revisions,
        snapshot,
        paged: true,
        next,
    })
}

/// Answer one `state.read` request for the store of `state`, in a read transaction of its own.
///
/// The payload is `{"collections": [...], "paths": [...], "filter": {...}, "page": {...}}`: a
/// collection is a record directory of the legacy generation (`batches`, `dispatch-status`,
/// `qa-lane`, `audit`, `reports`, ...), a path is one record file relative to the generation, and
/// an optional `filter` (`batch_id` and/or `dispatch_id`, only with `batches`, `plans`,
/// `dispatches` and `dispatch-status`) makes the store select the rows itself. An optional `page`
/// (`after`, `limit`, only with collections) answers one page of them in path order. A path that
/// holds no record is left out.
///
/// # Errors
/// See [`ReadError`].
pub fn read(
    state: &Path,
    payload: Option<&Value>,
    expected_revision: Option<u64>,
) -> Result<Answer, ReadError> {
    let connection = reader(state)?;
    let wanted = wanted(payload, &[])?;
    let snapshot = Snapshot::begin(connection)?;
    if let Some(expected) = expected_revision
        && expected != snapshot.revision
    {
        return Err(ReadError::RevisionConflict {
            expected,
            actual: snapshot.revision,
        });
    }
    let answer = snapshot.answer(&wanted);
    snapshot.close();
    answer
}

#[cfg(test)]
mod path_tests {
    use super::valid_path;

    #[test]
    fn a_record_path_is_relative_and_made_of_plain_names_only() {
        for bad in [
            "", ".", "..", "../x", "/abs", "./x", "a/./b", "a/../b", "a//b", "a/", "C:foo",
            "a/b:c", "a\\b",
        ] {
            assert!(!valid_path(bad), "{bad:?}");
        }
        for good in ["a", "batches/b.json", "qa-artifacts/x.log", "a/.hidden"] {
            assert!(valid_path(good), "{good:?}");
        }
    }
}

#[cfg(test)]
mod tests {
    use serde_json::{Map, Value, json};

    use super::{Answer, Page, ReadError, json_len, paginate};

    #[test]
    fn the_counted_length_is_the_length_of_the_written_text() {
        let values = [
            serde_json::from_str::<Value>(
                r#"{"big": 123456789012345678901234567890, "f": 1.50, "neg": -0}"#,
            )
            .unwrap(),
            json!({"текст": "ünïcödé 🦀", "nested": [1, null, true, {"k": "v"}]}),
            json!("control \u{1} \u{1f} tab\t quote\" backslash\\ \u{7f}"),
            json!([]),
            json!(7),
        ];
        for value in values {
            assert_eq!(
                json_len(&value).unwrap(),
                value.to_string().len(),
                "{value}"
            );
        }
    }

    fn answer(records: &[(&str, Value)]) -> Answer {
        Answer {
            revision: 7,
            generation_revision: 3,
            records: records
                .iter()
                .map(|(path, record)| ((*path).to_owned(), record.clone()))
                .collect(),
            revisions: Map::new(),
            snapshot: None,
            paged: false,
            next: None,
        }
    }

    #[test]
    fn a_page_ends_before_the_record_that_would_overflow_its_budget() {
        let whole = answer(&[
            ("audit/a.json", json!({"x": "1234"})),
            ("audit/b.json", json!({"x": "1234"})),
            ("audit/c.json", json!({"x": "1234"})),
        ]);
        // One record takes 12 bytes of path and 12 of JSON.
        let page = paginate(whole, &Page::default(), 50).unwrap();

        assert_eq!(
            page.records.keys().collect::<Vec<_>>(),
            ["audit/a.json", "audit/b.json"]
        );
        assert_eq!(page.next.as_deref(), Some("audit/b.json"));
        assert_eq!(page.revision, 7);
        assert_eq!(page.generation_revision, 3);
    }

    #[test]
    fn a_record_larger_than_the_budget_is_too_large() {
        let whole = answer(&[("audit/a.json", json!({"x": "1234"}))]);

        let refused = paginate(whole, &Page::default(), 10);

        assert!(matches!(refused, Err(ReadError::TooLarge)));
    }

    #[test]
    fn the_last_page_names_no_next() {
        let whole = answer(&[("audit/a.json", json!({})), ("audit/b.json", json!({}))]);
        let page = Page {
            after: Some("audit/a.json".to_owned()),
            limit: Some(1),
        };

        let last = paginate(whole, &page, 1_000).unwrap();

        assert_eq!(last.records.keys().collect::<Vec<_>>(), ["audit/b.json"]);
        assert_eq!(last.next, None);
    }
}
