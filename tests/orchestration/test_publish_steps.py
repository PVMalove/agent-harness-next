"""The steps of ``dispatch publish`` in the dispatch's worker log, the file the console reads.

Real ledger and real Git (a local bare remote) through the coordinator CLI functions; no mocks.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.worker_observation import (
    external_log_path,
    read_structured_steps,
)
from tests.orchestration.test_integration_record import PublishedBranch, _git


def _steps(repo: Path, brief: JsonObject) -> list[tuple[str, str]]:
    path, reason = external_log_path(repo, brief)
    assert path is not None, reason
    page = read_structured_steps(path, 0, 1 << 20)
    steps = page["steps"]
    assert isinstance(steps, list)
    return [(str(step["kind"]), str(step["text"])) for step in steps]


class PublishStepsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.branch = PublishedBranch()
        self.addCleanup(self.branch.close)
        self.fx = self.branch.fixture

    def _publish_brief(self) -> tuple[JsonObject, str]:
        batch_id = self.fx._create_batch()["batch_id"]
        self.fx._accepted_architect(batch_id)
        candidate = self.fx._accepted_candidate(batch_id, "x")
        self.fx._accepted_review_and_qa(batch_id, candidate)
        brief = self.fx._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]
        return brief, candidate

    def test_a_publish_logs_its_checks_its_push_and_its_outcome(self) -> None:
        brief, candidate = self._publish_brief()

        coordinator.publish_dispatch(
            self.branch.args(dispatch=brief["dispatch_id"], remote="origin")
        )

        steps = _steps(self.branch.repo, brief)
        self.assertEqual(
            [kind for kind, _ in steps],
            [
                "system",
                "tool",
                "tool-result",
                "tool",
                "tool-result",
                "tool",
                "tool-result",
                "result",
            ],
        )
        self.assertIn(candidate[:12], steps[0][1])
        self.assertEqual(
            [text for kind, text in steps if kind == "tool"],
            ["release-gate", "operation-access", "git push"],
        )
        self.assertIn(f"origin/{brief['branch']}", steps[-1][1])
        self.assertIn(candidate, steps[-1][1])

    def test_a_refused_publish_logs_the_refusal_as_an_error(self) -> None:
        brief, _ = self._publish_brief()
        # The remote is gone: the push, or a check before it, refuses the publish.
        _git(
            self.branch.repo,
            "remote",
            "set-url",
            "origin",
            str(self.branch.repo / "missing.git"),
        )

        with self.assertRaises(CoordinatorError) as refused:
            coordinator.publish_dispatch(
                self.branch.args(dispatch=brief["dispatch_id"], remote="origin")
            )

        steps = _steps(self.branch.repo, brief)
        self.assertEqual(steps[0][0], "system")
        self.assertEqual(steps[-1], ("error", str(refused.exception)))


if __name__ == "__main__":
    unittest.main()
