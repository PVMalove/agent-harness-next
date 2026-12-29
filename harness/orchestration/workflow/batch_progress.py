"""Role progress of a batch, computed by the coordinator for ``batch list``.

The consoles only read this field; they never rebuild the pipeline themselves. The function reads
the batch record alone (``role``, ``state`` and ``decision`` of each dispatch in the active chain),
so listing every batch costs no extra file I/O on either ledger epoch.

``publish`` is a pseudo-role: a writer dispatch that follows an accepted ``qa`` in the active chain
(an accepted ``mutation-qa`` when the batch froze a mutation policy, or an accepted ``code-review`` when the batch has no ``qa`` gate). The batch record carries no
dispatch ``purpose``, so the position in the chain is the only signal; in a batch with neither a
``review`` nor a ``qa`` gate a publish dispatch therefore counts as a writer attempt.
"""

from __future__ import annotations

from harness.orchestration.core.constants import (
    ACCEPTED_DECISIONS,
    MUTATION_QA_ROLE,
    DispatchState,
    batch_writer_role,
)
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.mutation_phase import POLICY_FIELD
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow.history import (
    _accepted_architect,
    confirmed_cause,
    is_bugfix,
)

ARCHITECT = "architect"
DIAGNOSTICIAN = "diagnostician"
CODE_REVIEW = "code-review"
QA = "qa"
PUBLISH = "publish"
# Roles between the writer and the review gates; shown only when the chain holds them.
OPTIONAL_ROLES = ("verification", "conflict-resolver", "rebaser")

DONE = "done"
RUNNING = "running"
AWAITING_DECISION = "awaiting-decision"
REJECTED = "rejected"
BLOCKED = "blocked"
CANCELLED = "cancelled"
WAITING = "waiting"
STATUSES = (DONE, RUNNING, AWAITING_DECISION, REJECTED, BLOCKED, CANCELLED, WAITING)

_STATE_STATUS: dict[str, str] = {
    DispatchState.BLOCKED.value: BLOCKED,
    DispatchState.FAILED.value: BLOCKED,
    DispatchState.ABANDONED.value: CANCELLED,
    DispatchState.CANCELLED.value: CANCELLED,
}


def _decision(entry: JsonObject) -> str | None:
    decision = entry.get("decision")
    if isinstance(decision, dict):
        value = decision.get("decision")
        return value if isinstance(value, str) else None
    return None


def _accepted(entry: JsonObject, role: str) -> bool:
    return (
        entry.get("role") == role
        and entry.get("state") == DispatchState.REPORTED
        and _decision(entry) in ACCEPTED_DECISIONS
    )


def _status(entry: JsonObject) -> str:
    state = entry.get("state")
    if state == DispatchState.REPORTED:
        decision = _decision(entry)
        if decision is None:
            return AWAITING_DECISION
        return DONE if decision in ACCEPTED_DECISIONS else REJECTED
    return _STATE_STATUS.get(str(state), RUNNING)


def _by_role(batch: JsonObject) -> dict[str, list[JsonObject]]:
    """Group the active chain by role, moving writer dispatches after the gate into publish."""
    writer = batch_writer_role(batch)
    gate = QA if QA in batch.get("required_gates", []) else CODE_REVIEW
    if POLICY_FIELD in batch:
        gate = MUTATION_QA_ROLE
    groups: dict[str, list[JsonObject]] = {}
    gate_passed = False
    for entry in active_dispatches(batch):
        role = str(entry.get("role", ""))
        if role == writer and gate_passed:
            role = PUBLISH
        if _accepted(entry, gate):
            gate_passed = True
        groups.setdefault(role, []).append(entry)
    return groups


def _segment(role: str, entries: list[JsonObject], batch: JsonObject) -> JsonObject:
    if entries:
        status = _status(entries[-1])
    elif role == ARCHITECT and _accepted_architect(batch):
        status = DONE
    elif role == DIAGNOSTICIAN and confirmed_cause(batch) is not None:
        status = DONE
    else:
        status = WAITING
    return {"role": role, "status": status, "attempts": len(entries)}


def batch_progress(batch: JsonObject) -> JsonObject:
    """Return ``{"segments": [{"role", "status", "attempts"}, ...]}`` in pipeline order.

    Order: ``architect``, the writer role, the optional roles present in the chain, other roles in
    order of first appearance, ``code-review`` and ``qa`` when gated or present, ``mutation-qa``
    when the batch froze its policy, ``publish`` last.
    """
    from harness.orchestration.workflow import flow_execution

    if flow_execution.has_flow(batch):
        return flow_execution.flow_progress(batch)
    groups = _by_role(batch)
    gates = batch.get("required_gates", [])
    writer = batch_writer_role(batch)
    # A bugfix batch starts with the diagnostician instead of the architect (ADR 0052).
    order = [DIAGNOSTICIAN if is_bugfix(batch) else ARCHITECT, writer]
    order += [role for role in OPTIONAL_ROLES if role in groups]
    tail = []
    if "review" in gates or CODE_REVIEW in groups:
        tail.append(CODE_REVIEW)
    if QA in gates or QA in groups:
        tail.append(QA)
    if POLICY_FIELD in batch:
        tail.append(MUTATION_QA_ROLE)
    fixed = set(order) | {CODE_REVIEW, QA, MUTATION_QA_ROLE, PUBLISH}
    order += [role for role in groups if role not in fixed]
    order += tail + [PUBLISH]
    progress: JsonObject = {
        "segments": [_segment(role, groups.get(role, []), batch) for role in order]
    }
    # ADR 0052, section 1: a bugfix batch shows its kind and stage; another batch is unchanged.
    if "bugfix_stage" in batch:
        progress["kind"] = batch.get("kind")
        progress["bugfix_stage"] = batch["bugfix_stage"]
    return progress
