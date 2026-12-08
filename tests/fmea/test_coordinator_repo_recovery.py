"""FMEA coordinator-repo-is-linked-worktree (ADR 0041, #1387)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _main_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "master")
    _git(
        main,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "base",
    )
    worktree = main / ".harness" / ".sandboxes" / "worktrees" / "issue-1-x"
    _git(main, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree))
    return main, worktree


@pytest.mark.fmea
def test_coordinator_repo_is_linked_worktree_recovers_from_the_main_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main, worktree = _main_with_worktree(tmp_path)
    monkeypatch.chdir(worktree)
    monkeypatch.setattr(sys, "argv", ["coordinator.py", "--repo", ".", "batch", "list"])

    assert coordinator.main() == 2

    entry = find_entry(FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE)
    assert entry is not None
    stderr = capsys.readouterr().err
    assert f"FMEA: {FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE.value}" in stderr
    assert str(worktree) in stderr
    assert entry.recovery in stderr
    assert not (worktree / ".harness" / "orchestration" / "state").exists()

    with pytest.raises(CoordinatorError) as caught:
        coordinator._refuse_linked_worktree(worktree)
    assert caught.value.fmea is FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE
    assert caught.value.remedy == entry.recovery

    coordinator._refuse_linked_worktree(main)


@pytest.mark.parametrize(
    ("command", "subcommand", "reads"),
    [
        ("batch", "list", True),
        ("worktree", "check", True),
        ("runtime", "status", False),
        ("worktree", "commit", False),
    ],
)
def test_only_commands_that_read_coordinator_state_refuse_a_linked_worktree(
    command: str, subcommand: str, reads: bool
) -> None:
    # The runtime of a linked worktree is the one of its main checkout (ADR 0021).
    assert coordinator._reads_coordinator_state(command, subcommand) is reads
