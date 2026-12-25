"""Versioned generation storage, pointer management, record persistence, and integrity validation."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import cast

from ...errors import INTERNAL_INVARIANT_REMEDY
from ..core import state_view
from ..core.constants import STATE_REL
from .lock import _LOCKED_GENERATIONS, LOCK_AUDIT_DIRECTORY
from .records import (
    _PURGED_DIRECTORIES,
    GENERATIONS,
    LEDGER_VERSION,
    NEW_PROJECT_MESSAGE,
    POINTER_NAME,
    RECORD_DIRECTORIES,
    STORE_EPOCH_MESSAGE,
    STORE_EPOCH_REMEDY,
    STORE_LEDGER_VERSION,
    SUPPORTED_LEDGER_VERSIONS,
    BatchRecord,
    DispatchRecord,
    DispatchStatusRecord,
    JsonObject,
    LedgerError,
    LedgerRecordVO,
    _canonical,
    _digest,
    _now,
    _validate_record_state,
    new_project_remedy,
    store_is_authority,
)
from .recovery_chain import event_audit
from .state_machine import BatchStateMachine, BugfixStageMachine


def read_ledger_json(path: Path, label: str) -> JsonObject:
    """Read one JSON record from the bound store view or from disk with state validation."""
    found = state_view.view_for(path)
    if found is not None:
        record = found[0].read(found[1])
        if record is None:
            raise LedgerError(
                f"{label} is not valid JSON: {path.name}",
                remedy=f"the store holds no record at {found[1]}",
            )
        return copy.deepcopy(record)
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LedgerError(
            f"{label} is not valid JSON: {path.name}",
            remedy=f"fix the JSON syntax in {path}",
        ) from exc
    if not isinstance(value, dict):
        raise LedgerError(
            f"{label} must be a JSON object: {path.name}",
            remedy=f"rewrite {path} as a JSON object",
        )
    record = cast(JsonObject, value)
    _validate_record_state(path.parent.name, record)
    return record


def open_dispatch_statuses(
    generation: Path, batch: JsonObject
) -> list[tuple[str, str]]:
    """The ``(dispatch_id, state)`` of every dispatch of ``batch`` whose status holds it open."""

    def _status_reader(dispatch_id: str) -> JsonObject | None:
        path = generation / DispatchStatusRecord.directory / f"{dispatch_id}.json"
        if not state_view.exists(path):
            return None
        return read_ledger_json(path, "dispatch status record")

    return BatchStateMachine.open_dispatch_statuses(batch, status_reader=_status_reader)


def _batch_of_dispatch(generation: Path, dispatch_id: str) -> JsonObject | None:
    """The batch record ``dispatch_id`` belongs to, when both records exist."""
    dispatch = generation / DispatchRecord.directory / f"{dispatch_id}.json"
    if not state_view.is_file(dispatch):
        return None
    batch_id = read_ledger_json(dispatch, "dispatch record").get("batch_id")
    if not isinstance(batch_id, str) or not batch_id:
        return None
    batch = generation / BatchRecord.directory / f"{batch_id}.json"
    if not state_view.is_file(batch):
        return None
    return read_ledger_json(batch, "batch record")


def refuse_live_status_write(
    generation: Path, relative: str, value: JsonObject
) -> None:
    """Apply ``refuse_live_status_in_closed_batch`` to a write of a ``dispatch-status`` record."""
    BatchStateMachine.refuse_live_status_write(
        relative,
        value,
        batch_of_dispatch=lambda dispatch_id: _batch_of_dispatch(
            generation, dispatch_id
        ),
    )


class LedgerStorage:
    """Own generation pointer selection, atomic persistence, audit appends, and validation."""

    def __init__(
        self,
        root: Path,
        *,
        state_machine: BatchStateMachine | None = None,
        version_getter: Callable[[], int] | None = None,
        is_store_authority: Callable[[Path], bool] = store_is_authority,
    ) -> None:
        self.root = root.resolve()
        self.state_machine = state_machine or BatchStateMachine()
        self._version_getter = version_getter or (lambda: LEDGER_VERSION)
        self._is_store_authority = is_store_authority

    @property
    def _ledger_version(self) -> int:
        return self._version_getter()

    @property
    def pointer_path(self) -> Path:
        return self.root / POINTER_NAME

    def pointer(self) -> JsonObject | None:
        if not self.pointer_path.exists():
            return None
        pointer = read_ledger_json(self.pointer_path, "ledger pointer")
        if pointer.get("version") == STORE_LEDGER_VERSION:
            raise LedgerError(STORE_EPOCH_MESSAGE, remedy=STORE_EPOCH_REMEDY)
        if set(pointer) != {"version", "generation", "selected_at"}:
            raise LedgerError(
                "ledger pointer has an invalid schema",
                remedy=f"fix or remove the corrupted pointer at {self.pointer_path} (it must have exactly version, generation and selected_at)",
            )
        version = pointer["version"]
        generation = pointer["generation"]
        selected_at = pointer["selected_at"]
        if (
            not isinstance(version, int)
            or version not in SUPPORTED_LEDGER_VERSIONS
            or not isinstance(generation, str)
        ):
            raise LedgerError(
                "ledger pointer has an unsupported version or generation",
                remedy=f"fix {self.pointer_path}: version must be one of {SUPPORTED_LEDGER_VERSIONS} and generation a string",
            )
        if (
            not generation.startswith("generation-")
            or "/" in generation
            or "\\" in generation
            or not isinstance(selected_at, str)
        ):
            raise LedgerError(
                "ledger pointer has an invalid generation",
                remedy=f"fix {self.pointer_path}: generation must be one directory name starting with 'generation-' and selected_at must be a string",
            )
        return pointer

    @staticmethod
    def pointer_generation(pointer: JsonObject) -> str:
        """Narrow a generation selected by ``pointer()``, which already validates this field."""
        generation = pointer["generation"]
        if not isinstance(generation, str):
            raise LedgerError(
                "ledger pointer generation is not a string after validation",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        return generation

    def records_root(self) -> Path:
        """Return the selected generation; legacy state is readable only by ``migrate``."""
        view = state_view.current_view()
        if view is not None and view.root == self.root:
            return view.virtual_root
        locked = _LOCKED_GENERATIONS.get()
        if locked is not None and (cached := locked.get(self.root)) is not None:
            return cached
        pointer = self.pointer()
        if pointer is None:
            if self.legacy_records_present():
                raise LedgerError(
                    "legacy lifecycle state requires an explicit ledger migrate",
                    remedy="run 'coordinator.py ledger migrate' once",
                )
            return self.root
        if pointer["version"] != self._ledger_version:
            raise LedgerError(
                "ledger generation requires an explicit ledger migrate to the current schema version",
                remedy=f"run 'coordinator.py ledger migrate' to move generation {self.pointer_generation(pointer)!r} to version {self._ledger_version}",
            )
        generation = self.root / GENERATIONS / self.pointer_generation(pointer)
        self.validate_generation(generation, complete=False)
        if locked is not None:
            locked[self.root] = generation
        return generation

    def records_root_lenient(self) -> Path | None:
        """Return the selected generation without raising, for read-only lenient consumers."""
        if not self.pointer_path.exists():
            return self.root if self.root.is_dir() else None
        try:
            pointer = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        generation = pointer.get("generation") if isinstance(pointer, dict) else None
        if not isinstance(generation, str):
            return None
        candidate = self.root / GENERATIONS / generation
        return candidate if candidate.is_dir() else None

    @staticmethod
    def read_record_lenient(path: Path) -> JsonObject | None:
        """Read one record file, returning ``None`` instead of raising."""
        try:
            return read_ledger_json(path, "ledger record")
        except LedgerError:
            return None

    def is_new_project(self) -> bool:
        """Neither a store, nor a ledger, nor a record of a layout older than the ledger."""
        return (
            not self._is_store_authority(self.root)
            and not self.pointer_path.exists()
            and not self.legacy_records_present()
        )

    def refuse_new_project(self, repo: Path | str = "<repo>") -> None:
        """A repository without orchestration state gets no file ledger (ADR 0036)."""
        if self.is_new_project():
            raise LedgerError(NEW_PROJECT_MESSAGE, remedy=new_project_remedy(repo))

    def ensure(self) -> JsonObject:
        """Return the ledger pointer; never reinterpret legacy records implicitly."""
        if self._is_store_authority(self.root):
            return {"version": STORE_LEDGER_VERSION}
        pointer = self.pointer()
        if pointer is not None:
            if pointer["version"] != self._ledger_version:
                raise LedgerError(
                    "ledger generation requires an explicit ledger migrate to the current schema version",
                    remedy=f"run 'coordinator.py ledger migrate' to move generation {self.pointer_generation(pointer)!r} to version {self._ledger_version}",
                )
            return pointer
        if self.legacy_records_present():
            raise LedgerError(
                "legacy lifecycle state requires an explicit ledger migrate",
                remedy="run 'coordinator.py ledger migrate' once",
            )
        raise LedgerError(NEW_PROJECT_MESSAGE, remedy=new_project_remedy())

    def status(self) -> JsonObject:
        if self._is_store_authority(self.root):
            store = self.validate_store(full=False)["store"]
            audit_records = (
                store.get("audit_records") if isinstance(store, dict) else None
            )
            return {
                "version": STORE_LEDGER_VERSION,
                "generation": None,
                "authority": "runtime-store",
                "audit_records": audit_records,
            }
        pointer = self.pointer()
        if pointer is None:
            return {
                "version": 0,
                "generation": None,
                "legacy": self.legacy_records_present(),
            }
        if pointer["version"] != self._ledger_version:
            return {
                "version": pointer["version"],
                "generation": pointer["generation"],
                "legacy": False,
                "stale_schema": True,
            }
        root = self.records_root()
        return {
            "version": pointer["version"],
            "generation": pointer["generation"],
            "selected_at": pointer["selected_at"],
            "audit_records": len(list((root / "audit").glob("*.json"))),
        }

    def validate_store(self, *, full: bool) -> JsonObject:
        """Ask the runtime to verify the store (``state.validate``)."""
        view = state_view.current_view()
        if view is None or view.root != self.root:
            raise LedgerError(STORE_EPOCH_MESSAGE, remedy=STORE_EPOCH_REMEDY)
        from ..runtime_client import RuntimeClient

        reply = RuntimeClient(self.repository()).call(
            "state.validate",
            operation_id=f"state.validate-{uuid.uuid4().hex}",
            payload={"full": full},
        )
        return {
            "valid": True,
            "version": STORE_LEDGER_VERSION,
            "generation": None,
            "batches": [name.removesuffix(".json") for name in view.names("batches")],
            "store": reply.result,
        }

    def repository(self) -> Path:
        """The repository whose runtime serves this state directory."""
        suffix = STATE_REL.parts
        if self.root.parts[-len(suffix) :] != suffix:
            raise LedgerError(
                "the runtime store serves only the state directory of its own repository",
                remedy="repeat the command without --state-dir",
            )
        return Path(*self.root.parts[: -len(suffix)])

    def validate(self, *, full: bool = False) -> JsonObject:
        """Validate the selected generation without ensure, migration or pointer writes."""
        if self._is_store_authority(self.root):
            return self.validate_store(full=full)
        pointer = self.pointer()
        root = (
            self.root
            if pointer is None
            else self.root / GENERATIONS / self.pointer_generation(pointer)
        )
        version = pointer["version"] if pointer else 0
        if pointer and version == self._ledger_version:
            self.validate_generation(root)
        elif pointer or self.legacy_records_present():
            self.validate_legacy(root)
            self.validate_audit(root / "audit")
        self.validate_audit(self.root / LOCK_AUDIT_DIRECTORY)
        return {
            "valid": True,
            "version": version,
            "generation": pointer["generation"] if pointer else None,
            "batches": [p.stem for p in sorted((root / "batches").glob("*.json"))],
        }

    def record_path(self, record: LedgerRecordVO) -> Path:
        self.check_record_id(record.record_id)
        return self.records_root() / record.directory / f"{record.record_id}.json"

    @staticmethod
    def check_record_id(record_id: object) -> None:
        if (
            not isinstance(record_id, str)
            or not record_id
            or "/" in record_id
            or "\\" in record_id
            or record_id in {".", ".."}
        ):
            raise LedgerError(
                "record id is not a valid path segment",
                remedy="use a non-empty record id with no path separators and not '.' or '..'",
            )

    def write_record(self, record: LedgerRecordVO) -> None:
        """Persist a new Value-Object-backed record, deriving its path from the record itself."""
        self.write_immutable(self.record_path(record), record.to_dict())

    def replace_record(
        self, record: LedgerRecordVO, *, decision: JsonObject | None = None
    ) -> None:
        """Persist a Value-Object-backed record transition, deriving its path from the record."""
        self.replace(self.record_path(record), record.to_dict(), decision=decision)

    def write_immutable(
        self, path: Path, value: JsonObject, *, artifact: bool = False
    ) -> None:
        if not artifact:
            _validate_record_state(path.parent.name, value)
            if path.parent.name == "batches":
                BugfixStageMachine.validate_new(value)
        generation, relative = self.selected_path(path)
        if not artifact:
            refuse_live_status_write(generation, relative, value)
        unit = self.unit()
        if unit is not None:
            existing = unit.view.read(relative)
            if existing is not None and not (artifact and existing == value):
                raise LedgerError(
                    f"refusing to overwrite immutable record: {path.name}",
                    remedy=f"use a different record id, or 'ledger clean'/inspect {path} if it is orphaned evidence",
                )
            unit.create(relative, value, _canonical(value), artifact=artifact)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(_canonical(value))
        except FileExistsError as exc:
            raise LedgerError(
                f"refusing to overwrite immutable record: {path.name}",
                remedy=f"use a different record id, or 'ledger clean'/inspect {path} if it is orphaned evidence",
            ) from exc
        self.append_audit(
            generation,
            "immutable-artifact" if artifact else "immutable-record",
            {
                "path": relative,
                "sha256": _digest(path),
            },
        )

    def write_artifact(self, path: Path, value: str) -> None:
        generation, relative = self.selected_path(path)
        unit = self.unit()
        if unit is not None:
            unit.create_text(relative, value)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(value)
        except FileExistsError as exc:
            if path.read_text(encoding="utf-8") != value:
                raise LedgerError(
                    f"refusing to overwrite immutable artifact: {path.name}",
                    remedy=f"write a new artifact under a different name instead of overwriting {path}",
                ) from exc
        self.append_audit(
            generation,
            "immutable-artifact",
            {"path": relative, "sha256": _digest(path)},
        )

    def validate_batch_transition(
        self, generation: Path, before: JsonObject, after: JsonObject
    ) -> None:
        self.state_machine.validate_transition(
            before,
            after,
            open_dispatches=lambda batch: open_dispatch_statuses(generation, batch),
            load_dispatch=lambda dispatch_id: read_ledger_json(
                generation / "dispatches" / f"{dispatch_id}.json", "approved dispatch"
            ),
        )

    def replace(
        self, path: Path, value: JsonObject, *, decision: JsonObject | None = None
    ) -> None:
        """Atomically persist one allowed record transition and append its immutable audit event."""
        _validate_record_state(path.parent.name, value)
        generation, relative = self.selected_path(path)
        unit = self.unit()
        if not (state_view.is_file(path) if unit is not None else path.is_file()):
            raise LedgerError(
                f"ledger transition targets a missing record: {relative}",
                remedy=f"write the record at {path} before transitioning it",
            )
        before = read_ledger_json(path, "current lifecycle record")
        transition: JsonObject = (
            {}
            if unit is not None
            else {"path": relative, "before_sha256": _digest(path)}
        )
        if relative.startswith("batches/"):
            self.validate_batch_transition(generation, before, value)
            # ADR 0052, section 1: on both backends a bugfix stage moves only with its decision.
            BugfixStageMachine.validate_transition(before, value, decision)
            events = cast(list[JsonObject], value.get("recovery_events", []))
            if len(events) > len(
                cast(list[JsonObject], before.get("recovery_events", []))
            ):
                if decision != event_audit(events[-1]):
                    raise LedgerError(
                        "recovery event requires its matching audit decision",
                        remedy="use the recovery command to bind approval and transition in one audit record",
                    )
            transition.update({"from": before.get("state"), "to": value.get("state")})
        refuse_live_status_write(generation, relative, value)
        if unit is not None:
            unit.replace(relative, value, _canonical(value), decision=decision)
            return
        self.atomic_write(path, value)
        transition["sha256"] = _digest(path)
        if decision is not None:
            transition["decision"] = decision
        self.append_audit(generation, "transition", transition)

    def delete(self, path: Path, *, reason: str) -> None:
        """Delete a mutable coordination lease/queue record with immutable evidence of removal."""
        generation, relative = self.selected_path(path)
        unit = self.unit()
        if not (state_view.is_file(path) if unit is not None else path.is_file()):
            raise LedgerError(
                f"ledger deletion targets a missing record: {relative}",
                remedy=f"verify {path} exists before deleting it",
            )
        if unit is not None:
            unit.delete(relative, reason=reason)
            return
        if relative.split("/", 1)[0] in _PURGED_DIRECTORIES:
            raise LedgerError(
                f"the file ledger keeps every batch record and refuses to delete {relative}",
                remedy="migrate with `ledger migrate`; only the runtime store purges a batch",
            )
        previous = _digest(path)
        path.unlink()
        self.append_audit(
            generation,
            "deletion",
            {"path": relative, "sha256": previous, "reason": reason},
        )

    def unit(self) -> state_view.StoreUnit | None:
        """The store unit of the running command, when it writes this ledger's state."""
        unit = state_view.current_unit()
        return unit if unit is not None and unit.view.root == self.root else None

    def selected_path(self, path: Path) -> tuple[Path, str]:
        generation = self.records_root()
        found = state_view.view_for(path)
        try:
            if found is not None:
                relative = found[1]
            else:
                relative = path.resolve().relative_to(generation).as_posix()
        except ValueError as exc:
            raise LedgerError(
                "lifecycle record escapes the selected generation",
                remedy=f"pass a path inside the selected generation {generation}",
            ) from exc
        if relative.startswith("audit/"):
            raise LedgerError(
                "lifecycle audit records are append-only",
                remedy="write a new audit event instead of modifying an existing one",
            )
        return generation, relative

    @staticmethod
    def atomic_write(path: Path, value: JsonObject) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(_canonical(value), encoding="utf-8", newline="\n")
            LedgerStorage.replace_with_windows_retry(temporary, path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def replace_with_windows_retry(source: Path, target: Path) -> None:
        """Retry brief Windows sharing conflicts while preserving atomic replacement."""
        for attempt in range(5):
            try:
                os.replace(source, target)
                return
            except PermissionError:
                if os.name != "nt" or attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))

    def legacy_records_present(self) -> bool:
        return any(
            (self.root / directory).exists()
            for directory in RECORD_DIRECTORIES
            if directory != "audit"
        )

    def new_generation(self, purpose: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        generation = self.root / GENERATIONS / f"generation-{uuid.uuid4().hex[:8]}"
        while generation.exists():
            generation = self.root / GENERATIONS / f"generation-{uuid.uuid4().hex[:8]}"
        generation.mkdir(parents=True)
        for directory in RECORD_DIRECTORIES:
            (generation / directory).mkdir(exist_ok=True)
        self.append_audit(generation, "generation-created", {"purpose": purpose})
        return generation

    def select(self, generation: Path) -> JsonObject:
        self.validate_generation(generation)
        pointer: JsonObject = {
            "version": self._ledger_version,
            "generation": generation.name,
            "selected_at": _now(),
        }
        temporary = self.pointer_path.with_name(
            f".{POINTER_NAME}.{uuid.uuid4().hex}.tmp"
        )
        try:
            temporary.write_text(_canonical(pointer), encoding="utf-8", newline="\n")
            self.replace_with_windows_retry(temporary, self.pointer_path)
            if (locked := _LOCKED_GENERATIONS.get()) is not None:
                locked.pop(self.root, None)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return pointer

    @staticmethod
    def append_audit(generation: Path, action: str, details: JsonObject) -> None:
        audit: JsonObject = {
            "audit_id": f"audit-{uuid.uuid4()}",
            "at": _now(),
            "action": action,
            "details": details,
        }
        audit["record_sha256"] = hashlib.sha256(
            _canonical(audit).encode("utf-8")
        ).hexdigest()
        path = generation / "audit" / f"{audit['audit_id']}.json"
        path.write_text(_canonical(audit), encoding="utf-8", newline="\n")

    def validate_legacy(self, root: Path) -> None:
        """Tolerantly validate a migration source."""
        for directory in RECORD_DIRECTORIES:
            source = root / directory
            if not source.exists():
                continue
            if not source.is_dir():
                raise LedgerError(
                    f"legacy lifecycle path is not a directory: {directory}",
                    remedy=f"remove or replace the non-directory at {source}",
                )
            self.validate_json_records(
                source,
                "legacy lifecycle record",
                allow_non_json=directory in {"qa-artifacts", "reports"},
            )
        self.validate_batch_plans(root)
        self.validate_record_graph(root)

    def validate_generation(self, generation: Path, *, complete: bool = True) -> None:
        if not generation.is_dir():
            raise LedgerError(
                "selected ledger generation is missing",
                remedy=f"restore or re-migrate the generation directory {generation}",
            )
        batches_by_name: dict[str, JsonObject] = {}
        plans_by_name: dict[str, JsonObject] = {}
        for directory in RECORD_DIRECTORIES:
            path = generation / directory
            if not path.is_dir():
                raise LedgerError(
                    f"ledger generation is missing {directory}",
                    remedy=f"restore the {directory} directory under {generation}",
                )
            if directory == "audit":
                self.validate_audit(path)
                continue
            loaded = self.validate_json_records(
                path,
                "ledger record",
                allow_non_json=directory in {"qa-artifacts", "reports"},
                collect_top_level=directory in {"batches", "plans"},
            )
            if directory == "batches":
                batches_by_name = loaded
            elif directory == "plans":
                plans_by_name = loaded
        self.validate_batch_plans(
            generation, batches=batches_by_name, plans=plans_by_name
        )
        if complete:
            self.validate_record_graph(generation)

    @staticmethod
    def validate_json_records(
        root: Path,
        label: str,
        *,
        allow_non_json: bool = False,
        collect_top_level: bool = False,
    ) -> dict[str, JsonObject]:
        collected: dict[str, JsonObject] = {}
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix != ".json":
                if allow_non_json:
                    continue
                raise LedgerError(
                    f"{label} has an unsupported file: {path.name}",
                    remedy=f"remove or rename {path} to end in .json",
                )
            record = read_ledger_json(path, label)
            if collect_top_level and path.parent == root:
                collected[path.name] = record
        return collected

    @staticmethod
    def validate_batch_plans(
        root: Path,
        *,
        batches: dict[str, JsonObject] | None = None,
        plans: dict[str, JsonObject] | None = None,
    ) -> None:
        batches_dir = root / "batches"
        plans_dir = root / "plans"
        if batches is not None and plans is not None:
            for name, batch in batches.items():
                plan = plans.get(name)
                if plan is None:
                    raise LedgerError(
                        f"batch has no immutable plan: {name}",
                        remedy=f"restore the missing plan record {plans_dir / name}",
                    )
                if any(batch.get(key) != value for key, value in plan.items()):
                    raise LedgerError(
                        f"batch does not match its immutable plan: {name}",
                        remedy=f"the batch record and its immutable plan {plans_dir / name} have diverged -- {INTERNAL_INVARIANT_REMEDY}",
                    )
            return
        for batch_path in batches_dir.glob("*.json"):
            batch = read_ledger_json(batch_path, "batch record")
            plan_path = plans_dir / batch_path.name
            if not plan_path.is_file():
                raise LedgerError(
                    f"batch has no immutable plan: {batch_path.name}",
                    remedy=f"restore the missing plan record {plan_path}",
                )
            plan = read_ledger_json(plan_path, "immutable batch plan")
            if any(batch.get(key) != value for key, value in plan.items()):
                raise LedgerError(
                    f"batch does not match its immutable plan: {batch_path.name}",
                    remedy=f"the batch record and its immutable plan {plan_path} have diverged -- {INTERNAL_INVARIANT_REMEDY}",
                )

    @staticmethod
    def validate_record_graph(root: Path) -> None:
        """Reject syntactically-valid but incomplete or orphaned lifecycle evidence."""
        dispatches = {path.stem: path for path in (root / "dispatches").glob("*.json")}
        statuses = {
            path.stem: path for path in (root / "dispatch-status").glob("*.json")
        }
        referenced: set[str] = set()
        for batch_path in (root / "batches").glob("*.json"):
            batch = read_ledger_json(batch_path, "batch record")
            entries = batch.get("dispatches", [])
            if not isinstance(entries, list):
                raise LedgerError(
                    f"batch dispatches are invalid: {batch_path.name}",
                    remedy=f"fix {batch_path.name} so its dispatches field is a list",
                )
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(
                    dispatch_id := entry.get("dispatch_id"), str
                ):
                    raise LedgerError(
                        f"batch has an invalid dispatch entry: {batch_path.name}",
                        remedy=f"fix {batch_path.name} so each dispatches entry is an object with a string dispatch_id",
                    )
                referenced.add(dispatch_id)
                dispatch_path = dispatches.get(dispatch_id)
                status_path = statuses.get(dispatch_id)
                if dispatch_path is None or status_path is None:
                    raise LedgerError(
                        f"batch dispatch evidence is incomplete: {dispatch_id}",
                        remedy=f"restore the missing dispatches/{dispatch_id}.json and/or dispatch-status/{dispatch_id}.json records",
                    )
                dispatch = read_ledger_json(dispatch_path, "dispatch record")
                status = read_ledger_json(status_path, "dispatch status")
                if dispatch.get("dispatch_id") != dispatch_id or dispatch.get(
                    "batch_id"
                ) != batch.get("batch_id"):
                    raise LedgerError(
                        f"dispatch does not belong to its batch: {dispatch_id}",
                        remedy=f"fix dispatches/{dispatch_id}.json's dispatch_id/batch_id fields, or remove it from {batch_path.name}",
                    )
                if status.get("dispatch_id") != dispatch_id or not isinstance(
                    status.get("state"), str
                ):
                    raise LedgerError(
                        f"dispatch status is invalid: {dispatch_id}",
                        remedy=f"fix dispatch-status/{dispatch_id}.json's dispatch_id/state fields",
                    )
                expected_brief = entry.get("brief_sha256")
                if (
                    expected_brief
                    != hashlib.sha256(_canonical(dispatch).encode("utf-8")).hexdigest()
                ):
                    raise LedgerError(
                        f"dispatch failed immutable brief integrity check: {dispatch_id}",
                        remedy=f"dispatches/{dispatch_id}.json was modified after its brief_sha256 was recorded -- {INTERNAL_INVARIANT_REMEDY}",
                    )
                if entry.get("state") == "reported":
                    report_name = entry.get("report")
                    if (
                        not isinstance(report_name, str)
                        or Path(report_name).is_absolute()
                        or ".." in Path(report_name).parts
                    ):
                        raise LedgerError(
                            f"reported dispatch has an invalid report path: {dispatch_id}",
                            remedy=f"fix {batch_path.name}'s report path for dispatch {dispatch_id} to a relative path inside the generation",
                        )
                    report_path = root / report_name
                    report = read_ledger_json(report_path, "completion report")
                    if (
                        entry.get("report_sha256")
                        != hashlib.sha256(
                            _canonical(report).encode("utf-8")
                        ).hexdigest()
                    ):
                        raise LedgerError(
                            f"completion report failed immutable integrity check: {dispatch_id}",
                            remedy=f"{report_path} was modified after its report_sha256 was recorded -- {INTERNAL_INVARIANT_REMEDY}",
                        )
        if set(dispatches) != referenced or set(statuses) != referenced:
            raise LedgerError(
                "lifecycle state contains orphaned dispatch evidence (run 'ledger clean' to fix)",
                remedy="run 'coordinator.py ledger clean' to remove dispatch/status records no batch references",
            )

    @staticmethod
    def validate_audit(root: Path) -> None:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix != ".json":
                raise LedgerError(
                    f"ledger record has an unsupported file: {path.name}",
                    remedy=f"remove or rename {path} to end in .json",
                )
            record = read_ledger_json(path, "ledger audit record")
            if path.parent != root:
                continue
            checksum = record.pop("record_sha256", None)
            expected = hashlib.sha256(_canonical(record).encode("utf-8")).hexdigest()
            if checksum != expected:
                raise LedgerError(
                    f"ledger audit record failed immutable integrity check: {path.name}",
                    remedy=f"{path} was modified after its record_sha256 was recorded -- {INTERNAL_INVARIANT_REMEDY}",
                )
