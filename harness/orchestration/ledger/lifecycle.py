"""Versioned, append-audited persistence facade for the orchestration lifecycle.

Composes four focused collaborators:
- ``LedgerLock`` (``lock.py``): exclusive file lock, owner tracking, forced release & lock audit.
- ``LedgerStorage`` (``storage.py``): generation pointer, atomic persistence, integrity validation.
- ``LedgerMigrator`` (``migrator.py``): legacy schema migration, reset, and orphan cleanup.
- ``BatchStateMachine`` (``state_machine.py``): pure batch/dispatch lifecycle invariants.
"""

from __future__ import annotations

import os as os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .lock import (
    _LOCK_OPERATION as _LOCK_OPERATION,
    _LOCKED_GENERATIONS as _LOCKED_GENERATIONS,
    BOOT_ID_FILE as BOOT_ID_FILE,
    FORCE_RELEASE_COMMAND as FORCE_RELEASE_COMMAND,
    LOCK_AUDIT_DIRECTORY as LOCK_AUDIT_DIRECTORY,
    LOCK_DIRECTORY as LOCK_DIRECTORY,
    LOCK_OWNER as LOCK_OWNER,
    LOCK_RELEASE_GUARD as LOCK_RELEASE_GUARD,
    PID_NAMESPACE_LINK as PID_NAMESPACE_LINK,
    LedgerLock as LedgerLock,
    _guard_byte as _guard_byte,
    lock_environment as lock_environment,
    set_lock_operation as set_lock_operation,
)
from .migrator import LedgerMigrator as LedgerMigrator
from .records import (
    GENERATIONS as GENERATIONS,
    LEDGER_VERSION as LEDGER_VERSION,
    NEW_PROJECT_MESSAGE as NEW_PROJECT_MESSAGE,
    POINTER_NAME as POINTER_NAME,
    RECORD_DIRECTORIES as RECORD_DIRECTORIES,
    STORE_EPOCH_MESSAGE as STORE_EPOCH_MESSAGE,
    STORE_EPOCH_REMEDY as STORE_EPOCH_REMEDY,
    STORE_LEDGER_VERSION as STORE_LEDGER_VERSION,
    SUPPORTED_LEDGER_VERSIONS as SUPPORTED_LEDGER_VERSIONS,
    BatchRecord as BatchRecord,
    CheckpointRecord as CheckpointRecord,
    ContextPackageRecord as ContextPackageRecord,
    DispatchRecord as DispatchRecord,
    DispatchStatusRecord as DispatchStatusRecord,
    IntegrationEvidenceRecord as IntegrationEvidenceRecord,
    IntegrationLocalQaRecord as IntegrationLocalQaRecord,
    IntegrationPairRecord as IntegrationPairRecord,
    IntegrationRecord as IntegrationRecord,
    IntegrationRefreshRecord as IntegrationRefreshRecord,
    JsonObject as JsonObject,
    JsonScalar as JsonScalar,
    JsonValue as JsonValue,
    LedgerError as LedgerError,
    LedgerLockBusy as LedgerLockBusy,
    LedgerRecordVO as LedgerRecordVO,
    LedgerSandboxDenied as LedgerSandboxDenied,
    PlanRecord as PlanRecord,
    ResolverEventRecord as ResolverEventRecord,
    ResolverRecord as ResolverRecord,
    RiskAssessmentRecord as RiskAssessmentRecord,
    _canonical as _canonical,
    _digest as _digest,
    _now as _now,
    _parse_state as _parse_state,
    _validate_record_state as _validate_record_state,
    new_project_remedy as new_project_remedy,
    store_is_authority as store_is_authority,
)
from .state_machine import (
    ALLOWED_BATCH_TRANSITIONS as ALLOWED_BATCH_TRANSITIONS,
    BatchStateMachine as BatchStateMachine,
    refuse_live_status_in_closed_batch as refuse_live_status_in_closed_batch,
)
from .storage import (
    LedgerStorage as LedgerStorage,
    open_dispatch_statuses as open_dispatch_statuses,
)


class LifecycleLedger:
    """Facade coordinating ``LedgerLock``, ``LedgerStorage``, ``LedgerMigrator``, and ``BatchStateMachine``."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.state_machine = BatchStateMachine()
        self.storage = LedgerStorage(
            self.root,
            state_machine=self.state_machine,
            version_getter=lambda: LEDGER_VERSION,
            is_store_authority=lambda path: store_is_authority(path),
        )
        self.lock_manager = LedgerLock(
            self.root,
            read_record_lenient=self.storage.read_record_lenient,
            is_store_authority=lambda path: store_is_authority(path),
        )
        self.migrator = LedgerMigrator(self.storage)

    @contextmanager
    def lock(self) -> Iterator[None]:
        with self.lock_manager.lock():
            yield

    def lock_state(self) -> JsonObject | None:
        return self.lock_manager.lock_state()

    def break_lock(
        self,
        observed: JsonObject,
        *,
        before_release: Callable[[JsonObject], None] | None = None,
    ) -> None:
        self.lock_manager.break_lock(observed, before_release=before_release)

    def force_break_lock(self, observed: JsonObject, decision: JsonObject) -> str:
        return self.lock_manager.force_break_lock(observed, decision)

    @property
    def pointer_path(self) -> Path:
        return self.storage.pointer_path

    def pointer(self) -> JsonObject | None:
        return self.storage.pointer()

    def records_root(self) -> Path:
        return self.storage.records_root()

    def records_root_lenient(self) -> Path | None:
        return self.storage.records_root_lenient()

    @staticmethod
    def read_record_lenient(path: Path) -> JsonObject | None:
        return LedgerStorage.read_record_lenient(path)

    def is_new_project(self) -> bool:
        return self.storage.is_new_project()

    def refuse_new_project(self, repo: Path | str = "<repo>") -> None:
        self.storage.refuse_new_project(repo)

    def ensure(self) -> JsonObject:
        return self.storage.ensure()

    def status(self) -> JsonObject:
        return self.storage.status()

    def repository(self) -> Path:
        return self.storage.repository()

    def validate(self, *, full: bool = False) -> JsonObject:
        return self.storage.validate(full=full)

    def upgrade_source_batches(self) -> list[JsonObject]:
        return self.migrator.upgrade_source_batches()

    def migrate(self) -> JsonObject:
        return self.migrator.migrate()

    def reset(self, confirmation: str) -> JsonObject:
        return self.migrator.reset(confirmation)

    def clean(self) -> JsonObject:
        return self.migrator.clean()

    def write_record(self, record: LedgerRecordVO) -> None:
        self.storage.write_record(record)

    def replace_record(
        self, record: LedgerRecordVO, *, decision: JsonObject | None = None
    ) -> None:
        self.storage.replace_record(record, decision=decision)

    def write_immutable(
        self, path: Path, value: JsonObject, *, artifact: bool = False
    ) -> None:
        self.storage.write_immutable(path, value, artifact=artifact)

    def write_artifact(self, path: Path, value: str) -> None:
        self.storage.write_artifact(path, value)

    def replace(
        self, path: Path, value: JsonObject, *, decision: JsonObject | None = None
    ) -> None:
        self.storage.replace(path, value, decision=decision)

    def delete(self, path: Path, *, reason: str) -> None:
        self.storage.delete(path, reason=reason)

    def _take_lock_directory(self) -> Path:
        return self.lock_manager._take_lock_directory()

    def _record_lock_owner(self, lock_dir: Path) -> Path:
        return self.lock_manager._record_lock_owner(lock_dir)

    @contextmanager
    def _release_guard(self) -> Iterator[None]:
        with self.lock_manager._release_guard():
            yield

    @staticmethod
    def _pointer_generation(pointer: JsonObject) -> str:
        return LedgerStorage.pointer_generation(pointer)

    def _selected_path(self, path: Path) -> tuple[Path, str]:
        return self.storage.selected_path(path)

    def _validate_generation(
        self, generation: Path, *, complete: bool = True
    ) -> None:
        self.storage.validate_generation(generation, complete=complete)

    def _validate_batch_transition(
        self, generation: Path, before: JsonObject, after: JsonObject
    ) -> None:
        """Contract hook referenced by ``system_fields.v1.json``; delegates to ``BatchStateMachine``."""
        self.storage.validate_batch_transition(generation, before, after)

    @staticmethod
    def _atomic_write(path: Path, value: JsonObject) -> None:
        LedgerStorage.atomic_write(path, value)

    @staticmethod
    def _replace_with_windows_retry(source: Path, target: Path) -> None:
        LedgerStorage.replace_with_windows_retry(source, target)

    def _new_generation(self, purpose: str) -> Path:
        return self.storage.new_generation(purpose)

    def _select(self, generation: Path) -> JsonObject:
        return self.storage.select(generation)

    def _append_audit(self, generation: Path, action: str, details: JsonObject) -> None:
        self.storage.append_audit(generation, action, details)
