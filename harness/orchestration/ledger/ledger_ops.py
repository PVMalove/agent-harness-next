"""Coordinator-facing access to the lifecycle ledger.

Two jobs, and nothing else: resolve where a request's state lives, and load or write a typed
record.  Every call translates `LedgerError` into `CoordinatorError` here, so no caller above this
layer can leak a ledger error into the CLI boundary, which only catches the coordinator's own.
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, cast

from harness.orchestration.core import state_view
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    RecordCorruptError as RecordCorruptError,
    RecordNotFoundError as RecordNotFoundError,
    _safe_id,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    CheckpointRecord,
    ContextPackageRecord,
    DispatchRecord,
    DispatchStatusRecord,
    LedgerError,
    LedgerRecordVO,
    LifecycleLedger,
    PlanRecord,
    RiskAssessmentRecord,
)
from harness.orchestration.ledger.lifecycle import (
    STORE_LEDGER_VERSION as STORE_LEDGER_VERSION,
)
from harness.orchestration.ledger.repository import (
    FileStateRepository as FileStateRepository,
    RuntimeStateRepository as RuntimeStateRepository,
    StateRepository as StateRepository,
    StorageCapabilities as StorageCapabilities,
    UnitOfWork as UnitOfWork,
    open_state_repository as open_state_repository,
    read_state_record as read_state_record,
)


if TYPE_CHECKING:
    from harness.orchestration.runtime_client import RuntimeClient, RuntimeReply


class LedgerBusyError(CoordinatorError):
    """Another coordinator operation holds the ledger lock."""


class SandboxDeniedError(CoordinatorError):
    """The environment forbids writing the ledger; classify as infrastructure, not the task."""


@contextmanager
def _ledger_errors() -> Iterator[None]:
    """Translate a ``LedgerError`` raised inside the block into ``CoordinatorError``."""
    try:
        yield
    except LedgerError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


def _write_exclusive(ledger: LifecycleLedger, path: Path, value: JsonObject) -> None:
    with _ledger_errors():
        ledger.write_immutable(path, value)


def _write_text_exclusive(ledger: LifecycleLedger, path: Path, value: str) -> None:
    with _ledger_errors():
        ledger.write_artifact(path, value)


def _write_record(ledger: LifecycleLedger, record: LedgerRecordVO) -> None:
    with _ledger_errors():
        ledger.write_record(record)


def _replace_record(
    ledger: LifecycleLedger,
    record: LedgerRecordVO,
    *,
    decision: JsonObject | None = None,
) -> None:
    with _ledger_errors():
        ledger.replace_record(record, decision=decision)


def _state_root(args: argparse.Namespace, repo: Path) -> Path:
    supplied = getattr(args, "state_dir", None)
    return (Path(supplied).resolve() if supplied else repo / STATE_REL).resolve()


def _records_root(root: Path) -> Path:
    with _ledger_errors():
        return LifecycleLedger(root).records_root()


@contextmanager
def _ledger_lock(ledger: LifecycleLedger) -> Iterator[None]:
    """Acquire the repository's transactional ``UnitOfWork`` (store unit or exclusive file lock)."""
    with open_state_repository(ledger.root, ledger=ledger).unit_of_work():
        yield


# How long a read waits for the runtime to answer before it is `runtime_unavailable`.
READ_TIMEOUT_SECONDS = 30.0
# The same for a write; the runtime itself gives up on a locked store after 5 seconds.
WRITE_TIMEOUT_SECONDS = 30.0


class _LazyClient:
    """The runtime client of a repository, made at the first request: a command that never
    reaches the runtime (a refusal of its arguments, a ``ledger`` command of the file epoch) does
    not need the address of the runtime to be resolvable."""

    def __init__(self, repo: Path, *, keep: bool = False) -> None:
        """``keep`` holds one connection, and its ``hello``, from the first request until
        ``release``: the reads of one snapshot need no new connection each."""
        self._repo = repo
        self._keep = keep
        self._client: RuntimeClient | None = None

    def release(self) -> None:
        """Close the kept connection; the next request opens a new one."""
        client, self._client = self._client, None
        if client is not None and self._keep:
            client.__exit__(None, None, None)

    def call(
        self,
        operation: str,
        *,
        operation_id: str,
        payload: JsonObject | None = None,
        expected_revision: int | None = None,
        batch_id: str | None = None,
        timeout_seconds: float,
        requires_minor: int = 0,
    ) -> RuntimeReply:
        if self._client is None:
            from harness.orchestration.runtime_client import RuntimeClient

            self._client = RuntimeClient(self._repo)
            if self._keep:
                self._client.__enter__()
        return self._client.call(
            operation,
            operation_id=operation_id,
            payload=payload,
            expected_revision=expected_revision,
            batch_id=batch_id,
            timeout_seconds=timeout_seconds,
            requires_minor=requires_minor,
        )


def _runtime_commit(repo: Path) -> state_view.Commit:
    """``state.write`` through ``runtime_client``.

    The ``operation_id`` follows ADR 0021, section 4: ``sha256(batch_id, expected_revision,
    operation, payload_digest)``. A repeat of the same request, such as one whose answer was
    lost, gets the same key and the stored result. A command that runs again after it was killed
    builds its payload from the clock again, so it gets another key, and the revision check
    answers ``revision_conflict`` instead of a stored result."""
    from harness.orchestration.operational_guards import _digest
    from harness.orchestration.runtime_client import RuntimeClientError

    client = _LazyClient(repo)

    def commit(
        batch_id: str | None,
        expected_revision: int | None,
        mutations: list[JsonObject],
        /,
        *,
        guard: state_view.Guard | None = None,
        answer: list[JsonObject] | None = None,
    ) -> dict[str, int]:
        payload: JsonObject = {"mutations": mutations}
        if guard is not None and guard.expected is not None:
            payload["expected_generation_revision"] = guard.expected
        try:
            reply = client.call(
                "state.write",
                operation_id=_digest(
                    [batch_id, expected_revision, "state.write", _digest(payload)]
                ),
                payload=payload,
                expected_revision=expected_revision,
                batch_id=batch_id,
                timeout_seconds=WRITE_TIMEOUT_SECONDS,
            )
        except RuntimeClientError as exc:
            if exc.code == "store_busy":
                raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
            raise
        if answer is not None:
            answer.append(reply.result)
        generation = reply.result.get("generation_revision")
        if guard is not None and isinstance(generation, int):
            # The next request of the unit expects the generation this one left.
            guard.expected = generation
        revisions = reply.result.get("revisions")
        return {
            path: revision
            for path, revision in (revisions if isinstance(revisions, dict) else {}).items()
            if isinstance(revision, int)
        }

    return commit


@contextmanager
def _store_unit(ledger: LifecycleLedger) -> Iterator[None]:
    """The store unit of one command: reads from the view, writes staged until a clean exit."""
    view = state_view.current_view()
    if view is not None and view.root != ledger.root:
        view = None
    if view is not None and view.unit is not None:
        yield
        return
    repo = ledger.repository()
    owned = view is None
    if view is None:
        view = state_view.StateView(ledger.root, _runtime_fetch(repo))
    else:
        # The view of the whole command (``command_state``) answered the reads before this
        # block. Each block starts on a fresh snapshot, as a ``read_state`` does.
        view.refresh()
    unit = view.begin_unit(_runtime_commit(repo))
    with state_view.bind(view) if owned else nullcontext():
        try:
            yield
        except BaseException:
            unit.abort()
            raise
        unit.flush()


def persist_writes(ledger: LifecycleLedger) -> None:
    """Keep what the running ``_ledger_lock`` block wrote when the block raises next.

    In the file epoch the writes are on disk already and this does nothing. In the store epoch a
    block that raises sends nothing, so a refusal that must leave its evidence behind (the
    attempt record of a QA access refusal, the attention flag of a refused dispatch) calls this
    right before it raises."""
    unit = state_view.current_unit()
    if unit is not None and unit.view.root == ledger.root:
        unit.persist()


# The collections a view reads by pages (ADR 0049): the ``audit`` grows with every write of the
# store and outgrows one frame in a long history. ``startup.validate`` and
# ``recovery_events.validate_events`` read it whole through ``state_view.glob``.
_PAGED_COLLECTIONS = frozenset({"audit"})


class _SnapshotRead:
    """``state.read`` through ``runtime_client``, from one read snapshot of the store.

    The first read opens the snapshot (``"snapshot": "open"``) and the later reads name it, so the
    reads of one view see the store as it was at its first read, while other commands commit
    (ADR 0020, section 3). ``close`` ends it; the view closes it at a refresh, after its unit
    commits and when it is unbound. A busy store and a snapshot the runtime no longer holds read
    as a busy ledger; the command repeats on a new snapshot. The reads of a snapshot share one
    runtime connection, which ``close`` closes with the snapshot."""

    def __init__(self, repo: Path) -> None:
        self._client = _LazyClient(repo, keep=True)
        self._snapshot: str | None = None
        self._generation: int | None = None

    @property
    def generation_revision(self) -> int | None:
        return self._generation

    def __call__(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
        /,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        from harness.orchestration.runtime_client import (
            FILTER_PROTOCOL_MINOR,
            RuntimeClientError,
            read_state,
            read_state_pages,
        )

        payload: JsonObject = {
            "collections": list(collections),
            "paths": list(paths),
            "snapshot": self._snapshot or "open",
        }
        if filter_ is not None:
            payload["filter"] = filter_.payload()
        paged = (
            filter_ is None
            and not paths
            and bool(collections)
            and _PAGED_COLLECTIONS.issuperset(collections)
        )
        try:
            if paged:
                read = read_state_pages(
                    self._client,
                    payload,
                    operation_id=f"state.read-{uuid.uuid4().hex}",
                    timeout_seconds=READ_TIMEOUT_SECONDS,
                )
            else:
                read = read_state(
                    self._client,
                    payload,
                    operation_id=f"state.read-{uuid.uuid4().hex}",
                    timeout_seconds=READ_TIMEOUT_SECONDS,
                    requires_minor=FILTER_PROTOCOL_MINOR if filter_ is not None else 0,
                )
        except RuntimeClientError as exc:
            if exc.facts.get("reason") in {"snapshot_expired", "snapshot_limit"}:
                self._snapshot, self._generation = None, None
            if exc.code in {"store_busy", "revision_conflict"}:
                raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
            if exc.facts.get("reason") == "answer_too_large":
                raise state_view.AnswerTooLarge(exc.message) from exc
            raise
        if self._snapshot is None and read.snapshot is not None:
            self._snapshot = read.snapshot
            self._generation = read.generation_revision
        return (
            cast(dict[str, JsonObject], read.records),
            read.revision,
            {
                path: revision
                for path, revision in read.revisions.items()
                if isinstance(revision, int)
            },
        )

    def close(self) -> None:
        snapshot, self._snapshot, self._generation = self._snapshot, None, None
        if snapshot is None:
            self._client.release()
            return
        from harness.orchestration.runtime_client import RuntimeClientError

        try:
            self._client.call(
                "state.read",
                operation_id=f"state.read-{uuid.uuid4().hex}",
                payload={"snapshot": snapshot, "close": True},
                timeout_seconds=READ_TIMEOUT_SECONDS,
            )
        except RuntimeClientError:
            # An expired snapshot is closed already, and the runtime ends an idle one itself.
            pass
        finally:
            self._client.release()


def _runtime_fetch(repo: Path) -> state_view.SnapshotFetch:
    """``state.read`` through ``runtime_client`` from one snapshot; a busy store, or a snapshot
    the runtime no longer holds, reads as a busy ledger."""
    return _SnapshotRead(repo)


@contextmanager
def repo_state(repo: Path, state_root: Path | None = None) -> Iterator[None]:
    """Bind one read view for ``repo`` through its ``StateRepository``."""
    resolved_repo = repo.resolve()
    root = (
        state_root.resolve()
        if state_root is not None
        else (resolved_repo / STATE_REL).resolve()
    )
    with open_state_repository(root).command_scope(resolved_repo):
        yield


@contextmanager
def command_state(args: argparse.Namespace) -> Iterator[None]:
    """The view of the runtime store for one command, when the store is the authority."""
    repo = Path(getattr(args, "repo", ".")).resolve()
    root = _state_root(args, repo)
    with repo_state(repo, root):
        yield


@contextmanager
def read_state(ledger: LifecycleLedger, repo: Path) -> Iterator[None]:
    """Read operational state for one command through ``StateRepository.read_scope``."""
    with open_state_repository(ledger.root, ledger=ledger).read_scope(repo):
        yield


def _read_store_record(root: Path, relative: str) -> tuple[JsonObject | None, int | None]:
    """Read one runtime-store record with its row revision through ``StateRepository``."""
    return open_state_repository(root).read_store_record(relative)


def load_batch_record(root: Path, batch_id: str) -> BatchRecord:
    """Load a validated typed ``BatchRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return BatchRecord.from_dict(
            open_state_repository(root).read_record(
                f"{BatchRecord.directory}/{_safe_id(batch_id, 'batch')}.json",
                "batch record",
            )
        )


def load_plan_record(root: Path, batch_id: str) -> PlanRecord:
    """Load a validated typed ``PlanRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return PlanRecord.from_dict(
            open_state_repository(root).read_record(
                f"{PlanRecord.directory}/{_safe_id(batch_id, 'batch')}.json",
                "immutable batch plan",
            )
        )


def load_dispatch_record(root: Path, dispatch_id: str) -> DispatchRecord:
    """Load a validated typed ``DispatchRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return DispatchRecord.from_dict(
            open_state_repository(root).read_record(
                f"{DispatchRecord.directory}/{_safe_id(dispatch_id, 'dispatch')}.json",
                "dispatch record",
            )
        )


def load_dispatch_status_record(root: Path, dispatch_id: str) -> DispatchStatusRecord:
    """Load a validated typed ``DispatchStatusRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return DispatchStatusRecord.from_dict(
            open_state_repository(root).read_record(
                f"{DispatchStatusRecord.directory}/{_safe_id(dispatch_id, 'dispatch')}.json",
                "dispatch status",
            )
        )


def load_risk_record(root: Path, risk_id: str) -> RiskAssessmentRecord:
    """Load a typed ``RiskAssessmentRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return RiskAssessmentRecord.from_dict(
            open_state_repository(root).read_record(
                f"{RiskAssessmentRecord.directory}/{_safe_id(risk_id, 'risk assessment')}.json",
                "risk assessment",
            )
        )


def load_checkpoint_record(root: Path, checkpoint_id: str) -> CheckpointRecord:
    """Load a typed ``CheckpointRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return CheckpointRecord.from_dict(
            open_state_repository(root).read_record(
                f"{CheckpointRecord.directory}/{_safe_id(checkpoint_id, 'checkpoint')}.json",
                "checkpoint",
            )
        )


def load_context_package_record(root: Path, package_id: str) -> ContextPackageRecord:
    """Load a typed ``ContextPackageRecord`` from ``StateRepository``."""
    with _ledger_errors():
        return ContextPackageRecord.from_dict(
            open_state_repository(root).read_record(
                f"{ContextPackageRecord.directory}/{_safe_id(package_id, 'context package')}.json",
                "context package",
            )
        )


def _load_batch(root: Path, batch_id: str) -> JsonObject:
    return load_batch_record(root, batch_id).to_dict()


def _load_dispatch(root: Path, dispatch_id: str) -> JsonObject:
    return load_dispatch_record(root, dispatch_id).to_dict()


def _load_dispatch_status(root: Path, dispatch_id: str) -> JsonObject:
    return load_dispatch_status_record(root, dispatch_id).to_dict()


def _load_risk(root: Path, risk_id: str) -> JsonObject:
    return load_risk_record(root, risk_id).to_dict()


def _load_checkpoint(root: Path, checkpoint_id: str) -> JsonObject:
    return load_checkpoint_record(root, checkpoint_id).to_dict()


def _load_context_package(root: Path, package_id: str) -> JsonObject:
    return load_context_package_record(root, package_id).to_dict()
