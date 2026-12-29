"""Pure domain state machine for orchestration batch and dispatch lifecycle transitions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from ..core.constants import (
    BATCH_KINDS,
    BUGFIX_ADVANCE_FIELDS,
    BUGFIX_REWIND_FIELDS,
    BUGFIX_REWIND_STAGES,
    DELETABLE_BATCH_STATES,
    OPEN_DISPATCH_STATUSES,
    TERMINAL_BATCH_STATES,
    BatchState,
    BugfixStage,
)
from ..core.utils import sealed
from .records import (
    DispatchStatusRecord,
    JsonObject,
    LedgerError,
    _parse_state,
    _validate_record_state,
    bugfix_stages,
    validate_bugfix_shape,
)


def _build_allowed_transitions() -> Mapping[BatchState, frozenset[BatchState]]:
    allowed: dict[BatchState, set[BatchState]] = {
        BatchState.PLANNED: {
            BatchState.PLANNED,
            BatchState.AWAITING_APPROVAL,
            BatchState.BLOCKED,
            BatchState.FAILED,
            BatchState.NOT_REQUIRED,
            BatchState.ABANDONED,
        },
        BatchState.AWAITING_APPROVAL: {
            BatchState.AWAITING_APPROVAL,
            BatchState.ACTIVE,
            BatchState.COMPLETED,
            BatchState.BLOCKED,
            BatchState.FAILED,
            BatchState.NOT_REQUIRED,
            BatchState.ABANDONED,
        },
        BatchState.ACTIVE: {
            BatchState.ACTIVE,
            BatchState.AWAITING_APPROVAL,
            BatchState.BLOCKED,
            BatchState.FAILED,
            BatchState.NOT_REQUIRED,
            BatchState.ABANDONED,
        },
        BatchState.BLOCKED: {
            BatchState.BLOCKED,
            BatchState.AWAITING_APPROVAL,
            BatchState.FAILED,
            BatchState.ABANDONED,
        },
        BatchState.FAILED: {BatchState.FAILED, BatchState.ABANDONED},
        BatchState.COMPLETED: {BatchState.COMPLETED, BatchState.DELETING},
        BatchState.NOT_REQUIRED: {BatchState.NOT_REQUIRED, BatchState.DELETING},
        BatchState.ABANDONED: {BatchState.ABANDONED, BatchState.DELETING},
        # A batch marked for deletion keeps its mark until purge (ADR 0048).
        BatchState.DELETING: {BatchState.DELETING},
    }
    for state in (
        BatchState.PLANNED,
        BatchState.AWAITING_APPROVAL,
        BatchState.ACTIVE,
        BatchState.BLOCKED,
        BatchState.FAILED,
    ):
        allowed[state].add(BatchState.PAUSED)
    allowed[BatchState.PAUSED] = {
        BatchState.PAUSED,
        BatchState.AWAITING_APPROVAL,
        BatchState.PLANNED,
        BatchState.ABANDONED,
    }
    allowed[BatchState.FAILED].update(
        {BatchState.AWAITING_APPROVAL, BatchState.PLANNED}
    )
    allowed[BatchState.ACTIVE].add(BatchState.PLANNED)
    allowed[BatchState.BLOCKED].add(BatchState.PLANNED)
    for state in (
        BatchState.PLANNED,
        BatchState.ACTIVE,
        BatchState.BLOCKED,
        BatchState.FAILED,
        BatchState.PAUSED,
    ):
        allowed[state].add(BatchState.COMPLETED)
    return {state: frozenset(targets) for state, targets in allowed.items()}


ALLOWED_BATCH_TRANSITIONS: Mapping[BatchState, frozenset[BatchState]] = (
    _build_allowed_transitions()
)


def refuse_live_status_in_closed_batch(
    batch: JsonObject, dispatch_id: str, status: object
) -> None:
    """The reverse direction of invariant I2 (#1370): a dispatch of a closed batch must not get a
    live ``dispatch_status``; ``blocked``, ``failed`` and the closed statuses stay allowed."""
    state = batch.get("state")
    if status not in OPEN_DISPATCH_STATUSES or state not in TERMINAL_BATCH_STATES:
        return
    batch_id = batch.get("batch_id")
    raise LedgerError(
        f"ledger refuses to move dispatch {dispatch_id} to the live dispatch_status {str(status)!r}: "
        f"its batch {batch_id} is {state!r}",
        remedy="a closed batch takes no live dispatch status: leave the dispatch blocked, failed "
        f"or closed, or continue the work in a new batch (`batch create --supersedes {batch_id}`) "
        "(ADR 0048)",
    )


class BatchStateMachine:
    """Pure validator for batch and dispatch lifecycle invariants and transitions."""

    allowed_transitions: Mapping[BatchState, frozenset[BatchState]] = (
        ALLOWED_BATCH_TRANSITIONS
    )

    @staticmethod
    def validate_record_state(directory: str, value: JsonObject) -> None:
        _validate_record_state(directory, value)

    @staticmethod
    def open_dispatch_statuses(
        batch: JsonObject,
        *,
        status_reader: Callable[[str], JsonObject | None],
    ) -> list[tuple[str, str]]:
        """The ``(dispatch_id, state)`` of every dispatch of ``batch`` whose status holds it open."""
        live: list[tuple[str, str]] = []
        for entry in cast(list[JsonObject], batch.get("dispatches", [])):
            dispatch_id = entry.get("dispatch_id")
            if not isinstance(dispatch_id, str) or not dispatch_id:
                continue
            record = status_reader(dispatch_id)
            if record is None:
                continue
            state = record.get("state")
            if state in OPEN_DISPATCH_STATUSES:
                live.append((dispatch_id, str(state)))
        return live

    @staticmethod
    def refuse_live_status_write(
        relative: str,
        value: JsonObject,
        *,
        batch_of_dispatch: Callable[[str], JsonObject | None],
    ) -> None:
        """Apply ``refuse_live_status_in_closed_batch`` to a write of a ``dispatch-status`` record."""
        if not relative.startswith(f"{DispatchStatusRecord.directory}/"):
            return
        dispatch_id = Path(relative).stem
        batch = batch_of_dispatch(dispatch_id)
        if batch is not None:
            refuse_live_status_in_closed_batch(batch, dispatch_id, value.get("state"))

    @classmethod
    def validate_transition(
        cls,
        before: JsonObject,
        after: JsonObject,
        *,
        open_dispatches: Callable[[JsonObject], list[tuple[str, str]]],
        load_dispatch: Callable[[str], JsonObject],
    ) -> None:
        """Enforce every append-only, approval, recovery, and state-graph invariant on ``before -> after``."""
        previous = _parse_state(before.get("state"), BatchState)
        target = _parse_state(after.get("state"), BatchState)
        old_events = before.get("recovery_events", [])
        new_events = after.get("recovery_events", [])
        if (
            not isinstance(old_events, list)
            or not isinstance(new_events, list)
            or new_events[: len(old_events)] != old_events
            or len(new_events) > len(old_events) + 1
        ):
            raise LedgerError(
                "recovery events are append-only",
                remedy="use one audited recovery command; never replace or remove historical evidence",
            )
        added = new_events[len(old_events) :]
        recovery = added[-1] if added else None
        if recovery is not None:
            if (
                not isinstance(recovery, dict)
                or recovery.get("sequence") != len(new_events)
                or recovery.get("before_state") != previous
                or recovery.get("state") != target
                or recovery.get("next_action") != after.get("next_action")
            ):
                raise LedgerError(
                    "recovery event does not bind this transition",
                    remedy="record the actual before/after state and next gate through the coordinator",
                )
            if recovery != sealed(
                {k: v for k, v in recovery.items() if k != "record_sha256"}
            ):
                raise LedgerError(
                    "recovery event checksum mismatch",
                    remedy="use the coordinator to create a sealed event",
                )
        if before.get("auto_stop") and before["auto_stop"] != after.get("auto_stop"):
            raise LedgerError(
                "historical auto stop is immutable",
                remedy="append a recovery event; preserve the original stop",
            )
        if before.get("manual_recovery") and not after.get("manual_recovery"):
            raise LedgerError(
                "recovered batches remain manual",
                remedy="keep manual_all after recovery",
            )
        if (
            after.get("manual_recovery")
            and not before.get("manual_recovery")
            and (not recovery or recovery.get("kind") not in {"resume-stop", "rewind"})
        ):
            raise LedgerError(
                "manual recovery requires a fresh recovery event",
                remedy="use batch resume-stop or rewind",
            )
        old_startup = before.get("startup_evidence", [])
        new_startup = after.get("startup_evidence", [])
        if (
            not isinstance(old_startup, list)
            or not isinstance(new_startup, list)
            or new_startup[: len(old_startup)] != old_startup
        ):
            raise LedgerError(
                "startup evidence is append-only",
                remedy="preserve original startup proof",
            )
        if target is BatchState.DELETING and previous not in (
            DELETABLE_BATCH_STATES | {BatchState.DELETING}
        ):
            raise LedgerError(
                f"ledger refuses to mark batch {after.get('batch_id')} for deletion while it is "
                f"{previous.value!r}",
                remedy="close the batch first with `batch abandon`; only a completed, "
                "not-required or abandoned batch is marked for deletion (ADR 0048)",
            )
        if target not in cls.allowed_transitions[previous]:
            allowed_targets = sorted(cls.allowed_transitions[previous])
            raise LedgerError(
                f"ledger rejects batch transition {previous.value!r} -> {target.value!r}",
                remedy=f"transition through one of the allowed states for {previous.value!r}: {[state.value for state in allowed_targets]}",
            )
        if target in TERMINAL_BATCH_STATES and previous != target:
            live = open_dispatches(after)
            if live:
                named = ", ".join(f"{dispatch} ({state})" for dispatch, state in live)
                raise LedgerError(
                    f"ledger refuses to close batch {after.get('batch_id')} as "
                    f"{target.value!r} while dispatches keep a live dispatch_status: {named}",
                    remedy="settle each listed dispatch first: let it report, `dispatch cancel` "
                    "an approved unsent one, or close the batch with `batch abandon` / "
                    "`batch not-required`, which settle open dispatch statuses; blocked and "
                    "failed do not hold a batch open (ADR 0048)",
                )
        if previous == "planned" and target == "awaiting-approval":
            approval = after.get("coordinator_approval")
            if not isinstance(approval, dict) or not all(
                isinstance(value := approval.get(key), str) and value.strip()
                for key in ("approved_by", "approved_at")
            ):
                raise LedgerError(
                    "ledger requires recorded coordinator approval before a batch awaits dispatch",
                    remedy="set coordinator_approval.approved_by and .approved_at before moving the batch to awaiting-approval",
                )
        if target == "abandoned" and previous != "abandoned":
            refusal = after.get("abandoned")
            if (
                not isinstance(refusal, dict)
                or not all(
                    isinstance(item := refusal.get(key), str) and item.strip()
                    for key in ("approved_by", "approved_at", "reason")
                )
                or not isinstance(refusal.get("approved_by"), str)
                or cast(str, refusal["approved_by"]).startswith("policy:")
            ):
                raise LedgerError(
                    "abandon requires recorded human refusal",
                    remedy="record approved_by, approved_at and reason through batch abandon",
                )
        if (
            target == "paused"
            and previous != "paused"
            and (not recovery or recovery.get("kind") != "pause")
        ):
            raise LedgerError(
                "pause requires a recorded stop event",
                remedy="use batch auto-decide to record the policy stop",
            )
        recovery_transition = (
            previous in {"paused", "failed", "blocked"}
            and target in {"planned", "awaiting-approval"}
        ) or (previous == "active" and target == "planned")
        human_event = (
            recovery
            and recovery.get("kind") in {"resume-stop", "rewind"}
            and isinstance(recovery.get("approved_by"), str)
            and not cast(str, recovery["approved_by"]).startswith("policy:")
        )
        if (
            recovery_transition
            and not human_event
            and not (
                previous == "blocked"
                and target == "awaiting-approval"
                and not new_events
            )
        ):
            raise LedgerError(
                "recovery transition requires a fresh human event",
                remedy="use batch resume-stop or rewind with human approval",
            )
        if previous == "blocked" and target == "awaiting-approval" and not human_event:
            before_entries = before.get("dispatches")
            after_entries = after.get("dispatches")
            decisions = after.get("coordinator_decisions")
            last_before = (
                before_entries[-1]
                if isinstance(before_entries, list) and before_entries
                else None
            )
            last_after = (
                after_entries[-1]
                if isinstance(after_entries, list) and after_entries
                else None
            )
            resume = (
                decisions[-1] if isinstance(decisions, list) and decisions else None
            )
            if not (
                isinstance(last_before, dict)
                and last_before.get("state") == "blocked"
                and isinstance(last_after, dict)
                and last_after.get("dispatch_id") == last_before.get("dispatch_id")
                and last_after.get("state") == "abandoned"
                and isinstance(resume, dict)
                and resume.get("decision") == "resume"
                and resume.get("dispatch_id") == last_before.get("dispatch_id")
                and isinstance(after.get("next_action"), str)
            ):
                raise LedgerError(
                    "ledger resume requires a retired blocked dispatch and recorded next action",
                    remedy="record a resume decision for the blocked dispatch without changing its immutable brief or accepted history",
                )
        if previous == "awaiting-approval" and target == "active":
            dispatches = after.get("dispatches")
            if not isinstance(dispatches, list) or not dispatches:
                raise LedgerError(
                    "ledger requires an approved dispatch before activating a batch",
                    remedy="approve a dispatch for this batch before activating it",
                )
            dispatch_id = (
                dispatches[-1].get("dispatch_id")
                if isinstance(dispatches[-1], dict)
                else None
            )
            if not isinstance(dispatch_id, str):
                raise LedgerError(
                    "ledger requires a valid approved dispatch ID before activating a batch",
                    remedy="ensure the batch's last dispatch entry has a string dispatch_id before activating it",
                )
            dispatch = load_dispatch(dispatch_id)
            if dispatch.get("state") != "approved" or not isinstance(
                dispatch.get("coordinator_approval"), dict
            ):
                raise LedgerError(
                    "ledger requires an immutable approved dispatch before activating a batch",
                    remedy=f"approve dispatch {dispatch_id!r} (state=approved with coordinator_approval) before activating this batch",
                )


BUGFIX_MOVE_REMEDY = (
    "move a bugfix stage one stage forward, or rewind it to 'diagnose', 'developer' or 'qa' "
    "with a recorded human approval and reason, through the coordinator's stage decision"
)


class BugfixStageMachine:
    """Pure validator of the stage of a bugfix batch (ADR 0052, section 1).

    ``state/src/bugfix.rs`` holds the same rules for the runtime store. Every check passes a
    batch without ``kind`` unchanged; ``BatchStateMachine`` keeps the shared lifecycle."""

    @staticmethod
    def stages(target: str) -> tuple[BugfixStage, ...]:
        return bugfix_stages(target)

    @classmethod
    def move(cls, from_stage: str, to_stage: str, target: str) -> str:
        """``advance`` to the next stage of ``target``, or ``rewind`` to an earlier stage of
        ``BUGFIX_REWIND_STAGES``; any other move is refused."""
        order = [stage.value for stage in cls.stages(target)]
        if from_stage not in order or to_stage not in order:
            raise LedgerError(
                f"bugfix_stage cannot move from {from_stage!r} to {to_stage!r} for the target "
                f"{target!r}",
                remedy=BUGFIX_MOVE_REMEDY,
            )
        before, after = order.index(from_stage), order.index(to_stage)
        if after == before + 1:
            return "advance"
        if after < before and to_stage in BUGFIX_REWIND_STAGES:
            return "rewind"
        raise LedgerError(
            f"bugfix_stage cannot move from {from_stage!r} to {to_stage!r}: only the next stage "
            "or a rewind to 'diagnose', 'developer' or 'qa' is allowed",
            remedy=BUGFIX_MOVE_REMEDY,
        )

    @staticmethod
    def validate_new(record: JsonObject) -> None:
        """A new batch has a well-formed shape, and a bugfix batch starts at ``diagnose``."""
        validate_bugfix_shape(record)
        if "bugfix_stage" in record and record["bugfix_stage"] != BugfixStage.DIAGNOSE:
            raise LedgerError(
                "a new bugfix batch starts at the stage 'diagnose'",
                remedy="create the bugfix batch through `batch create --kind bugfix`",
            )

    @classmethod
    def validate_transition(
        cls, before: JsonObject, after: JsonObject, decision: JsonObject | None
    ) -> None:
        """``kind: bugfix`` and ``bugfix`` never change, and a change of ``bugfix_stage`` is one
        move of the machine that ``decision["bugfix_stage"]`` names; an unchanged stage carries
        none. Another ``kind`` (a resolver batch) is not a bugfix field."""
        bugfix_kind = BATCH_KINDS[0]
        if before.get("bugfix") != after.get("bugfix") or (
            bugfix_kind in (before.get("kind"), after.get("kind"))
            and before.get("kind") != after.get("kind")
        ):
            raise LedgerError(
                "batch kind and bugfix are immutable",
                remedy="keep kind and bugfix as batch create recorded them; start a new batch "
                "for another target or QA scope",
            )
        validate_bugfix_shape(after)
        stage_decision = (
            decision.get("bugfix_stage") if isinstance(decision, dict) else None
        )
        has_stage_decision = isinstance(decision, dict) and "bugfix_stage" in decision
        from_stage, to_stage = before.get("bugfix_stage"), after.get("bugfix_stage")
        if from_stage == to_stage:
            if has_stage_decision:
                raise LedgerError(
                    "decision bugfix_stage names a move the batch did not make",
                    remedy=BUGFIX_MOVE_REMEDY,
                )
            return
        if before.get("state") in TERMINAL_BATCH_STATES:
            raise LedgerError(
                f"a closed batch never moves its bugfix_stage: {before.get('batch_id')} is "
                f"{before.get('state')!r}",
                remedy="continue the work in a new batch (`batch create --supersedes`)",
            )
        bugfix = cast(JsonObject, after["bugfix"])
        moved = cls.move(
            cast(str, from_stage), cast(str, to_stage), cast(str, bugfix["target"])
        )
        fields = BUGFIX_ADVANCE_FIELDS if moved == "advance" else BUGFIX_REWIND_FIELDS
        well_formed = (
            isinstance(stage_decision, dict)
            and set(stage_decision) == fields
            and stage_decision.get("from_stage") == from_stage
            and stage_decision.get("to_stage") == to_stage
            and stage_decision.get("move") == moved
            and (
                moved == "advance"
                or all(
                    isinstance(text := stage_decision.get(key), str) and text.strip()
                    for key in ("approved_at", "approved_by", "reason")
                )
            )
        )
        if not well_formed:
            raise LedgerError(
                f"decision bugfix_stage does not record the {moved} from {from_stage!r} to "
                f"{to_stage!r}",
                remedy=BUGFIX_MOVE_REMEDY,
            )
