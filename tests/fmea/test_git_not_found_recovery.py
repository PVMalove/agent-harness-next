"""FMEA git-not-found: Git cannot be started from PATH; recovery after Git is back on PATH (ADR 0041)."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from harness.context_builder.context_builder import _run_git as context_run_git
from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import _run_git as gate_run_git
from harness.repo_map.git_source import run_git as repo_map_run_git


def _repository(path: Path) -> Path:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(path)], check=True)
    return path


SITES: dict[str, Callable[[Path], object]] = {
    "context_builder": lambda repo: context_run_git(repo, "rev-parse", "--git-dir"),
    "gate_runner": lambda repo: gate_run_git(
        ["git", "-C", str(repo), "rev-parse", "--git-dir"]
    ),
    "repo_map": lambda repo: repo_map_run_git(repo, 30, "rev-parse", "--git-dir"),
}


@pytest.mark.fmea
@pytest.mark.parametrize("site", SITES.values(), ids=SITES.keys())
def test_git_not_found_recovers_after_git_is_back_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: Callable[[Path], object]
) -> None:
    repo = _repository(tmp_path / "repo")
    original_path = os.environ["PATH"]
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    with pytest.raises(HarnessError) as caught:
        site(repo)

    entry = find_entry(FmeaId.GIT_NOT_FOUND)
    assert entry is not None
    assert caught.value.fmea is FmeaId.GIT_NOT_FOUND
    assert caught.value.remedy == entry.recovery

    monkeypatch.setenv("PATH", original_path)
    site(repo)
