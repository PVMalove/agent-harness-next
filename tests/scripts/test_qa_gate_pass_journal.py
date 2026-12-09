"""A qa-gate pass (`record` after /qa-gate, `mark` after the last QA command) also appends the
tree it passed for to a bounded local journal of the main checkout, so the console can tell
which commit had its tests pass before it was made. The journal holds ids and a timestamp only,
and writing it never fails the hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.console.backend.infrastructure.batch_git import QA_PASS_JOURNAL

from .test_qa_gate_require import HOOK, Project, git, project  # noqa: F401  (fixture)

JOURNAL = Path(".harness/.sandboxes/logs/qa-gate-passes.jsonl")


def _record(checkout: Path) -> subprocess.CompletedProcess[str]:
    """Run the record hook the /qa-gate skill runs, from ``checkout`` without a project dir."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return subprocess.run(
        [sys.executable, str(HOOK), "record"],
        cwd=checkout,
        env=env,
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _entries(main: Path) -> list[dict[str, object]]:
    path = main / JOURNAL
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_console_reads_the_journal_the_hook_writes() -> None:
    assert QA_PASS_JOURNAL == JOURNAL.as_posix()


def test_a_pass_on_uncommitted_work_names_the_tree_of_the_commit_made_from_it(
    project: Project,  # noqa: F811
) -> None:
    (project.main / ".harness" / ".sandboxes").mkdir(parents=True)
    (project.linked / "b.txt").write_text("b2\n")
    (project.linked / "c.txt").write_text("new\n")
    index_before = git(project.linked, "ls-files", "--stage")

    assert _record(project.linked).returncode == 0
    assert project.mark().returncode == 0

    # The hook reads the work and leaves the index of the checkout alone.
    assert git(project.linked, "ls-files", "--stage") == index_before
    git(project.linked, "add", "-A")
    git(project.linked, "commit", "-q", "-m", "after the pass")
    tree = git(project.linked, "rev-parse", "HEAD^{tree}")
    parent = git(project.linked, "rev-parse", "HEAD~1")
    entries = _entries(project.main)
    assert [entry["mode"] for entry in entries] == ["record", "mark"]
    for entry in entries:
        # Ids and a timestamp only: no command line, path or message.
        assert set(entry) == {"at", "mode", "head", "tree"}
        assert (entry["head"], entry["tree"]) == (parent, tree)
        assert isinstance(entry["at"], str) and entry["at"].endswith("+00:00")


def test_the_journal_is_written_only_beside_existing_sandboxes(
    project: Project,  # noqa: F811
) -> None:
    assert _record(project.linked).returncode == 0

    assert not (project.main / JOURNAL).exists()
    assert (project.linked / ".claude" / ".qa-gate" / "passed").is_file()


def test_a_full_journal_rotates_into_one_older_generation(
    project: Project,  # noqa: F811
) -> None:
    logs = project.main / JOURNAL.parent
    logs.mkdir(parents=True)
    (project.main / JOURNAL).write_text("x" * (64 * 1024) + "\n")

    assert _record(project.linked).returncode == 0

    assert len(_entries(project.main)) == 1
    rotated = project.main / f"{JOURNAL}.1"
    assert rotated.read_text().startswith("x")


@pytest.mark.parametrize("blocker", ["directory", "file"])
def test_an_unwritable_journal_never_fails_the_pass(
    project: Project,  # noqa: F811
    blocker: str,
) -> None:
    logs = project.main / JOURNAL.parent
    if blocker == "file":
        logs.parent.mkdir(parents=True)
        logs.write_text("not a directory")
    else:
        (project.main / JOURNAL).mkdir(parents=True)

    assert project.mark().returncode == 0
    assert (project.linked / ".claude" / ".qa-gate" / "passed").is_file()
