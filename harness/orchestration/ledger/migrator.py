"""Legacy file-ledger migration, schema upgrade, reset, and orphan cleanup."""

from __future__ import annotations

import shutil
from pathlib import Path

from .records import (
    GENERATIONS,
    RECORD_DIRECTORIES,
    JsonObject,
    LedgerError,
    _digest,
)
from .recovery_chain import terminal
from .storage import LedgerStorage, read_ledger_json


class LedgerMigrator:
    """Own file-ledger schema migration, reset, and orphan dispatch evidence cleanup."""

    def __init__(self, storage: LedgerStorage) -> None:
        self._storage = storage

    def upgrade_source_batches(self) -> list[JsonObject]:
        """The batches of the older-schema generation ``migrate`` would upgrade."""
        pointer = self._storage.pointer()
        if pointer is None or pointer["version"] == self._storage._ledger_version:
            return []
        batches = (
            self._storage.root
            / GENERATIONS
            / self._storage.pointer_generation(pointer)
            / "batches"
        )
        return [
            read_ledger_json(path, "batch record")
            for path in sorted(batches.glob("*.json"))
        ]

    def migrate(self) -> JsonObject:
        """Explicitly select a current-schema generation from legacy or older-schema state."""
        pointer = self._storage.pointer()
        if pointer is not None and pointer["version"] == self._storage._ledger_version:
            return {
                "version": pointer["version"],
                "generation": pointer["generation"],
                "migrated": False,
            }
        if pointer is None and not self._storage.legacy_records_present():
            return {"version": 0, "generation": None, "migrated": False}
        if pointer is None:
            source_root = self._storage.root
            purpose = "migration"
            audit_details: JsonObject = {}
        else:
            source_root = (
                self._storage.root
                / GENERATIONS
                / self._storage.pointer_generation(pointer)
            )
            purpose = "schema-upgrade"
            audit_details = {
                "previous_generation": self._storage.pointer_generation(pointer),
                "previous_version": pointer["version"],
            }
        self._storage.validate_legacy(source_root)
        generation = self._storage.new_generation(purpose)
        for directory in RECORD_DIRECTORIES:
            source = source_root / directory
            if source.exists():
                shutil.copytree(source, generation / directory, dirs_exist_ok=True)
        self._storage.validate_generation(generation)
        imported: JsonObject = {
            path.relative_to(source_root).as_posix(): _digest(path)
            for directory in RECORD_DIRECTORIES
            for path in sorted((source_root / directory).rglob("*"))
            if path.is_file()
        }
        self._storage.append_audit(
            generation, purpose, {**audit_details, "legacy_records": imported}
        )
        self._storage.validate_generation(generation)
        pointer = self._storage.select(generation)
        return {
            "version": pointer["version"],
            "generation": pointer["generation"],
            "migrated": True,
        }

    def reset(self, confirmation: str) -> JsonObject:
        if confirmation != "RESET":
            raise LedgerError(
                "ledger reset requires --confirm RESET",
                remedy="pass --confirm RESET (the literal string) to acknowledge the reset",
            )
        self._storage.refuse_new_project()
        current = self._storage.records_root()
        active = []
        for path in (current / "batches").glob("*.json"):
            batch = read_ledger_json(path, "batch record")
            if batch.get("state") in {
                "active",
                "awaiting-approval",
                "paused",
                "blocked",
                "failed",
            } and not terminal(batch):
                active.append(batch.get("batch_id", path.stem))
        if active:
            raise LedgerError(
                "ledger reset is refused while batches are active: "
                + ", ".join(map(str, active)),
                remedy="decide (complete or abandon) the listed active batches before resetting the ledger",
            )
        previous = self._storage.pointer()
        generation = self._storage.new_generation("reset")
        self._storage.append_audit(
            generation,
            "reset",
            {
                "previous_generation": previous["generation"] if previous else None,
                "confirmation": "RESET",
            },
        )
        pointer = self._storage.select(generation)
        return {
            "version": pointer["version"],
            "generation": pointer["generation"],
            "reset": True,
        }

    def clean(self) -> JsonObject:
        """Remove orphaned dispatch evidence from the current generation or legacy state."""
        pointer = self._storage.pointer()
        if pointer is not None:
            if pointer["version"] != self._storage._ledger_version:
                raise LedgerError(
                    "ledger generation requires an explicit ledger migrate before cleaning",
                    remedy=f"run 'coordinator.py ledger migrate' to move generation {self._storage.pointer_generation(pointer)!r} to version {self._storage._ledger_version}",
                )
            root = (
                self._storage.root
                / GENERATIONS
                / self._storage.pointer_generation(pointer)
            )
        else:
            root = self._storage.root
            if not self._storage.legacy_records_present():
                return {"version": 0, "generation": None, "cleaned": 0}

        referenced: set[str] = set()
        for batch_path in (root / "batches").glob("*.json"):
            batch = read_ledger_json(batch_path, "batch record")
            entries = batch.get("dispatches", [])
            if not isinstance(entries, list):
                raise LedgerError(
                    f"batch dispatches are invalid: {batch_path.name}",
                    remedy=f"fix {batch_path.name} so its dispatches field is a list, "
                    "then run 'ledger clean' again",
                )
            for entry in entries:
                if isinstance(entry, dict) and isinstance(
                    dispatch_id := entry.get("dispatch_id"), str
                ):
                    referenced.add(dispatch_id)

        removed = 0
        for directory in ("dispatches", "dispatch-status", "reports", "checkpoints"):
            dir_path = root / directory
            if dir_path.exists():
                for path in dir_path.glob("*.json"):
                    if not self.dispatch_evidence_referenced(path, referenced):
                        path.unlink()
                        removed += 1

        return {
            "version": pointer["version"] if pointer else 0,
            "generation": pointer["generation"] if pointer else None,
            "cleaned": removed,
        }

    @staticmethod
    def dispatch_evidence_referenced(path: Path, referenced: set[str]) -> bool:
        """Whether a dispatch evidence file belongs to a dispatch some batch references."""
        if path.parent.name != "checkpoints":
            return path.stem in referenced
        record = LedgerStorage.read_record_lenient(path)
        owner = record.get("dispatch_id") if record is not None else None
        return isinstance(owner, str) and owner in referenced
