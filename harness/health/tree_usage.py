"""The disk usage of a disposable directory, walked once for every reader that asks at the same time.

The health check `orchestration.disposable_data` and the console maintenance snapshot size the
same cleanup-plan directories, and the console builds both snapshots in parallel threads. A walk
is hundreds of thousands of short system calls, and each one hands the GIL over: beside a thread
that parses JSON, a walk of 160 000 files took 10-90 s instead of 1.4 s. So a large tree is walked by
a child interpreter with a GIL of its own, and a caller that asks for a directory whose walk is
running waits for that walk instead of starting its own. A caller that asks after the walk ended
walks again: no result is older than the call that receives it.

Run as a script, the module walks the directories of the JSON list on its standard input (the
last one first) and prints their usage as JSON.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

# This process lists up to this many entries of a tree (about 0.1 s) and hands the directories
# left to a child interpreter, which costs 30-40 ms to start: a small tree never starts one.
IN_PROCESS_ENTRIES = 20000


@dataclass(frozen=True)
class TreeUsage:
    """What one walk found under a directory.

    `regular_bytes`/`regular_files` count regular files at any depth; a symlink is never followed
    and never descended. `linked_file_bytes` is the size of the targets of the symlinks to files.
    `error` is the first `OSError` of a walk that reads only directories and regular files (the
    strict reader stops there); the sizes leave out what the error hid and go on with the rest
    (the lenient reader's totals)."""

    regular_bytes: int
    regular_files: int
    linked_file_bytes: int
    error: OSError | None


_LOCK = threading.Lock()
_RUNNING: dict[str, Future[TreeUsage]] = {}


def measure(root: Path) -> TreeUsage:
    """The usage under `root`; joins the walk of the same path that another thread runs now."""
    key = os.fspath(root)
    with _LOCK:
        running = _RUNNING.get(key)
        owner = running is None
        if running is None:
            running = _RUNNING[key] = Future()
    if not owner:
        return running.result()
    try:
        usage = _survey(key)
    except BaseException as exc:
        running.set_exception(exc)
        raise
    else:
        running.set_result(usage)
        return usage
    finally:
        with _LOCK:
            del _RUNNING[key]


def _survey(root: str) -> TreeUsage:
    """A small tree walked here; the rest of a large one by a child interpreter, or here when
    the child cannot answer."""
    usage, rest = _walk([root], IN_PROCESS_ENTRIES)
    if not rest:
        return usage
    try:
        done = subprocess.run(
            [sys.executable, "-I", os.path.abspath(__file__)],
            input=json.dumps(rest).encode("ascii"),
            capture_output=True,
            check=False,
        )
        if done.returncode == 0:
            return _joined(usage, _decode(done.stdout))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    return _joined(usage, _walk(rest, None)[0])


def _joined(first: TreeUsage, then: TreeUsage) -> TreeUsage:
    """The usage of a walk whose directories after `first` were walked as `then`."""
    return TreeUsage(
        first.regular_bytes + then.regular_bytes,
        first.regular_files + then.regular_files,
        first.linked_file_bytes + then.linked_file_bytes,
        first.error or then.error,
    )


def _walk(pending: list[str], budget: int | None) -> tuple[TreeUsage, list[str]]:
    """One `os.scandir` pass over the directories `pending` (the last one first), depth first
    in listing order. Once more than `budget` entries are listed it stops after the directory
    at hand and returns the directories left, in the order the walk would take them. The entry
    type comes from the directory listing, so a regular file costs one `lstat` and a directory
    none."""
    regular_bytes = regular_files = linked_file_bytes = 0
    error: OSError | None = None
    pending = list(pending)
    while pending:
        if budget is not None and budget < 0:
            break
        try:
            with os.scandir(pending.pop()) as entries:
                listed = list(entries)
        except OSError as exc:
            error = error or exc
            continue
        if budget is not None:
            budget -= len(listed)
        for entry in listed:
            try:
                # Regular files first: they are most entries, and each test reads the listing.
                if entry.is_file(follow_symlinks=False):
                    regular_bytes += entry.stat(follow_symlinks=False).st_size
                    regular_files += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                    continue
                if not entry.is_symlink():
                    continue
            except OSError as exc:
                error = error or exc
                continue
            # Only the lenient reader follows a link, so its failure is no error of the walk.
            try:
                if entry.is_file():
                    linked_file_bytes += entry.stat().st_size
            except OSError:
                continue
    usage = TreeUsage(regular_bytes, regular_files, linked_file_bytes, error)
    return usage, pending


def _encode(usage: TreeUsage) -> str:
    error = usage.error
    return json.dumps(
        {
            "regular_bytes": usage.regular_bytes,
            "regular_files": usage.regular_files,
            "linked_file_bytes": usage.linked_file_bytes,
            "error": None
            if error is None
            else [error.errno, error.strerror, error.filename],
        }
    )


def _decode(output: bytes) -> TreeUsage:
    """The usage a child printed; anything else raises `ValueError`, `KeyError` or `TypeError`."""
    found = json.loads(output)
    numbers = [
        found["regular_bytes"],
        found["regular_files"],
        found["linked_file_bytes"],
    ]
    if not all(type(number) is int for number in numbers):
        raise ValueError("tree usage: the sizes are not integers")
    error: OSError | None = None
    if found["error"] is not None:
        number, text, filename = found["error"]
        # OSError picks the subclass of the errno, as the walk's own error had.
        error = (
            OSError(number, text)
            if filename is None
            else OSError(number, text, filename)
        )
    return TreeUsage(numbers[0], numbers[1], numbers[2], error)


if __name__ == "__main__":
    print(_encode(_walk(json.loads(sys.stdin.buffer.read()), None)[0]))
