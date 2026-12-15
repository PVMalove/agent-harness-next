"""Unified ``StateRepository`` / ``UnitOfWork`` port hiding runtime-store vs file-ledger storage.

Every business-logic caller in orchestration, health, cleanup, and console obtains a
``StateRepository`` through ``open_state_repository(root)`` instead of branching on
``store_is_authority()`` or relying on ambient ``ContextVar`` path interception in ``_read_object``.
"""

from __future__ import annotations

import copy
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from harness.json_types import JsonObject
from harness.orchestration.core import state_view
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.core.utils import (
    CoordinatorError,
    RecordCorruptError,
    RecordNotFoundError,
    _read_object,
)
from harness.orchestration.ledger.lifecycle import (
    LedgerError,
    LifecycleLedger,
    store_is_authority,
)

if TYPE_CHECKING:
    from harness.orchestration.runtime_client import RuntimeClient, StateRead


@dataclass(frozen=True)
class StorageCapabilities:
    """Explicit feature capabilities of a ``StateRepository`` implementation."""

    runtime_backed: bool
    supports_holds: bool
    supports_batch_deletion: bool
    supports_container_executor: bool
    supports_runtime_supervision: bool
    supports_recovery_store: bool
    supports_qa_evidence_verdicts: bool
    supports_file_ledger_admin: bool
    exports_worker_briefs: bool
    keeps_qa_log_in_runtime: bool
    uses_runtime_qa_lease: bool
    uses_runtime_worktree_ops: bool


RUNTIME_CAPABILITIES = StorageCapabilities(
    runtime_backed=True,
    supports_holds=True,
    supports_batch_deletion=True,
    supports_container_executor=True,
    supports_runtime_supervision=True,
    supports_recovery_store=True,
    supports_qa_evidence_verdicts=True,
    supports_file_ledger_admin=False,
    exports_worker_briefs=True,
    keeps_qa_log_in_runtime=True,
    uses_runtime_qa_lease=True,
    uses_runtime_worktree_ops=True,
)

FILE_CAPABILITIES = StorageCapabilities(
    runtime_backed=False,
    supports_holds=False,
    supports_batch_deletion=False,
    supports_container_executor=False,
    supports_runtime_supervision=False,
    supports_recovery_store=False,
    supports_qa_evidence_verdicts=False,
    supports_file_ledger_admin=True,
    exports_worker_briefs=False,
    keeps_qa_log_in_runtime=False,
    uses_runtime_qa_lease=False,
    uses_runtime_worktree_ops=False,
)


class _StateReaderFn(Protocol):
    def __call__(
        self,
        client: RuntimeClient,
        payload: JsonObject,
        *,
        operation_id: str,
        timeout_seconds: float,
    ) -> StateRead: ...


class UnitOfWork(Protocol):
    """Transactional write boundary over a ``StateRepository``."""

    def __enter__(self) -> None: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> bool | None: ...


class StateRepository(ABC):
    """Port unifying runtime-store and legacy file-ledger access."""

    capabilities: StorageCapabilities

    def __init__(self, root: Path, *, ledger: LifecycleLedger | None = None) -> None:
        self.root = root.resolve()
        self.ledger = ledger if ledger is not None else LifecycleLedger(self.root)

    @property
    def is_runtime_store(self) -> bool:
        return self.capabilities.runtime_backed

    def require_runtime(self, message: str, *, remedy: str) -> None:
        """Raise ``CoordinatorError`` when this backend does not support runtime-store features."""
        if not self.capabilities.runtime_backed:
            raise CoordinatorError(message, remedy=remedy)

    def refuse_in_runtime(self, command: str, *, remedy: str) -> None:
        """Raise ``CoordinatorError`` when a file-ledger admin command targets a runtime store."""
        if not self.capabilities.supports_file_ledger_admin:
            raise CoordinatorError(
                f"`ledger {command}` does not run in the runtime-store epoch",
                remedy=remedy,
            )

    @abstractmethod
    def read_record(self, relative: str, label: str = "record") -> JsonObject:
        """Read one JSON record by path relative to the records root.

        Raises ``RecordNotFoundError`` when missing and ``RecordCorruptError`` when invalid JSON.
        """

    def read_path(self, path: Path, label: str = "record") -> JsonObject:
        """Read one JSON record identified by a ``Path`` under this repository's records root."""
        view = state_view.current_view()
        if view is not None and view.root == self.root:
            rel = view.relative(path)
            if rel is not None:
                return self._read_from_view(view, rel, label)
        try:
            records_root = self.ledger.records_root()
        except LedgerError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        if path.is_relative_to(records_root):
            rel = path.relative_to(records_root).as_posix()
            return self.read_record(rel, label)
        return _read_object(path, label)

    def _read_from_view(
        self, view: state_view.StateView, relative: str, label: str
    ) -> JsonObject:
        record = view.read(relative)
        if record is None:
            raise RecordNotFoundError(
                f"{label} is not valid JSON",
                remedy=f"fix the JSON syntax in {label}",
            )
        if not isinstance(record, dict):
            raise RecordCorruptError(
                f"{label} must be a JSON object",
                remedy=f"set {label} to a JSON object",
            )
        return copy.deepcopy(record)

    @abstractmethod
    def read_store_record(self, relative: str) -> tuple[JsonObject | None, int | None]:
        """Read one runtime-store record with its row revision (store epoch only)."""

    @abstractmethod
    def read_scope(self, repo: Path) -> AbstractContextManager[None]:
        """Bind a consistent read snapshot (or file-ledger read lock) for one command."""

    @abstractmethod
    def health_read_scope(self, repo: Path) -> AbstractContextManager[None]:
        """Read-only lock-free scope for ``harness health`` checks."""

    @abstractmethod
    def command_scope(self, repo: Path) -> AbstractContextManager[None]:
        """Top-level command read scope (runtime snapshot or no-op on file ledger)."""

    @abstractmethod
    def unit_of_work(self) -> AbstractContextManager[None]:
        """Transactional write scope (runtime ``StoreUnit`` or exclusive file lock)."""

    @abstractmethod
    def read_named_records(
        self,
        repo: Path,
        paths: Sequence[str],
        *,
        operation_prefix: str,
        unavailable_error: str,
        timeout_seconds: float,
        client_factory: Callable[[Path], RuntimeClient] | None = None,
        state_reader: _StateReaderFn | None = None,
    ) -> dict[str, JsonObject]:
        """Read specific named records (console backend infrastructure)."""

    @abstractmethod
    def observe_execution(
        self,
        repo: Path,
        dispatch_id: str,
        *,
        timeout_seconds: float,
    ) -> JsonObject | None:
        """Observe live supervised execution metadata, or ``None`` when unsupported/unavailable."""

    @abstractmethod
    def remove_worktree(self, checkout: Path, path: Path) -> bool:
        """Remove a managed worktree via runtime RPC; returns ``False`` to fall back to local git."""


class RuntimeStateRepository(StateRepository):
    """Runtime-store backed ``StateRepository`` (ADR 0020)."""

    capabilities = RUNTIME_CAPABILITIES

    def read_record(self, relative: str, label: str = "record") -> JsonObject:
        view = state_view.current_view()
        if view is not None and view.root == self.root:
            return self._read_from_view(view, relative, label)
        raise RecordNotFoundError(
            f"{label} is not valid JSON",
            remedy=f"read {relative} inside a bound runtime read_state or _ledger_lock block",
        )

    def read_store_record(self, relative: str) -> tuple[JsonObject | None, int | None]:
        view = state_view.current_view()
        if view is None or view.root != self.root:
            raise CoordinatorError(
                f"{relative} is read only from the runtime store of the running command",
                remedy="read it inside the command's read_state or _ledger_lock block of the "
                "runtime-store epoch",
            )
        record = view.read(relative)
        return (
            None if record is None else dict(record),
            None if record is None else view.revisions.get(relative),
        )

    @contextmanager
    def read_scope(self, repo: Path) -> Iterator[None]:
        from harness.orchestration.ledger.ledger_ops import _runtime_fetch

        if self.root != (repo / STATE_REL).resolve():
            raise CoordinatorError(
                "the runtime store serves only the state directory of its own repository",
                remedy="repeat the command without --state-dir",
            )
        view = state_view.current_view()
        if view is not None and view.root == self.root:
            if view.unit is None:
                view.refresh()
            yield
            return
        with state_view.bind(state_view.StateView(self.root, _runtime_fetch(repo))):
            yield

    def health_read_scope(self, repo: Path) -> AbstractContextManager[None]:
        return self.read_scope(repo)

    @contextmanager
    def command_scope(self, repo: Path) -> Iterator[None]:
        from harness.orchestration.ledger.ledger_ops import _runtime_fetch

        resolved_repo = repo.resolve()
        if (
            state_view.current_view() is not None
            or self.root != (resolved_repo / STATE_REL).resolve()
        ):
            yield
            return
        with state_view.bind(
            state_view.StateView(self.root, _runtime_fetch(resolved_repo))
        ):
            yield

    @contextmanager
    def unit_of_work(self) -> Iterator[None]:
        from harness.orchestration.ledger.ledger_ops import (
            LedgerBusyError,
            SandboxDeniedError,
            _store_unit,
        )
        from harness.orchestration.ledger.lifecycle import (
            LedgerLockBusy,
            LedgerSandboxDenied,
        )

        try:
            with _store_unit(self.ledger):
                yield
        except LedgerLockBusy as exc:
            raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
        except LedgerSandboxDenied as exc:
            raise SandboxDeniedError(exc.message, remedy=exc.remedy) from exc
        except LedgerError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc

    def read_named_records(
        self,
        repo: Path,
        paths: Sequence[str],
        *,
        operation_prefix: str,
        unavailable_error: str,
        timeout_seconds: float,
        client_factory: Callable[[Path], RuntimeClient] | None = None,
        state_reader: _StateReaderFn | None = None,
    ) -> dict[str, JsonObject]:
        from harness.orchestration.runtime_client import (
            RuntimeClient,
            RuntimeClientError,
            read_state,
        )

        factory = client_factory or RuntimeClient
        reader = state_reader or read_state
        try:
            raw = reader(
                factory(repo),
                {"collections": [], "paths": list(paths)},
                operation_id=f"{operation_prefix}-{uuid.uuid4().hex}",
                timeout_seconds=timeout_seconds,
            ).records
        except RuntimeClientError as exc:
            raise RuntimeError(unavailable_error) from exc
        return {
            path: dict(record)
            for path, record in raw.items()
            if isinstance(record, Mapping)
        }

    def observe_execution(
        self,
        repo: Path,
        dispatch_id: str,
        *,
        timeout_seconds: float,
    ) -> JsonObject | None:
        from harness.orchestration.runtime_client import (
            RuntimeClient,
            RuntimeClientError,
        )

        try:
            reply = RuntimeClient(repo).call(
                "execution.observe",
                operation_id=f"console.execution-{uuid.uuid4().hex}",
                payload={"dispatch_id": dispatch_id},
                timeout_seconds=timeout_seconds,
            )
        except RuntimeClientError:
            return None
        record = reply.result.get("execution")
        return dict(record) if isinstance(record, Mapping) else None

    def remove_worktree(self, checkout: Path, path: Path) -> bool:
        from harness.orchestration.runtime_client import (
            RuntimeClient,
            RuntimeClientError,
        )

        try:
            RuntimeClient(checkout).call(
                "worktree.remove",
                operation_id=f"cleanup.worktree-remove-{uuid.uuid4().hex}",
                payload={"path": str(path)},
            )
            return True
        except RuntimeClientError as exc:
            if exc.code not in {"unknown_operation", "protocol_unsupported"}:
                raise
            return False


class FileStateRepository(StateRepository):
    """Legacy file-ledger backed ``StateRepository``."""

    capabilities = FILE_CAPABILITIES

    def read_record(self, relative: str, label: str = "record") -> JsonObject:
        try:
            records_root = self.ledger.records_root()
        except LedgerError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        return _read_object(records_root / relative, label)

    def read_store_record(self, relative: str) -> tuple[JsonObject | None, int | None]:
        raise CoordinatorError(
            f"{relative} is read only from the runtime store of the running command",
            remedy="read it inside the command's read_state or _ledger_lock block of the "
            "runtime-store epoch",
        )

    @contextmanager
    def read_scope(self, repo: Path) -> Iterator[None]:
        del repo
        with self.unit_of_work():
            yield

    def health_read_scope(self, repo: Path) -> AbstractContextManager[None]:
        del repo
        return nullcontext()

    @contextmanager
    def command_scope(self, repo: Path) -> Iterator[None]:
        del repo
        yield

    @contextmanager
    def unit_of_work(self) -> Iterator[None]:
        from harness.orchestration.ledger.ledger_ops import (
            LedgerBusyError,
            SandboxDeniedError,
            _store_unit,
        )
        from harness.orchestration.ledger.lifecycle import (
            LedgerLockBusy,
            LedgerSandboxDenied,
        )

        try:
            with self.ledger.lock():
                if not store_is_authority(self.root):
                    yield
                    return
            # The migration finished between epoch detection and the file lock: continue on store.
            with _store_unit(self.ledger):
                yield
        except LedgerLockBusy as exc:
            raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
        except LedgerSandboxDenied as exc:
            raise SandboxDeniedError(exc.message, remedy=exc.remedy) from exc
        except LedgerError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc

    def read_named_records(
        self,
        repo: Path,
        paths: Sequence[str],
        *,
        operation_prefix: str,
        unavailable_error: str,
        timeout_seconds: float,
        client_factory: Callable[[Path], RuntimeClient] | None = None,
        state_reader: _StateReaderFn | None = None,
    ) -> dict[str, JsonObject]:
        del repo, operation_prefix, unavailable_error, timeout_seconds, client_factory, state_reader
        records_root = self.ledger.records_root_lenient()
        if records_root is None:
            return {}
        loaded: dict[str, JsonObject] = {}
        for relative in paths:
            record = self.ledger.read_record_lenient(records_root / relative)
            if record is not None:
                loaded[relative] = record
        return loaded

    def observe_execution(
        self,
        repo: Path,
        dispatch_id: str,
        *,
        timeout_seconds: float,
    ) -> JsonObject | None:
        del repo, dispatch_id, timeout_seconds
        return None

    def remove_worktree(self, checkout: Path, path: Path) -> bool:
        del checkout, path
        return False


def open_state_repository(
    root: Path, *, ledger: LifecycleLedger | None = None
) -> StateRepository:
    """Select ``RuntimeStateRepository`` or ``FileStateRepository`` for ``root`` in one place."""
    resolved = root.resolve()
    if store_is_authority(resolved):
        return RuntimeStateRepository(resolved, ledger=ledger)
    return FileStateRepository(resolved, ledger=ledger)


def read_state_record(root: Path, path: Path, label: str = "record") -> JsonObject:
    """Explicitly read a lifecycle JSON record through ``StateRepository`` (no ambient interception)."""
    return open_state_repository(root).read_path(path, label)
