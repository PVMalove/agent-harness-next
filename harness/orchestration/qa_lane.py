"""Repository-scoped clean-room QA lane.

The lane owns queueing, leasing and gate execution.  It constructs its own ``LifecycleLedger`` for
the state root it is given and uses the ledger's own lock/write/replace/delete primitives directly;
its workflow adapter carries only batch validation, loading and report persistence. Queue and
lease operations depend directly on the ledger and core primitives, never the CLI facade.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import socket
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol, cast

from ..errors import HarnessError
from ..storage import storage_path
from . import (
    hook_policy,
    mutation_phase,
    operation_access,
    operational_guards,
    operational_hold,
    qa_lease,
)
from . import verification_plan
from .qa_execution import (
    NO_REPORT_DOMAINS,
    RuntimeQaPolicy,
    container_brief,
    executable_check,
    gate_executables,
    next_attempt,
)
from .core import state_view
from .infrastructure_retry import pinned
from .pinned_configuration import read_snapshot, capture_unaccepted
from .core.config import _execution_policy, _lease_ttl, _qa_preparation_commands
from .core.constants import (
    MUTATION_QA_ROLE,
    QA_NOT_RUN_RESULT,
    QA_OWNER_FIELDS,
    QA_QUEUE_FIELDS,
    QA_LEASE_FIELDS,
    RUNNER_OWNED_ROLES,
    STATE_REL,
    FailureDomain,
    QaOwnerKind,
)
from .core.utils import (
    CoordinatorError,
    _safe_id,
    _non_empty,
    _now,
    _moment,
    _repo,
)
from ..gate_runner.gate_runner import (
    CleanRoomPolicy,
    EvidenceBundle,
    EvidenceContext,
    PlannedStage,
    GateRunnerError,
    QAStagesResult,
    format_evidence_trailer,
    parse_command_log,
    run_gate,
    run_qa_stages,
)
from .contract import JsonObject
from .workflow.failure_domains import of_qa_stages, qa_report_outcome
from .ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LedgerError,
    LedgerRecordVO,
    LifecycleLedger,
)
from .ledger.lifecycle import refuse_live_status_in_closed_batch
from .ledger.ledger_ops import (
    LedgerBusyError,
    _ledger_lock,
    open_state_repository,
    persist_writes,
    read_state,
    read_state_record,
)


class QaWorkflowOps(Protocol):
    """Batch QA workflow adapter; queue and lease operations require no adapter."""

    def _repo(self, args: argparse.Namespace) -> Path: ...

    def _candidate_commit(self, repo: Path, value: object) -> str: ...

    def _batch_for_ticket_branch(
        self,
        root: Path,
        ticket: str,
        branch: str,
        candidate: str,
        requested_batch: object = None,
    ) -> JsonObject: ...

    def _accepted_qa_for_candidate(
        self, root: Path, batch: JsonObject, candidate: str
    ) -> JsonObject: ...

    def _load_batch(self, root: Path, batch_id: str) -> JsonObject: ...

    def _load_dispatch(self, root: Path, dispatch_id: str) -> JsonObject: ...

    def _load_dispatch_status(self, root: Path, dispatch_id: str) -> JsonObject: ...

    def _validate_batch_integrity(self, root: Path, batch: JsonObject) -> None: ...

    def _validate_dispatch(
        self,
        repo: Path,
        config: JsonObject,
        root: Path,
        batch: JsonObject,
        dispatch: JsonObject,
    ) -> None: ...

    def _config(self, repo: Path) -> JsonObject: ...

    def _role(self, repo: Path, name: str) -> JsonObject: ...

    def _validate_report(
        self,
        report: JsonObject,
        dispatch: JsonObject,
        role: JsonObject,
        repo: Path | None = None,
        base_commit: str | None = None,
    ) -> None: ...

    def _persist_report(
        self,
        ledger: LifecycleLedger,
        root: Path,
        batch: JsonObject,
        dispatch: JsonObject,
        report: JsonObject,
    ) -> Path: ...

    def _approval(self, args: argparse.Namespace) -> dict[str, str]: ...


def _state_root(args: argparse.Namespace, repo: Path) -> Path:
    if getattr(args, "state_dir", None):
        raise CoordinatorError(
            "QA lane is repository-scoped and does not support --state-dir",
            remedy="run the QA lane without --state-dir; it always uses the repository's .harness/orchestration/state",
        )
    return repo / STATE_REL


@contextmanager
def _ledger_errors() -> Iterator[None]:
    """Translate ``LedgerError`` to ``CoordinatorError`` at this module's ledger call sites.

    ``ledger.py`` deliberately never imports from ``coordinator.py``, and coordinator's CLI boundary
    only catches ``CoordinatorError``, so every direct ledger call this module makes must translate
    here (mirrors coordinator.py's own ``_ledger_lock``)."""
    try:
        yield
    except LedgerError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


@contextmanager
def _lock(ledger: LifecycleLedger) -> Iterator[None]:
    """Exclusive ledger lock, or in the runtime-store epoch the store unit of the command; a
    ``LedgerError`` inside it becomes ``CoordinatorError``."""
    with _ledger_lock(ledger):
        yield


# How long a lane release after ``qa run`` waits for a busy ledger, and how often it retries.
RELEASE_LOCK_WAIT_SECONDS = 30.0
RELEASE_LOCK_POLL_SECONDS = 0.25


@contextmanager
def _lock_waiting(ledger: LifecycleLedger, dispatch_id: str) -> Iterator[None]:
    """Exclusive ledger lock for releasing this dispatch's lane, waiting a bounded time for it.

    A release that gave up on the first busy answer would leave the lease and the queue entry
    held until the lease expires and every later QA run waiting; a lock still busy at the
    deadline names the lane state left behind."""
    deadline = time.monotonic() + RELEASE_LOCK_WAIT_SECONDS
    while True:
        entered = False
        try:
            with _ledger_lock(ledger):
                entered = True
                yield
            return
        except LedgerBusyError as exc:
            if entered:
                raise
            if time.monotonic() >= deadline:
                raise _lane_not_released(ledger, dispatch_id) from exc
            time.sleep(RELEASE_LOCK_POLL_SECONDS)


def _lane_not_released(ledger: LifecycleLedger, dispatch_id: str) -> CoordinatorError:
    lease = _lease(ledger)
    if lease:
        kind, identity = _owner(lease)
        lane = f"the QA lease belongs to {kind} {identity} and expires at {lease['expires_at']}"
    else:
        lane = "the QA lane holds no lease"
    return CoordinatorError(
        f"QA dispatch {dispatch_id} was not released: the ledger stayed locked for "
        f"{RELEASE_LOCK_WAIT_SECONDS:g} seconds; {lane}, and the dispatch stays working",
        remedy="run 'coordinator.py ledger lock-status' to find the operation holding the ledger; "
        "after the lease expires, 'qa clear-stale-lease' clears the lease and its queue entry "
        "and returns the dispatch to approved; then run 'qa run' for it again",
    )


def _records_root(ledger: LifecycleLedger) -> Path:
    with _ledger_errors():
        return ledger.records_root()


def _write_immutable(ledger: LifecycleLedger, path: Path, value: JsonObject) -> None:
    with _ledger_errors():
        ledger.write_immutable(path, value)


def _write_artifact(ledger: LifecycleLedger, path: Path, value: str) -> None:
    with _ledger_errors():
        ledger.write_artifact(path, value)


def _replace_path(ledger: LifecycleLedger, path: Path, value: JsonObject) -> None:
    with _ledger_errors():
        ledger.replace(path, value)


def _replace_record(ledger: LifecycleLedger, record: LedgerRecordVO) -> None:
    with _ledger_errors():
        ledger.replace_record(record)


def _delete_record(ledger: LifecycleLedger, path: Path, *, reason: str) -> None:
    with _ledger_errors():
        ledger.delete(path, reason=reason)


def _lane_path(ledger: LifecycleLedger) -> Path:
    return _records_root(ledger) / "qa-lane" / "lease.json"


def _queue_root(ledger: LifecycleLedger) -> Path:
    return _records_root(ledger) / "qa-lane" / "queue"


def _counter_path(ledger: LifecycleLedger) -> Path:
    return _records_root(ledger) / "qa-lane" / "sequence.json"


def _artifact_path(ledger: LifecycleLedger, checksum: str) -> Path:
    return _records_root(ledger) / "qa-artifacts" / f"{checksum}.log"


def _plan_stages(
    plan: object,
) -> tuple[tuple[PlannedStage, ...], tuple[PlannedStage, ...]]:
    """The stage descriptions a ticket-diff or ticket-impact plan gives its QA run (ADR 0023,
    section 7).

    The brief commands are the plan stages minus the pytest stages that selected no test, so the
    n-th remaining stage is the evidence stage ``gate-n``. A pytest stage without a selected test
    has no command: the evidence records it as ``not_run`` under the id ``no-tests-in-diff``
    (``no-tests-in-diff-2`` and so on for further ones). Any other plan describes nothing.
    """
    if not isinstance(plan, dict) or verification_plan.scoped_section(plan) is None:
        return (), ()
    planned: list[PlannedStage] = []
    unselected: list[PlannedStage] = []
    for stage in plan["stages"]:
        nodeids = tuple(stage["nodeids"])
        if stage["kind"] == "pytest" and not nodeids:
            suffix = f"-{len(unselected) + 1}" if unselected else ""
            unselected.append(
                PlannedStage(
                    f"{verification_plan.NO_TESTS_IN_DIFF}{suffix}",
                    stage["kind"],
                    stage["selection"],
                    (),
                )
            )
            continue
        selected = (
            nodeids
            if stage["selection"]
            in (verification_plan.TICKET_DIFF, verification_plan.TICKET_IMPACT)
            else None
        )
        planned.append(
            PlannedStage(
                f"gate-{len(planned) + 1}", stage["kind"], stage["selection"], selected
            )
        )
    return tuple(planned), tuple(unselected)


def evidence_context(
    repo: Path, candidate: str, dispatch: JsonObject | None = None
) -> EvidenceContext:
    """The identity a QA run's stage evidence carries: candidate, plan, image and environment.

    A dispatch brief supplies its verification plan and pinned images; without one (a local QA
    run) only the candidate and the environment fingerprint of that commit are known.
    """
    brief = dispatch or {}
    plan = brief.get("verification_plan")
    images = brief.get("runtime_images")
    fingerprint: str | None = None
    if isinstance(plan, dict) and plan.get("stages"):
        fingerprint = plan["stages"][0]["environment_fingerprint"]
    else:
        try:
            fingerprint = verification_plan.environment_fingerprint(
                repo, candidate, images if isinstance(images, dict) else None
            )
        except HarnessError:
            # The fingerprint is optional evidence: an unreadable manifest must not stop QA.
            fingerprint = None
    planned, unselected = _plan_stages(plan)
    return EvidenceContext(
        candidate_sha=candidate,
        plan_sha256=verification_plan.plan_sha256(plan)
        if isinstance(plan, dict)
        else None,
        image_digest=operational_guards.runtime_images_digest(images)
        if isinstance(images, dict)
        else None,
        environment_fingerprint=fingerprint,
        planned=planned,
        unselected=unselected,
    )


def persist_stage_evidence(ledger: LifecycleLedger, bundle: EvidenceBundle) -> str:
    """Store the run's output streams and its stage-evidence document as immutable qa-artifacts.

    Returns the trailer line that links the QA log to the document: the log, the document and the
    streams then form one chain of sha256 references.
    """
    root = _records_root(ledger)
    for relative, text in bundle.files.items():
        _write_artifact(ledger, root / relative, text)
    document = bundle.document.dumps()
    checksum = hashlib.sha256(document.encode("utf-8")).hexdigest()
    relative = f"qa-artifacts/{checksum}.stage-evidence.json"
    _write_artifact(ledger, root / relative, document)
    return format_evidence_trailer(relative, checksum)


def _attempt_path(ledger: LifecycleLedger) -> Path:
    return _records_root(ledger) / "qa-lane" / "attempts" / f"{uuid.uuid4()}.json"


def _queue_entries(ledger: LifecycleLedger) -> list[tuple[Path, JsonObject]]:
    entries: list[tuple[Path, JsonObject]] = []
    for path in state_view.glob(_queue_root(ledger), "*.json"):
        entry = read_state_record(ledger.root, path, "QA queue entry")
        if (
            not _valid_owner_schema(entry, QA_QUEUE_FIELDS)
            or not isinstance(entry["sequence"], int)
            or entry["sequence"] < 1
        ):
            raise CoordinatorError(
                "QA queue entry has an invalid schema",
                remedy=f"fix {path}: it must hold exactly dispatch_id, sequence (an integer >= 1) and queued_at",
            )
        _validate_owner(entry)
        if not _non_empty(entry["queued_at"]):
            raise CoordinatorError(
                "QA queue entry has an invalid queued_at value",
                remedy=f"set a non-empty queued_at in {path}",
            )
        entries.append((path, entry))
    return sorted(entries, key=lambda item: item[1]["sequence"])


def _owner(value: JsonObject) -> tuple[str, str]:
    """Normalize legacy dispatch records without rewriting their history."""
    return (
        str(value.get("owner_kind", QaOwnerKind.DISPATCH)),
        str(value.get("owner_id", value.get("dispatch_id"))),
    )


def _owner_document(kind: str, identity: str) -> JsonObject:
    return (
        {"dispatch_id": identity}
        if kind == QaOwnerKind.DISPATCH
        else {"owner_kind": kind, "owner_id": identity}
    )


def _valid_owner_schema(value: JsonObject, legacy_fields: set[str]) -> bool:
    return (
        set(value) == legacy_fields
        or set(value) == (legacy_fields - {"dispatch_id"}) | QA_OWNER_FIELDS
    )


def _validate_owner(value: JsonObject) -> None:
    kind, identity = _owner(value)
    if kind not in tuple(QaOwnerKind):
        raise CoordinatorError(
            "QA owner kind is invalid", remedy="use a dispatch or local-qa owner"
        )
    if kind == QaOwnerKind.DISPATCH:
        _safe_id(identity, "QA owner")
    elif re.fullmatch(r"local-qa-[0-9a-f]{32}", identity) is None:
        raise CoordinatorError(
            "local QA owner ID is invalid",
            remedy="use the request_id returned by integration local-qa",
        )


def _require_lease_seconds(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CoordinatorError(
            "QA lease-seconds must be a positive integer",
            remedy="pass --lease-seconds as an integer >= 1",
        )
    return value


def _batch_entry(batch: JsonObject, dispatch_id: str) -> JsonObject | None:
    """The batch's entry for one dispatch, or ``None`` when the batch does not list it."""
    return next(
        (
            item
            for item in batch.get("dispatches", [])
            if item["dispatch_id"] == dispatch_id
        ),
        None,
    )


def acquire(
    ledger: LifecycleLedger,
    owner_id: str,
    *,
    owner_kind: str = QaOwnerKind.DISPATCH,
    lease_seconds: int,
) -> JsonObject:
    """Enqueue and acquire the one FIFO lane. Caller holds the short ledger lock."""
    _require_lease_seconds(lease_seconds)
    _validate_owner(_owner_document(owner_kind, owner_id))
    queue_path, _ = _enqueue(ledger, owner_id, owner_kind=owner_kind)
    queue = _queue_entries(ledger)
    position = next(
        index
        for index, (_, entry) in enumerate(queue, start=1)
        if _owner(entry) == (owner_kind, owner_id)
    )
    lease = _lease(ledger)
    if qa_lease.active(ledger):
        # The runtime owns the lease: an expired one was reaped before the admission, if its
        # owner was provably dead, and the runtime grants the lane only while it is free.
        if lease or position != 1:
            return {"state": "queued", "position": position}
        return {
            "state": "acquired",
            "position": position,
            "lease": qa_lease.acquire(
                ledger, owner_id, owner_kind=owner_kind, lease_seconds=lease_seconds
            ),
            "queue_path": str(queue_path),
        }
    if lease and _lease_expired(lease):
        raise CoordinatorError(
            "QA lease is stale; a coordinator must clear it explicitly before another gate runs",
            remedy="have a coordinator run 'qa clear-stale-lease' for the expired lease, then run the QA runner again",
        )
    if lease or position != 1:
        return {"state": "queued", "position": position}
    lease = {
        **_owner_document(owner_kind, owner_id),
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "acquired_at": _now(),
        "expires_at": (
            datetime.now(UTC) + timedelta(seconds=lease_seconds)
        ).isoformat(),
    }
    _write_immutable(ledger, _lane_path(ledger), lease)
    return {
        "state": "acquired",
        "position": position,
        "lease": lease,
        "queue_path": str(queue_path),
    }


def release(ledger: LifecycleLedger, claimed: JsonObject) -> None:
    """Release exactly the acquired lease and its queue entry. Caller holds the lock."""
    if qa_lease.active(ledger):
        # The runtime releases the lease only for its owner and fencing token.
        for path, entry in _queue_entries(ledger):
            if _owner(entry) == _owner(claimed):
                _delete_record(ledger, path, reason="complete QA queue entry")
        qa_lease.release(ledger, claimed, reason="complete QA lease")
        return
    current = _lease(ledger)
    if current != claimed:
        raise CoordinatorError(
            "QA lease owner changed; refusing release",
            remedy="inspect 'qa status' and retain the current owner's lease",
        )
    for path, entry in _queue_entries(ledger):
        if _owner(entry) == _owner(claimed):
            _delete_record(ledger, path, reason="complete QA queue entry")
    _delete_record(ledger, _lane_path(ledger), reason="complete QA lease")


def withdraw(ledger: LifecycleLedger, owner_id: str, *, owner_kind: str) -> None:
    """Remove a waiting request whose pair became unusable; never remove a lease."""
    current = _lease(ledger)
    if current and _owner(current) == (owner_kind, owner_id):
        return
    for path, entry in _queue_entries(ledger):
        if _owner(entry) == (owner_kind, owner_id):
            _delete_record(ledger, path, reason="withdraw unavailable QA request")


def running_owner(
    ledger: LifecycleLedger, owner_id: str, *, owner_kind: str
) -> JsonObject | None:
    """Observe an already running owner without changing its admission or retry budget."""
    current = _lease(ledger)
    if not current or _owner(current) != (owner_kind, owner_id):
        return None
    # In the store epoch the runtime decides whether an expired lease's owner lives.
    if not qa_lease.active(ledger) and _lease_expired(current):
        raise CoordinatorError(
            "QA lease is stale; a coordinator must clear it explicitly before another gate runs",
            remedy="have a coordinator run 'qa clear-stale-lease' for the expired lease",
        )
    position = next(
        (
            index
            for index, (_, entry) in enumerate(_queue_entries(ledger), start=1)
            if _owner(entry) == (owner_kind, owner_id)
        ),
        None,
    )
    if position is None:
        # A release that failed between its queue and lease deletions leaves an orphan lease.
        raise CoordinatorError(
            "QA lease has no queue entry for its owner",
            remedy="run 'qa status'; after the lease expires, have a coordinator run 'qa clear-stale-lease'",
        )
    return {"state": "queued", "position": position, "running": True}


def _enqueue(
    ledger: LifecycleLedger,
    dispatch_id: str,
    *,
    owner_kind: str = QaOwnerKind.DISPATCH,
) -> tuple[Path, JsonObject]:
    for path, entry in _queue_entries(ledger):
        if _owner(entry) == (owner_kind, dispatch_id):
            return path, entry
    counter_path = _counter_path(ledger)
    counter = (
        read_state_record(ledger.root, counter_path, "QA queue sequence")
        if state_view.exists(counter_path)
        else {"next": 1}
    )
    if (
        set(counter) != {"next"}
        or not isinstance(counter["next"], int)
        or counter["next"] < 1
    ):
        raise CoordinatorError(
            "QA queue sequence is invalid",
            remedy=f"fix {counter_path}: it must be a JSON object holding only an integer 'next' >= 1",
        )
    entry = {
        **_owner_document(owner_kind, dispatch_id),
        "sequence": counter["next"],
        "queued_at": _now(),
    }
    path = _queue_root(ledger) / f"{entry['sequence']:020d}-{dispatch_id}.json"
    _write_immutable(ledger, path, entry)
    next_counter = {"next": counter["next"] + 1}
    if state_view.exists(counter_path):
        _replace_path(ledger, counter_path, next_counter)
    else:
        # The first queue entry in a fresh ledger has no mutable counter yet.  Seed it as an
        # immutable record; subsequent enqueues may use the ledger transition primitive.
        _write_immutable(ledger, counter_path, next_counter)
    return path, entry


def release_queue(ledger: LifecycleLedger, dispatch_ids: list[str]) -> list[str]:
    """Drop the queue entries of dispatches that will never run, so they cannot hold up the lane.

    Only queue entries go: a lease is left to ``clear_stale_lease``, which refuses a live one.
    """
    released = []
    for path, entry in _queue_entries(ledger):
        kind, identity = _owner(entry)
        if kind == QaOwnerKind.DISPATCH and identity in dispatch_ids:
            _delete_record(ledger, path, reason="release abandoned QA queue entry")
            released.append(identity)
    return released


def _lease(ledger: LifecycleLedger) -> JsonObject | None:
    path = _lane_path(ledger)
    if not state_view.exists(path):
        return None
    lease = read_state_record(ledger.root, path, "QA lease")
    if qa_lease.active(ledger):
        # The runtime wrote the lease; the coordinator shows it in the shape of the file lane.
        return qa_lease.normalize(lease)
    if (
        not _valid_owner_schema(lease, QA_LEASE_FIELDS)
        or not _non_empty(lease.get("host"))
        or not isinstance(lease.get("pid"), int)
    ):
        raise CoordinatorError(
            "QA lease has an invalid schema",
            remedy=f"fix {path}: it must hold exactly dispatch_id, host, pid (an integer), acquired_at and expires_at",
        )
    _validate_owner(lease)
    for field in ("acquired_at", "expires_at"):
        if not _non_empty(lease.get(field)):
            raise CoordinatorError(
                f"QA lease has an invalid {field}",
                remedy=f"set a non-empty {field} in {path}",
            )
    return lease


def lane_summary(ledger: LifecycleLedger) -> JsonObject | None:
    """Who holds the QA lane and whether its owner missed its heartbeat, for ``dispatch status``;
    ``None`` for a free lane. The caller reads the state."""
    return qa_lease.summary(_lease(ledger))


def _lease_expired(lease: JsonObject) -> bool:
    return _moment(lease["expires_at"], "QA lease expiry") <= datetime.now(UTC)


def qa_evidence(args: argparse.Namespace, ops: QaWorkflowOps) -> JsonObject:
    """Verify accepted green QA evidence for one current issue-branch candidate."""
    repo = ops._repo(args)
    root = _state_root(args, repo)
    ticket = args.ticket.strip() if _non_empty(args.ticket) else ""
    branch = args.branch.strip() if _non_empty(args.branch) else ""
    if not ticket or not branch:
        raise CoordinatorError(
            "QA evidence requires non-empty ticket and branch",
            remedy="pass non-empty --ticket and --branch",
        )
    candidate = ops._candidate_commit(repo, args.candidate_commit)
    ledger = LifecycleLedger(root)
    with _lock(ledger):
        batch = ops._batch_for_ticket_branch(
            root, ticket, branch, candidate, getattr(args, "batch", None)
        )
        report = ops._accepted_qa_for_candidate(root, batch, candidate)
    return {
        "batch_id": batch["batch_id"],
        "ticket": ticket,
        "branch": branch,
        "candidate_commit": candidate,
        "qa_report": report,
    }


def _extract_qa_artifact_sha(report: JsonObject) -> str | None:
    output = report.get("output")
    if not isinstance(output, str):
        return None
    match = re.search(r"qa-artifacts/([0-9a-f]{64})\.log", output)
    if match:
        return match.group(1)
    sha_match = re.search(r"sha256:([0-9a-f]{64})", output)
    return sha_match.group(1) if sha_match else None


def _read_qa_artifact_text(ledger: LifecycleLedger, checksum: str) -> tuple[str, str]:
    artifact = _artifact_path(ledger, checksum)
    relative = f"qa-artifacts/{checksum}.log"
    found = state_view.view_for(artifact)
    if found is not None:
        view, rel = found
        record = view.read(rel)
        if not isinstance(record, dict) or not isinstance(record.get("content"), str):
            raise CoordinatorError(
                f"QA artifact {relative} is missing from the runtime store",
                remedy="run the QA dispatch again to capture immutable QA evidence",
            )
        return relative, record["content"]
    if not artifact.is_file():
        raise CoordinatorError(
            f"QA artifact {artifact} is missing",
            remedy="run the QA dispatch again to capture immutable QA evidence",
        )
    return relative, artifact.read_text(encoding="utf-8")


def qa_log(args: argparse.Namespace, ops: QaWorkflowOps) -> JsonObject:
    """Read the recorded QA report and sanitised artifact log of any QA dispatch (passed, failed or blocked)."""
    repo = ops._repo(args)
    root = _state_root(args, repo)
    tail = getattr(args, "tail", None)
    if tail is not None and tail < 1:
        raise CoordinatorError(
            f"--tail must be >= 1 (got {tail})",
            remedy="pass a positive --tail line count or omit --tail for the full log",
        )
    ledger = LifecycleLedger(root)
    with read_state(ledger, repo):
        dispatch = ops._load_dispatch(root, args.dispatch)
        if dispatch.get("role") not in RUNNER_OWNED_ROLES:
            raise CoordinatorError(
                f"dispatch {args.dispatch} has role {dispatch.get('role')!r}, not one of: "
                f"{', '.join(RUNNER_OWNED_ROLES)}",
                remedy="pass a dispatch id of the QA lane to 'qa log --dispatch <id>'",
            )
        batch = ops._load_batch(root, dispatch["batch_id"])
        entry = _batch_entry(batch, dispatch["dispatch_id"])
        report_ref = entry.get("report") if isinstance(entry, dict) else None
        if not isinstance(report_ref, str) or not report_ref:
            raise CoordinatorError(
                f"QA dispatch {args.dispatch} has no recorded report yet",
                remedy="run 'qa run --dispatch <id>' first, then read its log with 'qa log'",
            )
        report = read_state_record(
            ledger.root, _records_root(ledger) / report_ref, "QA completion report"
        )
        checksum = _extract_qa_artifact_sha(report)
        if checksum is None:
            raise CoordinatorError(
                f"QA report for {args.dispatch} references no qa-artifacts log",
                remedy="inspect the report output or re-run the QA dispatch",
            )
        relative, full_log = _read_qa_artifact_text(ledger, checksum)
    lines = full_log.splitlines()
    truncated = tail is not None and len(lines) > tail
    shown = "\n".join(lines[-tail:]) if truncated and tail is not None else full_log
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "batch_id": batch["batch_id"],
        "role": dispatch.get("role"),
        "outcome": report.get("outcome"),
        "checks_run": report.get("checks_run", []),
        "blockers": report.get("blockers"),
        "artifact": relative,
        "sha256": checksum,
        "truncated": truncated,
        "log": shown,
    }


def _qa_report(
    dispatch: JsonObject,
    checks: list[dict[str, str]],
    artifact: Path,
    checksum: str,
    stages: JsonObject | None = None,
) -> JsonObject:
    """The QA completion report.

    ``checks_run`` always lists every approved command: one the run never reached is ``not_run``.
    Without ``stages`` (a verification-only configuration) a failed gate command fails the report.
    With them, the failing stage decides the outcome: a failed gate or a confirmed project-file defect is a
    ``failed`` report for the developer; an infrastructure or unknown preparation failure is a
    ``blocked`` one, whose ``checks_run`` records the commands never reached as ``not_run`` rather
    than as failed code checks.
    """
    failed = any(check["result"] == "fail" for check in checks)
    reference = f"full sanitised output: {artifact.as_posix()} (sha256:{checksum})"
    report: JsonObject = {
        "dispatch_id": dispatch["dispatch_id"],
        "ticket": dispatch["ticket"],
        "role": "qa",
        "outcome": "failed" if failed else "completed",
        "output": f"QA gate {'failed' if failed else 'passed'}; {reference}",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": checks,
        "risks": {
            "status": "present",
            "details": "QA gate failed; inspect immutable evidence",
        }
        if failed
        else {"status": "none", "details": ""},
        "blockers": {
            "status": "present",
            "details": "new approved developer retry required",
        }
        if failed
        else {"status": "none", "details": ""},
        "next_coordinator_action": "create a new approved developer retry"
        if failed
        else "accept or continue",
        "report_language": "ru",
        "qa_artifact": {"path": artifact.as_posix(), "sha256": checksum},
    }
    # A command the run never reached is not_run, with or without a preparation stage: the report
    # must list every approved command (ADR 0023, section 5).
    report["checks_run"] = [
        *checks,
        *(
            {
                "command": command,
                "result": QA_NOT_RUN_RESULT,
                "evidence": "not run: an earlier QA stage failed before this command",
                "not_run_reason": "an earlier QA stage failed before this command",
            }
            for command in dispatch["verification_commands"][len(checks) :]
        ),
    ]
    if stages is None:
        return report
    report["qa_stages"] = stages
    if stages["failed_stage"] != "preparation":
        return report
    broken = next(stage for stage in stages["stages"] if stage["result"] == "fail")
    diagnosis = stages["diagnosis"]
    category = diagnosis["category"]
    report["output"] = (
        f"QA environment preparation failed at `{broken['command']}` "
        f"(exit {broken['exit_code']}, cause: {category}); code was not verified, "
        f"no code check started; {reference}"
    )
    if category == "project-defect":
        report.update(
            outcome="failed",
            risks={
                "status": "present",
                "details": "the candidate's project files break environment preparation; code was not verified",
            },
            blockers={
                "status": "present",
                "details": "new approved developer retry required to fix the project-file defect",
            },
            next_coordinator_action="create a new approved developer retry",
        )
    elif category == "infrastructure":
        report.update(
            outcome="blocked",
            risks={
                "status": "present",
                "details": "infrastructure failure before code checks; the candidate code was not verified",
            },
            blockers={
                "status": "present",
                "details": "QA infrastructure failure; no developer retry is needed",
            },
            next_coordinator_action="restore the QA environment, then decide a same-SHA QA retry",
        )
    else:
        report.update(
            outcome="blocked",
            risks={
                "status": "present",
                "details": "cause of the preparation failure is unknown; the candidate code was not verified",
            },
            blockers={
                "status": "present",
                "details": "coordinator triage required; no automatic retry",
            },
            next_coordinator_action="triage the preparation failure, then decide the retry route",
        )
    return report


def _container_domain(
    policy: object, stages: JsonObject | None
) -> FailureDomain | None:
    """The failure domain of a container QA run: the one the runtime classified, else an
    environment that failed the preparation; ``None`` for a host QA and for own exit codes."""
    if not isinstance(policy, RuntimeQaPolicy):
        return None
    if policy.domain is not None:
        return policy.domain
    failure = of_qa_stages(stages)
    if failure is not None and failure.domain == FailureDomain.ENVIRONMENT_PREPARATION:
        return failure.domain
    return None


def _missing_executable(
    stages: JsonObject | None, executables: Mapping[str, tuple[str, str]]
) -> tuple[str, str] | None:
    """The executable and the gate command that needs it, when the failed preparation command is
    a generated ``executable_check``; ``None`` otherwise."""
    entries = stages.get("stages") if stages is not None else None
    failed = next(
        (
            entry
            for entry in (entries if isinstance(entries, list) else [])
            if isinstance(entry, dict)
            and entry.get("stage") == "preparation"
            and entry.get("result") == "fail"
        ),
        None,
    )
    return None if failed is None else executables.get(str(failed.get("command")))


# A failed preparation or probe output that reads as a network failure of the egress route.
_NETWORK_FAILURE = re.compile(
    r"(?i)timed out|timeout|tunnel connection failed|502 bad gateway|could not connect"
    r"|connection (?:refused|reset)|name resolution"
    r"|dns error|failed to lookup address information|tunnel error"
    r"|could not resolve host|name or service not known"
)


def _unreachable_host(stages: JsonObject | None, hosts: list[str]) -> str | None:
    """The allowlisted host a failed preparation or environment probe could not reach over the
    network: the first plan host named in those failures, or every plan host when none is named;
    ``None`` without a network failure."""
    entries = stages.get("stages") if stages is not None else None
    failed = [
        f"{entry.get('command', '')}\n{entry.get('diagnostics', '')}"
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
        and entry.get("stage") in {"preparation", "environment-probe"}
        and entry.get("result") == "fail"
    ]
    network = [text for text in failed if _NETWORK_FAILURE.search(text)]
    if not network or not hosts:
        return None
    named = next(
        (host for host in hosts if any(host in text for text in network)), None
    )
    return named if named is not None else ", ".join(hosts)


def _blocked_by(report: JsonObject, domain: FailureDomain) -> None:
    """A container QA whose command ended with a tooling, timeout or unknown failure: the code
    was not judged, so the report is ``blocked`` with that domain and no developer retry."""
    report.update(
        outcome="blocked",
        output=f"QA blocked: a command ended with a {domain} failure; {report['output']}",
        risks={
            "status": "present",
            "details": f"a {domain} ending stopped the QA gate; the candidate code was not judged",
        },
        blockers={
            "status": "present",
            "details": f"QA {domain} failure; no developer retry is needed",
        },
        next_coordinator_action=f"resolve the {domain} failure, then decide a same-SHA QA retry",
    )


def _verify_stages_against_artifact(
    stages: JsonObject, artifact: Path, checksum: str, written: str | None = None
) -> None:
    """Prove the recorded stages against the persisted immutable artifact, read back from disk.

    The artifact must still hash to its recorded checksum, and its command blocks must be exactly
    the stage entries' executed commands and exit codes, in order. In the store epoch the runtime
    holds the artifact and checks its bytes on write: ``written`` is the text it accepted.
    """
    try:
        data = artifact.read_bytes() if written is None else written.encode("utf-8")
    except OSError as exc:
        raise CoordinatorError(
            f"could not read back the immutable QA evidence {artifact}: {exc}",
            remedy="restore access to the ledger's QA evidence and run the QA runner again",
        ) from exc
    if hashlib.sha256(data).hexdigest() != checksum:
        raise CoordinatorError(
            "immutable QA evidence does not match its recorded checksum",
            remedy="the persisted evidence changed after it was written; run the QA runner again",
        )
    logged = parse_command_log(data.decode("utf-8").splitlines())
    recorded = [
        (stage.get("executed_command", stage["command"]), stage["exit_code"])
        for stage in stages["stages"]
    ]
    if logged != recorded:
        differing = next(
            (
                position
                for position, (block, stage) in enumerate(zip(logged, recorded), 1)
                if block != stage
            ),
            min(len(logged), len(recorded)) + 1,
        )
        raise CoordinatorError(
            "the QA stage record does not match the immutable evidence: the artifact has "
            f"{len(logged)} command block{'' if len(logged) == 1 else 's'}, the record has "
            f"{len(recorded)} stage{'' if len(recorded) == 1 else 's'}, and they first differ "
            f"at position {differing}",
            # The checksum above already matched, so the evidence did not change after the write.
            remedy="a repeated QA run gives the same result, because the artifact and the record "
            "come from one run. Check whether the output of a stage command imitates a command "
            "block (a `$ <command>` line followed by `exit_code=<code>`); otherwise report the "
            "stage command at that position as a harness defect",
        )


def _record_report(
    ledger: LifecycleLedger,
    root: Path,
    repo: Path,
    dispatch: JsonObject,
    report: JsonObject,
    ops: QaWorkflowOps,
    *,
    checksum: str | None = None,
    last_try: bool = True,
) -> Path:
    batch = ops._load_batch(root, dispatch["batch_id"])
    try:
        ops._validate_batch_integrity(root, batch)
        policy = read_snapshot(dispatch)
        ops._validate_dispatch(repo, policy["config"], root, batch, dispatch)
    except CoordinatorError as exc:
        busy = isinstance(exc, LedgerBusyError)
        if busy and not last_try:
            raise
        acceptance: JsonObject | None = (
            None
            if checksum is None
            else {
                "refusal": STORE_BUSY if busy else "refused",
                "sha256": checksum,
                "captured_at": _now(),
            }
        )
        path = capture_unaccepted(root, dispatch, report, exc, acceptance=acceptance)
        # The refusal below aborts the store unit: the evidence is sent before it.
        persist_writes(ledger)
        remedy = (
            f"run `qa run --dispatch {dispatch['dispatch_id']}` again: it accepts this "
            "evidence without a new QA run"
            if busy and acceptance is not None
            else exc.remedy
        )
        raise CoordinatorError(
            exc.message,
            remedy=f"QA evidence captured without acceptance at {path}; {remedy}",
        ) from exc
    status = ops._load_dispatch_status(root, dispatch["dispatch_id"])
    entry = _batch_entry(batch, dispatch["dispatch_id"])
    if (
        not entry
        or entry.get("state") != "dispatched"
        or status.get("state") != "working"
    ):
        raise CoordinatorError(
            "QA report requires a running QA dispatch",
            remedy="the batch entry must be dispatched and the dispatch status working; if they are out of sync, abandon the batch and create a new QA dispatch",
        )
    # QA is a read-only role: its report lists no changed files, so this base measures nothing.
    ops._validate_report(
        report,
        dispatch,
        policy["role"],
        repo,
        batch.get("integration_base_commit") or batch.get("base_commit"),
    )
    return ops._persist_report(ledger, root, batch, dispatch, report)


# How long the acceptance of QA evidence reads a busy store again, each time from a new snapshot.
ACCEPT_BUSY_WAIT_SECONDS = 30.0
# The refusal of a captured QA report that a repeat of ``qa run`` accepts without a new run.
STORE_BUSY = "store_busy"


class _ReadAgain(Exception):
    """A read of the acceptance block was refused as busy: the block runs again."""


def _accept_report(
    ledger: LifecycleLedger,
    root: Path,
    repo: Path,
    dispatch: JsonObject,
    report: JsonObject,
    ops: QaWorkflowOps,
    checksum: str,
) -> Path:
    """Record the report of a finished QA run in a block of its own.

    A read snapshot can expire or the store be busy while the block reads (``store_busy``); the
    evidence is already captured, so the block runs again on a new snapshot instead of throwing
    the run away. The last try keeps the refusal of ``_record_report``. A lock another operation
    holds is not read again: that refusal stays the caller's."""
    deadline = time.monotonic() + ACCEPT_BUSY_WAIT_SECONDS
    while True:
        last_try = time.monotonic() >= deadline
        try:
            with _lock(ledger):
                try:
                    return _record_report(
                        ledger,
                        root,
                        repo,
                        dispatch,
                        report,
                        ops,
                        checksum=checksum,
                        last_try=last_try,
                    )
                except LedgerBusyError as exc:
                    if last_try:
                        raise
                    # Leave the block by an exception, so that its unit stages nothing.
                    raise _ReadAgain from exc
        except _ReadAgain:
            time.sleep(RELEASE_LOCK_POLL_SECONDS)


def _captured_report(
    ledger: LifecycleLedger, dispatch: JsonObject
) -> JsonObject | None:
    """The QA evidence of ``dispatch`` that a repeat of ``qa run`` accepts without a new run, or
    ``None``.

    Only the latest captured report of the dispatch counts, and only when a busy store refused it:
    a later refusal for another reason, of a new run or of this evidence, makes the next ``qa run``
    run the QA commands again. The dispatch record is immutable, so its candidate and brief are
    those the evidence ran on."""
    dispatch_id = _safe_id(dispatch["dispatch_id"], "dispatch")
    captured: list[tuple[str, JsonObject]] = []
    for path in state_view.glob(
        _records_root(ledger) / "unaccepted-evidence", f"{dispatch_id}-*.json"
    ):
        record = read_state_record(ledger.root, path, "unaccepted evidence")
        acceptance = record.get("acceptance")
        report = record.get("input")
        if (
            isinstance(acceptance, dict)
            and isinstance(acceptance.get("sha256"), str)
            and isinstance(acceptance.get("captured_at"), str)
            and isinstance(report, dict)
            and report.get("dispatch_id") == dispatch_id
            and report.get("role") == dispatch["role"]
        ):
            captured.append((str(acceptance["captured_at"]), record))
    if not captured:
        return None
    _, latest = max(captured, key=lambda item: item[0])
    refusal = cast(JsonObject, latest["acceptance"]).get("refusal")
    return latest if refusal == STORE_BUSY else None


def _run_attempt(
    dispatch: JsonObject, status: JsonObject, captured: JsonObject | None
) -> int | None:
    """The attempt of this run of a container QA dispatch (ADR 0021, section 4), or ``None``.

    A rerun after an infrastructure ending is the next attempt, with its own operation id.
    Accepting captured evidence runs nothing, so it keeps the recorded attempt."""
    if not container_brief(dispatch):
        return None
    if captured is None:
        return next_attempt(status)
    recorded = status.get("attempt")
    return recorded if isinstance(recorded, int) else None


@dataclass(frozen=True)
class AcquiredLane:
    """The QA lane one run of ``dispatch`` acquired: its queue entry and lease in ``ledger``.

    Until the report is accepted, every failure of the run undoes the lane: it records the failed
    attempt, frees the queue entry and the run's own lease and returns the dispatch to
    ``approved``."""

    ledger: LifecycleLedger
    root: Path
    dispatch: JsonObject
    queue_path: Path
    lease: JsonObject
    ops: QaWorkflowOps

    def recover(
        self, failure: HarnessError, stage: str, details: JsonObject | None = None
    ) -> None:
        """Return the QA dispatch to its retryable state after a non-terminal failure;
        ``details`` (the attempt of a container QA, its domain and evidence) join the attempt
        record."""
        ledger, dispatch = self.ledger, self.dispatch
        with _lock_waiting(ledger, dispatch["dispatch_id"]):
            _write_immutable(
                ledger,
                _attempt_path(ledger),
                {
                    "dispatch_id": dispatch["dispatch_id"],
                    "stage": stage,
                    "failed_at": _now(),
                    "message": failure.message,
                    "remedy": failure.remedy,
                    **(details or {}),
                },
            )
            if state_view.exists(self.queue_path):
                _delete_record(
                    ledger, self.queue_path, reason="release transient QA queue entry"
                )
            lease_path = _lane_path(ledger)
            current = _lease(ledger)
            # An expired lease may have been cleared and the lane taken by another owner,
            # including a local QA run without a dispatch_id; only this dispatch's own lease is
            # released.
            if current and _owner(current) == (
                QaOwnerKind.DISPATCH,
                dispatch["dispatch_id"],
            ):
                mine = (
                    current.get("fencing_token") == self.lease.get("fencing_token")
                    if qa_lease.active(ledger)
                    else current == self.lease
                )
                if not mine:
                    # A newer run of this dispatch took the lane after its lease was cleared;
                    # that run owns the lease and the dispatch state.
                    return
                if qa_lease.active(ledger):
                    qa_lease.release(
                        ledger, self.lease, reason="release transient QA lease"
                    )
                else:
                    _delete_record(
                        ledger, lease_path, reason="release transient QA lease"
                    )
            _restore_approved(ledger, self.root, dispatch, self.ops)

    def release_after_failure(
        self, exc: BaseException, stage: str, details: JsonObject | None = None
    ) -> None:
        """Undo the lane after any failure and raise a coordinator error for an unexpected one.

        A held lease, a queue entry or a ``dispatched`` state that outlives a failed run would
        block every later QA run until a human clears it. A harness error keeps its own message
        and remedy."""
        if isinstance(exc, HarnessError):
            failure: HarnessError = exc
        elif isinstance(exc, Exception):
            failure = CoordinatorError(
                f"QA run failed unexpectedly at {stage}: {exc}",
                remedy="inspect the cause above; the QA lane and the dispatch were released, so run the QA runner again",
            )
        else:
            failure = CoordinatorError(
                f"QA run was interrupted at {stage}",
                remedy="the QA lane and the dispatch were released; run the QA runner again",
            )
        self.recover(failure, stage, details)
        if failure is not exc and isinstance(exc, Exception):
            raise failure from exc

    @contextmanager
    def undo_on_failure(
        self,
        stage: str,
        *,
        expected: type[HarnessError] = CoordinatorError,
        translate: Callable[[HarnessError], HarnessError] | None = None,
        details: Callable[[BaseException], JsonObject | None] = lambda _exc: None,
    ) -> Iterator[None]:
        """Undo the lane when the block fails at ``stage``, then let the failure go on.

        An ``expected`` failure is recovered as it is, or as the error ``translate`` makes of it,
        raised from the original; any other failure goes to ``release_after_failure``. The
        ``details`` of a failure join its attempt record."""
        try:
            yield
        except expected as exc:
            failure = exc if translate is None else translate(exc)
            self.recover(failure, stage, details(exc))
            if failure is exc:
                raise
            raise failure from exc
        except BaseException as exc:
            self.release_after_failure(exc, stage, details(exc))
            raise

    def accept_and_release(
        self, repo: Path, build_report: Callable[[], JsonObject], checksum: str
    ) -> JsonObject:
        """Accept the QA report that ``build_report`` builds for the evidence ``checksum``, then
        release the lane; a refusal returns the dispatch to ``approved`` and frees the lane."""
        ledger, dispatch = self.ledger, self.dispatch
        with self.undo_on_failure("report-persistence"):
            report_path = _accept_report(
                ledger, self.root, repo, dispatch, build_report(), self.ops, checksum
            )
        with _lock_waiting(ledger, dispatch["dispatch_id"]):
            release(ledger, self.lease)
        return {
            "dispatch_id": dispatch["dispatch_id"],
            "state": "reported",
            "report": str(report_path),
            "artifact": str(_artifact_path(ledger, checksum)),
            "sha256": checksum,
        }


def _restore_approved(
    ledger: LifecycleLedger, root: Path, dispatch: JsonObject, ops: QaWorkflowOps
) -> None:
    """Return a QA dispatch whose run ended without a report to ``approved``. Caller holds the lock.

    A batch that closed in the meantime keeps the dispatch as it is: the refusal names the batch
    and its state before anything is written (invariant I2, #1370)."""
    batch = ops._load_batch(root, dispatch["batch_id"])
    refuse_live_status_in_closed_batch(batch, dispatch["dispatch_id"], "approved")
    entry = next(
        item
        for item in batch["dispatches"]
        if item["dispatch_id"] == dispatch["dispatch_id"]
    )
    entry["state"] = "approved"
    _safe_id(batch["batch_id"], "batch")
    _replace_record(ledger, BatchRecord.from_dict(batch))
    _safe_id(dispatch["dispatch_id"], "dispatch")
    # The attempt of a container QA outlives the run, so the next run is the next attempt.
    attempt = ops._load_dispatch_status(root, dispatch["dispatch_id"]).get("attempt")
    _replace_record(
        ledger,
        DispatchStatusRecord.from_dict(
            {
                "dispatch_id": dispatch["dispatch_id"],
                "state": "approved",
                "updated_at": _now(),
                **({} if attempt is None else {"attempt": attempt}),
            }
        ),
    )


def _running_dispatch(
    root: Path, ledger: LifecycleLedger, owner: tuple[str, str], ops: QaWorkflowOps
) -> JsonObject | None:
    """The cleared lease's dispatch when its run left it running, or ``None``.

    A run that could not release its lane leaves its dispatch ``working`` without a report, and
    the QA runner refuses it until it is ``approved`` again. Another state, a local QA lease and
    a dispatch without records are left as they are."""
    kind, dispatch_id = owner
    if kind != "dispatch":
        return None
    status_path = (
        _records_root(ledger)
        / DispatchStatusRecord.directory
        / f"{_safe_id(dispatch_id, 'dispatch')}.json"
    )
    if not state_view.exists(status_path):
        return None
    dispatch = ops._load_dispatch(root, dispatch_id)
    entry = _batch_entry(ops._load_batch(root, dispatch["batch_id"]), dispatch_id)
    status = ops._load_dispatch_status(root, dispatch_id)
    if (
        not entry
        or entry.get("state") != "dispatched"
        or status.get("state") != "working"
    ):
        return None
    return dispatch


def _verify_access(
    ledger: LifecycleLedger,
    repo: Path,
    dispatch: JsonObject,
    ops: QaWorkflowOps,
) -> None:
    """Prove the QA operation's access before the lane is acquired; record a refusal as an attempt.

    A refusal changes nothing else: there is no queue entry or lease to undo, the dispatch stays
    approved, and every earlier attempt and artifact is untouched.
    """
    try:
        operation_access.require(
            repo,
            ops._config(repo),
            "qa",
            brief=dispatch,
            checkout=storage_path(repo, "runs", "qa"),
        )
    except operation_access.OperationAccessError as exc:
        _write_immutable(
            ledger,
            _attempt_path(ledger),
            {
                "dispatch_id": dispatch["dispatch_id"],
                "stage": "access",
                "failed_at": _now(),
                "message": exc.message,
                "remedy": exc.remedy,
                "evidence": exc.evidence,
            },
        )
        # The attempt outlives the refusal that follows, as it did on the file ledger.
        persist_writes(ledger)
        raise


@dataclass(frozen=True)
class _Admission:
    """A run admitted to the lane: the lane, the captured evidence it accepts instead of a new
    run (or ``None``), the attempt of a container QA and the lifetime of its lease."""

    lane: AcquiredLane
    captured: JsonObject | None
    attempt: int | None
    lease_seconds: int


@dataclass(frozen=True)
class GateRun:
    """What the QA commands of one run left: the policy they ran under, the stage record of a run
    with preparation, the artifact text, the gate checks, the stage evidence and, for a container
    QA, the generated executable checks with the executable and gate command each checks."""

    policy: CleanRoomPolicy | RuntimeQaPolicy
    staged: QAStagesResult | None
    artifact_text: str
    checks: list[dict[str, str]]
    bundle: EvidenceBundle | None
    executables: dict[str, tuple[str, str]]


@dataclass(frozen=True)
class PersistedEvidence:
    """The immutable evidence of one run: its artifact, checksum, stage-evidence trailer and the
    stage record proved against the artifact."""

    artifact: Path
    checksum: str
    trailer: str
    stages: JsonObject | None


def _mark_working(
    ledger: LifecycleLedger,
    batch: JsonObject,
    entry: JsonObject,
    dispatch: JsonObject,
    attempt: int | None,
) -> None:
    """Move an admitted QA dispatch to ``dispatched`` in its batch and ``working`` in its status.
    Caller holds the lock."""
    entry["state"] = "dispatched"
    _safe_id(dispatch["dispatch_id"], "dispatch")
    _replace_record(
        ledger,
        DispatchStatusRecord.from_dict(
            {
                "dispatch_id": dispatch["dispatch_id"],
                "state": "working",
                "updated_at": _now(),
                **({} if attempt is None else {"attempt": attempt}),
            }
        ),
    )
    _safe_id(batch["batch_id"], "batch")
    _replace_record(ledger, BatchRecord.from_dict(batch))


def _admit(
    args: argparse.Namespace,
    ops: QaWorkflowOps,
    ledger: LifecycleLedger,
    root: Path,
    repo: Path,
    lease_seconds: int,
) -> JsonObject | _Admission:
    """Validate the QA dispatch, then acquire the lane and mark the dispatch working.

    Returns the queued state when another run holds the lane. A failed state transition undoes
    the lane after the lock is released and goes on."""
    held: BaseException | None = None
    with _lock(ledger):
        dispatch = ops._load_dispatch(root, args.dispatch)
        batch = ops._load_batch(root, dispatch["batch_id"])
        operational_hold.require_no_hold(root, dispatch["batch_id"])
        ops._validate_batch_integrity(root, batch)
        ops._validate_dispatch(repo, ops._config(repo), root, batch, dispatch)
        if dispatch["role"] not in RUNNER_OWNED_ROLES:
            raise CoordinatorError(
                "clean-room QA runner accepts only QA dispatches",
                remedy="pass --dispatch the ID of a dispatch whose role is one of: "
                f"{', '.join(RUNNER_OWNED_ROLES)}",
            )
        if not dispatch["verification_commands"]:
            raise CoordinatorError(
                "clean-room QA runner requires configured verification_commands",
                remedy="configure verification_commands for the QA role in the project's orchestration config and create a new dispatch",
            )
        status = ops._load_dispatch_status(root, dispatch["dispatch_id"])
        entry = _batch_entry(batch, dispatch["dispatch_id"])
        if (
            not entry
            or entry.get("state") != "approved"
            or status.get("state") != "approved"
        ):
            raise CoordinatorError(
                "QA runner requires an approved, unsent dispatch",
                remedy="approve the QA dispatch and run the QA runner before sending it to any agent",
            )
        _verify_access(ledger, repo, dispatch, ops)
        captured = _captured_report(ledger, dispatch)
        if dispatch["role"] != MUTATION_QA_ROLE:
            # Strict fails closed before the lease, by the policy the brief pinned (ADR 0024, 2a).
            hook_policy.check_strict_boundary(
                repo,
                hook_policy.dispatch_policy(dispatch),
                role="qa",
                boundary="qa run",
                batch=batch,
                candidate=str(dispatch.get("candidate_commit")),
                plan=dispatch.get("verification_plan"),
            )
        elif args.lease_seconds is None:
            # The phase has a lease of its own, never the one of the ordinary QA (ADR 0054, 5).
            lease_seconds = mutation_phase.operation_limits(
                read_snapshot(dispatch)["config"]
            ).lease_seconds
        if qa_lease.active(ledger) and args.lease_seconds is None:
            # The runtime lease is renewed by a heartbeat: its lifetime is the one the dispatch
            # pinned (lease_ttl_seconds), not the long lease of the file lane.
            lease_seconds = _lease_ttl(read_snapshot(dispatch)["config"])
        admission = acquire(
            ledger, dispatch["dispatch_id"], lease_seconds=lease_seconds
        )
        if admission["state"] == "queued":
            return {"dispatch_id": dispatch["dispatch_id"], **admission}
        lane = AcquiredLane(
            ledger,
            root,
            dispatch,
            Path(admission["queue_path"]),
            admission["lease"],
            ops,
        )
        attempt = _run_attempt(dispatch, status, captured)
        try:
            _mark_working(ledger, batch, entry, dispatch, attempt)
        except BaseException as exc:
            # The lock is still held here; release it first, then undo the lane and the state.
            held = exc
    if held is not None:
        lane.release_after_failure(held, "state-transition")
        raise held
    return _Admission(lane, captured, attempt, lease_seconds)


def pinned_config(dispatch: JsonObject) -> JsonObject:
    """The configuration a dispatch pinned, with the QA commands its approval bound."""
    config = cast(JsonObject, read_snapshot(dispatch)["config"])
    return {**config, **(pinned(dispatch) or {})}


def _run_gates(
    lane: AcquiredLane, repo: Path, attempt: int | None, lease_seconds: int
) -> GateRun:
    """Run the QA commands of the dispatch under its lease heartbeat; a failure undoes the lane.

    A gate runner error is an infrastructure ending of a container QA attempt; another failure
    records the domain it carries, if any."""
    dispatch = lane.dispatch

    def details(exc: BaseException) -> JsonObject | None:
        if attempt is None:
            return None
        if isinstance(exc, GateRunnerError):
            return {"attempt": attempt, "domain": "infrastructure"}
        # Only some failures carry a domain (a runtime refusal does), and no common type names it.
        return {"attempt": attempt, "domain": getattr(exc, "domain", None)}

    with lane.undo_on_failure(
        "gate-run",
        expected=GateRunnerError,
        translate=lambda exc: CoordinatorError(exc.message, remedy=exc.remedy),
        details=details,
    ):
        with qa_lease.heartbeat(lane.ledger, lane.lease, lease_seconds):
            # The first failed deterministic gate is sufficient evidence for a developer retry.  Do
            # not consume CI time and coordinator context collecting unrelated failures afterwards.
            policy: CleanRoomPolicy | RuntimeQaPolicy = (
                RuntimeQaPolicy(
                    repo, dispatch, attempt, lane.lease.get("fencing_token")
                )
                if attempt is not None
                else CleanRoomPolicy(repo, dispatch["candidate_commit"])
            )
            config = pinned_config(dispatch)
            preparation = _qa_preparation_commands(config)
            executables: dict[str, tuple[str, str]] = {}
            if isinstance(policy, RuntimeQaPolicy):
                # The brief pins a check of every bare gate executable after the preparation and
                # as a probe (``with_executable_checks``): a failed one names its executable.
                executables = {
                    executable_check(name): (name, command)
                    for name, command in gate_executables(
                        dispatch["verification_commands"]
                    )
                }
            context = evidence_context(repo, dispatch["candidate_commit"], dispatch)
            if preparation:
                staged = run_qa_stages(
                    preparation,
                    dispatch["verification_commands"],
                    policy,
                    environment_probes=_qa_preparation_commands(
                        config, "qa_environment_probes"
                    ),
                    project_file_checks=_qa_preparation_commands(
                        config, "qa_project_file_checks"
                    ),
                    evidence=context,
                )
                return GateRun(
                    policy,
                    staged,
                    staged.artifact,
                    staged.gate_checks,
                    staged.evidence,
                    executables,
                )
            gate = run_gate(
                dispatch["verification_commands"],
                policy,
                stop_on_failure=True,
                evidence=context,
            )
            return GateRun(
                policy, None, gate.artifact, gate.checks, gate.evidence, executables
            )


def persist_evidence(lane: AcquiredLane, gates: GateRun) -> PersistedEvidence:
    """Write the immutable QA evidence, then prove the stage record against it; a failure undoes
    the lane."""
    ledger = lane.ledger
    artifact_text = gates.artifact_text
    trailer = ""
    store = open_state_repository(ledger.root, ledger=ledger).is_runtime_store
    with lane.undo_on_failure(
        "artifact-persistence",
        translate=lambda _exc: CoordinatorError(
            "could not persist immutable QA evidence",
            remedy="resolve the underlying ledger error reported as its cause and run the QA runner again",
        ),
    ):
        # In the store epoch an artifact is written in a store unit of the command.
        with _lock(ledger) if store else nullcontext():
            if gates.bundle is not None:
                trailer = persist_stage_evidence(ledger, gates.bundle)
                artifact_text += trailer
            checksum = hashlib.sha256(artifact_text.encode("utf-8")).hexdigest()
            artifact = _artifact_path(ledger, checksum)
            _write_artifact(ledger, artifact, artifact_text)
    stages = gates.staged.record() if gates.staged is not None else None
    if stages is not None:
        with lane.undo_on_failure("stage-verification"):
            _verify_stages_against_artifact(
                stages,
                artifact,
                checksum,
                artifact_text if store else None,
            )
    return PersistedEvidence(artifact, checksum, trailer, stages)


def _unreported_failure(
    dispatch: JsonObject,
    attempt: int | None,
    domain: FailureDomain | None,
    unrecorded: bool,
    gates: GateRun,
    evidence: PersistedEvidence,
) -> CoordinatorError:
    """The error of a container QA attempt that ends without a report: the run is a new attempt
    after the QA environment is restored, and a missing gate executable is named."""
    cause = (
        f"a {domain} failure that no recorded QA stage carries"
        if unrecorded
        else f"a {domain} failure"
    )
    remedy = (
        f"restore the QA environment, then run qa run for {dispatch['dispatch_id']} "
        f"again: it is attempt {(attempt or 0) + 1} with a new operation id and spends no "
        "developer retry"
    )
    missing = _missing_executable(evidence.stages, gates.executables)
    if missing is not None:
        name, command = missing
        cause += (
            f": the QA image has no executable {name} on PATH, which the gate command "
            f"`{command}` needs"
        )
        remedy = (
            f"install {name} in the QA image (access_policy.operations.qa.container."
            "worker_image; for cargo, build it from .harness/container/Dockerfile.qa), "
            "rebuild it, repeat dispatch propose (the image id is pinned), then "
            + remedy
        )
    else:
        network = dispatch.get("runtime_access", {}).get("network", {})
        hosts = [str(host) for host in network.get("hosts", [])]
        host = _unreachable_host(evidence.stages, hosts)
        if host is not None:
            cause += (
                f": allowlisted host {host} was unreachable from the egress sidecar "
                "(network timeout)"
            )
            remedy = (
                "start harness-runtime with HTTPS_PROXY/HTTP_PROXY (and NO_PROXY) naming an "
                "upstream proxy reachable from containers, rebuild harness-proxy:local, repeat "
                "dispatch propose (the image id is pinned), then " + remedy
            )
    return CoordinatorError(
        f"QA attempt {attempt} of {dispatch['dispatch_id']} ended with {cause}; "
        f"its evidence is {evidence.artifact.name}",
        remedy=remedy,
    )


def _settle(
    lane: AcquiredLane,
    repo: Path,
    attempt: int | None,
    gates: GateRun,
    evidence: PersistedEvidence,
) -> JsonObject:
    """Accept the report of the run, or end a container QA attempt without one."""
    stages = evidence.stages
    domain = _container_domain(gates.policy, stages)
    # The runner and the report validator share one outcome rule: a run-level domain that no
    # recorded stage carries (a backstop timeout, for one) would be a report with a mismatched
    # outcome, so the run is a new attempt instead.
    unrecorded = (
        domain is not None
        and stages is not None
        and qa_report_outcome(stages) != "blocked"
    )
    if domain in NO_REPORT_DOMAINS or unrecorded:
        failure = _unreported_failure(
            lane.dispatch, attempt, domain, unrecorded, gates, evidence
        )
        lane.recover(
            failure,
            "gate-run",
            {
                "attempt": attempt,
                "domain": str(domain),
                "artifact": evidence.artifact.name,
                "sha256": evidence.checksum,
                "stage_evidence": evidence.trailer.strip() or None,
            },
        )
        # A signal stopped the run: its partial evidence is recorded, then the signal goes on.
        interrupted = (
            gates.policy.interrupted
            if isinstance(gates.policy, RuntimeQaPolicy)
            else None
        )
        raise interrupted if interrupted is not None else failure

    def build_report() -> JsonObject:
        report = _qa_report(
            lane.dispatch, gates.checks, evidence.artifact, evidence.checksum, stages
        )
        if domain is not None:
            _blocked_by(report, domain)
        if stages is not None:
            report["outcome"] = qa_report_outcome(stages)
        return report

    return lane.accept_and_release(repo, build_report, evidence.checksum)


def run(args: argparse.Namespace, ops: QaWorkflowOps) -> JsonObject:
    repo = ops._repo(args)
    root = _state_root(args, repo)
    lease_seconds = _require_lease_seconds(
        args.lease_seconds
        if args.lease_seconds is not None
        else _execution_policy(ops._config(repo))["qa_lease_seconds"],
    )
    ledger = LifecycleLedger(root)
    reap_dead_owner(ledger, root, ops)
    admitted = _admit(args, ops, ledger, root, repo, lease_seconds)
    if not isinstance(admitted, _Admission):
        return admitted
    lane, captured = admitted.lane, admitted.captured
    if captured is not None:
        accepted = cast(JsonObject, captured["acceptance"])
        return lane.accept_and_release(
            repo,
            lambda: cast(JsonObject, captured["input"]),
            str(accepted["sha256"]),
        )
    if lane.dispatch["role"] == MUTATION_QA_ROLE:
        from . import mutation_lane

        return mutation_lane.run(lane, repo, admitted.lease_seconds)
    gates = _run_gates(lane, repo, admitted.attempt, admitted.lease_seconds)
    evidence = persist_evidence(lane, gates)
    return _settle(lane, repo, admitted.attempt, gates, evidence)


def status(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with read_state(ledger, repo):
        queue, lease = _queue_entries(ledger), _lease(ledger)
        stale = _lease_expired(lease) if lease else False
        return {
            "lease": lease,
            "lease_stale": stale,
            # The owner of an expired lease missed its heartbeat. In the store epoch the runtime
            # keeps such a lease while its owner may live, and reaps only a dead owner's lease.
            "stale_heartbeat": stale,
            "queue": [entry for _, entry in queue],
        }


def _recover_cleared_owner(
    ledger: LifecycleLedger,
    root: Path,
    lease: JsonObject,
    ops: QaWorkflowOps,
    *,
    approval: JsonObject | None,
    reason: str,
    verdict: str | None = None,
) -> str | None:
    """The recovery of the owner of a cleared lease: a ``qa-lane/recoveries`` record, its queue
    entry removed and its QA dispatch, if the run left it working, back to ``approved``. Returns
    the restored state. Caller holds the lock."""
    running = _running_dispatch(root, ledger, _owner(lease), ops)
    restored = "approved" if running else None
    recovery: JsonObject = {
        "cleared_dispatch_id": _owner(lease)[1],
        "lease": lease,
        "approval": approval,
        "reason": reason,
        "cleared_at": _now(),
        "restored_dispatch_state": restored,
    }
    if verdict is not None:
        recovery["verdict"] = verdict
    _write_immutable(
        ledger,
        _records_root(ledger) / "qa-lane" / "recoveries" / f"{uuid.uuid4()}.json",
        recovery,
    )
    owner = next(
        (
            (path, entry)
            for path, entry in _queue_entries(ledger)
            if _owner(entry) == _owner(lease)
        ),
        None,
    )
    if owner is not None:
        _delete_record(ledger, owner[0], reason="clear stale QA lease queue entry")
    if running:
        if (
            container_brief(running)
            and open_state_repository(
                ledger.root, ledger=ledger
            ).capabilities.supports_container_executor
        ):
            # The owner's container QA run may still run in the runtime: it ends before the
            # dispatch is approved again, so the next run is the next attempt.
            attempt = ops._load_dispatch_status(root, running["dispatch_id"]).get(
                "attempt"
            )
            repo = root.parents[len(STATE_REL.parts) - 1]
            RuntimeQaPolicy(repo, running, int(cast(int, attempt or 1)), None).stop()
        _restore_approved(ledger, root, running, ops)
    return restored


def reap_dead_owner(ledger: LifecycleLedger, root: Path, ops: QaWorkflowOps) -> None:
    """In the store epoch, before an admission: reap an expired lease whose owner the runtime
    proves dead, with the recovery of ``qa clear-stale-lease`` and no ``--force``. A live owner
    keeps its lease: the command ends with ``[lease_held]`` and ``stale_heartbeat``."""

    def recover(lease: JsonObject) -> None:
        _recover_cleared_owner(
            ledger,
            root,
            lease,
            ops,
            approval=None,
            reason="the runtime reaped the expired QA lease of a dead owner",
            verdict="owner-dead",
        )

    qa_lease.reap_expired(ledger, _lock, _lease, recover)


def clear_lease(
    ledger: LifecycleLedger,
    root: Path,
    ops: QaWorkflowOps,
    *,
    approval: JsonObject,
    reason: str,
) -> str | None:
    """In the store epoch: clear the lease whatever its verdict, behind a human approval (the
    ``--force`` of ``ledger release-lock``), with the recovery of ``qa clear-stale-lease``.
    Returns the restored dispatch state."""
    with _lock(ledger):
        lease = _lease(ledger)
        if lease is None:
            return None
        qa_lease.clear(ledger, lease, approval=approval, reason=reason)
        return _recover_cleared_owner(
            ledger, root, lease, ops, approval=approval, reason=reason
        )


def clear_stale_lease(args: argparse.Namespace, ops: QaWorkflowOps) -> JsonObject:
    repo = ops._repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _lock(ledger):
        lease = _lease(ledger)
        if lease is None:
            raise CoordinatorError(
                "there is no QA lease to clear",
                remedy="run 'qa status' to confirm the lane holds no lease; there is nothing to clear",
            )
        if not _lease_expired(lease):
            raise CoordinatorError(
                "a live QA lease cannot be force-unlocked",
                remedy="wait until the lease expires (see 'qa status'), then run 'qa clear-stale-lease' again",
            )
        expected = {
            "host": args.expected_host,
            "pid": args.expected_pid,
            "expires_at": args.expected_expiry,
        }
        if any(lease[field] != value for field, value in expected.items()):
            raise CoordinatorError(
                "QA lease changed; coordinator must validate the current owner again",
                remedy="run 'qa status' and pass the current lease's host, pid and expiry as --expected-host, --expected-pid and --expected-expiry",
            )
        approval = ops._approval(args)
        if qa_lease.active(ledger):
            qa_lease.clear(ledger, lease, approval=approval, reason=args.reason.strip())
        else:
            _delete_record(ledger, _lane_path(ledger), reason="clear stale QA lease")
        restored = _recover_cleared_owner(
            ledger, root, lease, ops, approval=approval, reason=args.reason.strip()
        )
    return {
        "state": "cleared",
        **_owner_document(*_owner(lease)),
        "restored_dispatch_state": restored,
    }
