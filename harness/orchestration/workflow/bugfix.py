"""The bugfix batch (ADR 0052, sections 1 and 5): ``batch create --kind bugfix`` and the move of
its stage.

A batch created without ``--kind`` never reaches this module's checks: ``bugfix_plan`` returns
``None`` and the batch keeps the fields it had. The stage decisions of the bugfix route call
``move_bugfix_stage``; this module adds no command of its own for them.
"""

from __future__ import annotations

import argparse
import uuid
from pathlib import Path

from harness.fmea.ids import FmeaId
from harness.orchestration.core.constants import (
    MUTATION_QA_ROLE,
    BATCH_KINDS,
    BUGFIX_QA_SCOPES,
    BUGFIX_STORE_FEATURE,
    BugfixStage,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _replace_record,
)
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
from harness.orchestration.ledger.records import LedgerError, valid_bugfix_target
from harness.orchestration.ledger.state_machine import BugfixStageMachine
from harness.orchestration.runtime_client import RuntimeClient, RuntimeClientError

# The probe of the runtime answers at once or not at all; it never waits for retries.
RUNTIME_PROBE_SECONDS = 5.0
BUGFIX_STAGE_DECISION = "bugfix-stage"
STORE_REMEDY = (
    "start or update harness-runtime to the release whose store has the schema version 9 "
    "(`harness-runtime serve --repo <repo>`), then repeat `batch create --kind bugfix`"
)


def runtime_serves_bugfix(repo: Path) -> bool:
    """Whether the runtime of ``repo`` answers and lists ``state.bugfix`` in its ``hello``: its
    store has the schema version 9. A file ledger never gets the capability."""
    try:
        client = RuntimeClient(repo)
        # A runtime that never started wrote no token: answer now, not after the retries.
        if not client.paths.token.is_file():
            return False
        reply = client.call(
            "status",
            operation_id=f"status-{uuid.uuid4().hex}",
            timeout_seconds=RUNTIME_PROBE_SECONDS,
        )
    except RuntimeClientError:
        return False
    features = reply.hello.get("features")
    return isinstance(features, list) and BUGFIX_STORE_FEATURE in features


def require_bugfix_store(repo: Path) -> None:
    """Refuse a bugfix batch until the runtime confirms the store schema version 9."""
    if not runtime_serves_bugfix(repo):
        raise CoordinatorError(
            "a bugfix batch needs a runtime whose store has the schema version 9; the runtime "
            f"of this repository does not list {BUGFIX_STORE_FEATURE!r}",
            remedy=STORE_REMEDY,
        )


def bugfix_plan(
    args: argparse.Namespace, integration_ref: str | None
) -> tuple[str, JsonObject] | None:
    """The integration ref and the ``bugfix`` object of a ``--kind bugfix`` batch, or ``None``
    for a batch without ``--kind``. The bugfix flags never pass silently without the kind."""
    kind = getattr(args, "kind", None)
    target = getattr(args, "target", None)
    qa_scope = getattr(args, "qa_scope", None)
    if kind is None:
        if target is not None or qa_scope is not None:
            raise CoordinatorError(
                "--target and --qa-scope describe a bugfix batch and need --kind bugfix",
                remedy="pass --kind bugfix, or drop --target and --qa-scope",
            )
        return None
    if kind not in BATCH_KINDS:
        raise CoordinatorError(
            f"unknown batch kind {kind!r}",
            remedy=f"pass --kind with one of: {', '.join(BATCH_KINDS)}",
        )
    if not valid_bugfix_target(target):
        raise CoordinatorError(
            "a bugfix batch needs --target integration/<name> or release/<name>",
            remedy="pass the epic branch (integration/<name>) of a bug or the release branch "
            "(release/<X.Y>) of a hotfix as --target",
        )
    scope = qa_scope if qa_scope is not None else BUGFIX_QA_SCOPES[0]
    if scope not in BUGFIX_QA_SCOPES:
        raise CoordinatorError(
            f"unknown QA scope {scope!r}",
            remedy=f"pass --qa-scope with one of: {', '.join(BUGFIX_QA_SCOPES)}",
        )
    target_ref = str(target)
    if integration_ref is not None and integration_ref.strip() != target_ref:
        raise CoordinatorError(
            f"--integration-ref {integration_ref!r} differs from the bugfix target {target_ref!r}",
            remedy="drop --integration-ref: a bugfix batch takes its base from --target",
        )
    return target_ref, {"qa_scope": scope, "target": target_ref}


def bugfix_fields(bugfix: JsonObject) -> JsonObject:
    """The fields a new bugfix batch adds to its record; its plan takes ``kind`` and ``bugfix``."""
    return {
        "kind": BATCH_KINDS[0],
        "bugfix": bugfix,
        "bugfix_stage": BugfixStage.DIAGNOSE.value,
    }


# The stage each dispatch of the bugfix route needs (#1542): QA never runs before the changelog
# fragment, and the code review is never skipped.
_STAGE_OF_DISPATCH: dict[tuple[str, str], str] = {
    ("code-review", "work"): BugfixStage.CODE_REVIEW.value,
    ("qa", "work"): BugfixStage.QA.value,
    # The mutation phase has no stage of its own: it holds the publish of its candidate back.
    (MUTATION_QA_ROLE, "work"): BugfixStage.PUBLISH.value,
}
_NEXT_STEP: dict[str, str] = {
    BugfixStage.CODE_REVIEW.value: "dispatch the code-review of the candidate",
    BugfixStage.CHANGELOG.value: "run `batch changelog` to commit the changelog fragment",
    BugfixStage.QA.value: "assess the risk of the candidate and dispatch QA",
    BugfixStage.PUBLISH.value: "dispatch the publish",
}


def stage_gate(
    batch: JsonObject, role_name: str, purpose: str, writer_role: str
) -> CoordinatorError | None:
    """The refusal of a dispatch that the stage of the bugfix ``batch`` does not allow, or
    ``None``. A batch without a stage is never refused here.

    The dispatch already matches the batch's ``next_action``. A code-review or QA dispatch at the
    stage ``developer`` therefore means the stage lags the general route: its refusal names that
    failure mode instead of advising another developer dispatch, which would loop (#1603). A QA
    dispatch at the stage ``publish`` means the stage ran ahead of the route (#1661): its refusal
    names that failure mode and points to ``batch rewind --to qa`` instead of advising publish."""
    stage = batch.get("bugfix_stage")
    if not isinstance(stage, str):
        return None
    if role_name == writer_role:
        needed = (
            BugfixStage.PUBLISH.value
            if purpose == "publish"
            else BugfixStage.DEVELOPER.value
        )
    else:
        needed = _STAGE_OF_DISPATCH.get((role_name, purpose), stage)
    if needed == stage:
        return None
    message = (
        f"a {role_name}/{purpose} dispatch of a bugfix batch needs the stage {needed!r}; the "
        f"batch is at the stage {stage!r}"
    )
    if stage == BugfixStage.DEVELOPER.value:
        return CoordinatorError(message, fmea=FmeaId.BUGFIX_STAGE_BEHIND_ROUTE)
    if stage == BugfixStage.PUBLISH.value and needed == BugfixStage.QA.value:
        return CoordinatorError(message, fmea=FmeaId.BUGFIX_STAGE_AHEAD_OF_ROUTE)
    return CoordinatorError(
        message,
        remedy=_NEXT_STEP.get(stage, "finish the current stage of the batch first"),
    )


def move_bugfix_stage(
    root: Path,
    batch_id: str,
    to_stage: str,
    *,
    approver: JsonObject | None,
    reason: str | None,
) -> JsonObject:
    """Move the stage of the bugfix batch ``batch_id`` to ``to_stage`` under the ledger lock.

    An advance needs no approval; a rewind needs ``approver`` (``approved_by``, ``approved_at``)
    and a ``reason``. The audit record of the batch transition carries the decision."""
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, batch_id)
        return move_stage_locked(
            ledger, batch, to_stage, approver=approver, reason=reason
        )


def move_stage_locked(
    ledger: LifecycleLedger,
    batch: JsonObject,
    to_stage: str,
    *,
    approver: JsonObject | None,
    reason: str | None,
) -> JsonObject:
    """``move_bugfix_stage`` for a caller that already holds the ledger lock and the current
    record ``batch``; ``batch`` itself gets the new stage."""
    stage = batch.get("bugfix_stage")
    bugfix = batch.get("bugfix")
    if not isinstance(stage, str) or not isinstance(bugfix, dict):
        raise CoordinatorError(
            f"batch {batch.get('batch_id')} is not a bugfix batch",
            remedy="move a stage only in a batch created with `batch create --kind bugfix`",
        )
    try:
        moved = BugfixStageMachine.move(stage, to_stage, str(bugfix["target"]))
    except LedgerError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    entry: JsonObject = {"from_stage": stage, "move": moved, "to_stage": to_stage}
    if moved == "rewind":
        entry.update(
            {
                "approved_at": (approver or {}).get("approved_at"),
                "approved_by": (approver or {}).get("approved_by"),
                "reason": reason,
            }
        )
    decision: JsonObject = {
        "decision": BUGFIX_STAGE_DECISION,
        "bugfix_stage": entry,
    }
    batch["bugfix_stage"] = to_stage
    _replace_record(ledger, BatchRecord.from_dict(batch), decision=decision)
    return batch
