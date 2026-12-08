"""FMEA brief-text-not-english, role-file-outside-repo, worktree-session-not-writable (ADR 0041)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.core.workspace import (
    _agent_authored_file,
    _reject_non_english,
    _require_writable_worktree,
)


def _assert_fmea(error: CoordinatorError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


def _repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


@pytest.mark.fmea
def test_brief_text_not_english_recovers_after_translation() -> None:
    with pytest.raises(CoordinatorError) as caught:
        _reject_non_english(["Проверить `make lint` в harness/errors.py"], "definition_of_done")
    _assert_fmea(caught.value, FmeaId.BRIEF_TEXT_NOT_ENGLISH)
    assert "definition_of_done" in caught.value.message

    _reject_non_english(["Check `make lint` in harness/errors.py"], "definition_of_done")


@pytest.mark.fmea
def test_role_file_outside_repo_recovers_inside_the_staging_inbox(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    outside = tmp_path / "elsewhere" / "report.json"

    with pytest.raises(CoordinatorError) as caught:
        _agent_authored_file(repo, str(outside), "completion report")
    _assert_fmea(caught.value, FmeaId.ROLE_FILE_OUTSIDE_REPO)
    assert str(outside) in caught.value.message

    inside = repo / ".harness" / ".sandboxes" / "scratch" / "inbox" / "report.json"
    assert _agent_authored_file(repo, str(inside), "completion report") == inside.resolve()


@pytest.mark.fmea
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="a privileged process is not denied by file permissions",
)
@pytest.mark.skipif(os.name == "nt", reason="Windows does not deny writes by POSIX mode bits")
def test_worktree_session_not_writable_recovers_after_access_is_opened(tmp_path: Path) -> None:
    worktree = _repo(tmp_path / "worktree")
    worktree.chmod(0o555)
    try:
        with pytest.raises(CoordinatorError) as caught:
            _require_writable_worktree(str(worktree))
    finally:
        worktree.chmod(0o755)
    _assert_fmea(caught.value, FmeaId.WORKTREE_SESSION_NOT_WRITABLE)
    assert str(worktree) in caught.value.message

    _require_writable_worktree(str(worktree))
