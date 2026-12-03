"""FMEA worktree-not-registered and worktree-lost: the issue worktree is not one git lists (ADR 0041)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.workspace import _validate_worktree
from harness.orchestration.runtime_attestation import attest


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return repo


def _assert_fmea(error: HarnessError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


@pytest.mark.fmea
def test_worktree_not_registered_recovers_after_worktree_create(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    worktree = tmp_path / "issue-1-x"
    worktree.mkdir()

    with pytest.raises(HarnessError) as caught:
        _validate_worktree(repo, str(worktree))
    _assert_fmea(caught.value, FmeaId.WORKTREE_NOT_REGISTERED)
    # The message quotes the path with repr, which doubles Windows backslashes.
    assert repr(str(worktree)) in caught.value.message

    worktree.rmdir()
    _git(repo, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree))
    _validate_worktree(repo, str(worktree))


@pytest.mark.fmea
def test_worktree_lost_recovers_after_the_worktree_is_added_again(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    worktree = tmp_path / "issue-1-x"
    _git(repo, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree))
    head = _git(worktree, "rev-parse", "HEAD")
    shutil.rmtree(worktree)
    _git(repo, "worktree", "prune")
    dispatch = {
        "role": "code-review",
        "worker_worktree": str(worktree),
        "branch": "feature/issue-1-x",
        "candidate_commit": head,
    }

    with pytest.raises(HarnessError) as caught:
        attest(repo, dispatch, str(worktree))
    _assert_fmea(caught.value, FmeaId.WORKTREE_LOST)
    assert f"worktree add {worktree.resolve()} feature/issue-1-x" in caught.value.message

    _git(repo, "worktree", "add", "-q", str(worktree), "feature/issue-1-x")
    assert attest(repo, dispatch, str(worktree))["head_commit"] == head
