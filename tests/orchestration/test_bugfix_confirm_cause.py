"""The confirm-cause decision (ADR 0052, section 2; R5): ``batch auto-decide`` confirms the cause
without a human only under approval_policy auto, outside a hotfix, with a red red_test and a root
cause equal to the ticket RCA; every other case waits for a human."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from harness.orchestration import coordinator
from harness.orchestration.core.utils import JsonObject

from ._bugfix_harness import GREEN_BODY, HOTFIX_TARGET, RED_BODY, BugfixBatchBase

CAUSE = "The parser drops the last line."


class ConfirmCauseTests(BugfixBatchBase):
    def _rca_file(
        self, root_cause: str = CAUSE, labels: list[str] | None = None
    ) -> str:
        path = Path(self.tmp) / "ticket-rca.json"
        path.write_text(
            json.dumps(
                {
                    "ticket": "#244",
                    "labels": ["bug", "rca::done"] if labels is None else labels,
                    "root_cause": root_cause,
                }
            ),
            encoding="utf-8",
        )
        return str(path)

    def _confirm(self, batch_id: str, rca_file: str | None) -> JsonObject:
        return coordinator.auto_decide(
            self._args(
                batch=batch_id,
                findings_file=None,
                commit_plan_file=None,
                bug_ticket=None,
                block_bypass=False,
                note=None,
                ticket_rca_file=rca_file,
            )
        )

    def _red_diagnosis(self, target: str | None = None) -> str:
        batch_id, _ = (
            self._submitted_diagnosis(RED_BODY)
            if target is None
            else self._submitted_diagnosis(RED_BODY, target)
        )
        self._red_test(batch_id)
        return batch_id

    def _pending_decision(self, batch_id: str) -> object:
        return self._batch_record(batch_id)["dispatches"][-1].get("decision")

    def _stop(self, batch_id: str) -> JsonObject:
        stop = self._batch_record(batch_id).get("auto_stop")
        self.assertIsInstance(stop, dict)
        return cast(JsonObject, stop)

    def test_confirm_cause_auto_accepts_a_root_cause_equal_to_the_ticket_rca(
        self,
    ) -> None:
        self._patch_config(approval_policy="auto")
        batch_id = self._red_diagnosis()

        self._confirm(batch_id, self._rca_file("  the parser DROPS the last\nline. "))

        batch = self._batch_record(batch_id)
        decision = batch["dispatches"][-1]["decision"]
        self.assertEqual(decision["decision"], "accept")
        self.assertEqual(decision["cause_confirmation"]["mode"], "auto")
        self.assertTrue(decision["cause_confirmation"]["rca_match"])
        self.assertEqual(batch["bugfix_stage"], "developer")

    def test_confirm_cause_auto_stops_on_a_root_cause_that_differs_from_the_ticket(
        self,
    ) -> None:
        self._patch_config(approval_policy="auto")
        batch_id = self._red_diagnosis()

        self._confirm(batch_id, self._rca_file("The lexer drops the last line."))

        self.assertIsNone(self._pending_decision(batch_id))
        stop = self._stop(batch_id)
        self.assertEqual(stop["reason"], "cause-confirmation-required")
        self.assertEqual(stop["evidence"]["reason"], "rca-mismatch")

    def test_confirm_cause_auto_stops_without_the_rca_done_label(self) -> None:
        self._patch_config(approval_policy="auto")
        batch_id = self._red_diagnosis()

        self._confirm(batch_id, self._rca_file(labels=["bug"]))

        self.assertIsNone(self._pending_decision(batch_id))
        self.assertEqual(self._stop(batch_id)["evidence"]["reason"], "rca-missing")

    def test_confirm_cause_auto_stops_on_a_hotfix(self) -> None:
        self._patch_config(approval_policy="auto")
        batch_id = self._red_diagnosis(HOTFIX_TARGET)

        self._confirm(batch_id, self._rca_file())

        self.assertIsNone(self._pending_decision(batch_id))
        self.assertEqual(self._stop(batch_id)["evidence"]["reason"], "hotfix")

    def test_confirm_cause_is_never_auto_accepted_under_milestone(self) -> None:
        self._patch_config(approval_policy="milestone")
        batch_id = self._red_diagnosis()

        self.assertIsNone(self._pending_decision(batch_id))
        self.assertEqual(self._batch_record(batch_id)["bugfix_stage"], "confirm-cause")

    def test_confirm_cause_by_a_human_accept_records_the_human_mode(self) -> None:
        batch_id = self._red_diagnosis()

        self._decide(batch_id, "accept")

        decision = self._batch_record(batch_id)["dispatches"][-1]["decision"]
        self.assertEqual(decision["cause_confirmation"]["mode"], "human")
        self.assertIsNone(decision["cause_confirmation"]["rca_match"])

    def test_confirm_cause_auto_retries_the_diagnosis_of_a_green_red_test(self) -> None:
        self._patch_config(approval_policy="auto")
        batch_id, _ = self._submitted_diagnosis(GREEN_BODY)
        self._red_test(batch_id)

        self._confirm(batch_id, self._rca_file())

        batch = self._batch_record(batch_id)
        self.assertEqual(batch["next_action"], "diagnose")
        self.assertEqual(self._routing(batch)["route"], "diagnose-retry")
        self.assertEqual(batch["bugfix_stage"], "diagnose")
