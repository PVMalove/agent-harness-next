"""One walk of a disposable directory serves the strict (maintenance) and the lenient (health) size."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import cast

import pytest

from harness.health import tree_usage
from harness.health.tree_usage import TreeUsage, measure


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    (root / "a" / "b").mkdir(parents=True)
    (root / "top.txt").write_bytes(b"x" * 10)
    (root / "a" / "mid.bin").write_bytes(b"y" * 100)
    (root / "a" / "b" / ".hidden").write_bytes(b"z" * 7)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "big").write_bytes(b"q" * 1000)
    (root / "link-dir").symlink_to(outside, target_is_directory=True)
    (root / "a" / "link-file").symlink_to(outside / "big")
    (root / "dangling").symlink_to(tmp_path / "missing")
    return root


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need privileges on Windows"
)
def test_one_walk_counts_regular_files_and_the_targets_of_file_links_apart(
    tmp_path: Path,
) -> None:
    """Regular files at any depth (hidden ones too) are counted; a symlink to a file adds its
    target's bytes on its own; a symlink to a directory is never descended; a dangling one is
    ignored."""
    assert measure(_tree(tmp_path)) == TreeUsage(
        regular_bytes=117, regular_files=3, linked_file_bytes=1000, error=None
    )


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="POSIX permissions; root reads every directory",
)
def test_an_unreadable_directory_is_the_error_and_is_left_out_of_the_sizes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "tree"
    locked = root / "locked"
    locked.mkdir(parents=True)
    (locked / "secret").write_bytes(b"s" * 5)
    (root / "open.txt").write_bytes(b"o" * 3)
    locked.chmod(0)
    try:
        usage = measure(root)
    finally:
        locked.chmod(0o700)

    assert (usage.regular_bytes, usage.regular_files) == (3, 1)
    assert isinstance(usage.error, PermissionError)
    assert usage.error.filename == os.fspath(locked)


def test_concurrent_callers_of_one_directory_share_one_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second caller that asks while the first walk of the same directory runs waits for it;
    a caller after that walk ended walks again, so nothing older than its own call is served."""
    root = tmp_path / "tree"
    root.mkdir()
    (root / "f").write_bytes(b"1234")
    real = tree_usage._survey
    started = threading.Event()
    release = threading.Event()
    walks: list[str] = []

    def slow(path: str) -> TreeUsage:
        walks.append(path)
        started.set()
        assert release.wait(5)
        return real(path)

    monkeypatch.setattr(tree_usage, "_survey", slow)
    results: list[TreeUsage] = []
    first = threading.Thread(target=lambda: results.append(measure(root)))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=lambda: results.append(measure(root)))
    second.start()
    # The second caller is parked on the first walk, not walking on its own.
    second.join(0.2)
    assert second.is_alive() and walks == [os.fspath(root)]
    release.set()
    first.join(5)
    second.join(5)

    assert [usage.regular_bytes for usage in results] == [4, 4]
    assert walks == [os.fspath(root)]
    (root / "g").write_bytes(b"56")
    assert measure(root).regular_bytes == 6
    assert len(walks) == 2


def test_a_failed_walk_reaches_every_waiter_and_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "tree"
    root.mkdir()

    def broken(path: str) -> TreeUsage:
        raise RuntimeError("boom")

    monkeypatch.setattr(tree_usage, "_survey", broken)
    with pytest.raises(RuntimeError, match="boom"):
        measure(root)
    monkeypatch.undo()
    assert measure(root) == TreeUsage(0, 0, 0, None)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need privileges on Windows"
)
def test_a_tree_beyond_the_in_process_budget_is_walked_by_a_child_to_the_same_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path)
    here = measure(root)
    monkeypatch.setattr(tree_usage, "IN_PROCESS_ENTRIES", 0)
    handed: list[object] = []
    run = subprocess.run

    def recording(argv: list[str], **kwargs: object) -> object:
        handed.append(json.loads(cast(bytes, kwargs["input"])))
        return run(argv, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("harness.health.tree_usage.subprocess.run", recording)

    assert measure(root) == here
    # This process listed the top directory; the child walked the subdirectories it found.
    assert [sorted(cast(list[str], rest)) for rest in handed] == [
        [os.fspath(root / "a")]
    ]


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="POSIX permissions; root reads every directory",
)
def test_the_error_a_child_met_comes_back_as_the_same_os_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "tree"
    locked = root / "locked"
    locked.mkdir(parents=True)
    (root / "open.txt").write_bytes(b"o" * 3)
    locked.chmod(0)
    monkeypatch.setattr(tree_usage, "IN_PROCESS_ENTRIES", 0)
    try:
        usage = measure(root)
    finally:
        locked.chmod(0o700)

    assert (usage.regular_bytes, usage.regular_files) == (3, 1)
    assert isinstance(usage.error, PermissionError)
    assert str(usage.error) == str(
        PermissionError(13, "Permission denied", os.fspath(locked))
    )


def test_a_child_that_cannot_answer_leaves_the_walk_to_this_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "f").write_bytes(b"1234")
    monkeypatch.setattr(tree_usage, "IN_PROCESS_ENTRIES", 0)
    monkeypatch.setattr(
        "harness.health.tree_usage.sys.executable", os.fspath(tmp_path / "no-python")
    )

    assert measure(root) == TreeUsage(4, 1, 0, None)
