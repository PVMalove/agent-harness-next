"""Coordinator-facing access to the lifecycle ledger.

Two jobs, and nothing else: resolve where a request's state lives, and load or write a typed
record.  Every call translates `LedgerError` into `CoordinatorError` here, so no caller above this
layer can leak a ledger error into the CLI boundary, which only catches the coordinator's own.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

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
from harness.orchestration.ledger.runtime_unit import (
    READ_TIMEOUT_SECONDS as READ_TIMEOUT_SECONDS,
    WRITE_TIMEOUT_SECONDS as WRITE_TIMEOUT_SECONDS,
    LedgerBusyError as LedgerBusyError,
    SandboxDeniedError as SandboxDeniedError,
    _LazyClient as _LazyClient,
    _SnapshotRead as _SnapshotRead,
    _runtime_commit as _runtime_commit,
    _runtime_fetch as _runtime_fetch,
    _store_unit as _store_unit,
    persist_writes as persist_writes,
)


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


def _read_store_record(
    root: Path, relative: str
) -> tuple[JsonObject | None, int | None]:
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
