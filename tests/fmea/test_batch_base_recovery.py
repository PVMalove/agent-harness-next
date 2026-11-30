"""FMEA batch-base-missing: the issue branch starts below the integration base (ADR 0041)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.batch import _reject_start_without_base


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-qm", name)
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.fmea
def test_batch_base_missing_recovers_after_the_branch_takes_the_base(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    start = _commit(repo, "a.txt")
    worktree = tmp_path / "issue"
    _git(repo, "worktree", "add", "-q", "-b", "feature/issue-1-x", str(worktree), start)
    base = _commit(repo, "upstream.txt")

    with pytest.raises(CoordinatorError) as caught:
        _reject_start_without_base(repo, str(worktree), base, start)
    entry = find_entry(FmeaId.BATCH_BASE_MISSING)
    assert entry is not None
    assert caught.value.fmea is FmeaId.BATCH_BASE_MISSING
    assert caught.value.remedy == entry.recovery
    assert f"git -C {worktree} merge --ff-only {base}" in caught.value.message

    _git(worktree, "merge", "--ff-only", base)
    _reject_start_without_base(repo, str(worktree), base, _git(worktree, "rev-parse", "HEAD"))
