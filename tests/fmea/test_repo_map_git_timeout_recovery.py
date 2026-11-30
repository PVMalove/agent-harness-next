"""FMEA repo-map-git-timeout: detection in the Repo Map run_git and recovery with a larger timeout (ADR 0041)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.repo_map.git_source import RepoMapGitError, run_git

RUN = "harness.repo_map.git_source.subprocess.run"
READ_SECONDS = 30


def _git_read_of_fixed_length(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
    if kwargs["timeout"] < READ_SECONDS:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])
    return subprocess.CompletedProcess(args=command, returncode=0, stdout=b"ok", stderr=b"")


@pytest.mark.fmea
def test_repo_map_git_timeout_recovers_with_a_larger_timeout(tmp_path: Path) -> None:
    with patch(RUN, side_effect=_git_read_of_fixed_length):
        with pytest.raises(RepoMapGitError) as caught:
            run_git(tmp_path, 1, "ls-tree", "-r", "HEAD")

        entry = find_entry(FmeaId.REPO_MAP_GIT_TIMEOUT)
        assert entry is not None
        assert caught.value.fmea is FmeaId.REPO_MAP_GIT_TIMEOUT
        assert caught.value.remedy == entry.recovery

        assert run_git(tmp_path, 60, "ls-tree", "-r", "HEAD") == b"ok"
