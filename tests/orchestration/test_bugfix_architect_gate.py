"""The coding gate of a batch (ADR 0052, section 2; R6): a bugfix batch starts with the
diagnostician and needs an accepted confirm-cause decision before a coding dispatch; an ordinary
batch keeps the accepted-architect gate."""

from __future__ import annotations

from harness.orchestration.core.utils import CoordinatorError

from ._bugfix_harness import BugfixBatchBase


class BugfixArchitectGateTests(BugfixBatchBase):
    def test_architect_gate_refuses_a_developer_of_a_bugfix_batch_without_confirm_cause(
        self,
    ) -> None:
        batch_id = self._create_bugfix_batch()["batch_id"]

        with self.assertRaises(CoordinatorError) as refused:
            self._dispatch(batch_id, "developer")

        self.assertIn("confirm-cause", refused.exception.message)

    def test_architect_gate_keeps_the_architect_requirement_of_an_ordinary_batch(
        self,
    ) -> None:
        batch_id = self._create_batch()["batch_id"]

        with self.assertRaises(CoordinatorError) as refused:
            self._dispatch(batch_id, "developer")

        self.assertIn("architect", refused.exception.message)
        self.assertNotIn("confirm-cause", refused.exception.message)

    def test_architect_gate_starts_a_bugfix_batch_with_the_diagnostician_in_test_paths(
        self,
    ) -> None:
        batch_id = self._create_bugfix_batch()["batch_id"]

        brief = self._dispatch(batch_id, "diagnostician")["brief"]

        self.assertEqual(brief["role"], "diagnostician")
        self.assertEqual(brief["write_paths"], ["tests/**"])

    def test_architect_gate_refuses_an_architect_in_a_bugfix_batch(self) -> None:
        batch_id = self._create_bugfix_batch()["batch_id"]

        with self.assertRaises(CoordinatorError):
            self._dispatch(batch_id, "architect")

    def test_architect_gate_refuses_a_diagnostician_in_an_ordinary_batch(self) -> None:
        batch_id = self._create_batch()["batch_id"]

        with self.assertRaises(CoordinatorError):
            self._dispatch(batch_id, "diagnostician")
