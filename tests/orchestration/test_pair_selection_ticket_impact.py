"""Strictness of the Release Gate pair selection: full > ticket-impact > ticket-diff (#1539, R8).

Real ledger and real Git through the fixtures of ``test_release_gate_pair``; no mocks.
"""

from __future__ import annotations

import unittest

from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.workflow import release_gate
from tests.orchestration import test_release_gate_pair as pair_tests
from tests.orchestration.test_integration_record import PublishedBranch

FULL = pair_tests.FULL
TICKET_DIFF = pair_tests.TICKET_DIFF
TICKET_IMPACT = "ticket-impact"


def _bugfix(
    target: str, qa_scope: str = TICKET_IMPACT, flag: bool = True
) -> JsonObject:
    return {
        "kind": "bugfix",
        "integration_ref": target,
        "bugfix": {"qa_scope": qa_scope, "target": target},
        "verification_plan_policy": {"ticket_diff_selection": flag},
    }


class PairSelectionTicketImpactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.branch = PublishedBranch()
        self.addCleanup(self.branch.close)
        self.pairs = pair_tests.ReleaseGatePairTests()
        self.pairs.branch = self.branch

    def test_pair_selection_of_a_bugfix_into_integration_or_release_is_ticket_impact(
        self,
    ) -> None:
        published = self.branch.publish()
        for index, target_ref in enumerate(("integration/web", "release/1.2")):
            with self.subTest(target_ref):
                batch = _bugfix(target_ref)
                required = release_gate.required_selection(self.branch.repo, batch)
                self.assertEqual(required, TICKET_IMPACT)
                target = str(index + 3) * 40

                stored = self.pairs.record(published["candidate"], target, required)

                self.assertEqual(stored["selection"], TICKET_IMPACT)
                self.assertEqual(
                    self.pairs.selection_of(published["candidate"], target),
                    TICKET_IMPACT,
                )
                self.assertTrue(
                    release_gate.selection_confirms(TICKET_IMPACT, required)
                )

    def test_pair_selection_ticket_diff_record_does_not_confirm_ticket_impact(
        self,
    ) -> None:
        published = self.branch.publish()
        target = "2" * 40
        stored = self.pairs.record(published["candidate"], target, TICKET_DIFF)

        with self.assertRaises(CoordinatorError) as raised:
            self.pairs.record(published["candidate"], target, TICKET_IMPACT)

        self.assertIn("selection", raised.exception.message)
        self.assertTrue(raised.exception.remedy.strip())
        self.assertEqual(self.pairs.stored_pair(published["candidate"], target), stored)
        self.assertFalse(release_gate.selection_confirms(TICKET_DIFF, TICKET_IMPACT))

    def test_pair_selection_strictness_order(self) -> None:
        self.assertEqual(
            release_gate.PAIR_SELECTIONS, (FULL, TICKET_IMPACT, TICKET_DIFF)
        )
        self.assertTrue(release_gate.selection_confirms(FULL, TICKET_IMPACT))
        self.assertTrue(release_gate.selection_confirms(TICKET_IMPACT, TICKET_DIFF))
        self.assertFalse(release_gate.selection_confirms(TICKET_IMPACT, FULL))

    def test_pair_selection_of_an_ordinary_batch_into_the_base_branch_is_full(
        self,
    ) -> None:
        batch: JsonObject = {
            "integration_ref": "master",
            "verification_plan_policy": {"ticket_diff_selection": True},
        }
        self.assertEqual(release_gate.required_selection(self.branch.repo, batch), FULL)

    def test_pair_selection_of_a_bugfix_follows_its_frozen_fields(self) -> None:
        repo = self.branch.repo
        cases = [
            ("qa_scope full", _bugfix("integration/web", qa_scope=FULL), FULL),
            ("flag off", _bugfix("release/1.2", flag=False), TICKET_IMPACT),
            ("target outside the prefixes", _bugfix("master"), FULL),
        ]
        for name, batch, expected in cases:
            with self.subTest(name):
                self.assertEqual(release_gate.required_selection(repo, batch), expected)
