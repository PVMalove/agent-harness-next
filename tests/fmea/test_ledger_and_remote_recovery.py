"""FMEA ledger-lock-busy and git-remote-unreachable: transient coordinator refusals (ADR 0041)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core import git_utils
from harness.orchestration.ledger import LifecycleLedger


def _assert_fmea(error: HarnessError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


@pytest.mark.fmea
def test_ledger_lock_busy_recovers_once_the_other_operation_finishes(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    first = LifecycleLedger(state_root)
    second = LifecycleLedger(state_root)

    with first.lock():
        with pytest.raises(HarnessError) as caught, second.lock():
            pass
    _assert_fmea(caught.value, FmeaId.LEDGER_LOCK_BUSY)

    with second.lock():
        pass


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.mark.fmea
def test_git_remote_unreachable_recovers_when_the_remote_is_reachable(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    repo = tmp_path / "work"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q",
         "--allow-empty", "-m", "seed")
    _git(repo, "remote", "add", "origin", str(tmp_path / "moved" / "origin.git"))

    with pytest.raises(HarnessError) as caught:
        git_utils._remote_branch_tip(repo, "origin", "master")
    _assert_fmea(caught.value, FmeaId.GIT_REMOTE_UNREACHABLE)

    _git(repo, "remote", "set-url", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "master")
    assert git_utils._remote_branch_tip(repo, "origin", "master") == _git(repo, "rev-parse", "HEAD")
