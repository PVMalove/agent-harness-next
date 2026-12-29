"""The lock, journal and manifest of a worktree resource profile switch (#1165).

`harness worktree-profile` (`harness/worktree_profiles.py`) and the worker adapters
(`skill_session.require_profile_settled`) share three files in the worktree's own Git directory,
which Git never shows:

- `harness-worktree-profile.lock` — a permanent lock file. An OS lock on its first byte marks a
  running switch; the OS releases it when the process dies, so no PID check is needed. The file is
  never deleted: deleting a held lock file would let a second process lock a new inode.
- `harness-worktree-profile.journal.json` — written before the first change of a switch and deleted
  after its commit point; a journal left behind means an interrupted switch.
- `harness-worktree-profile.json` — the manifest of the applied profile and its managed links.

The managed links point into an immutable resource snapshot (#1166) under `SNAPSHOTS_REL` of the
main checkout; `verify_snapshot` checks it before a worker launch, and `hold` with `STORE_LOCK_NAME`
guards the snapshot store.

Only the standard library: the installed adapters import this module from their own directory and
never import the `harness` package.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

LOCK_NAME = "harness-worktree-profile.lock"
JOURNAL_NAME = "harness-worktree-profile.journal.json"
MANIFEST_NAME = "harness-worktree-profile.json"
SCHEMA = 1
SNAPSHOTS_REL = ".harness/.sandboxes/resource-snapshots"
STORE_LOCK_NAME = ".lock"
PROVENANCE_NAME = "provenance.json"
SNAPSHOT_ID = re.compile(r"^[0-9a-f]{64}$")


class SwitchBusy(Exception):
    """Another process holds the lock of the worktree profile switch."""


class StateError(ValueError):
    """A journal or manifest file cannot be read or has an unsupported schema."""


def git_dir(worktree: Path) -> Path | None:
    """The worktree's own Git directory; None when the path is not a Git checkout."""
    try:
        result = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--absolute-git-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode or not result.stdout.strip():
        return None
    return Path(result.stdout.strip())


def _lock(stream: BinaryIO) -> None:
    """Take a non-blocking exclusive lock on the first byte; raise OSError when it is held."""
    if sys.platform == "win32":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(stream: BinaryIO) -> None:
    if sys.platform == "win32":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def hold(
    directory: Path, *, name: str = LOCK_NAME, wait_seconds: float = 0.0
) -> Iterator[None]:
    """Hold the lock file `name` of `directory` for the block.

    A held lock raises SwitchBusy at once, or after `wait_seconds` of repeated non-blocking tries.
    """
    path = directory / name
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+b") as stream:
        if os.fstat(stream.fileno()).st_size == 0:
            stream.write(b"0")
            stream.flush()
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                _lock(stream)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SwitchBusy(str(path)) from None
                time.sleep(0.1)
        try:
            yield
        finally:
            _unlock(stream)


def busy(git_directory: Path) -> bool:
    """Whether a switch holds the lock now; only reads, and creates no lock file."""
    path = git_directory / LOCK_NAME
    try:
        stream = path.open("rb")
    except FileNotFoundError:
        return False
    with stream:
        try:
            _lock(stream)
        except OSError:
            return True
        _unlock(stream)
    return False


def read(path: Path) -> dict[str, object] | None:
    """A state file as a JSON object; None when it is absent, StateError when it is unreadable."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise StateError(f"cannot read '{path}': {exc}") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise StateError(f"'{path}' has an unsupported schema")
    return data


def write(path: Path, data: dict[str, object]) -> None:
    """Replace a state file atomically: a fsynced `.partial` file, then `os.replace`."""
    partial = path.with_name(path.name + ".partial")
    with partial.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps({**data, "schema": SCHEMA}, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)


def canonical_json(value: object) -> bytes:
    """Canonical JSON bytes of a snapshot's provenance; their SHA-256 is the snapshot id."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _declared_files(data: object) -> dict[str, dict[str, object]] | None:
    """`{snapshot-relative path: {sha256, executable}}` of every resource; None when malformed."""
    resources = data.get("resources") if isinstance(data, dict) else None
    if not isinstance(resources, list):
        return None
    declared: dict[str, dict[str, object]] = {}
    for resource in resources:
        if not isinstance(resource, dict):
            return None
        for field in ("files", "licenses"):
            entries = resource.get(field)
            if not isinstance(entries, dict):
                return None
            for relative, entry in entries.items():
                if not isinstance(entry, dict) or ".." in relative.split("/"):
                    return None
                declared[relative] = entry
    return declared


def _disk_files(root: Path) -> tuple[set[str], list[str]]:
    """Snapshot-relative files under `root` except the provenance, and any links found there."""
    files: set[str] = set()
    links: list[str] = []
    for current, directories, names in os.walk(root, followlinks=False):
        base = Path(current)
        for entry in [*directories, *names]:
            relative = (base / entry).relative_to(root).as_posix()
            if (base / entry).is_symlink():
                links.append(relative)
            elif entry in names and relative != PROVENANCE_NAME:
                files.add(relative)
    return files, links


def verify_snapshot(store: Path, snapshot_id: str) -> list[str]:
    """Problems of snapshot `snapshot_id` in `store`; an empty list means its bytes are intact.

    The id must be the SHA-256 of the canonical provenance, the files on disk must be exactly the
    declared ones, and each file must keep its SHA-256 and, on POSIX, its executable bit.
    """
    if not SNAPSHOT_ID.fullmatch(snapshot_id):
        return [f"snapshot id {snapshot_id!r} is invalid"]
    root = store / snapshot_id
    if root.is_symlink() or not root.is_dir():
        return [f"snapshot {snapshot_id} is missing"]
    try:
        data = json.loads((root / PROVENANCE_NAME).read_bytes())
    except (OSError, ValueError, RecursionError):
        return [f"snapshot {snapshot_id}: {PROVENANCE_NAME} cannot be read"]
    if hashlib.sha256(canonical_json(data)).hexdigest() != snapshot_id:
        return [f"snapshot {snapshot_id}: {PROVENANCE_NAME} does not match the snapshot id"]
    declared = _declared_files(data)
    if declared is None:
        return [f"snapshot {snapshot_id}: {PROVENANCE_NAME} is malformed"]
    on_disk, links = _disk_files(root)
    problems = [f"snapshot {snapshot_id}: unexpected link '{link}'" for link in links]
    problems.extend(
        f"snapshot {snapshot_id}: missing file '{relative}'"
        for relative in sorted(set(declared) - on_disk)
    )
    problems.extend(
        f"snapshot {snapshot_id}: unexpected file '{relative}'"
        for relative in sorted(on_disk - set(declared))
    )
    for relative in sorted(set(declared) & on_disk):
        path = root / relative
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            mode = path.stat().st_mode
        except OSError:
            problems.append(f"snapshot {snapshot_id}: cannot read '{relative}'")
            continue
        if digest != declared[relative].get("sha256"):
            problems.append(f"snapshot {snapshot_id}: '{relative}' was changed")
        elif os.name != "nt" and bool(mode & stat.S_IXUSR) != declared[relative].get("executable"):
            problems.append(f"snapshot {snapshot_id}: '{relative}' changed its executable bit")
    return problems
