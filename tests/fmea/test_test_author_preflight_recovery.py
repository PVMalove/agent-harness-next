"""FMEA test-author preflight modes (#1331): each refusal names its entry and recovers."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.health import test_author
from tests.test_author.test_preflight import (
    AGENT,
    PREFLIGHT,
    PREFLIGHT_FMEA,
    _project,
    _run,
    _runner,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the preflight is a bash script"
)


def test_the_installed_literals_match_the_catalog() -> None:
    shell = {
        reason: guid
        for reasons, guid in re.findall(
            r'^\s*([a-z_|]+)\) FMEA="([0-9a-f-]+)"', PREFLIGHT.read_text("utf-8"), re.M
        )
        for reason in reasons.split("|")
    }
    expected = {reason: fmea.value for reason, fmea in PREFLIGHT_FMEA.items()}
    assert shell == expected
    assert test_author.PREFLIGHT_FMEA == expected
    assert all(find_entry(fmea) is not None for fmea in PREFLIGHT_FMEA.values())


def _disabled(result_stdout: str, reason: str, fmea: FmeaId) -> None:
    assert f'"reason":"{reason}"' in result_stdout
    assert f'"fmea":"{fmea.value}"' in result_stdout


@pytest.mark.fmea
def test_project_dir_mismatch_recovers_in_a_session_of_the_worktree(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    _runner(project, '{"status":"ok"}')
    main_checkout = tmp_path / "main-checkout"
    main_checkout.mkdir()

    refused = _run(project, env_overrides={"CLAUDE_PROJECT_DIR": str(main_checkout)})
    _disabled(
        refused.stdout, "project_dir_mismatch", FmeaId.TEST_AUTHOR_PROJECT_DIR_MISMATCH
    )

    # A session started in the worktree (the adapter sets CLAUDE_PROJECT_DIR to it).
    assert _run(
        project, env_overrides={"CLAUDE_PROJECT_DIR": str(project)}
    ).stdout.strip() == ('{"status":"ok"}')


@pytest.mark.fmea
def test_checkout_mismatch_recovers_with_the_preflight_of_the_worktree(
    tmp_path: Path,
) -> None:
    main_checkout = _project(tmp_path, name="main")
    worktree = _project(tmp_path, name="worktree")
    for checkout in (main_checkout, worktree):
        _runner(checkout, '{"status":"ok"}')

    refused = _run(main_checkout, args=("--worktree", str(worktree)))
    _disabled(refused.stdout, "checkout_mismatch", FmeaId.TEST_AUTHOR_CHECKOUT_MISMATCH)

    assert (
        _run(worktree, args=("--worktree", str(worktree))).stdout.strip()
        == '{"status":"ok"}'
    )


@pytest.mark.fmea
def test_runtime_missing_recovers_after_the_runtime_is_seeded(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _runner(project, '{"status":"ok"}')
    agent = project / ".claude" / "agents" / "test-author.md"
    agent.unlink()

    refused = _run(project)
    _disabled(refused.stdout, "agent_missing", FmeaId.TEST_AUTHOR_RUNTIME_MISSING)
    entry = find_entry(FmeaId.TEST_AUTHOR_RUNTIME_MISSING)
    assert entry is not None and "worktree create" in entry.recovery

    # What harness-runtime worktree.create seeds from the main checkout (see the ipc test
    # create_seeds_the_installed_agent_runtime_without_state).
    agent.write_bytes(AGENT.read_bytes())
    assert _run(project).stdout.strip() == '{"status":"ok"}'


def test_a_broken_runtime_file_names_no_seeding_recovery(tmp_path: Path) -> None:
    """Seeding never replaces an existing file, so a present but broken guard has no FMEA."""
    project = _project(tmp_path)
    _runner(project, '{"status":"ok"}')
    guard = project / ".claude" / "hooks" / "test-author-guard.py"
    guard.chmod(0o644)

    answer = _run(project).stdout.strip()

    assert answer == '{"status":"disabled","reason":"guard_hook_unavailable"}'
