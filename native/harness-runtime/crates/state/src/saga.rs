//! Unified journaled saga engine shared by all seven operational contours (ADR 0054).
//!
//! Ordinary step transitions live solely in `saga_steps` (never in the hash-chained `audit`
//! table). Only crossing a `pivot` step seals a `saga-pivot` record in `audit`, in the same
//! SQLite transaction. After a pivot step completes, rollback/compensation is rejected in both
//! Rust and SQLite triggers; only forward-recovery using the same `idempotency_key` (or an
//! explicit revert PR) is permitted.

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use rusqlite::{Connection, OptionalExtension, Row, Transaction, TransactionBehavior};
use serde_json::{Value, json};

use crate::audit;
use crate::store_error::invariant;
use crate::write::{failure, sqlite};

/// The seven operational contours supported by the unified saga engine (ADR 0054, section 2).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum SagaContour {
    EpicAutopilot,
    TicketBatch,
    ContainerLaunch,
    MergeRebase,
    QaRun,
    ReleaseCut,
    Recovery,
}

impl SagaContour {
    pub const ALL: [Self; 7] = [
        Self::EpicAutopilot,
        Self::TicketBatch,
        Self::ContainerLaunch,
        Self::MergeRebase,
        Self::QaRun,
        Self::ReleaseCut,
        Self::Recovery,
    ];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::EpicAutopilot => "epic_autopilot",
            Self::TicketBatch => "ticket_batch",
            Self::ContainerLaunch => "container_launch",
            Self::MergeRebase => "merge_rebase",
            Self::QaRun => "qa_run",
            Self::ReleaseCut => "release_cut",
            Self::Recovery => "recovery",
        }
    }

    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|c| c.as_str() == text)
    }

    /// Return the ADR 0054 classification of `step_name` inside this contour, or `None` if
    /// `step_name` is not part of the contour's closed catalog.
    #[must_use]
    pub fn step_kind(self, step_name: &str) -> Option<StepKind> {
        use StepKind::{Compensatable, Pivot, Reversible};
        match (self, step_name) {
            // 1. epic_autopilot
            (
                Self::EpicAutopilot,
                "intake" | "sort_deps" | "epic_reconcile" | "await_human_merge",
            ) => Some(Reversible),
            (Self::EpicAutopilot, "run_ticket" | "open_integration_pr") => Some(Compensatable),
            (Self::EpicAutopilot, "merge_ticket_pr") => Some(Pivot),
            // 2. ticket_batch
            (Self::TicketBatch, "plan" | "review" | "qa" | "merge_ticket_pr" | "close_ticket") => {
                Some(Reversible)
            }
            (Self::TicketBatch, "worktree" | "implement") => Some(Compensatable),
            (Self::TicketBatch, "push" | "open_pr") => Some(Pivot),
            // 3. container_launch
            (
                Self::ContainerLaunch,
                "create_network" | "start_sidecar" | "start_worker" | "attach" | "teardown",
            ) => Some(Compensatable),
            // 4. merge_rebase
            (Self::MergeRebase, "fetch_tip" | "delta_check" | "verify_closed") => Some(Reversible),
            (Self::MergeRebase, "rebase" | "push_with_lease") => Some(Compensatable),
            (Self::MergeRebase, "merge_if_sha_matches") => Some(Pivot),
            // 5. qa_run
            (
                Self::QaRun,
                "prepare_env" | "build_bundle" | "run_stages" | "collect_evidence" | "cleanup",
            ) => Some(Compensatable),
            // 6. release_cut
            (Self::ReleaseCut, "collect_fragments" | "full_qa" | "sync_prs") => Some(Reversible),
            (Self::ReleaseCut, "bump_version" | "release_pr") => Some(Compensatable),
            (Self::ReleaseCut, "tag") => Some(Pivot),
            // 7. recovery
            (Self::Recovery, "paused") => Some(Pivot),
            (Self::Recovery, "diagnosing" | "rewound" | "resumed_auto" | "manual_hold") => {
                Some(Reversible)
            }
            (Self::Recovery, "compensating") => Some(Compensatable),
            _ => None,
        }
    }
}

/// Step reversibility classification (ADR 0054).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum StepKind {
    Reversible,
    Compensatable,
    Pivot,
}

impl StepKind {
    pub const ALL: [Self; 3] = [Self::Reversible, Self::Compensatable, Self::Pivot];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Reversible => "reversible",
            Self::Compensatable => "compensatable",
            Self::Pivot => "pivot",
        }
    }

    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|k| k.as_str() == text)
    }
}

/// Lifecycle state of a single row in `saga_steps`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum StepState {
    Pending,
    Running,
    Completed,
    Failed,
    Compensating,
    Compensated,
    Skipped,
}

impl StepState {
    pub const ALL: [Self; 7] = [
        Self::Pending,
        Self::Running,
        Self::Completed,
        Self::Failed,
        Self::Compensating,
        Self::Compensated,
        Self::Skipped,
    ];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Pending => "pending",
            Self::Running => "running",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Compensating => "compensating",
            Self::Compensated => "compensated",
            Self::Skipped => "skipped",
        }
    }

    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|s| s.as_str() == text)
    }

    #[must_use]
    pub const fn is_terminal(self) -> bool {
        matches!(self, Self::Compensated | Self::Skipped)
    }

    /// Whether the state machine and SQLite trigger `saga_steps_transition` allow `from -> to`.
    #[must_use]
    pub const fn allowed(from: Self, to: Self) -> bool {
        use StepState::{Compensated, Compensating, Completed, Failed, Pending, Running, Skipped};
        matches!(
            (from, to),
            (
                Pending,
                Running | Completed | Failed | Compensating | Skipped
            ) | (Running, Completed | Failed | Compensating)
                | (Failed, Running | Compensating | Skipped)
                | (Completed, Compensating)
                | (Compensating, Compensated | Failed)
        )
    }
}

/// One row of `saga_steps`.
#[derive(Clone, Debug, PartialEq)]
pub struct SagaStep {
    pub seq: i64,
    pub step_id: String,
    pub saga_id: String,
    pub contour: SagaContour,
    pub step_name: String,
    pub step_kind: StepKind,
    pub idempotency_key: String,
    pub state: StepState,
    pub attempt: i64,
    pub revision: i64,
    pub payload: Value,
    pub result: Option<Value>,
    pub compensation: Option<Value>,
    pub error: Option<Value>,
    pub created_at: String,
    pub updated_at: String,
    pub completed_at: Option<String>,
    pub compensated_at: Option<String>,
}

const COLUMNS: &str = "seq, step_id, saga_id, contour, step_name, step_kind, idempotency_key,
    state, attempt, revision, payload_json, result_json, compensation_json, error_json,
    created_at, updated_at, completed_at, compensated_at";

fn parse_json(row: &Row<'_>, index: usize) -> rusqlite::Result<Option<Value>> {
    row.get::<_, Option<String>>(index)?
        .map(|text| {
            serde_json::from_str(&text).map_err(|err| {
                rusqlite::Error::FromSqlConversionFailure(
                    index,
                    rusqlite::types::Type::Text,
                    Box::new(err),
                )
            })
        })
        .transpose()
}

impl SagaStep {
    fn from_row(row: &Row<'_>) -> rusqlite::Result<Self> {
        let contour_text: String = row.get(3)?;
        let kind_text: String = row.get(5)?;
        let state_text: String = row.get(7)?;
        let contour = SagaContour::parse(&contour_text).ok_or_else(|| {
            rusqlite::Error::FromSqlConversionFailure(
                3,
                rusqlite::types::Type::Text,
                format!("unknown saga contour {contour_text:?}").into(),
            )
        })?;
        let step_kind = StepKind::parse(&kind_text).ok_or_else(|| {
            rusqlite::Error::FromSqlConversionFailure(
                5,
                rusqlite::types::Type::Text,
                format!("unknown saga step_kind {kind_text:?}").into(),
            )
        })?;
        let state = StepState::parse(&state_text).ok_or_else(|| {
            rusqlite::Error::FromSqlConversionFailure(
                7,
                rusqlite::types::Type::Text,
                format!("unknown saga step state {state_text:?}").into(),
            )
        })?;
        Ok(Self {
            seq: row.get(0)?,
            step_id: row.get(1)?,
            saga_id: row.get(2)?,
            contour,
            step_name: row.get(4)?,
            step_kind,
            idempotency_key: row.get(6)?,
            state,
            attempt: row.get(8)?,
            revision: row.get(9)?,
            payload: parse_json(row, 10)?.unwrap_or(Value::Null),
            result: parse_json(row, 11)?,
            compensation: parse_json(row, 12)?,
            error: parse_json(row, 13)?,
            created_at: row.get(14)?,
            updated_at: row.get(15)?,
            completed_at: row.get(16)?,
            compensated_at: row.get(17)?,
        })
    }
}

/// Specification for starting or registering a saga step.
pub struct BeginStep<'a> {
    pub step_id: &'a str,
    pub saga_id: &'a str,
    pub contour: SagaContour,
    pub step_name: &'a str,
    pub idempotency_key: &'a str,
    pub payload: &'a Value,
}

/// Result of an idempotent [`begin_step`] call.
#[derive(Clone, Debug, PartialEq)]
pub enum BeginOutcome {
    Started(SagaStep),
    AlreadyDone(SagaStep),
    InProgress(SagaStep),
}

/// Complete replay view of one saga ordered by `seq ASC`.
#[derive(Clone, Debug, PartialEq)]
pub struct SagaReplay {
    pub saga_id: String,
    pub contour: SagaContour,
    pub pivot_crossed: bool,
    pub steps: Vec<SagaStep>,
}

const POST_PIVOT_REMEDY: &str = "rollback after a completed pivot step is forbidden; use forward-recovery with the same idempotency_key or open an explicit revert PR";

fn post_pivot_error(saga_id: &str, detail: &str) -> ErrorBody {
    tracing::error!(
        target: "harness.runtime.saga.compensation",
        event = "saga.post_pivot_rollback_forbidden",
        saga_id = %saga_id,
        detail = %detail,
        "post-pivot rollback or compensation rejected"
    );
    invariant(format!("saga {saga_id}: {detail}"))
        .with_fact("reason", "post_pivot_rollback_forbidden")
        .with_fact("saga_id", saga_id)
        .with_fact("remedy", POST_PIVOT_REMEDY)
}

fn require_step_kind(contour: SagaContour, step_name: &str) -> Result<StepKind, ErrorBody> {
    contour.step_kind(step_name).ok_or_else(|| {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.unknown_step",
            contour = contour.as_str(),
            step_name = %step_name,
            "unknown saga step for contour"
        );
        invariant(format!(
            "unknown saga step {step_name:?} for contour {}",
            contour.as_str()
        ))
    })
}

fn check_idempotency_match(
    existing: &SagaStep,
    spec: &BeginStep<'_>,
    kind: StepKind,
) -> Result<(), ErrorBody> {
    if existing.saga_id != spec.saga_id
        || existing.contour != spec.contour
        || existing.step_name != spec.step_name
        || existing.step_kind != kind
    {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.idempotency_conflict",
            saga_id = %spec.saga_id,
            step_id = %spec.step_id,
            contour = spec.contour.as_str(),
            step_name = %spec.step_name,
            step_kind = kind.as_str(),
            attempt = existing.attempt,
            "idempotency key conflict on saga step"
        );
        return Err(failure(
            ErrorCode::IdempotencyConflict,
            FailureDomain::Policy,
            false,
            format!(
                "idempotency_key {:?} is already bound to {}/{}::{} ({})",
                spec.idempotency_key,
                existing.saga_id,
                existing.contour.as_str(),
                existing.step_name,
                existing.step_kind.as_str()
            ),
            "reuse the original saga parameters for this idempotency_key or pick a new key",
        ));
    }
    Ok(())
}

fn revision_conflict(step: &SagaStep, actual: i64) -> ErrorBody {
    tracing::warn!(
        target: "harness.runtime.saga.step",
        event = "saga.revision_conflict",
        saga_id = %step.saga_id,
        step_id = %step.step_id,
        contour = step.contour.as_str(),
        step_name = %step.step_name,
        step_kind = step.step_kind.as_str(),
        attempt = step.attempt,
        expected_revision = step.revision,
        actual_revision = actual,
        "revision conflict on saga step"
    );
    failure(
        ErrorCode::RevisionConflict,
        FailureDomain::Infrastructure,
        true,
        format!("another writer changed saga step {}", step.step_id),
        "reload the saga step and retry the transition",
    )
    .with_fact("expected_revision", step.revision)
    .with_fact("actual_revision", actual)
}

/// Begin an immediate write transaction after verifying the audit chain tail.
///
/// # Errors
/// Returns `store_busy` past the busy timeout or an invariant error for a broken audit chain.
pub fn begin(connection: &mut Connection) -> Result<Transaction<'_>, ErrorBody> {
    let tx = sqlite(connection.transaction_with_behavior(TransactionBehavior::Immediate))?;
    audit::verify_tail(&tx).map_err(|broken| broken.to_error())?;
    Ok(tx)
}

/// Load a saga step by `step_id`.
///
/// # Errors
/// Returns a store error if the row cannot be read or contains invalid JSON/enum text.
pub fn load_by_id(connection: &Connection, step_id: &str) -> Result<Option<SagaStep>, ErrorBody> {
    sqlite(
        connection
            .query_row(
                &format!("SELECT {COLUMNS} FROM saga_steps WHERE step_id = ?1"),
                [step_id],
                SagaStep::from_row,
            )
            .optional(),
    )
}

/// Load a saga step by `idempotency_key`.
///
/// # Errors
/// Returns a store error if the row cannot be read or contains invalid JSON/enum text.
pub fn load_by_key(
    connection: &Connection,
    idempotency_key: &str,
) -> Result<Option<SagaStep>, ErrorBody> {
    sqlite(
        connection
            .query_row(
                &format!("SELECT {COLUMNS} FROM saga_steps WHERE idempotency_key = ?1"),
                [idempotency_key],
                SagaStep::from_row,
            )
            .optional(),
    )
}

/// Return whether any `pivot` step of `saga_id` has reached `completed`.
///
/// # Errors
/// Returns a store error if the query fails.
pub fn is_pivot_crossed(connection: &Connection, saga_id: &str) -> Result<bool, ErrorBody> {
    sqlite(connection.query_row(
        "SELECT EXISTS (
             SELECT 1 FROM saga_steps
             WHERE saga_id = ?1 AND step_kind = 'pivot' AND state = 'completed'
         )",
        [saga_id],
        |row| row.get(0),
    ))
}

fn insert_step(
    tx: &Connection,
    spec: &BeginStep<'_>,
    kind: StepKind,
    initial: StepState,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    sqlite(tx.execute(
        "INSERT INTO saga_steps (
             step_id, saga_id, contour, step_name, step_kind, idempotency_key,
             state, attempt, revision, payload_json, created_at, updated_at
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, 1, 1, ?8, ?9, ?9)",
        rusqlite::params![
            spec.step_id,
            spec.saga_id,
            spec.contour.as_str(),
            spec.step_name,
            kind.as_str(),
            spec.idempotency_key,
            initial.as_str(),
            spec.payload.to_string(),
            at,
        ],
    ))?;
    load_by_key(tx, spec.idempotency_key)?
        .ok_or_else(|| invariant("the newly inserted saga step is not stored"))
}

/// Insert a step in `pending` state without starting it (used for `executions::insert`).
/// If the same `idempotency_key` already exists with matching parameters, returns the existing row.
///
/// # Errors
/// Returns `invariant_violation` for unknown step names, `idempotency_conflict` for mismatched
/// parameters, or a store error.
pub fn insert_pending(
    tx: &Connection,
    spec: &BeginStep<'_>,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    let kind = require_step_kind(spec.contour, spec.step_name)?;
    if let Some(existing) = load_by_key(tx, spec.idempotency_key)? {
        check_idempotency_match(&existing, spec, kind)?;
        return Ok(existing);
    }
    let created = insert_step(tx, spec, kind, StepState::Pending, at)?;
    tracing::debug!(
        target: "harness.runtime.saga.step",
        event = "saga.step_pending",
        saga_id = %created.saga_id,
        step_id = %created.step_id,
        contour = created.contour.as_str(),
        step_name = %created.step_name,
        step_kind = created.step_kind.as_str(),
        attempt = created.attempt,
        "saga step inserted as pending"
    );
    Ok(created)
}

/// Idempotently start a saga step in `running` state.
///
/// Returns `AlreadyDone` for `completed`/`compensated`/`skipped` steps, `InProgress` for
/// `pending`/`running`/`failed`/`compensating` steps, and `Started` for a new row.
///
/// # Errors
/// Returns `invariant_violation` for unknown step names, `idempotency_conflict` when an existing
/// row with the same `idempotency_key` has different saga/contour/step parameters, or a store error.
pub fn begin_step(
    tx: &Connection,
    spec: &BeginStep<'_>,
    at: &str,
) -> Result<BeginOutcome, ErrorBody> {
    let kind = require_step_kind(spec.contour, spec.step_name)?;
    if let Some(existing) = load_by_key(tx, spec.idempotency_key)? {
        check_idempotency_match(&existing, spec, kind)?;
        return Ok(match existing.state {
            StepState::Completed | StepState::Compensated | StepState::Skipped => {
                BeginOutcome::AlreadyDone(existing)
            }
            StepState::Pending
            | StepState::Running
            | StepState::Failed
            | StepState::Compensating => BeginOutcome::InProgress(existing),
        });
    }
    let created = insert_step(tx, spec, kind, StepState::Running, at)?;
    tracing::debug!(
        target: "harness.runtime.saga.step",
        event = "saga.step_started",
        saga_id = %created.saga_id,
        step_id = %created.step_id,
        contour = created.contour.as_str(),
        step_name = %created.step_name,
        step_kind = created.step_kind.as_str(),
        attempt = created.attempt,
        "saga step started"
    );
    Ok(BeginOutcome::Started(created))
}

/// Start a saga step or resume an in-progress/failed one into `running`, returning `Ok(None)` when
/// the step is already settled (`completed`, `compensated`, or `skipped`).
///
/// # Errors
/// Returns any error from [`begin_step`], [`mark_running`], or [`retry_forward`].
pub fn begin_or_resume(
    tx: &Connection,
    spec: &BeginStep<'_>,
    at: &str,
) -> Result<Option<SagaStep>, ErrorBody> {
    match begin_step(tx, spec, at)? {
        BeginOutcome::Started(step) => Ok(Some(step)),
        BeginOutcome::AlreadyDone(_) => Ok(None),
        BeginOutcome::InProgress(existing) => match existing.state {
            StepState::Pending => Ok(Some(mark_running(tx, &existing, None, at)?)),
            StepState::Failed => Ok(Some(retry_forward(tx, &existing, at)?)),
            StepState::Running => Ok(Some(existing)),
            _ => Ok(None),
        },
    }
}

/// Transition a `pending` step to `running` with CAS on `revision`.
///
/// # Errors
/// Returns `invariant_violation` for an illegal state transition, `revision_conflict` on stale
/// revision, or a store error.
pub fn mark_running(
    tx: &Connection,
    step: &SagaStep,
    result: Option<&Value>,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    if step.state == StepState::Running {
        return update_result_only(tx, step, result, at);
    }
    if !StepState::allowed(step.state, StepState::Running) {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "running",
            "illegal saga step transition"
        );
        return Err(invariant(format!(
            "saga step {} cannot move from {} to running",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'running', revision = revision + 1,
             result_json = COALESCE(?3, result_json), updated_at = ?4
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![
            step.step_id,
            step.revision,
            result.map(Value::to_string),
            at,
        ],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after update"))?;
    tracing::debug!(
        target: "harness.runtime.saga.step",
        event = "saga.step_running",
        saga_id = %updated.saga_id,
        step_id = %updated.step_id,
        contour = updated.contour.as_str(),
        step_name = %updated.step_name,
        step_kind = updated.step_kind.as_str(),
        attempt = updated.attempt,
        "saga step transitioned to running"
    );
    Ok(updated)
}

fn update_result_only(
    tx: &Connection,
    step: &SagaStep,
    result: Option<&Value>,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET revision = revision + 1,
             result_json = COALESCE(?3, result_json), updated_at = ?4
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![
            step.step_id,
            step.revision,
            result.map(Value::to_string),
            at,
        ],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    load_by_id(tx, &step.step_id)?.ok_or_else(|| invariant("saga step vanished after update"))
}

/// Complete a step with CAS on `revision`. Completing a `pivot` step also seals a `saga-pivot`
/// event in `audit` within the same transaction (without a top-level `"path"` key).
///
/// # Errors
/// Returns `invariant_violation` for an illegal state transition, `revision_conflict` on stale
/// revision, or a store/audit error.
pub fn complete_step(
    tx: &Connection,
    step: &SagaStep,
    result: &Value,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    if !StepState::allowed(step.state, StepState::Completed) {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "completed",
            "illegal saga step transition"
        );
        return Err(invariant(format!(
            "saga step {} cannot move from {} to completed",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'completed', revision = revision + 1,
             result_json = ?3, completed_at = ?4, updated_at = ?4
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![step.step_id, step.revision, result.to_string(), at],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after completion"))?;
    if updated.step_kind == StepKind::Pivot {
        audit::append_saga_pivot(
            tx,
            at,
            &json!({
                "saga_id": updated.saga_id,
                "step_id": updated.step_id,
                "contour": updated.contour.as_str(),
                "step_name": updated.step_name,
                "idempotency_key": updated.idempotency_key,
                "attempt": updated.attempt,
            }),
        )?;
        tracing::info!(
            target: "harness.runtime.saga.pivot",
            event = "saga.pivot_completed",
            saga_id = %updated.saga_id,
            step_id = %updated.step_id,
            contour = updated.contour.as_str(),
            step_name = %updated.step_name,
            step_kind = updated.step_kind.as_str(),
            attempt = updated.attempt,
            "saga pivot step completed"
        );
    } else {
        tracing::debug!(
            target: "harness.runtime.saga.step",
            event = "saga.step_completed",
            saga_id = %updated.saga_id,
            step_id = %updated.step_id,
            contour = updated.contour.as_str(),
            step_name = %updated.step_name,
            step_kind = updated.step_kind.as_str(),
            attempt = updated.attempt,
            "saga step completed"
        );
    }
    Ok(updated)
}

/// Fail a step with CAS on `revision`.
///
/// # Errors
/// Returns `invariant_violation` for an illegal state transition, `revision_conflict` on stale
/// revision, or a store error.
pub fn fail_step(
    tx: &Connection,
    step: &SagaStep,
    error: &Value,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    if !StepState::allowed(step.state, StepState::Failed) {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "failed",
            "illegal saga step transition"
        );
        return Err(invariant(format!(
            "saga step {} cannot move from {} to failed",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'failed', revision = revision + 1,
             error_json = ?3, updated_at = ?4
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![step.step_id, step.revision, error.to_string(), at],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after failure"))?;
    tracing::warn!(
        target: "harness.runtime.saga.step",
        event = "saga.step_failed",
        saga_id = %updated.saga_id,
        step_id = %updated.step_id,
        contour = updated.contour.as_str(),
        step_name = %updated.step_name,
        step_kind = updated.step_kind.as_str(),
        attempt = updated.attempt,
        "saga step failed"
    );
    Ok(updated)
}

/// Retry a failed step forward under the same `idempotency_key`, incrementing `attempt`.
/// Allowed both before and after a pivot step.
///
/// # Errors
/// Returns `invariant_violation` if the step is not in `failed`, `revision_conflict` on stale
/// revision, or a store error.
pub fn retry_forward(tx: &Connection, step: &SagaStep, at: &str) -> Result<SagaStep, ErrorBody> {
    if step.state != StepState::Failed {
        tracing::warn!(
            target: "harness.runtime.saga.step",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "running",
            "illegal saga retry_forward transition"
        );
        return Err(invariant(format!(
            "saga step {} can only retry_forward from failed, not {}",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'running', attempt = attempt + 1, revision = revision + 1,
             updated_at = ?3
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![step.step_id, step.revision, at],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after retry"))?;
    tracing::debug!(
        target: "harness.runtime.saga.step",
        event = "saga.step_retry_forward",
        saga_id = %updated.saga_id,
        step_id = %updated.step_id,
        contour = updated.contour.as_str(),
        step_name = %updated.step_name,
        step_kind = updated.step_kind.as_str(),
        attempt = updated.attempt,
        "saga step retried forward"
    );
    Ok(updated)
}

/// Begin compensating a step before any pivot has completed.
///
/// # Errors
/// Returns `invariant_violation` with `reason = post_pivot_rollback_forbidden` if the step is a
/// pivot or the saga has already crossed a pivot, `revision_conflict` on stale revision, or a
/// store error.
pub fn begin_compensation(
    tx: &Connection,
    step: &SagaStep,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    if step.step_kind == StepKind::Pivot {
        return Err(post_pivot_error(
            &step.saga_id,
            "pivot step cannot be compensated",
        ));
    }
    if is_pivot_crossed(tx, &step.saga_id)? {
        return Err(post_pivot_error(
            &step.saga_id,
            "cannot compensate step after a completed pivot",
        ));
    }
    if !StepState::allowed(step.state, StepState::Compensating) {
        tracing::warn!(
            target: "harness.runtime.saga.compensation",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "compensating",
            "illegal saga compensation transition"
        );
        return Err(invariant(format!(
            "saga step {} cannot move from {} to compensating",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'compensating', revision = revision + 1, updated_at = ?3
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![step.step_id, step.revision, at],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after begin_compensation"))?;
    tracing::debug!(
        target: "harness.runtime.saga.compensation",
        event = "saga.compensation_started",
        saga_id = %updated.saga_id,
        step_id = %updated.step_id,
        contour = updated.contour.as_str(),
        step_name = %updated.step_name,
        step_kind = updated.step_kind.as_str(),
        attempt = updated.attempt,
        "saga step compensation started"
    );
    Ok(updated)
}

/// Mark a compensating step as `compensated` before any pivot has completed.
///
/// # Errors
/// Returns `invariant_violation` with `reason = post_pivot_rollback_forbidden` if the step is a
/// pivot or the saga has already crossed a pivot, `revision_conflict` on stale revision, or a
/// store error.
pub fn complete_compensation(
    tx: &Connection,
    step: &SagaStep,
    compensation: &Value,
    at: &str,
) -> Result<SagaStep, ErrorBody> {
    if step.step_kind == StepKind::Pivot {
        return Err(post_pivot_error(
            &step.saga_id,
            "pivot step cannot be compensated",
        ));
    }
    if is_pivot_crossed(tx, &step.saga_id)? {
        return Err(post_pivot_error(
            &step.saga_id,
            "cannot complete compensation after a completed pivot",
        ));
    }
    if !StepState::allowed(step.state, StepState::Compensated) {
        tracing::warn!(
            target: "harness.runtime.saga.compensation",
            event = "saga.illegal_transition",
            saga_id = %step.saga_id,
            step_id = %step.step_id,
            contour = step.contour.as_str(),
            step_name = %step.step_name,
            step_kind = step.step_kind.as_str(),
            attempt = step.attempt,
            from = step.state.as_str(),
            to = "compensated",
            "illegal saga compensation transition"
        );
        return Err(invariant(format!(
            "saga step {} cannot move from {} to compensated",
            step.step_id,
            step.state.as_str()
        )));
    }
    let changed = sqlite(tx.execute(
        "UPDATE saga_steps
         SET state = 'compensated', revision = revision + 1,
             compensation_json = ?3, compensated_at = ?4, updated_at = ?4
         WHERE step_id = ?1 AND revision = ?2",
        rusqlite::params![step.step_id, step.revision, compensation.to_string(), at],
    ))?;
    if changed == 0 {
        let actual = load_by_id(tx, &step.step_id)?.map_or(0, |s| s.revision);
        return Err(revision_conflict(step, actual));
    }
    let updated = load_by_id(tx, &step.step_id)?
        .ok_or_else(|| invariant("saga step vanished after complete_compensation"))?;
    tracing::debug!(
        target: "harness.runtime.saga.compensation",
        event = "saga.compensation_completed",
        saga_id = %updated.saga_id,
        step_id = %updated.step_id,
        contour = updated.contour.as_str(),
        step_name = %updated.step_name,
        step_kind = updated.step_kind.as_str(),
        attempt = updated.attempt,
        "saga step compensation completed"
    );
    Ok(updated)
}

/// Return the compensatable steps of `saga_id` in reverse execution order (`seq DESC`).
///
/// # Errors
/// Returns `invariant_violation` with `reason = post_pivot_rollback_forbidden` if the saga has
/// already crossed a pivot step, or a store error.
pub fn rollback_plan(connection: &Connection, saga_id: &str) -> Result<Vec<SagaStep>, ErrorBody> {
    if is_pivot_crossed(connection, saga_id)? {
        return Err(post_pivot_error(
            saga_id,
            "cannot build rollback plan after a completed pivot",
        ));
    }
    let mut statement = sqlite(connection.prepare(&format!(
        "SELECT {COLUMNS} FROM saga_steps
         WHERE saga_id = ?1
           AND step_kind = 'compensatable'
           AND state IN ('pending', 'running', 'completed', 'failed', 'compensating')
         ORDER BY seq DESC"
    )))?;
    let rows = sqlite(statement.query_map([saga_id], SagaStep::from_row))?;
    sqlite(rows.collect())
}

/// Load the full replay view of `saga_id` ordered by `seq ASC`.
///
/// # Errors
/// Returns `not_found` when `saga_id` has no rows, or a store error.
pub fn replay_saga(connection: &Connection, saga_id: &str) -> Result<SagaReplay, ErrorBody> {
    let mut statement = sqlite(connection.prepare(&format!(
        "SELECT {COLUMNS} FROM saga_steps WHERE saga_id = ?1 ORDER BY seq ASC"
    )))?;
    let rows = sqlite(statement.query_map([saga_id], SagaStep::from_row))?;
    let steps: Vec<SagaStep> = sqlite(rows.collect())?;
    let Some(first) = steps.first() else {
        return Err(failure(
            ErrorCode::NotFound,
            FailureDomain::Policy,
            false,
            format!("no saga steps found for saga_id {saga_id:?}"),
            "verify the saga_id or ensure the saga has been journaled",
        ));
    };
    let contour = first.contour;
    let pivot_crossed = steps
        .iter()
        .any(|s| s.step_kind == StepKind::Pivot && s.state == StepState::Completed);
    Ok(SagaReplay {
        saga_id: saga_id.to_owned(),
        contour,
        pivot_crossed,
        steps,
    })
}

/// Return all incomplete sagas (optionally filtered by `contour`).
///
/// A saga is incomplete if any of its steps is in `pending`, `running`, `failed`, or
/// `compensating`. For `container_launch`, a saga whose steps are only `completed` without a
/// settled `attach` or `teardown` step is also reported so mid-launch crashes between commands
/// are recovered.
///
/// # Errors
/// Returns a store error if the query fails.
pub fn incomplete_sagas(
    connection: &Connection,
    contour: Option<SagaContour>,
) -> Result<Vec<SagaReplay>, ErrorBody> {
    let sql_text = match contour {
        Some(_) => {
            "SELECT DISTINCT s.saga_id
             FROM saga_steps s
             WHERE s.contour = ?1
               AND (
                   s.state IN ('pending', 'running', 'failed', 'compensating')
                   OR (
                       s.contour = 'container_launch'
                       AND s.state = 'completed'
                       AND NOT EXISTS (
                           SELECT 1 FROM saga_steps done
                           WHERE done.saga_id = s.saga_id
                             AND done.step_name IN ('attach', 'teardown')
                             AND done.state IN ('completed', 'compensated', 'skipped')
                       )
                   )
               )
             ORDER BY s.saga_id"
        }
        None => {
            "SELECT DISTINCT s.saga_id
             FROM saga_steps s
             WHERE s.state IN ('pending', 'running', 'failed', 'compensating')
                OR (
                    s.contour = 'container_launch'
                    AND s.state = 'completed'
                    AND NOT EXISTS (
                        SELECT 1 FROM saga_steps done
                        WHERE done.saga_id = s.saga_id
                          AND done.step_name IN ('attach', 'teardown')
                          AND done.state IN ('completed', 'compensated', 'skipped')
                    )
                )
             ORDER BY s.saga_id"
        }
    };
    let mut statement = sqlite(connection.prepare(sql_text))?;
    let saga_ids: Vec<String> = match contour {
        Some(c) => {
            let rows = sqlite(statement.query_map([c.as_str()], |row| row.get(0)))?;
            sqlite(rows.collect())?
        }
        None => {
            let rows = sqlite(statement.query_map([], |row| row.get(0)))?;
            sqlite(rows.collect())?
        }
    };
    let mut out = Vec::with_capacity(saga_ids.len());
    for saga_id in saga_ids {
        out.push(replay_saga(connection, &saga_id)?);
    }
    Ok(out)
}
