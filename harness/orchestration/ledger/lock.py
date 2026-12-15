"""Exclusive directory lock, owner tracking, and audited forced lock release for the file ledger."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import socket
import sys
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from ...fmea.ids import FmeaId
from .records import (
    STORE_EPOCH_MESSAGE,
    STORE_EPOCH_REMEDY,
    JsonObject,
    LedgerError,
    LedgerLockBusy,
    LedgerSandboxDenied,
    _canonical,
    _now,
    store_is_authority,
)

# Active exclusive-lock validation cache (per state root): once `records_root()` has validated
# the selected generation after acquiring `LedgerLock.lock()`, subsequent `records_root()`
# calls inside the same locked critical section reuse it instead of re-reading and re-hashing
# every file on disk dozens of times per coordinator command. Cleared on lock exit and on any
# pointer switch (`_select`).
_LOCKED_GENERATIONS: ContextVar[dict[Path, Path] | None] = ContextVar(
    "_LOCKED_GENERATIONS", default=None
)

LOCK_DIRECTORY = ".coordinator.lock"
LOCK_OWNER = "owner.json"
# The operating-system file lock that lets one release at a time judge and remove the ledger lock.
LOCK_RELEASE_GUARD = ".coordinator.lock.release"
# Append-only, integrity-checked records of human-approved forced lock releases. The lock belongs
# to the state root rather than to a generation, so its audit lives beside it.
LOCK_AUDIT_DIRECTORY = "lock-audit"
PID_NAMESPACE_LINK = Path("/proc/self/ns/pid")
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")

# The coordinator command that takes the lock, recorded in the owner record when it is known.
_LOCK_OPERATION: ContextVar[str | None] = ContextVar(
    "ledger_lock_operation", default=None
)

_DENIED_ERRNOS = frozenset({errno.EROFS, errno.EACCES, errno.EPERM})

# The operator's audited release of a lock whatever its owner verdict; every remedy names it.
FORCE_RELEASE_COMMAND = (
    "coordinator.py ledger release-lock --force --approved-by <operator> "
    "--approved-at <time> --reason <why>"
)


def set_lock_operation(operation: str | None) -> None:
    """Name the coordinator operation every later lock of this process records as its owner."""
    _LOCK_OPERATION.set(operation)


def lock_environment() -> dict[str, str]:
    """The PID namespace and boot of this process, as far as the platform reveals them.

    A pid identifies a process only inside one PID namespace of one boot: a worker sandboxed with
    ``--unshare-pid`` records a pid that names another process, or a kernel thread, outside its
    sandbox. Both values are absent where the platform has no ``/proc``."""
    environment: dict[str, str] = {}
    with contextlib.suppress(OSError):
        environment["pid_namespace"] = os.readlink(PID_NAMESPACE_LINK)
    with contextlib.suppress(OSError):
        boot_id = BOOT_ID_FILE.read_text(encoding="utf-8").strip()
        if boot_id:
            environment["boot_id"] = boot_id
    return environment


def _lock_busy() -> LedgerLockBusy:
    return LedgerLockBusy(
        "ledger is locked by another operation", fmea=FmeaId.LEDGER_LOCK_BUSY
    )


def _guard_byte(handle: BinaryIO, *, acquire: bool) -> None:
    """Take without waiting, or drop, the operating-system lock on a file's first byte."""
    handle.seek(0)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(
            handle.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1
        )
    else:
        import fcntl

        fcntl.flock(
            handle.fileno(),
            (fcntl.LOCK_EX | fcntl.LOCK_NB) if acquire else fcntl.LOCK_UN,
        )


class LedgerLock:
    """Own exclusive locking, owner metadata, and audited forced lock release for ``root``."""

    def __init__(
        self,
        root: Path,
        *,
        read_record_lenient: Callable[[Path], JsonObject | None],
        is_store_authority: Callable[[Path], bool] = store_is_authority,
    ) -> None:
        self.root = root.resolve()
        self._read_record_lenient = read_record_lenient
        self._is_store_authority = is_store_authority

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Non-blocking exclusive lock on ``self.root``, raising ``LedgerLockBusy`` on contention."""
        if self._is_store_authority(self.root):
            raise LedgerError(STORE_EPOCH_MESSAGE, remedy=STORE_EPOCH_REMEDY)
        lock_dir = self._take_lock_directory()
        owner = self._record_lock_owner(lock_dir)
        previous = _LOCKED_GENERATIONS.get()
        locked = dict(previous) if previous is not None else {}
        locked.pop(self.root, None)
        token = _LOCKED_GENERATIONS.set(locked)
        try:
            yield
        finally:
            _LOCKED_GENERATIONS.reset(token)
            try:
                owner.unlink(missing_ok=True)
                lock_dir.rmdir()
            except OSError:
                pass

    def _take_lock_directory(self) -> Path:
        """The first step of ``lock()``: create the lock directory, or be busy."""
        lock_dir = self.root / LOCK_DIRECTORY
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            lock_dir.mkdir()
        except FileExistsError as exc:
            raise _lock_busy() from exc
        except OSError as exc:
            if exc.errno not in _DENIED_ERRNOS:
                raise
            raise LedgerSandboxDenied(
                f"sandbox_denied: the coordinator cannot write {lock_dir} ({exc.strerror})",
                remedy=f"let this process write {self.root} (for the Claude Code sandbox: "
                "sandbox.filesystem.allowWrite; a Claude Code worker also needs the report "
                "inbox and the main checkout's .harness/.sandboxes/runs/qa, runs/tests, logs, "
                "cache/npm and cache/ms-playwright, or the whole .harness/.sandboxes), or run "
                "the command where that directory is writable; an infrastructure refusal, "
                "not a task error",
            ) from exc
        return lock_dir

    def _record_lock_owner(self, lock_dir: Path) -> Path:
        """The second step of ``lock()``: hold the lock by creating its owner record exclusively."""
        owner = lock_dir / LOCK_OWNER
        created = False
        try:
            record: JsonObject = {
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "acquired_at": _now(),
                **lock_environment(),
            }
            operation = _LOCK_OPERATION.get()
            if operation:
                record["operation"] = operation
            with owner.open("x", encoding="utf-8") as stream:
                created = True
                stream.write(json.dumps(record))
        except (FileExistsError, FileNotFoundError) as exc:
            raise _lock_busy() from exc
        except OSError as exc:
            with contextlib.suppress(OSError):
                if created:
                    owner.unlink()
                lock_dir.rmdir()
            raise LedgerError(
                "ledger lock owner could not be recorded",
                remedy=f"make {self.root} writable, then repeat the command",
            ) from exc
        return owner

    def lock_state(self) -> JsonObject | None:
        """The current lock as its owner recorded it, or ``None`` when nothing holds it."""
        lock_dir = self.root / LOCK_DIRECTORY
        try:
            age_origin = lock_dir.stat().st_mtime
        except FileNotFoundError:
            return None
        record = lock_dir / LOCK_OWNER
        owner = self._read_record_lenient(record)
        owner_record = "readable"
        if owner is None:
            try:
                age_origin = record.stat().st_mtime
            except FileNotFoundError:
                owner_record = "absent"
            else:
                owner_record = "unreadable"
        recorded = owner.get("acquired_at") if owner is not None else None
        try:
            since = (
                datetime.fromisoformat(recorded) if isinstance(recorded, str) else None
            )
        except ValueError:
            since = None
        if since is None or since.tzinfo is None:
            since = datetime.fromtimestamp(age_origin, UTC)
        held = (datetime.now(UTC) - since).total_seconds()
        return {
            "path": str(lock_dir),
            "owner": owner,
            "owner_record": owner_record,
            "acquired_at": since.isoformat(),
            "held_seconds": max(0, int(held)),
        }

    @contextmanager
    def _release_guard(self) -> Iterator[None]:
        """Let one ``break_lock`` at a time judge and remove the lock."""
        with (self.root / LOCK_RELEASE_GUARD).open("a+b") as handle:
            try:
                _guard_byte(handle, acquire=True)
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise LedgerError(
                        f"ledger release guard could not be taken: {exc.strerror}",
                        remedy=f"make {self.root} support file locks, then run "
                        "'coordinator.py ledger release-lock' again",
                    ) from exc
                raise LedgerError(
                    "another ledger release-lock is releasing the ledger lock",
                    remedy="run 'coordinator.py ledger release-lock' again once it finishes",
                ) from exc
            try:
                yield
            finally:
                _guard_byte(handle, acquire=False)

    def break_lock(
        self,
        observed: JsonObject,
        *,
        before_release: Callable[[JsonObject], None] | None = None,
    ) -> None:
        """Remove the lock ``lock_state()`` returned as ``observed``, and only that lock."""
        lock_dir = self.root / LOCK_DIRECTORY
        owner = lock_dir / LOCK_OWNER
        changed = LedgerError(
            "ledger lock changed while it was being released",
            remedy="run 'coordinator.py ledger release-lock' again",
        )
        with self._release_guard():
            current = self.lock_state()
            if current is None or any(
                current[key] != observed.get(key)
                for key in ("owner", "owner_record", "acquired_at")
            ):
                raise changed
            if before_release is not None:
                before_release(current)
            try:
                if current["owner_record"] != "absent":
                    owner.unlink()
                lock_dir.rmdir()
            except OSError as exc:
                raise changed from exc

    def force_break_lock(self, observed: JsonObject, decision: JsonObject) -> str:
        """Remove the observed lock whatever its owner, after auditing the human ``decision``."""
        audit_id = f"audit-{uuid.uuid4()}"
        audited = False

        def audit(current: JsonObject) -> None:
            nonlocal audited
            self._write_lock_audit(
                audit_id,
                "ledger-lock-force-release",
                {**decision, "lock": current},
            )
            audited = True

        try:
            self.break_lock(observed, before_release=audit)
        except LedgerError as exc:
            if audited:
                self._write_lock_audit(
                    f"audit-{uuid.uuid4()}",
                    "ledger-lock-force-release-failed",
                    {"release_audit_id": audit_id, "error": exc.message},
                )
            raise
        return audit_id

    def _write_lock_audit(
        self, audit_id: str, action: str, details: JsonObject
    ) -> None:
        """Create one integrity-checked record in ``lock-audit/``; an existing one is never touched."""
        record: JsonObject = {
            "audit_id": audit_id,
            "at": _now(),
            "action": action,
            "details": details,
        }
        record["record_sha256"] = hashlib.sha256(
            _canonical(record).encode("utf-8")
        ).hexdigest()
        directory = self.root / LOCK_AUDIT_DIRECTORY
        try:
            directory.mkdir(exist_ok=True)
            with (directory / f"{audit_id}.json").open("x", encoding="utf-8") as out:
                out.write(_canonical(record))
        except OSError as exc:
            raise LedgerError(
                f"forced ledger lock release could not be audited: {exc.strerror}",
                remedy=f"make {directory} writable, then repeat the forced release",
            ) from exc
