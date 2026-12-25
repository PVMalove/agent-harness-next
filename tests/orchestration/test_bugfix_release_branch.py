"""``batch release-branch`` (#1542, R10): after a human 'yes' a missing ``release/X.Y`` is created
from the newest tag of its line and pushed; an existing branch never moves; without the command a
hotfix batch for the line is never created."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest import mock

from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError

from ._coordinator_harness import CoordinatorLedgerMigrationBase, _git, _ns

SERVES = "harness.orchestration.workflow.bugfix.runtime_serves_bugfix"


class ReleaseBranchTests(CoordinatorLedgerMigrationBase):
    def setUp(self) -> None:
        super().setUp()
        self.tags: dict[str, str] = {}
        for tag in ("v2.1.0", "v2.2.0", "v2.2.3", "v2.3.0"):
            (self.repo / "VERSION").write_text(tag, encoding="utf-8")
            _git(self.repo, "add", "VERSION")
            _git(self.repo, "commit", "-m", tag)
            _git(self.repo, "tag", "-a", tag, "-m", tag)
            self.tags[tag] = _git(self.repo, "rev-parse", "HEAD")
        _git(self.repo, "push", "origin", "master", "--tags")

    def _release(self, **overrides: object) -> argparse.Namespace:
        values: dict[str, object] = {
            "repo": str(self.repo),
            "line": "2.2",
            "confirmed_by": "maintainer",
            "remote": "origin",
        }
        values.update(overrides)
        return _ns(**values)

    def _remote_tip(self, branch: str) -> str:
        return _git(self.tmp / "origin.git", "rev-parse", f"refs/heads/{branch}")

    def _batches(self) -> list[Path]:
        return sorted((self._records_root() / "batches").glob("*.json"))

    def _create_hotfix_batch(self) -> dict[str, object]:
        worktree = self.tmp / "worktree"
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            "feature/issue-7-fix",
            str(worktree),
            "master",
        )
        args = _ns(
            repo=str(self.repo),
            state_dir=str(self.state_dir),
            ticket="#7",
            goal=None,
            branch="feature/issue-7-fix",
            worktree=str(worktree),
            allowed_path=["**"],
            integration_ref=None,
            definition_of_done=["fix the bug"],
            prohibited_change=["secrets"],
            required_gate=None,
            dependency=None,
            expected_file=["services/x.py"],
            expected_service=["core"],
            expected_changed_lines=10,
            expected_context_tokens=None,
            kind="bugfix",
            target="release/2.2",
            qa_scope=None,
        )
        with mock.patch(SERVES, return_value=True):
            return coordinator.create_batch(args)

    def test_release_branch_is_created_from_the_newest_tag_of_its_line(self) -> None:
        result = coordinator.create_release_branch(self._release())

        assert result["created"] is True
        assert result["branch"] == "release/2.2"
        assert result["tag"] == "v2.2.3"
        assert result["sha"] == self.tags["v2.2.3"]
        assert self._remote_tip("release/2.2") == self.tags["v2.2.3"]

    def test_release_branch_that_exists_is_never_moved(self) -> None:
        _git(
            self.repo, "push", "origin", f"{self.tags['v2.2.0']}:refs/heads/release/2.2"
        )

        result = coordinator.create_release_branch(self._release())

        assert result["created"] is False
        assert result["sha"] == self.tags["v2.2.0"]
        assert self._remote_tip("release/2.2") == self.tags["v2.2.0"]

    def test_release_branch_of_an_unreleased_line_or_without_a_confirmation_is_refused(
        self,
    ) -> None:
        for overrides in ({"line": "3.0"}, {"line": "2"}, {"confirmed_by": " "}):
            with self.assertRaises(CoordinatorError, msg=str(overrides)):
                coordinator.create_release_branch(self._release(**overrides))
        listed = _git(self.tmp / "origin.git", "branch", "--list", "release/*")
        assert listed == ""

    def test_release_branch_refused_means_no_hotfix_batch(self) -> None:
        before = self._batches()

        with self.assertRaises(CoordinatorError):
            self._create_hotfix_batch()

        assert self._batches() == before

    def test_release_branch_confirmed_lets_the_hotfix_batch_start_from_the_tag(
        self,
    ) -> None:
        coordinator.create_release_branch(self._release())

        created = self._create_hotfix_batch()

        path = self._records_root() / "batches" / f"{created['batch_id']}.json"
        batch = json.loads(path.read_text(encoding="utf-8"))
        assert batch["integration_ref"] == "release/2.2"
        assert batch["bugfix"]["target"] == "release/2.2"


def test_release_branch_command_requires_the_confirmation() -> None:
    parser = coordinator.parser()
    parsed = parser.parse_args(
        ["batch", "release-branch", "--line", "2.2", "--confirmed-by", "maintainer"]
    )
    assert (parsed.line, parsed.confirmed_by, parsed.remote) == (
        "2.2",
        "maintainer",
        "origin",
    )
    assert parsed.handler is coordinator.create_release_branch
    try:
        parser.parse_args(["batch", "release-branch", "--line", "2.2"])
    except SystemExit:
        return
    raise AssertionError("--confirmed-by must be required")
