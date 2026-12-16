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

Only the standard library: the installed adapters import this module from their own directory and
never import the `harness` package.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

LOCK_NAME = "harness-worktree-profile.lock"
JOURNAL_NAME = "harness-worktree-profile.journal.json"
MANIFEST_NAME = "harness-worktree-profile.json"
SCHEMA = 1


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
def hold(git_directory: Path) -> Iterator[None]:
    """Hold the switch lock for the block; raise SwitchBusy when another process holds it."""
    path = git_directory / LOCK_NAME
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+b") as stream:
        if os.fstat(stream.fileno()).st_size == 0:
            stream.write(b"0")
            stream.flush()
        try:
            _lock(stream)
        except OSError:
            raise SwitchBusy(str(path)) from None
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
