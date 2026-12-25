"""The live step list of the web console: the dispatches it follows and the items it shows.

One list merges two observed sources: the orchestration events of the console journal and the
worker steps of the dispatches that are live. Only allowlisted fields reach a client: the event
fields of `domain/events.py` and the kind and text of a worker step, which the worker log reader
already cut to text and tool names. Pure: the caller reads the journal and the logs.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime

from ....orchestration.core.constants import (
    DELETABLE_BATCH_STATES,
    TERMINAL_BATCH_STATES,
    DispatchState,
)
from ...kernel.execution_view import ExecutionSummary, execution_summary
from ...kernel.json_fields import text
from ...kernel.protocol import ID_BYTES, MESSAGE_BYTES, _clip
from ...kernel.task_order import TaskOrderKey, task_order_key
from .worker_steps import StepsPage

__all__ = ["ExecutionSummary", "execution_summary"]

ORCHESTRATION_EVENTS = (
    "batch.transition",
    "dispatch.transition",
    "gate.decision",
    "qa.run",
    "qa.attempt",
    "auto.decision",
    "auto.stop",
)
# Step items in one reply: with the envelope the reply stays below `MESSAGE_LIMIT`.
REPLY_BUDGET_BYTES = 48 * 1024
# A live dispatch without a heartbeat or state change for this long is silent: two heartbeat
# intervals of the worker contract.
SILENT_AFTER_SECONDS = 600
# Why an in-process dispatch has no step stream: it runs inside the coordinator session (#1015).
IN_PROCESS_REASON = "in_process"
# The newest checkpoints of an in-process dispatch a roster entry carries, so the roster reply
# stays below `MESSAGE_LIMIT`; `checkpoint_count` says how many it recorded.
MAX_CHECKPOINTS = 20


@dataclass(frozen=True)
class ObservedSelfReport:
    """The model the worker reported for itself and whether it matched the assigned one."""

    reported_model: str
    match: bool
    reported_at: str


@dataclass(frozen=True)
class ObservedCheckpoint:
    checkpoint_id: str
    commit_sha: str
    created_at: str


@dataclass(frozen=True)
class InProcessObservation:
    """What the ledger shows of an in-process worker, which has no step stream: the reason, its
    latest heartbeat, its model self-report and the newest checkpoints it recorded."""

    stream_reason: str
    heartbeat_at: str
    self_report: ObservedSelfReport | None
    checkpoints: tuple[ObservedCheckpoint, ...]
    checkpoint_count: int

    def to_wire(self) -> dict[str, object]:
        return {
            **asdict(self),
            "checkpoints": [asdict(item) for item in self.checkpoints],
        }


def in_process_observation(
    status: Mapping[str, object] | None, checkpoints: Sequence[Mapping[str, object]]
) -> InProcessObservation:
    """The observation of an in-process dispatch from its status record and the checkpoints it
    recorded, oldest first."""
    found = status or {}
    report = found.get("model_self_report")
    return InProcessObservation(
        stream_reason=IN_PROCESS_REASON,
        heartbeat_at=_clip(text(found.get("heartbeat_at")), ID_BYTES),
        self_report=ObservedSelfReport(
            reported_model=_clip(text(report.get("reported_model")), ID_BYTES),
            match=report.get("match") is True,
            reported_at=_clip(text(report.get("reported_at")), ID_BYTES),
        )
        if isinstance(report, Mapping)
        else None,
        checkpoints=tuple(
            ObservedCheckpoint(
                checkpoint_id=_clip(text(item.get("checkpoint_id")), ID_BYTES),
                commit_sha=_clip(text(item.get("commit_sha")), ID_BYTES),
                created_at=_clip(text(item.get("created_at")), ID_BYTES),
            )
            for item in checkpoints[-MAX_CHECKPOINTS:]
        ),
        checkpoint_count=len(checkpoints),
    )


@dataclass(frozen=True)
class RosterDispatch:
    """A dispatch of a batch in the journal view, with its current state."""

    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    state: str
    batch_state: str = ""
    branch: str = ""
    # When the batch was created; "" until the journal view carries it.
    batch_created_at: str = ""
    # When it was created and its latest heartbeat or state change ("" until read); for a dispatch
    # that is not live, that change is when it ended. `silent` is set for a live dispatch only:
    # its latest event is older than `SILENT_AFTER_SECONDS`.
    started_at: str = ""
    last_event_at: str = ""
    silent: bool = False
    # An in-process dispatch only, in any state: the ledger facts shown instead of its absent
    # step stream.
    observation: InProcessObservation | None = None
    # `work` or `publish` from the dispatch record; "" until it is read.
    purpose: str = ""
    # A dispatch whose execution the runtime supervises: what the runtime observes of it.
    execution: ExecutionSummary | None = None
    # Whether the coordinator accepts `batch mark-delete` for this batch: its state is one of
    # `DELETABLE_BATCH_STATES`. The console only enables its trash icon by it.
    batch_deletable: bool = False
    # The runtime the dispatch record resolved (`resolved_runtime`: claude, codex, ...); ""
    # until the record is read or when it names none.
    runtime: str = ""
    # The commits the dispatch authored on the batch branch, as `batch.commits` counts them;
    # None until counted or when its batch cannot be read.
    commits: int | None = None
    # The coordinator decision recorded on the batch entry (`accept`, `retry`, ...), or None while
    # undecided.
    decision: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "dispatch_id": self.dispatch_id,
            "batch_id": self.batch_id,
            "ticket": self.ticket,
            "role": self.role,
            "state": self.state,
            "batch_state": self.batch_state,
            "batch_deletable": self.batch_deletable,
            "batch_created_at": self.batch_created_at,
            "branch": self.branch,
            "started_at": self.started_at,
            "last_event_at": self.last_event_at,
            "silent": self.silent,
            "observation": None
            if self.observation is None
            else self.observation.to_wire(),
            "purpose": self.purpose,
            "execution": None if self.execution is None else self.execution.to_wire(),
            "runtime": self.runtime,
            "commits": self.commits,
            "decision": self.decision,
        }


@dataclass(frozen=True)
class DispatchTiming:
    """When a dispatch was created and its latest heartbeat or state change; "" when unknown.
    ``purpose`` and ``runtime`` (its `resolved_runtime`) come from the same dispatch record."""

    started_at: str
    last_event_at: str
    purpose: str = ""
    runtime: str = ""


@dataclass(frozen=True)
class SettledDispatch:
    """What one ledger read gives of a dispatch that is not live: its timing and, for an
    in-process dispatch, its observation; None when unknown."""

    timing: DispatchTiming | None
    observation: InProcessObservation | None


def _moment(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def dispatch_timing(
    dispatch: Mapping[str, object], status: Mapping[str, object] | None
) -> DispatchTiming:
    """The timing of a dispatch from its record and status record."""
    found = status or {}
    moments = [
        (moment, value)
        for value in (text(found.get("heartbeat_at")), text(found.get("updated_at")))
        if value and (moment := _moment(value)) is not None
    ]
    return DispatchTiming(
        started_at=_clip(text(dispatch.get("created_at")), ID_BYTES),
        last_event_at=_clip(max(moments)[1], ID_BYTES) if moments else "",
        purpose=_clip(text(dispatch.get("purpose")), ID_BYTES),
        runtime=_clip(text(dispatch.get("resolved_runtime")), ID_BYTES),
    )


def timed(
    entry: RosterDispatch, timing: DispatchTiming | None, now: str, *, live: bool = True
) -> RosterDispatch:
    """`entry` with its timing and, for a live dispatch, whether it is silent at `now`; a
    dispatch that is not live is never silent: its latest state change is when it ended."""
    if timing is None:
        return entry
    last, current = _moment(timing.last_event_at), _moment(now)
    since = _moment(timing.started_at) if last is None else last
    silent = (
        live
        and since is not None
        and current is not None
        and (current - since).total_seconds() > SILENT_AFTER_SECONDS
    )
    return replace(
        entry,
        started_at=timing.started_at,
        last_event_at=timing.last_event_at,
        silent=silent,
        purpose=timing.purpose or entry.purpose,
        runtime=timing.runtime or entry.runtime,
    )


def _id(value: object) -> str | None:
    return _clip(value, ID_BYTES) if isinstance(value, str) and value else None


_CLOSED_BATCH_STATES = frozenset(str(state) for state in TERMINAL_BATCH_STATES)
_DELETABLE_BATCH_STATES = frozenset(str(state) for state in DELETABLE_BATCH_STATES)


def _batch_order(item: tuple[str, object]) -> TaskOrderKey:
    batch_id, batch = item
    found = batch if isinstance(batch, dict) else {}
    return task_order_key(
        text(found.get("ticket")), text(found.get("created_at")), batch_id
    )


def roster_from_view(view: Mapping[str, object] | None) -> tuple[RosterDispatch, ...]:
    """The dispatches of the compact journal view, grouped by task: tickets by descending number,
    the batches of one ticket from newest to oldest, and dispatches in batch order.

    The state of a dispatch's status record wins over the state of its batch entry, except in a
    closed batch: there a non-empty batch entry wins, so a stale status record of an abandoned or
    completed batch never shows the dispatch as live. A dispatch marked for deletion, in its status
    record or its batch entry, is not listed; its batch stays with the dispatches left."""
    if view is None:
        return ()
    batches = view.get("batches")
    states = view.get("dispatch_states")
    batches = batches if isinstance(batches, dict) else {}
    states = states if isinstance(states, dict) else {}
    roster: list[RosterDispatch] = []
    seen: set[str] = set()
    for batch_id, batch in sorted(batches.items(), key=_batch_order):
        if not isinstance(batch, dict) or not _id(batch_id):
            continue
        batch_state = _id(batch.get("state")) or ""
        closed = batch_state in _CLOSED_BATCH_STATES
        deletable = batch_state in _DELETABLE_BATCH_STATES
        entries = batch.get("dispatches")
        raw_decisions = batch.get("dispatch_decisions")
        dispatch_decisions = raw_decisions if isinstance(raw_decisions, dict) else {}
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, list) or len(entry) != 3:
                continue
            dispatch_id, role, entry_state = (_id(item) for item in entry)
            if dispatch_id is None or dispatch_id in seen:
                continue
            seen.add(dispatch_id)
            status_state = _id(states.get(dispatch_id))
            if DispatchState.DELETING in (status_state, entry_state):
                continue
            state = (
                entry_state if closed and entry_state else status_state or entry_state
            )
            roster.append(
                RosterDispatch(
                    dispatch_id=dispatch_id,
                    batch_id=_clip(batch_id, ID_BYTES),
                    ticket=_id(batch.get("ticket")) or "",
                    role=role or "",
                    state=state or "",
                    batch_state=batch_state,
                    branch=_id(batch.get("branch")) or "",
                    batch_created_at=_id(batch.get("created_at")) or "",
                    batch_deletable=deletable,
                    decision=_id(dispatch_decisions.get(dispatch_id)),
                )
            )
    return tuple(roster)


@dataclass(frozen=True)
class AgentStep:
    """One visible worker step: its kind and text, never thinking, tool inputs or raw JSON."""

    dispatch_id: str
    batch_id: str
    role: str
    source: str
    structure: str
    kind: str
    text: str
    observed_at: str

    def to_wire(self) -> dict[str, object]:
        return {
            "origin": "agent",
            "dispatch_id": self.dispatch_id,
            "batch_id": self.batch_id,
            "role": self.role,
            "source": self.source,
            "structure": self.structure,
            "kind": self.kind,
            "text": self.text,
            "observed_at": self.observed_at,
        }


@dataclass(frozen=True)
class OrchestrationStep:
    """One orchestration event with the fields its text needs; ``role`` and ``ticket`` come from
    the roster when the event itself has none."""

    seq: int
    observed_at: str
    event: str
    batch_id: str | None
    dispatch_id: str | None
    ticket: str | None
    role: str | None
    from_state: str | None
    to_state: str | None
    decision: str | None
    next_role: str | None
    outcome: str | None
    stage: str | None
    message: str
    # Who approved a decision (a person or `policy:auto`) and the category of a stop of the
    # automatic path; None for the other events.
    approved_by: str | None = None
    category: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "origin": "orchestration",
            "seq": self.seq,
            "observed_at": self.observed_at,
            "event": self.event,
            "batch_id": self.batch_id,
            "dispatch_id": self.dispatch_id,
            "ticket": self.ticket,
            "role": self.role,
            "from_state": self.from_state,
            "to_state": self.to_state,
            "decision": self.decision,
            "next_role": self.next_role,
            "outcome": self.outcome,
            "stage": self.stage,
            "message": self.message,
            "approved_by": self.approved_by,
            "category": self.category,
        }


type Step = AgentStep | OrchestrationStep


def orchestration_step(
    event: Mapping[str, object], roster: Iterable[RosterDispatch]
) -> OrchestrationStep | None:
    """The step of one journal event; an event of an unknown type gives none."""
    kind = event.get("event")
    seq = event.get("seq")
    if kind not in ORCHESTRATION_EVENTS or not isinstance(seq, int):
        return None
    dispatches = {entry.dispatch_id: entry for entry in roster}
    tickets = {entry.batch_id: entry.ticket for entry in dispatches.values()}
    dispatch_id = _id(event.get("dispatch_id"))
    known = dispatches.get(dispatch_id) if dispatch_id else None
    batch_id = _id(event.get("batch_id")) or (known.batch_id if known else None)
    role = _id(event.get("role")) or (known.role if known else None)
    ticket = _id(event.get("ticket")) or (tickets.get(batch_id) if batch_id else None)
    return OrchestrationStep(
        seq=seq,
        observed_at=_id(event.get("observed_at")) or "",
        event=str(kind),
        batch_id=batch_id,
        dispatch_id=dispatch_id,
        ticket=ticket or None,
        role=None if kind == "batch.transition" else role,
        from_state=_id(event.get("from")),
        to_state=_id(event.get("to")),
        decision=_id(event.get("decision")),
        next_role=_id(event.get("next_role")),
        outcome=_id(event.get("outcome")),
        stage=_id(event.get("stage")),
        message=_clip(text(event.get("message")), MESSAGE_BYTES),
        approved_by=_id(event.get("approved_by")),
        category=_id(event.get("category")),
    )


def agent_steps(
    page: StepsPage, entry: RosterDispatch, observed_at: str
) -> tuple[AgentStep, ...]:
    """The visible steps of one worker log page; a page without a log has none."""
    if page.source not in ("structured", "plain", "stages"):
        return ()
    return tuple(
        AgentStep(
            dispatch_id=entry.dispatch_id,
            batch_id=entry.batch_id,
            role=entry.role,
            source=page.source,
            structure=page.structure,
            kind=step.kind,
            text=step.text,
            observed_at=observed_at,
        )
        for step in page.steps
    )


def followed(
    roster: Iterable[RosterDispatch],
    draining: Collection[str],
    live_states: Collection[str],
    cap: int,
) -> tuple[RosterDispatch, ...]:
    """The dispatches whose logs are read: those left a live state but not yet read to the end
    first, then the live ones, in roster order, at most `cap`."""
    entries = tuple(roster)
    ending = [entry for entry in entries if entry.dispatch_id in draining]
    live = [
        entry
        for entry in entries
        if entry.state in live_states and entry.dispatch_id not in draining
    ]
    return tuple((ending + live)[:cap])


def chunks(steps: Iterable[Step], budget: int = REPLY_BUDGET_BYTES) -> list[list[Step]]:
    """Consecutive steps in groups whose encoded size stays within `budget`; one step that alone
    exceeds it is a group of its own."""
    groups: list[list[Step]] = []
    used = budget
    for step in steps:
        size = len(json.dumps(step.to_wire(), ensure_ascii=False).encode("utf-8")) + 1
        if not groups or used + size > budget:
            groups.append([])
            used = 0
        groups[-1].append(step)
        used += size
    return groups
