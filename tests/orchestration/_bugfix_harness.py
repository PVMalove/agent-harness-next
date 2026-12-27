"""A bugfix batch (ADR 0052) on a real ledger and real git, for the diagnostician tests."""

from __future__ import annotations

import json
import sys
from typing import cast
from unittest import mock

from harness.orchestration import coordinator
from harness.orchestration.core.utils import JsonObject

from ._coordinator_harness import ORCHESTRATION_ROOT, CoordinatorRetryRoutingBase, _git

SERVES = "harness.orchestration.workflow.bugfix.runtime_serves_bugfix"
TARGET = "integration/epic-x"
HOTFIX_TARGET = "release/2.2"
TEST_FILE = "tests/test_bug.py"
TEST_ID = f"{TEST_FILE}::test_bug"


class BugfixBatchBase(CoordinatorRetryRoutingBase):
    """The template repository plus the diagnostician manifest, ``test_paths``, ``test_runner``
    and the bugfix targets on ``origin``."""

    def setUp(self) -> None:
        super().setUp()
        roles = self.repo / ".harness" / "orchestration" / "roles"
        (roles / "diagnostician.md").write_text(
            (ORCHESTRATION_ROOT / "roles" / "diagnostician.md").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        project = self.repo / ".harness" / "project.json"
        data = json.loads(project.read_text(encoding="utf-8"))
        data["test_paths"] = ["tests/**"]
        data["test_runner"] = {
            "command": [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "{test_id}",
            ]
        }
        project.write_text(json.dumps(data), encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "diagnostician")
        _git(self.repo, "push", "origin", "master")
        for target in (TARGET, HOTFIX_TARGET):
            _git(self.repo, "push", "origin", f"master:{target}")

    def _create_bugfix_batch(self, target: str = TARGET) -> JsonObject:
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        plan = {**self._batch_plan(), "integration_ref": None}
        with mock.patch(SERVES, return_value=True):
            batch = coordinator.create_batch(
                self._args(**plan, kind="bugfix", target=target, qa_scope=None)
            )
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = cast(str, batch["batch_id"])
        return batch

    def _diagnostician(self, batch_id: str) -> JsonObject:
        """A started diagnostician dispatch of ``batch_id``."""
        brief = cast(JsonObject, self._dispatch(batch_id, "diagnostician")["brief"])
        self._start(brief["dispatch_id"])
        return brief

    def _commit_test(self, body: str, path: str = TEST_FILE) -> str:
        """Commit ``body`` as ``path`` in the batch worktree; return the commit SHA."""
        target = self.worktree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        _git(self.worktree, "add", path)
        _git(self.worktree, "commit", "-m", f"test: {path}")
        return _git(self.worktree, "rev-parse", "HEAD").strip()

    def _diagnostician_report(
        self, brief: JsonObject, commit: str, **overrides: object
    ) -> JsonObject:
        fields: JsonObject = {
            "commit_sha": commit,
            "changed_files": [TEST_FILE],
            "checks_run": [],
            "output": "red: python3 -m pytest tests/test_bug.py::test_bug fails with 1",
            "red_test": {"path": TEST_FILE, "test_id": TEST_ID},
            "root_cause": {
                "source": "ticket-rca",
                "statement": "The parser drops the last line.",
                "node": "1.2",
            },
            "commit_plan": [
                {
                    "id": "fix",
                    "summary": "fix the parser",
                    "expected_paths": ["services/**"],
                    "covers": [1],
                }
            ],
        }
        fields.update(overrides)
        return self._base_report(brief, "diagnostician", **fields)

    def _red_test(self, batch_id: str) -> JsonObject:
        return coordinator.run_red_test(self._args(batch=batch_id))

    def _submitted_diagnosis(
        self, body: str, target: str = TARGET
    ) -> tuple[str, JsonObject]:
        """A bugfix batch whose diagnostician committed ``body`` as the red test and reported it."""
        batch_id = cast(str, self._create_bugfix_batch(target)["batch_id"])
        brief = self._diagnostician(batch_id)
        commit = self._commit_test(body)
        self._submit(brief["dispatch_id"], self._diagnostician_report(brief, commit))
        return batch_id, brief


RED_BODY = "def test_bug():\n    assert 1 + 1 == 3\n"
GREEN_BODY = "def test_bug():\n    assert 1 + 1 == 2\n"
BROKEN_BODY = "import module_that_does_not_exist\n\n\ndef test_bug():\n    pass\n"
# A test that skips itself, as a runtime test does without a built harness-runtime (#1576).
SKIPPED_BODY = "import pytest\n\n\ndef test_bug():\n    pytest.skip('harness-runtime is not built')\n"
