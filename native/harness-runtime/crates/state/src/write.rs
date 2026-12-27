//! The write operation of the store: what `state.write` of the IPC does (ADR 0020, sections 2 to
//! 4; ADR 0021, sections 3 and 4).
//!
//! A request carries the mutations of one command: a record to create, to replace or to delete,
//! by its path in the legacy generation, with the revision the command read. The whole request is
//! one `BEGIN IMMEDIATE` transaction, so a reader never sees half of it and two writers never
//! interleave. Inside it the rows are touched in the fixed order `batch -> qa_lane -> generation`
//! (the batch rows, then the QA lane, then the audit chain and the operation row), which is the
//! order every writer uses, so two transactions cannot wait for each other.
//!
//! The policy (which transition is allowed) stays in the Python coordinator. The store enforces
//! what it can prove: the revision of every row a command read, the immutability of evidence, the
//! CHECK and foreign-key invariants of the schema, one batch per request, and the audit chain,
//! one record per mutation. The operation row makes a repeat of a request return its stored
//! result instead of a second effect.
//!
//! The generation class also guards the shared state (ADR 0020, section 3): a request that creates
//! a batch or changes the state of one moves the revision of the singleton `generation` row, and a
//! request whose command decided over every batch (the concurrency budget, a duplicate batch)
//! carries `expected_generation_revision`. Two such requests in different batches cannot both
//! commit, while requests of different batches that decide nothing shared do not conflict.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::time::Duration;

use contracts::{ErrorBody, ErrorCode, FailureDomain, PROTOCOL_REMEDY, Request};
use rusqlite::types::Value as Sql;
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior};
use serde_json::{Map, Value, json};

use crate::audit;
use crate::authority::{Epoch, STORE_NAME, epoch};
use crate::canonical::{canonical_json, canonical_object_json, object_sha256, sha256_hex};
use crate::closed_batch;
use crate::error::Error;
use crate::executions::{self, EXECUTIONS_DIRECTORY};
use crate::hooks;
use crate::lease::{self, LeaseRequest};
use crate::open::{Access, store_open};
use crate::project::{BATCH, DISPATCH, DISPATCH_STATUS, PLAN, Spec};
use crate::qa_evidence;
use crate::read::valid_path;
use crate::route::{Target, classify};
use crate::schema;
use crate::store_error::{self, store_failed};
use crate::time::iso_now;
use crate::vocabulary::DELETABLE_BATCH_STATES;

/// The record directories a generation holds outside the typed tables and the audit chain.
/// `unaccepted-evidence` keeps a submission the coordinator refused (a report or a checkpoint of
/// a held batch) without a report, a checkpoint or a decision.
const FREE_COLLECTIONS: [&str; 4] = ["reports", "qa-lane", "qa-artifacts", "unaccepted-evidence"];
/// The collections whose records are evidence: written once, never replaced or deleted.
const EVIDENCE_COLLECTIONS: [&str; 3] = ["reports", "qa-artifacts", "unaccepted-evidence"];
/// The recovery records of a batch (ADR 0026): `recovery/hold/<batch_id>.json`, its operational
/// hold, and `recovery/intent/<batch_id>.json`, its recovery intent. The coordinator decides them;
/// the store creates and replaces them under the revision of the row and never deletes one.
const RECOVERY: &str = "recovery";
const RECOVERY_KINDS: [&str; 2] = ["hold", "intent"];
const MAX_MUTATIONS: usize = 1_000;

/// The order of the rows a transaction touches: the class of a mutation.
const CLASS_BATCH: &str = "batch";
const CLASS_QA_LANE: &str = "qa_lane";
const CLASS_GENERATION: &str = "generation";

#[derive(Debug)]
struct Mutation {
    path: String,
    kind: MutationKind,
}

/// What one mutation does, with exactly the fields that operation uses.
#[derive(Debug)]
enum MutationKind {
    Create {
        content: String,
    },
    CreateArtifact {
        content: String,
    },
    Replace {
        content: String,
        expected_revision: Option<i64>,
        decision: Option<Value>,
    },
    Delete {
        reason: String,
        expected_revision: Option<i64>,
    },
    /// A typed operation on the QA lease (`lease_acquire`, ...); see `lease`.
    Lease {
        request: LeaseRequest,
        reason: Option<String>,
        decision: Option<Value>,
    },
}

impl MutationKind {
    /// The content a create or a replace writes.
    fn content(&self) -> Option<&str> {
        match self {
            Self::Create { content }
            | Self::CreateArtifact { content }
            | Self::Replace { content, .. } => Some(content),
            Self::Delete { .. } | Self::Lease { .. } => None,
        }
    }

    /// The revision a replace or a delete expects of the row it changes.
    fn expected_revision(&self) -> Option<i64> {
        match self {
            Self::Replace {
                expected_revision, ..
            }
            | Self::Delete {
                expected_revision, ..
            } => *expected_revision,
            Self::Create { .. } | Self::CreateArtifact { .. } | Self::Lease { .. } => None,
        }
    }

    /// The reason of a delete or a lease operation.
    fn reason(&self) -> Option<&str> {
        match self {
            Self::Delete { reason, .. } => Some(reason),
            Self::Lease { reason, .. } => reason.as_deref(),
            Self::Create { .. } | Self::CreateArtifact { .. } | Self::Replace { .. } => None,
        }
    }
}

/// The place of the row a path names.
#[derive(Debug)]
enum Place {
    Typed(&'static Spec, String),
    QaLease,
    QaQueue(String),
    Record(String),
    Artifact,
}

impl Place {
    const fn class(&self) -> &'static str {
        match self {
            Self::QaLease | Self::QaQueue(_) => CLASS_QA_LANE,
            _ => CLASS_BATCH,
        }
    }
}

/// A mutation whose path and content were checked.
struct Planned {
    mutation: Mutation,
    place: Place,
    record: Option<Map<String, Value>>,
}

/// The mutations of a request and the generation revision its command read, if it decided over
/// every batch.
struct Parsed {
    mutations: Vec<Mutation>,
    expected_generation_revision: Option<i64>,
}

/// What a committed request did.
#[derive(Debug)]
pub struct Written {
    /// The `seq` of the last audit record: the revision of the store after the request.
    pub revision: u64,
    /// `{"revisions": {path: revision}, "audit_seq": n, "generation_revision": g}`.
    pub result: Value,
    /// The classes of the rows the transaction touched, in order (a test reads it).
    pub touched: Vec<&'static str>,
}

pub(crate) fn failure(
    code: ErrorCode,
    domain: FailureDomain,
    retryable: bool,
    message: impl Into<String>,
    remedy: &str,
) -> ErrorBody {
    ErrorBody::new(code, domain, retryable, message, remedy)
}

fn malformed(detail: impl AsRef<str>) -> ErrorBody {
    ErrorBody::malformed(detail.as_ref(), PROTOCOL_REMEDY)
}

fn revision_conflict(path: &str, expected: i64, actual: i64) -> ErrorBody {
    failure(
        ErrorCode::RevisionConflict,
        FailureDomain::Infrastructure,
        true,
        format!("another command changed {path} after this command read it"),
        "repeat the command: it reads the store again and applies the policy to the current state",
    )
    .with_fact("path", path)
    .with_fact("expected_revision", expected)
    .with_fact("actual_revision", actual)
}

pub(crate) fn store_busy(detail: &str) -> ErrorBody {
    failure(
        ErrorCode::StoreBusy,
        FailureDomain::Infrastructure,
        true,
        format!("the runtime store stayed locked longer than the limit: {detail}"),
        "repeat the command",
    )
}

fn invariant(detail: impl AsRef<str>) -> ErrorBody {
    store_error::invariant(format!(
        "the change breaks a store invariant: {}",
        detail.as_ref()
    ))
}

/// The refusal of a request that closes a batch while `live` (not empty, one batch) hold it open.
fn closed_batch_refused(live: &[closed_batch::LiveDispatch]) -> ErrorBody {
    let (batch, state) = live
        .first()
        .map(|first| (first.batch_id.as_str(), first.batch_state.as_str()))
        .unwrap_or_default();
    let named = live
        .iter()
        .map(|item| format!("{} ({})", item.dispatch_id, item.status))
        .collect::<Vec<_>>()
        .join(", ");
    let listed: Vec<Value> = live
        .iter()
        .map(|item| json!({"dispatch_id": item.dispatch_id, "dispatch_status": item.status}))
        .collect();
    failure(
        ErrorCode::InvariantViolation,
        FailureDomain::Tooling,
        false,
        format!(
            "the change moves batch {batch} to {state} while its dispatches keep a live \
             dispatch_status: {named}"
        ),
        "settle every listed dispatch first (its report, dispatch cancel, batch abandon or batch \
         not-required close it); blocked and failed do not hold a batch open (ADR 0048)",
    )
    .with_fact("batch_id", batch)
    .with_fact("state", state)
    .with_fact("live_dispatches", Value::Array(listed))
}

/// The refusal of a change that marks batch `batch` for deletion from the open state `from`.
fn deleting_refused(batch: &str, from: &str) -> ErrorBody {
    failure(
        ErrorCode::InvariantViolation,
        FailureDomain::Tooling,
        false,
        format!(
            "the change moves batch {batch} from {from} to deleting; only a completed, \
             not-required or abandoned batch is marked for deletion"
        ),
        "close the batch first with batch abandon (ADR 0048)",
    )
    .with_fact("batch_id", batch)
    .with_fact("state", from)
}

/// Whether a batch moving from `from` to `to` is marked for deletion from an open state.
fn marks_open_batch_deleting(from: Option<&str>, to: Option<&str>) -> bool {
    to == Some("deleting")
        && from.is_none_or(|from| from != "deleting" && !DELETABLE_BATCH_STATES.contains(&from))
}

/// The refusal of a request that gives `revived`, a dispatch of a closed batch, a live status again.
fn revived_refused(revived: &closed_batch::LiveDispatch) -> ErrorBody {
    let closed_batch::LiveDispatch {
        batch_id,
        batch_state,
        dispatch_id,
        status,
    } = revived;
    failure(
        ErrorCode::InvariantViolation,
        FailureDomain::Tooling,
        false,
        format!(
            "the change moves dispatch {dispatch_id} to the live dispatch_status {status} while \
             its batch {batch_id} is {batch_state}"
        ),
        "a closed batch takes no live dispatch status: leave the dispatch blocked, failed or \
         closed, or continue the work in a new batch (ADR 0048)",
    )
    .with_fact("batch_id", batch_id.as_str())
    .with_fact("state", batch_state.as_str())
    .with_fact("dispatch_id", dispatch_id.as_str())
    .with_fact("dispatch_status", status.as_str())
}

fn not_found(path: &str) -> ErrorBody {
    failure(
        ErrorCode::NotFound,
        FailureDomain::Tooling,
        false,
        format!("the store has no record at {path}"),
        "read the store again; the record the command changes does not exist",
    )
    .with_fact("path", path)
}

fn from_sqlite(err: &rusqlite::Error) -> ErrorBody {
    if store_error::is_busy(err) {
        return store_busy(&err.to_string());
    }
    match err.sqlite_error_code() {
        Some(rusqlite::ErrorCode::ConstraintViolation) => invariant(err.to_string()),
        _ => store_failed(err),
    }
}

fn from_state(err: &Error) -> ErrorBody {
    match err {
        Error::Refused {
            code: ErrorCode::StoreBusy,
            message,
            ..
        } => store_busy(message),
        Error::Refused {
            code,
            message,
            remedy,
        } => failure(
            *code,
            FailureDomain::Tooling,
            false,
            message.clone(),
            remedy,
        ),
        other => store_failed(other),
    }
}

pub(crate) fn sqlite<T>(result: rusqlite::Result<T>) -> Result<T, ErrorBody> {
    result.map_err(|err| from_sqlite(&err))
}

/// The SHA-256 of a request without what changes between two attempts of one operation: its
/// id, its deadline and its protocol version. Two requests with the same `operation_id` and this
/// digest are one request.
pub fn request_digest(request: &Request) -> String {
    let envelope = json!({
        "operation": request.operation,
        "batch_id": request.batch_id,
        "dispatch_id": request.dispatch_id,
        "candidate_sha": request.candidate_sha,
        "plan_digest": request.plan_digest,
        "expected_revision": request.expected_revision,
        "fencing_token": request.fencing_token,
        "payload": request.payload,
    });
    sha256_hex(canonical_json(&envelope).as_bytes())
}

fn busy_timeout() -> Duration {
    #[cfg(debug_assertions)]
    if let Some(millis) = std::env::var("HARNESS_RUNTIME_TEST_BUSY_TIMEOUT_MS")
        .ok()
        .and_then(|value| value.parse::<u64>().ok())
    {
        return Duration::from_millis(millis);
    }
    Duration::from_secs(5)
}

fn parse_mutation(index: usize, item: &Value) -> Result<Mutation, ErrorBody> {
    let at = |detail: &str| malformed(format!("mutation {index}: {detail}"));
    let Value::Object(members) = item else {
        return Err(at("must be an object"));
    };
    if let Some(unknown) = members.keys().find(|key| {
        !matches!(
            key.as_str(),
            "op" | "path" | "content" | "expected_revision" | "decision" | "reason" | "lease"
        )
    }) {
        return Err(at(&format!("unknown field {unknown:?}")));
    }
    let text = |key: &str| match members.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(at(&format!("{key} must be a string"))),
    };
    let op = members.get("op").and_then(Value::as_str);
    let lease_kind = op.and_then(lease::Kind::of);
    if lease_kind.is_none()
        && !matches!(
            op,
            Some("create" | "create_artifact" | "replace" | "delete")
        )
    {
        return Err(at(
            "op must be create, create_artifact, replace, delete or a lease operation",
        ));
    }
    let Some(path) = text("path")? else {
        return Err(at("path is required"));
    };
    let content = text("content")?;
    let reason = text("reason")?;
    let expected_revision = match members.get("expected_revision") {
        None | Some(Value::Null) => None,
        Some(value) => Some(
            value
                .as_u64()
                .and_then(|revision| i64::try_from(revision).ok())
                .ok_or_else(|| at("expected_revision must be a non-negative integer"))?,
        ),
    };
    let decision = match members.get("decision") {
        None | Some(Value::Null) => None,
        Some(value) => Some(value.clone()),
    };
    if let Some(kind) = lease_kind {
        if path != lease::LEASE_PATH || content.is_some() || expected_revision.is_some() {
            return Err(at(&format!(
                "a lease operation names {} and carries no content and no expected_revision",
                lease::LEASE_PATH
            )));
        }
        if decision.is_some() && kind != lease::Kind::Clear {
            return Err(at("only lease_clear carries a decision"));
        }
        let request = lease::parse(kind, members.get("lease")).map_err(|detail| at(&detail))?;
        return Ok(Mutation {
            path,
            kind: MutationKind::Lease {
                request,
                reason,
                decision,
            },
        });
    }
    if members.contains_key("lease") {
        return Err(at("only a lease operation carries a lease object"));
    }
    if path == lease::LEASE_PATH {
        return Err(at(&format!(
            "{} changes only through the lease operations (lease_acquire, lease_release, \
             lease_heartbeat, lease_reap, lease_clear)",
            lease::LEASE_PATH
        )));
    }
    // A `reason` of a create or a replace and an `expected_revision` of a create are accepted and
    // have no effect; the request digest covers the payload as it came.
    if op == Some("delete") {
        if content.is_some() || reason.is_none() {
            return Err(at("a delete has a reason and no content"));
        }
    } else if content.is_none() {
        return Err(at("content is required"));
    }
    if decision.is_some() && op != Some("replace") {
        return Err(at("only a replace carries a decision"));
    }
    let kind = match (op, content, reason) {
        (Some("delete"), None, Some(reason)) => MutationKind::Delete {
            reason,
            expected_revision,
        },
        (Some("replace"), Some(content), _) => MutationKind::Replace {
            content,
            expected_revision,
            decision,
        },
        (Some("create_artifact"), Some(content), _) => MutationKind::CreateArtifact { content },
        (_, Some(content), _) => MutationKind::Create { content },
        _ => return Err(at("content is required")),
    };
    Ok(Mutation { path, kind })
}

fn parse_payload(payload: Option<&Value>) -> Result<Parsed, ErrorBody> {
    let Some(Value::Object(members)) = payload else {
        return Err(malformed("state.write needs a payload object"));
    };
    if let Some(unknown) = members
        .keys()
        .find(|key| !matches!(key.as_str(), "mutations" | "expected_generation_revision"))
    {
        return Err(malformed(format!("unknown payload field {unknown:?}")));
    }
    let expected_generation_revision = match members.get("expected_generation_revision") {
        None | Some(Value::Null) => None,
        Some(value) => Some(
            value
                .as_u64()
                .and_then(|revision| i64::try_from(revision).ok())
                .ok_or_else(|| {
                    malformed("expected_generation_revision must be a non-negative integer")
                })?,
        ),
    };
    let Some(Value::Array(items)) = members.get("mutations") else {
        return Err(malformed("mutations must be a list"));
    };
    if items.is_empty() || items.len() > MAX_MUTATIONS {
        return Err(malformed(format!(
            "a request holds from 1 to {MAX_MUTATIONS} mutations"
        )));
    }
    let mutations = items
        .iter()
        .enumerate()
        .map(|(index, item)| parse_mutation(index, item))
        .collect::<Result<_, _>>()?;
    Ok(Parsed {
        mutations,
        expected_generation_revision,
    })
}

/// The record that `content` is, when it is a JSON object in the canonical form of the ledger.
fn canonical_object(content: &str) -> Option<Map<String, Value>> {
    let Ok(Value::Object(record)) = serde_json::from_str::<Value>(content) else {
        return None;
    };
    (canonical_object_json(&record) == content).then_some(record)
}

/// Check one mutation: the path, the canonical content and the row it names.
fn plan(mutation: Mutation) -> Result<Planned, ErrorBody> {
    let path = &mutation.path;
    if !valid_path(path) || path.split('/').count() < 2 {
        return Err(malformed(format!("{path:?} is not a record path")));
    }
    if path.starts_with("audit/") {
        return Err(malformed(
            "the audit chain is append-only: the store writes it, a command never does",
        ));
    }
    let json_path = path.ends_with(".json");
    let artifact = matches!(mutation.kind, MutationKind::CreateArtifact { .. });
    let (place, record) = match (mutation.kind.content(), json_path) {
        (Some(content), true) => match canonical_object(content) {
            Some(record) => {
                let target = classify(path, content.as_bytes());
                (place_of(path, target)?, Some(record))
            }
            // An artifact is evidence by its bytes: a document that is not in the canonical
            // form of the ledger (a stage-evidence document keeps the order of its schema) is
            // stored as it is, because a hash somewhere refers to exactly these bytes.
            None if artifact => (place_of(path, Target::Artifact)?, None),
            None => {
                return Err(malformed(format!(
                    "the content of {path} is not a JSON object in the canonical form of the ledger"
                )));
            }
        },
        (None, true) => (place_of(path, classify(path, b"{}"))?, None),
        (_, false) => (place_of(path, Target::Artifact)?, None),
    };
    if artifact && !matches!(place, Place::Record(_) | Place::Artifact) {
        return Err(malformed(format!("{path} is not a place for an artifact")));
    }
    if matches!(&place, Place::Record(collection) if collection == RECOVERY) {
        check_recovery(&mutation, record.as_ref())?;
    }
    if path.starts_with(&format!("{}/", qa_evidence::PAIR_DIRECTORY)) {
        check_pair(&mutation, record.as_ref())?;
    }
    Ok(Planned {
        mutation,
        place,
        record,
    })
}

/// Check a mutation of a Release Gate pair record (ADR 0026, section 4): only a create of an
/// object with the exact fields, ids and `pair_id` of its pair; it is evidence, never replaced.
fn check_pair(mutation: &Mutation, record: Option<&Map<String, Value>>) -> Result<(), ErrorBody> {
    let path = &mutation.path;
    let Some(record) = record.filter(|_| matches!(mutation.kind, MutationKind::Create { .. }))
    else {
        return Err(invariant(format!(
            "{path} is a Release Gate pair record: it is created once as a record and never \
             replaced or deleted"
        )));
    };
    qa_evidence::check_pair_record(path, record).map_err(invariant)
}

/// The batch the recovery record at `path` belongs to, when `path` is one of the two recovery
/// paths of a batch.
fn recovery_batch(path: &str) -> Option<&str> {
    let mut parts = path.split('/');
    match (parts.next(), parts.next(), parts.next(), parts.next()) {
        (Some(RECOVERY), Some(kind), Some(name), None) if RECOVERY_KINDS.contains(&kind) => {
            name.strip_suffix(".json").filter(|id| !id.is_empty())
        }
        _ => None,
    }
}

/// Check a mutation of a recovery record: a create or a replace of an object whose `batch_id` is
/// the batch of its path.
fn check_recovery(
    mutation: &Mutation,
    record: Option<&Map<String, Value>>,
) -> Result<(), ErrorBody> {
    let path = &mutation.path;
    if !matches!(
        mutation.kind,
        MutationKind::Create { .. } | MutationKind::Replace { .. }
    ) {
        return Err(malformed(format!(
            "{path} is a recovery record: it is created and replaced, never deleted"
        )));
    }
    let named = record
        .and_then(|record| record.get("batch_id"))
        .and_then(Value::as_str);
    if named.is_none() || named != recovery_batch(path) {
        return Err(malformed(format!(
            "the batch_id of the recovery record {path} must name the batch of its path"
        )));
    }
    Ok(())
}

fn place_of(path: &str, target: Target) -> Result<Place, ErrorBody> {
    let collection = path.split('/').next().unwrap_or_default();
    let free = |collection: &str| -> Result<(), ErrorBody> {
        if FREE_COLLECTIONS.contains(&collection) {
            Ok(())
        } else {
            Err(malformed(format!(
                "{path} is not in a record directory a command writes"
            )))
        }
    };
    match target {
        Target::Typed { spec, id, .. } => Ok(Place::Typed(spec, id)),
        Target::QaLease(_) => Ok(Place::QaLease),
        Target::QaQueue { id, .. } => Ok(Place::QaQueue(id)),
        Target::Record { collection, .. } if collection == RECOVERY => {
            if recovery_batch(path).is_none() {
                return Err(malformed(format!(
                    "{path} is not a recovery record: recovery/hold/<batch_id>.json or \
                     recovery/intent/<batch_id>.json"
                )));
            }
            Ok(Place::Record(collection))
        }
        Target::Record { collection, .. } => {
            free(&collection)?;
            Ok(Place::Record(collection))
        }
        Target::Artifact => {
            free(collection)?;
            Ok(Place::Artifact)
        }
        Target::Audit => Err(malformed("the audit chain is append-only")),
    }
}

/// The batch a row belongs to, when the row names one; `lookup` finds the batch of a dispatch.
fn batch_of(
    planned: &Planned,
    created: &BTreeMap<String, String>,
    tx: &Transaction<'_>,
) -> Result<Option<String>, ErrorBody> {
    if let Place::Record(collection) = &planned.place
        && collection == RECOVERY
    {
        return Ok(recovery_batch(&planned.mutation.path).map(str::to_owned));
    }
    let Place::Typed(spec, id) = &planned.place else {
        return Ok(None);
    };
    if spec.table == BATCH.table || spec.table == PLAN.table {
        return Ok(Some(id.clone()));
    }
    if spec.table == DISPATCH.table {
        // A delete carries no record: the stored row names the batch.
        let Some(record) = planned.record.as_ref() else {
            return dispatch_batch(tx, id);
        };
        return Ok(record
            .get("batch_id")
            .and_then(Value::as_str)
            .map(str::to_owned));
    }
    if spec.table == DISPATCH_STATUS.table {
        if let Some(batch) = created.get(id) {
            return Ok(Some(batch.clone()));
        }
        return dispatch_batch(tx, id);
    }
    Ok(None)
}

/// The batch of the stored dispatch `id`, if the store holds it.
fn dispatch_batch(tx: &Connection, id: &str) -> Result<Option<String>, ErrorBody> {
    sqlite(
        tx.query_row("SELECT batch_id FROM dispatch WHERE id = ?1", [id], |row| {
            row.get(0)
        })
        .optional(),
    )
}

/// One batch per request (ADR 0020, section 3).
fn check_one_batch(
    planned: &[Planned],
    request: &Request,
    tx: &Transaction<'_>,
) -> Result<(), ErrorBody> {
    let mut created = BTreeMap::new();
    for item in planned {
        if let (Place::Typed(spec, id), MutationKind::Create { .. }) =
            (&item.place, &item.mutation.kind)
            && spec.table == DISPATCH.table
            && let Some(batch) = batch_of(item, &BTreeMap::new(), tx)?
        {
            created.insert(id.clone(), batch);
        }
    }
    let mut batches: BTreeSet<String> = BTreeSet::new();
    batches.extend(request.batch_id.clone());
    for item in planned {
        batches.extend(batch_of(item, &created, tx)?);
    }
    if batches.len() > 1 {
        return Err(malformed(format!(
            "a request writes the rows of one batch, and this one names {}",
            batches.len()
        )));
    }
    Ok(())
}

/// A row as the store holds it.
struct Stored {
    revision: i64,
    record: Map<String, Value>,
}

fn object(text: &str) -> Result<Map<String, Value>, ErrorBody> {
    match serde_json::from_str::<Value>(text) {
        Ok(Value::Object(record)) => Ok(record),
        _ => Err(invariant("a stored record is not a JSON object")),
    }
}

/// The SHA-256 of the canonical projection of the row at `path` (of the bytes of an artifact), or
/// `None` when the store holds no row there. `ledger validate --full` compares it with the last
/// audit record of the path.
///
/// # Errors
/// A path that no row can have, or a store that cannot be read.
pub(crate) fn row_sha(connection: &Connection, path: &str) -> Result<Option<String>, ErrorBody> {
    // The store writes an execution row itself; its path appears only in the record of its
    // deletion, and a command never names it (`place_of` refuses the directory).
    if let Some(id) = execution_id(path) {
        return Ok(executions::load(connection, id)?.map(|execution| execution.digest()));
    }
    let target = if path.ends_with(".json") {
        classify(path, b"{}")
    } else {
        Target::Artifact
    };
    let place = place_of(path, target)?;
    if !matches!(place, Place::Artifact)
        && let Some(stored) = load(connection, &place, path)?
    {
        return Ok(Some(sha_of(&stored.record)));
    }
    // A JSON document outside the canonical form is kept as bytes, next to the other artifacts.
    sqlite(
        connection
            .query_row(
                "SELECT sha256 FROM artifact WHERE path = ?1",
                [path],
                |row| row.get(0),
            )
            .optional(),
    )
}

/// The id of the execution the audit path `executions/<id>.json` names.
fn execution_id(path: &str) -> Option<&str> {
    path.strip_prefix(EXECUTIONS_DIRECTORY)?
        .strip_prefix('/')?
        .strip_suffix(".json")
        .filter(|id| !id.is_empty() && !id.contains('/'))
}

fn load(tx: &Connection, place: &Place, path: &str) -> Result<Option<Stored>, ErrorBody> {
    let body_row = |sql: &str, key: Sql| -> Result<Option<Stored>, ErrorBody> {
        let found: Option<(String, i64)> = sqlite(
            tx.query_row(sql, [key], |row| Ok((row.get(0)?, row.get(1)?)))
                .optional(),
        )?;
        found
            .map(|(body, revision)| {
                Ok(Stored {
                    revision,
                    record: object(&body)?,
                })
            })
            .transpose()
    };
    match place {
        Place::Typed(spec, id) => {
            let sql = spec
                .select_sql()
                .replace("ORDER BY id", "WHERE id = ?1 ORDER BY id");
            let found = sqlite(
                tx.query_row(&sql, [id], |row| {
                    let (_, record) = spec.join(row)?;
                    let revision = if spec.revisioned() {
                        row.get::<_, i64>(spec.typed.len() + 2)?
                    } else {
                        1
                    };
                    Ok(Stored { revision, record })
                })
                .optional(),
            )?;
            Ok(found)
        }
        // The lane row stays after a release; only a held lease is a row of `qa-lane/lease.json`.
        Place::QaLease => body_row(
            "SELECT body_json, revision FROM qa_lane WHERE id = ?1 AND owner_id IS NOT NULL",
            Sql::Integer(1),
        ),
        Place::QaQueue(id) => body_row(
            "SELECT body_json, revision FROM qa_queue WHERE id = ?1",
            Sql::Text(id.clone()),
        ),
        Place::Record(_) => body_row(
            "SELECT body_json, revision FROM record WHERE path = ?1",
            Sql::Text(path.to_owned()),
        ),
        Place::Artifact => Ok(None),
    }
}

pub(crate) fn sha_of(record: &Map<String, Value>) -> String {
    object_sha256(record)
}

pub(crate) fn compact(record: &Map<String, Value>) -> String {
    Value::Object(record.clone()).to_string()
}

/// What a mutation did, for the audit chain and the answer.
struct Effect {
    action: &'static str,
    details: Value,
    /// The revision of the row after the mutation; `None` when the row is gone or has none.
    revision: Option<i64>,
}

struct Applying<'a> {
    tx: &'a Transaction<'a>,
    /// The paths this request touched already: a repeat touch carries no revision.
    seen: BTreeSet<String>,
    /// The request created a batch or changed the state of one: the generation moves.
    moves_generation: bool,
    /// The batches the request moves to a closed state (ADR 0048, invariant I2).
    closing: BTreeSet<String>,
    /// The dispatches whose status the request writes: none may stay live in a closed batch.
    status_writes: BTreeSet<String>,
    /// The pid of the IPC client, as the kernel reported it.
    peer_pid: Option<u32>,
    /// The QA lease after the last lease operation of the request.
    lease: Option<Value>,
}

/// The refusal of a create, replace or delete of the QA lease: `parse_mutation` already refuses
/// them, and the lease changes only through `Applying::lease`.
fn generic_lease_refused(path: &str) -> ErrorBody {
    invariant(format!("{path} changes only through the lease operations"))
}

/// Free the lane row: no owner, no identity, a new revision, the same `fencing_token`.
pub(crate) fn free_lane(tx: &Transaction<'_>) -> Result<(), ErrorBody> {
    sqlite(tx.execute(
        "UPDATE qa_lane SET revision = revision + 1, body_json = '{}', owner_kind = NULL,
             owner_id = NULL, acquired_at = NULL, expires_at = NULL, heartbeat_at = NULL,
             host = NULL, boot_id = NULL, pid_namespace = NULL, pid = NULL, start_time = NULL,
             owner_pid_namespace = NULL
         WHERE id = 1",
        [],
    ))?;
    Ok(())
}

impl Applying<'_> {
    fn check_revision(&self, item: &Planned, stored_revision: i64) -> Result<(), ErrorBody> {
        let path = &item.mutation.path;
        if self.seen.contains(path) {
            return Ok(());
        }
        match item.mutation.kind.expected_revision() {
            None => Err(malformed(format!(
                "the first touch of the existing row {path} needs its expected_revision"
            ))),
            Some(expected) if expected == stored_revision => Ok(()),
            Some(expected) => Err(revision_conflict(path, expected, stored_revision)),
        }
    }

    fn create(&mut self, item: &Planned) -> Result<Effect, ErrorBody> {
        let path = &item.mutation.path;
        let content = item.mutation.kind.content().unwrap_or_default();
        let artifact = matches!(item.mutation.kind, MutationKind::CreateArtifact { .. });
        let action = if artifact {
            "immutable-artifact"
        } else {
            "immutable-record"
        };
        let sha256 = sha256_hex(content.as_bytes());
        let details = json!({"path": path, "sha256": sha256});
        if let Place::Artifact = item.place {
            return self.create_bytes(path, content, &sha256, details);
        }
        let existing = load(self.tx, &item.place, path)?;
        if let Some(stored) = existing {
            if artifact {
                // The same artifact twice is the same evidence; another content is a defect.
                if sha_of(&stored.record) == sha256 {
                    return Ok(Effect {
                        action,
                        details,
                        revision: Some(stored.revision),
                    });
                }
                return Err(invariant(format!(
                    "{path} is immutable evidence and holds other content"
                )));
            }
            return Err(revision_conflict(path, 0, stored.revision));
        }
        let record = item.record.clone().unwrap_or_default();
        match &item.place {
            Place::Typed(spec, id) => {
                if spec.table == BATCH.table {
                    crate::bugfix::check_new(&record)
                        .map_err(|problem| invariant(format!("{path}: {problem}")))?;
                    if marks_open_batch_deleting(None, record.get("state").and_then(Value::as_str))
                    {
                        return Err(deleting_refused(id, "nothing"));
                    }
                    self.moves_generation = true;
                    if closed_batch::is_closed(record.get("state").and_then(Value::as_str)) {
                        self.closing.insert(id.clone());
                    }
                }
                if spec.table == DISPATCH_STATUS.table {
                    self.status_writes.insert(id.clone());
                }
                let params = spec.split(id, record);
                sqlite(
                    self.tx
                        .execute(&spec.insert_sql(), rusqlite::params_from_iter(params)),
                )?;
            }
            Place::QaLease => return Err(generic_lease_refused(path)),
            Place::QaQueue(id) => {
                sqlite(self.tx.execute(
                    "INSERT INTO qa_queue (id, body_json) VALUES (?1, ?2)",
                    rusqlite::params![id, compact(&record)],
                ))?;
            }
            Place::Record(collection) => {
                sqlite(self.tx.execute(
                    "INSERT INTO record (path, collection, body_json) VALUES (?1, ?2, ?3)",
                    rusqlite::params![path, collection, compact(&record)],
                ))?;
            }
            Place::Artifact => {}
        }
        Ok(Effect {
            action,
            details,
            revision: Some(1),
        })
    }

    fn create_bytes(
        &self,
        path: &str,
        content: &str,
        sha256: &str,
        details: Value,
    ) -> Result<Effect, ErrorBody> {
        let stored: Option<String> = sqlite(
            self.tx
                .query_row(
                    "SELECT sha256 FROM artifact WHERE path = ?1",
                    [path],
                    |row| row.get(0),
                )
                .optional(),
        )?;
        match stored {
            Some(found) if found == sha256 => {}
            Some(_) => {
                return Err(invariant(format!(
                    "{path} is immutable evidence and holds other content"
                )));
            }
            None => {
                sqlite(self.tx.execute(
                    "INSERT INTO artifact (path, bytes, sha256) VALUES (?1, ?2, ?3)",
                    rusqlite::params![path, content.as_bytes(), sha256],
                ))?;
            }
        }
        Ok(Effect {
            action: "immutable-artifact",
            details,
            revision: None,
        })
    }

    fn replace(&mut self, item: &Planned) -> Result<Effect, ErrorBody> {
        let path = &item.mutation.path;
        let immutable = match &item.place {
            Place::Typed(spec, _) => !spec.replaceable(),
            Place::Record(collection) => EVIDENCE_COLLECTIONS.contains(&collection.as_str()),
            Place::Artifact => true,
            Place::QaLease | Place::QaQueue(_) => false,
        };
        if immutable {
            return Err(invariant(format!("{path} is immutable evidence")));
        }
        let Some(stored) = load(self.tx, &item.place, path)? else {
            return Err(not_found(path));
        };
        self.check_revision(item, stored.revision)?;
        let record = item.record.clone().unwrap_or_default();
        match &item.place {
            Place::Typed(spec, id) => {
                if spec.table == BATCH.table {
                    // Issue #1330: a scope extension is appended, never rewritten or dropped.
                    crate::policy::scope_extensions_append_only(&stored.record, &record)
                        .map_err(|problem| invariant(format!("{path}: {problem}")))?;
                    // Issue #1168: a batch's flow_contract is pinned once and never mutated.
                    crate::policy::flow_contract_immutable(&stored.record, &record)
                        .map_err(|problem| invariant(format!("{path}: {problem}")))?;
                    // Issue #1169: enforce flow_state monotonicity, append-only logs, and candidate binding.
                    crate::policy::flow_state_invariants(&stored.record, &record)
                        .map_err(|problem| invariant(format!("{path}: {problem}")))?;
                    // ADR 0052, section 1: a bugfix stage moves only with its decision.
                    let decision = match &item.mutation.kind {
                        MutationKind::Replace { decision, .. } => decision.as_ref(),
                        _ => None,
                    };
                    crate::bugfix::check_replace(&stored.record, &record, decision)
                        .map_err(|problem| invariant(format!("{path}: {problem}")))?;
                }
                if spec.table == BATCH.table && stored.record.get("state") != record.get("state") {
                    let from = stored.record.get("state").and_then(Value::as_str);
                    if marks_open_batch_deleting(from, record.get("state").and_then(Value::as_str))
                    {
                        return Err(deleting_refused(id, from.unwrap_or("nothing")));
                    }
                    self.moves_generation = true;
                    if closed_batch::is_closed(record.get("state").and_then(Value::as_str)) {
                        self.closing.insert(id.clone());
                    }
                }
                if spec.table == DISPATCH_STATUS.table {
                    self.status_writes.insert(id.clone());
                }
                let mut params = spec.split(id, record.clone());
                let id_param = params.remove(0);
                params.push(id_param);
                sqlite(
                    self.tx
                        .execute(&spec.update_sql(), rusqlite::params_from_iter(params)),
                )?;
            }
            Place::QaLease => return Err(generic_lease_refused(path)),
            Place::QaQueue(id) => {
                sqlite(self.tx.execute(
                    "UPDATE qa_queue SET body_json = ?1, revision = revision + 1 WHERE id = ?2",
                    rusqlite::params![compact(&record), id],
                ))?;
            }
            Place::Record(_) => {
                sqlite(self.tx.execute(
                    "UPDATE record SET body_json = ?1, revision = revision + 1 WHERE path = ?2",
                    rusqlite::params![compact(&record), path],
                ))?;
            }
            Place::Artifact => {}
        }
        let content = item.mutation.kind.content().unwrap_or_default();
        let mut details = Map::new();
        details.insert("path".to_owned(), json!(path));
        details.insert("before_sha256".to_owned(), json!(sha_of(&stored.record)));
        details.insert("sha256".to_owned(), json!(sha256_hex(content.as_bytes())));
        if path.starts_with("batches/") {
            details.insert(
                "from".to_owned(),
                stored.record.get("state").cloned().unwrap_or(Value::Null),
            );
            details.insert(
                "to".to_owned(),
                record.get("state").cloned().unwrap_or(Value::Null),
            );
        }
        if let MutationKind::Replace {
            decision: Some(decision),
            ..
        } = &item.mutation.kind
        {
            details.insert("decision".to_owned(), decision.clone());
        }
        Ok(Effect {
            action: "transition",
            details: Value::Object(details),
            revision: Some(stored.revision + 1),
        })
    }

    fn delete(&mut self, item: &Planned) -> Result<Vec<Effect>, ErrorBody> {
        let path = &item.mutation.path;
        let deletable = match &item.place {
            Place::Record(collection) => !EVIDENCE_COLLECTIONS.contains(&collection.as_str()),
            Place::QaLease | Place::QaQueue(_) => true,
            Place::Typed(spec, id) if spec.purgeable() => return self.purge_row(item, spec, id),
            Place::Typed(..) | Place::Artifact => false,
        };
        if !deletable {
            return Err(invariant(format!("{path} is immutable evidence")));
        }
        let Some(stored) = load(self.tx, &item.place, path)? else {
            return Err(not_found(path));
        };
        self.check_revision(item, stored.revision)?;
        match &item.place {
            Place::QaLease => return Err(generic_lease_refused(path)),
            Place::QaQueue(id) => {
                sqlite(self.tx.execute("DELETE FROM qa_queue WHERE id = ?1", [id]))?;
            }
            Place::Record(_) => {
                sqlite(
                    self.tx
                        .execute("DELETE FROM record WHERE path = ?1", [path]),
                )?;
            }
            Place::Typed(..) | Place::Artifact => {}
        }
        Ok(vec![deletion(
            path,
            sha_of(&stored.record),
            item.mutation.kind.reason(),
        )])
    }

    /// Delete one row of a batch marked `deleting` (ADR 0048): every check runs before any row
    /// goes, and a dispatch takes its finished executions with it, each with its own record.
    fn purge_row(
        &mut self,
        item: &Planned,
        spec: &Spec,
        id: &str,
    ) -> Result<Vec<Effect>, ErrorBody> {
        let path = &item.mutation.path;
        let reason = item.mutation.kind.reason();
        let Some(stored) = load(self.tx, &item.place, path)? else {
            return Err(not_found(path));
        };
        let batch = if spec.table == BATCH.table || spec.table == PLAN.table {
            Some(id.to_owned())
        } else if spec.table == DISPATCH.table {
            stored
                .record
                .get("batch_id")
                .and_then(Value::as_str)
                .map(str::to_owned)
        } else {
            dispatch_batch(self.tx, id)?
        };
        self.require_deleting(path, batch.as_deref())?;
        self.require_children_gone(path, spec, id)?;
        // A plan is immutable and a read names no revision for it.
        if spec.revisioned() {
            self.check_revision(item, stored.revision)?;
        }
        let mut effects = Vec::new();
        if spec.table == DISPATCH.table {
            let found = executions::every_of_dispatch(self.tx, id)?;
            if let Some(live) = found
                .iter()
                .find(|execution| !executions::is_terminal(execution.state))
            {
                return Err(live_execution_refused(id, live));
            }
            for execution in found {
                sqlite(
                    self.tx
                        .execute("DELETE FROM executions WHERE id = ?1", [&execution.id]),
                )?;
                effects.push(deletion(
                    &format!("{EXECUTIONS_DIRECTORY}/{}.json", execution.id),
                    execution.digest(),
                    reason,
                ));
            }
        }
        if spec.table == BATCH.table {
            self.moves_generation = true;
        }
        sqlite(
            self.tx
                .execute(&format!("DELETE FROM {} WHERE id = ?1", spec.table), [id]),
        )?;
        effects.push(deletion(path, sha_of(&stored.record), reason));
        Ok(effects)
    }

    /// The row at `path` belongs to `batch`, and the batch is marked `deleting`.
    fn require_deleting(&self, path: &str, batch: Option<&str>) -> Result<(), ErrorBody> {
        let state: Option<String> = match batch {
            Some(batch) => sqlite(
                self.tx
                    .query_row("SELECT state FROM batch WHERE id = ?1", [batch], |row| {
                        row.get(0)
                    })
                    .optional(),
            )?,
            None => None,
        };
        if state.as_deref() == Some("deleting") {
            return Ok(());
        }
        Err(failure(
            ErrorCode::InvariantViolation,
            FailureDomain::Tooling,
            false,
            format!(
                "the change deletes {path}, whose batch {} is {}; only the rows of a batch \
                 marked deleting are deleted",
                batch.unwrap_or("(none)"),
                state.as_deref().unwrap_or("not stored")
            ),
            "mark the batch for deletion first with batch mark-delete (ADR 0048)",
        )
        .with_fact("batch_id", batch.map_or(Value::Null, |batch| json!(batch)))
        .with_fact("state", state.map_or(Value::Null, Value::String)))
    }

    /// A parent row goes only after its children: the statuses of a dispatch before it, the plan
    /// and the dispatches of a batch before the batch.
    fn require_children_gone(&self, path: &str, spec: &Spec, id: &str) -> Result<(), ErrorBody> {
        let children: i64 = if spec.table == BATCH.table {
            sqlite(self.tx.query_row(
                "SELECT (SELECT COUNT(*) FROM plan WHERE id = ?1)
                      + (SELECT COUNT(*) FROM dispatch WHERE batch_id = ?1)",
                [id],
                |row| row.get(0),
            ))?
        } else if spec.table == DISPATCH.table {
            sqlite(self.tx.query_row(
                "SELECT COUNT(*) FROM dispatch_status WHERE id = ?1",
                [id],
                |row| row.get(0),
            ))?
        } else {
            0
        };
        if children == 0 {
            return Ok(());
        }
        Err(failure(
            ErrorCode::InvariantViolation,
            FailureDomain::Tooling,
            false,
            format!("the change deletes {path} while {children} of its child rows remain"),
            "delete the rows of a batch in the order dispatch_status -> dispatch -> plan -> batch \
             (ADR 0048)",
        )
        .with_fact("path", path)
        .with_fact("remaining_children", children))
    }

    fn lease(&mut self, item: &Planned) -> Result<Effect, ErrorBody> {
        let MutationKind::Lease {
            request,
            reason,
            decision,
        } = &item.mutation.kind
        else {
            return Err(malformed("a lease operation carries a lease object"));
        };
        let applied = lease::apply(
            self.tx,
            request,
            reason.as_deref(),
            decision.as_ref(),
            self.peer_pid,
        )?;
        self.lease = Some(applied.lease);
        Ok(Effect {
            action: applied.action,
            details: applied.details,
            revision: applied.revision,
        })
    }

    /// A recovery record belongs to a batch the store holds, in this transaction.
    fn require_batch(&self, item: &Planned) -> Result<(), ErrorBody> {
        let Place::Record(collection) = &item.place else {
            return Ok(());
        };
        let Some(batch) = recovery_batch(&item.mutation.path).filter(|_| collection == RECOVERY)
        else {
            return Ok(());
        };
        let held: Option<i64> = sqlite(
            self.tx
                .query_row("SELECT 1 FROM batch WHERE id = ?1", [batch], |row| {
                    row.get(0)
                })
                .optional(),
        )?;
        match held {
            Some(_) => Ok(()),
            None => Err(not_found(&format!("batches/{batch}.json"))),
        }
    }

    /// The effects of one mutation; the effect on its own path comes last.
    fn apply(&mut self, item: &Planned) -> Result<Vec<Effect>, ErrorBody> {
        self.require_batch(item)?;
        let effects = match item.mutation.kind {
            MutationKind::Create { .. } | MutationKind::CreateArtifact { .. } => {
                vec![self.create(item)?]
            }
            MutationKind::Replace { .. } => vec![self.replace(item)?],
            MutationKind::Delete { .. } => self.delete(item)?,
            MutationKind::Lease { .. } => vec![self.lease(item)?],
        };
        self.seen.insert(item.mutation.path.clone());
        Ok(effects)
    }
}

/// The audit effect of a deleted row.
fn deletion(path: &str, sha256: String, reason: Option<&str>) -> Effect {
    Effect {
        action: "deletion",
        details: json!({"path": path, "sha256": sha256, "reason": reason}),
        revision: None,
    }
}

/// The refusal to delete dispatch `dispatch` while `live`, one of its executions, may still run.
/// It is in the policy domain: the store does not remember it, so the same purge succeeds once
/// the execution has finished.
fn live_execution_refused(dispatch: &str, live: &executions::Execution) -> ErrorBody {
    failure(
        ErrorCode::InvariantViolation,
        FailureDomain::Policy,
        false,
        format!(
            "the change deletes dispatch {dispatch} while its execution {} is {}",
            live.id,
            live.state.as_str()
        ),
        "wait until the execution exits or is lost (dispatch cancel stops it), then purge the \
         batch again (ADR 0048)",
    )
    .with_fact("dispatch_id", dispatch)
    .with_fact("execution_id", live.id.as_str())
    .with_fact("execution_state", live.state.as_str())
}

/// How a request ended inside its transaction.
enum Step {
    /// The request was applied; the transaction must commit.
    Done(Written),
    /// An earlier attempt of the same request was committed; nothing changed.
    Replayed(Written),
}

fn stored_result(result_json: &str) -> Result<Written, ErrorBody> {
    let result: Value = serde_json::from_str(result_json)
        .map_err(|err| store_failed(format!("a stored result is not JSON: {err}")))?;
    let revision = result
        .get("audit_seq")
        .and_then(Value::as_u64)
        .ok_or_else(|| store_failed("a stored result has no audit_seq"))?;
    Ok(Written {
        revision,
        result,
        touched: Vec::new(),
    })
}

/// The operation row of an earlier attempt: its stored result, its stored failure, or the
/// conflict of another request that used the same id.
fn replay(
    tx: &Transaction<'_>,
    operation_id: &str,
    digest: &str,
) -> Result<Option<Written>, ErrorBody> {
    let found: Option<(String, String, Option<String>)> = sqlite(
        tx.query_row(
            "SELECT request_digest, state, result_json FROM operations WHERE operation_id = ?1",
            [operation_id],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .optional(),
    )?;
    let Some((stored_digest, state, result_json)) = found else {
        return Ok(None);
    };
    if stored_digest != digest {
        return Err(failure(
            ErrorCode::IdempotencyConflict,
            FailureDomain::Tooling,
            false,
            format!("the operation id {operation_id} was used for another request"),
            "this operation id was used for another request; repeat the command, it derives a new id from the current revision",
        ));
    }
    let result_json = result_json.unwrap_or_default();
    match state.as_str() {
        "committed" => stored_result(&result_json).map(Some),
        "failed" => Err(serde_json::from_str::<ErrorBody>(&result_json)
            .map_err(|err| store_failed(format!("a stored failure is not an error: {err}")))?),
        _ => Err(store_busy("the operation is still being applied")),
    }
}

/// The generation class of a request: check the revision its command read, then move it when the
/// request created a batch or changed the state of one. Returns the revision after the request.
fn guard_generation(
    tx: &Transaction<'_>,
    expected: Option<i64>,
    moves: bool,
) -> Result<i64, ErrorBody> {
    let current: i64 = sqlite(tx.query_row(
        "SELECT COALESCE((SELECT revision FROM generation WHERE id = 1), 0)",
        [],
        |row| row.get(0),
    ))?;
    if let Some(expected) = expected
        && expected != current
    {
        return Err(revision_conflict("generation", expected, current));
    }
    if !moves {
        return Ok(current);
    }
    sqlite(tx.execute(
        "INSERT INTO generation (id, revision) VALUES (1, 1)
         ON CONFLICT (id) DO UPDATE SET revision = revision + 1",
        [],
    ))?;
    Ok(current + 1)
}

fn run(
    tx: &Transaction<'_>,
    request: &Request,
    digest: &str,
    parsed: Parsed,
    peer_pid: Option<u32>,
) -> Result<Step, ErrorBody> {
    let Parsed {
        mutations,
        expected_generation_revision,
    } = parsed;
    if let Some(written) = replay(tx, &request.operation_id, digest)? {
        return Ok(Step::Replayed(written));
    }
    // An ordinary command verifies the audit records after the checkpoint (ADR 0020, section 4)
    // before it adds to the chain.
    audit::verify_tail(tx).map_err(|broken| broken.to_error())?;
    if let (Some(expected), Some(batch)) = (request.expected_revision, &request.batch_id) {
        let path = format!("batches/{batch}.json");
        let actual: i64 = sqlite(
            tx.query_row("SELECT revision FROM batch WHERE id = ?1", [batch], |row| {
                row.get(0)
            })
            .optional(),
        )?
        .unwrap_or(0);
        let expected = i64::try_from(expected).unwrap_or(i64::MAX);
        if expected != actual {
            return Err(revision_conflict(&path, expected, actual));
        }
    }
    let planned = mutations
        .into_iter()
        .map(plan)
        .collect::<Result<Vec<_>, _>>()?;
    check_one_batch(&planned, request, tx)?;

    // The rows are touched class by class; inside a class the order of the request holds.
    let mut order: Vec<usize> = (0..planned.len()).collect();
    order.sort_by_key(|index| u8::from(planned[*index].place.class() == CLASS_QA_LANE));
    let mut applying = Applying {
        tx,
        seen: BTreeSet::new(),
        moves_generation: false,
        closing: BTreeSet::new(),
        status_writes: BTreeSet::new(),
        peer_pid,
        lease: None,
    };
    let mut effects: Vec<Vec<Effect>> = planned.iter().map(|_| Vec::new()).collect();
    let mut touched: Vec<&'static str> = Vec::new();
    let mut revisions = Map::new();
    for index in order {
        let item = &planned[index];
        let applied = applying.apply(item)?;
        touched.push(item.place.class());
        match applied.last().and_then(|effect| effect.revision) {
            Some(revision) => {
                revisions.insert(item.mutation.path.clone(), json!(revision));
            }
            None => {
                revisions.remove(&item.mutation.path);
            }
        }
        effects[index] = applied;
    }
    // Invariant I2 (ADR 0048), after every mutation of the request: a status the same request
    // settles no longer holds its batch open, whatever the order of the mutations.
    for batch in &applying.closing {
        let live = sqlite(closed_batch::live_dispatches(
            tx,
            &closed_batch::Scope::Batch(batch),
        ))?;
        if !live.is_empty() {
            return Err(closed_batch_refused(&live));
        }
    }
    // The reverse direction of invariant I2 (issue #1370), after every mutation of the request:
    // the request must not leave a dispatch whose status it writes live in a closed batch.
    for dispatch in &applying.status_writes {
        let revived = sqlite(closed_batch::live_dispatches(
            tx,
            &closed_batch::Scope::ClosedDispatch(dispatch),
        ))?;
        if let Some(first) = revived.first() {
            return Err(revived_refused(first));
        }
    }

    // The generation class: the guard of the shared state, then one audit record per mutation, in
    // the order of the request.
    let generation_revision =
        guard_generation(tx, expected_generation_revision, applying.moves_generation)?;
    let at = iso_now();
    let mut audit_seq = 0;
    for effect in effects.into_iter().flatten() {
        audit_seq = sqlite_audit(tx, &at, &effect)?;
    }
    // The chain was verified up to its old tail and this request appended to it: the checkpoint
    // moves to the new tail in the same transaction.
    if let Some((seq, chain)) = sqlite(audit::tail(tx))? {
        sqlite(audit::move_checkpoint(tx, seq, &chain))?;
    }
    touched.push(CLASS_GENERATION);
    let mut result = json!({
        "revisions": revisions,
        "audit_seq": audit_seq,
        "generation_revision": generation_revision,
    });
    if let Some(lease) = applying.lease {
        result["lease"] = lease;
    }
    sqlite(tx.execute(
        "INSERT INTO operations (operation_id, operation, request_digest, state, result_json, created_at, completed_at)
         VALUES (?1, ?2, ?3, 'committed', ?4, ?5, ?5)",
        rusqlite::params![request.operation_id, request.operation, digest, result.to_string(), at],
    ))?;
    Ok(Step::Done(Written {
        revision: u64::try_from(audit_seq).unwrap_or(0),
        result,
        touched,
    }))
}

fn sqlite_audit(tx: &Transaction<'_>, at: &str, effect: &Effect) -> Result<i64, ErrorBody> {
    audit::append(tx, at, effect.action, &effect.details).map_err(|err| match err {
        Error::Interrupted(message) => store_failed(message),
        other => from_state(&other),
    })
}

fn open(state: &Path) -> Result<Connection, ErrorBody> {
    let mut connection = sqlite(store_open(
        &state.join(STORE_NAME),
        Access::Write,
        Some(busy_timeout()),
    ))?;
    schema::upgrade(&mut connection).map_err(|err| from_state(&err))?;
    Ok(connection)
}

/// Remember a deterministic refusal, so a repeat of the same operation gets the same error. The
/// record is best effort: a repeat that finds none is refused by the same checks again.
fn record_failure(connection: &mut Connection, request: &Request, digest: &str, error: &ErrorBody) {
    let Ok(body) = serde_json::to_string(error) else {
        return;
    };
    let at = iso_now();
    let Ok(tx) = connection.transaction_with_behavior(TransactionBehavior::Immediate) else {
        return;
    };
    let inserted = tx.execute(
        "INSERT OR IGNORE INTO operations (operation_id, operation, request_digest, state, result_json, created_at, completed_at)
         VALUES (?1, ?2, ?3, 'failed', ?4, ?5, ?5)",
        rusqlite::params![request.operation_id, request.operation, digest, body, at],
    );
    if inserted.is_ok() {
        let _ = tx.commit();
    }
}

/// A refusal the same request meets again: a stale revision, or a change that breaks an invariant
/// of the schema. A broken chain (the infrastructure domain) is not one: it ends when the store
/// is restored, and the same operation must then be able to run.
fn is_recorded(error: &ErrorBody) -> bool {
    error.code == ErrorCode::RevisionConflict
        || (error.code == ErrorCode::InvariantViolation && error.domain == FailureDomain::Tooling)
}

/// Apply one `state.write` request to the store of `state`, from a client whose pid is unknown.
///
/// # Errors
/// See [`write_for`].
pub fn write(state: &Path, request: &Request) -> Result<Written, ErrorBody> {
    write_for(state, request, None)
}

/// Apply one `state.write` request to the store of `state`. `peer_pid` is the pid of the client
/// process as the kernel reported it to the IPC server; a lease the request acquires records the
/// identity of that process.
///
/// # Errors
/// The typed error the response carries: `malformed_request`, `not_found`, `revision_conflict`,
/// `idempotency_conflict`, `store_busy`, `invariant_violation`, `lease_held`,
/// `fencing_mismatch`, `policy_denied` or `internal`.
pub fn write_for(
    state: &Path,
    request: &Request,
    peer_pid: Option<u32>,
) -> Result<Written, ErrorBody> {
    match epoch(state) {
        Epoch::Store(_) => {}
        Epoch::FileLedger => {
            return Err(not_attached(
                "the file ledger is the authority of this repository",
            ));
        }
        Epoch::Inconsistent(reason) => return Err(not_attached(&reason)),
    }
    let parsed = parse_payload(request.payload.as_ref())?;
    let digest = request_digest(request);
    hooks::reach_once("state.write:before-begin").map_err(store_failed)?;
    let mut connection = open(state)?;
    // A store without a checkpoint is verified whole here, outside the transaction.
    audit::ensure_checkpoint(&mut connection).map_err(|broken| broken.to_error())?;
    let outcome = transact(&mut connection, request, &digest, parsed, peer_pid);
    // The transaction is rolled back by now; a refusal that a repeat would meet again is kept.
    if let Err(error) = &outcome
        && is_recorded(error)
    {
        record_failure(&mut connection, request, &digest, error);
    }
    outcome
}

fn transact(
    connection: &mut Connection,
    request: &Request,
    digest: &str,
    parsed: Parsed,
    peer_pid: Option<u32>,
) -> Result<Written, ErrorBody> {
    let tx = sqlite(connection.transaction_with_behavior(TransactionBehavior::Immediate))?;
    hooks::reach_once("state.write:in-transaction").map_err(store_failed)?;
    match run(&tx, request, digest, parsed, peer_pid)? {
        Step::Done(written) => {
            sqlite(tx.commit())?;
            Ok(written)
        }
        Step::Replayed(written) => Ok(written),
    }
}

fn not_attached(reason: &str) -> ErrorBody {
    failure(
        ErrorCode::NotFound,
        FailureDomain::Policy,
        false,
        format!("the runtime store is not the authority of this repository: {reason}"),
        "run `harness-runtime migrate --repo <repo>`, or use the installation that matches the state",
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_store_busy_refusal_of_the_state_stays_retryable() {
        let busy = from_state(&Error::refused(ErrorCode::StoreBusy, "locked", "repeat"));
        let refused = from_state(&Error::refused(
            ErrorCode::ProtocolUnsupported,
            "newer",
            "update",
        ));

        assert_eq!(
            (busy.code, busy.domain, busy.retryable),
            (ErrorCode::StoreBusy, FailureDomain::Infrastructure, true)
        );
        assert_eq!(
            (refused.code, refused.domain, refused.retryable),
            (
                ErrorCode::ProtocolUnsupported,
                FailureDomain::Tooling,
                false
            )
        );
    }
}
