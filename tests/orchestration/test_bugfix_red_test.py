"""The red test of a diagnostician report (ADR 0052, section 2; R4): ``report submit`` refuses a
red_test outside the project test paths, ``batch red-test`` runs it in a clean-room checkout of the
reported commit, and only a red result lets the confirm-cause accept pass."""

from __future__ import annotations

import unittest
from typing import cast
from unittest import mock

import pytest

from harness.orchestration import coordinator
from harness.orchestration.core import config
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.workflow import dispatch

from ._bugfix_harness import (
    BROKEN_BODY,
    GREEN_BODY,
    RED_BODY,
    SKIPPED_BODY,
    TEST_FILE,
    BugfixBatchBase,
)
from ._coordinator_harness import _git
from .runtime_store_support import runtime_binary


class DiagnosticianRedTestTests(BugfixBatchBase):
    def test_red_test_outside_the_project_test_paths_is_refused_at_submit(self) -> None:
        batch_id = cast(str, self._create_bugfix_batch()["batch_id"])
        brief = self._diagnostician(batch_id)
        commit = self._commit_test(RED_BODY)

        with self.assertRaises(CoordinatorError) as refused:
            self._submit(
                brief["dispatch_id"],
                self._diagnostician_report(
                    brief,
                    commit,
                    red_test={
                        "path": "services/check.py",
                        "test_id": "services/check.py::t",
                    },
                ),
            )

        self.assertIn("outside the project test paths", refused.exception.message)

    def test_red_test_path_escaping_the_test_paths_through_dot_dot_is_refused_at_submit(
        self,
    ) -> None:
        batch_id = cast(str, self._create_bugfix_batch()["batch_id"])
        brief = self._diagnostician(batch_id)
        commit = self._commit_test(RED_BODY)
        escaping = "tests/../services/check.py"

        with self.assertRaises(CoordinatorError) as refused:
            self._submit(
                brief["dispatch_id"],
                self._diagnostician_report(
                    brief,
                    commit,
                    red_test={"path": escaping, "test_id": f"{escaping}::t"},
                ),
            )

        self.assertIn("outside the project test paths", refused.exception.message)

    def test_red_test_id_escaping_its_path_through_dot_dot_is_refused_at_submit(
        self,
    ) -> None:
        batch_id = cast(str, self._create_bugfix_batch()["batch_id"])
        brief = self._diagnostician(batch_id)
        commit = self._commit_test(RED_BODY)

        with self.assertRaises(CoordinatorError) as refused:
            self._submit(
                brief["dispatch_id"],
                self._diagnostician_report(
                    brief,
                    commit,
                    red_test={
                        "path": TEST_FILE,
                        "test_id": f"{TEST_FILE}/../../services/check.py::t",
                    },
                ),
            )

        self.assertIn(f"is not a test id of {TEST_FILE!r}", refused.exception.message)

    def test_red_test_fields_are_refused_in_another_role_report(self) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        brief = cast(JsonObject, self._dispatch(batch_id, "architect")["brief"])
        self._start(brief["dispatch_id"])

        with self.assertRaises(CoordinatorError) as refused:
            self._submit(
                brief["dispatch_id"],
                self._base_report(
                    brief,
                    "architect",
                    red_test={"path": TEST_FILE, "test_id": f"{TEST_FILE}::test_bug"},
                ),
            )

        self.assertIn(
            "belong only to a diagnostician report", refused.exception.message
        )

    def test_a_green_red_test_is_recorded_and_its_accept_is_refused(self) -> None:
        batch_id, _ = self._submitted_diagnosis(GREEN_BODY)

        record = self._red_test(batch_id)

        self.assertEqual((record["result"], record["exit_code"]), ("green", 0))
        self.assertEqual(self._batch_record(batch_id)["bugfix_stage"], "diagnose")
        with self.assertRaises(CoordinatorError) as refused:
            self._decide(batch_id, "accept")
        self.assertIn("red_test is green", refused.exception.message)

    def test_a_green_red_test_is_retried_by_a_new_diagnosis(self) -> None:
        batch_id, _ = self._submitted_diagnosis(GREEN_BODY)
        self._red_test(batch_id)

        self._decide(
            batch_id, "retry", reason_category="requirements", note="the test passes"
        )

        batch = self._batch_record(batch_id)
        self.assertEqual(batch["next_action"], "diagnose")
        self.assertEqual(self._routing(batch)["route"], "diagnose-retry")
        self.assertEqual(
            self._dispatch(batch_id, "diagnostician")["brief"]["role"], "diagnostician"
        )

    def test_a_red_test_that_cannot_run_is_not_runnable(self) -> None:
        batch_id, _ = self._submitted_diagnosis(BROKEN_BODY)

        record = self._red_test(batch_id)

        self.assertEqual(record["result"], "not-runnable")
        with self.assertRaises(CoordinatorError):
            self._decide(batch_id, "accept")

    def test_a_red_red_test_moves_to_confirm_cause_and_its_accept_starts_the_developer(
        self,
    ) -> None:
        batch_id, _ = self._submitted_diagnosis(RED_BODY)

        record = self._red_test(batch_id)

        self.assertEqual((record["result"], record["exit_code"]), ("red", 1))
        self.assertEqual(self._batch_record(batch_id)["bugfix_stage"], "confirm-cause")
        self._decide(batch_id, "accept")
        batch = self._batch_record(batch_id)
        self.assertEqual(batch["bugfix_stage"], "developer")
        self.assertEqual(batch["next_action"], "developer")
        developer = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(developer["snapshot_commit"], record["commit_sha"])
        self.assertEqual(
            developer["accepted_design"]["red_test"]["test_id"], record["test_id"]
        )


class DiagnoseRetryRegressionTests(BugfixBatchBase):
    """Issue #1576: a diagnose-retry starts from the previous diagnostician commit, and a red test
    that runs no test is not-runnable, not green."""

    def _diagnostician_preflight(self, batch_id: str) -> JsonObject:
        planned = config._config
        with (
            mock.patch.object(dispatch, "_configured", return_value=True),
            mock.patch.object(
                config,
                "_config",
                lambda repo: {
                    **planned(repo),
                    "assignment_plans": {"diagnostician": {"runtimes": {"claude": {}}}},
                },
            ),
        ):
            return coordinator.preflight_dispatch(
                self._args(
                    batch=batch_id,
                    role="diagnostician",
                    purpose="work",
                    runtime="claude",
                    candidate_commit=None,
                    worktree=str(self.worktree),
                )
            )

    def check_diagnose_retry_starts_from_the_previous_diagnostician_commit(
        self,
    ) -> None:
        batch_id, _ = self._submitted_diagnosis(GREEN_BODY)
        previous = _git(self.worktree, "rev-parse", "HEAD").strip()
        self._red_test(batch_id)
        self._decide(
            batch_id, "retry", reason_category="requirements", note="the test passes"
        )

        preview = self._diagnostician_preflight(batch_id)
        retry = self._dispatch(batch_id, "diagnostician")["brief"]

        self.assertEqual(preview["worker_snapshot_commit"], previous)
        self.assertEqual(retry["snapshot_commit"], previous)

    def test_a_skipped_red_test_is_not_runnable(self) -> None:
        batch_id, _ = self._submitted_diagnosis(SKIPPED_BODY)

        record = self._red_test(batch_id)

        self.assertEqual(record["result"], "not-runnable")
        with self.assertRaises(CoordinatorError):
            self._decide(batch_id, "accept")


@pytest.mark.fmea
def test_a_diagnose_retry_starts_from_the_previous_diagnostician_commit() -> None:
    """FMEA diagnose-retry-snapshot-mismatch: the retry pins the previous diagnostician commit."""
    # The case runs under unittest, which turns a pytest skip into an error: settle the runtime
    # binary here, so the test skips without it as the other runtime tests do.
    runtime_binary()
    case = DiagnoseRetryRegressionTests(
        "check_diagnose_retry_starts_from_the_previous_diagnostician_commit"
    )
    result = unittest.TestResult()
    case.run(result)

    assert result.wasSuccessful(), result.failures + result.errors
