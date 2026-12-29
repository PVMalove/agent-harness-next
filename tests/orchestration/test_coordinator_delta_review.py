"""Coordinator delta-review, carried-items, and fix-forward tests."""

from __future__ import annotations
import hashlib
import json
import unittest
from pathlib import Path
from typing import cast
from unittest import mock
from harness.orchestration import (
    coordinator,
    operational_guards,
)
from harness.orchestration.core import git_utils, utils
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    ledger_ops,
)
from harness.orchestration.workflow import (
    carried_items,
    commit_plan,
    decisions,
    delta_review,
    fix_forward,
    dispatch,
    history,
    reports,
    supersede,
)

from tests.orchestration._coordinator_harness import (
    CoordinatorRetryRoutingBase,
    _git,
    _ns,
)


class CoordinatorDeltaReviewTests(CoordinatorRetryRoutingBase):
    def test_a_confirmed_architect_report_never_accepted_is_carried_without_a_new_architect(
        self,
    ) -> None:
        source, architect, entries = self._abandoned_with_unaccepted_architect()
        self.assertIsNone(self._batch_record(source)["abandoned"]["last_accepted"])

        batch = self._supersede(source, **self._architect_confirmation(architect))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        reference = {
            "batch_id": source,
            "dispatch_id": architect["dispatch_id"],
            "report": architect["report"],
            "report_sha256": architect["report_sha256"],
            "commit_plan_sha256": commit_plan.plan_sha256(entries),
            "confirmed_by": "Reviewer",
            "confirmed_at": self.APPROVED_AT,
        }
        link = batch["supersedes"]
        self.assertEqual(
            (
                link["architect"],
                link["last_accepted"],
                link["start_commit"],
                link["rebase_target_commit"],
            ),
            (reference, None, None, None),
        )
        self.assertEqual(
            (batch["commit_plan"], batch["next_action"]), (entries, "developer")
        )
        (audit,) = self._decision_audits(batch["batch_id"])
        self.assertEqual(audit["evidence"]["architect"], reference)

        brief = self._dispatch(batch["batch_id"], "developer")["brief"]

        self.assertEqual(brief["commit_plan"], entries)
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual([item["role"] for item in stored["dispatches"]], ["developer"])

    def test_a_report_batch_abandon_closed_without_a_decision_is_carried(self) -> None:
        """Issue #1685: ``batch abandon`` closes the undecided report, and the report stays valid."""
        source, architect, entries = self._abandoned_with_unaccepted_architect(decided=False)
        self.assertEqual((architect["state"], architect.get("decision")), ("abandoned", None))

        batch = self._supersede(source, **self._architect_confirmation(architect))

        carried = batch["supersedes"]["architect"]
        self.assertEqual(
            (carried["batch_id"], carried["dispatch_id"], carried["report_sha256"]),
            (source, architect["dispatch_id"], architect["report_sha256"]),
        )
        self.assertEqual(
            (batch["commit_plan"], batch["next_action"]), (entries, "developer")
        )
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(brief["commit_plan"], entries)

    def test_a_report_the_auto_policy_stopped_on_is_carried_after_batch_abandon(self) -> None:
        """Issue #1685 as reported: the policy cannot decide the report, and a human abandons."""
        source = self._auto_batch()
        brief = self._auto_dispatch("architect")
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                blockers={"status": "present", "details": "the plan needs a human"},
            ),
        )
        self._auto_decide()
        stop = self._batch_record(source)["auto_stop"]
        self.assertEqual(
            (stop["category"], stop["reason"]), ("no-automatic-route", "unknown-reason")
        )
        closed = coordinator.abandon_batch(
            self._args(batch=source, reason="split the ticket", **self._approval())
        )
        self.assertEqual(closed["abandoned_dispatches"], [brief["dispatch_id"]])
        (architect,) = self._batch_record(source)["dispatches"]

        batch = self._supersede(source, **self._architect_confirmation(architect))

        self.assertEqual(
            (batch["supersedes"]["architect"]["dispatch_id"], batch["next_action"]),
            (brief["dispatch_id"], "developer"),
        )

    def test_an_architect_without_a_report_is_not_carried(self) -> None:
        source = cast(str, self._create_batch()["batch_id"])
        dispatch_id = self._dispatch(source, "architect")["brief"]["dispatch_id"]
        coordinator.abandon_batch(
            self._args(batch=source, reason="the worker died", **self._approval())
        )
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(
                self._args(
                    **self._superseding_plan(
                        source,
                        **self._architect_confirmation(
                            {"dispatch_id": dispatch_id, "report_sha256": "0" * 64}
                        ),
                    )
                )
            )

        self.assertIn("not a reported architect dispatch", refused.exception.message)
        self.assertIn(f"'dispatch status --batch {source}'", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)

    def test_an_architect_report_is_not_carried_without_a_human_confirmation_of_its_bytes(
        self,
    ) -> None:
        source, architect, _ = self._abandoned_with_unaccepted_architect()
        before = self._ledger_bytes()

        for label, plan, message in (
            (
                "no confirmer",
                self._superseding_plan(
                    source,
                    **self._architect_confirmation(
                        architect, architect_confirmed_by=None
                    ),
                ),
                "requires a human confirmation",
            ),
            (
                "no report digest",
                self._superseding_plan(
                    source,
                    **self._architect_confirmation(
                        architect, architect_report_sha256=None
                    ),
                ),
                "requires a human confirmation",
            ),
            (
                "a policy confirmer",
                self._superseding_plan(
                    source,
                    **self._architect_confirmation(
                        architect, architect_confirmed_by="policy:auto"
                    ),
                ),
                "--architect-confirmed-by is a human, never a policy",
            ),
            (
                "a dispatch the abandoned batch does not hold",
                self._superseding_plan(
                    source,
                    **self._architect_confirmation(
                        architect, carry_architect="dispatch-unknown"
                    ),
                ),
                "not a reported architect dispatch",
            ),
            (
                "another report digest",
                self._superseding_plan(
                    source,
                    **self._architect_confirmation(
                        architect, architect_report_sha256="0" * 64
                    ),
                ),
                "does not match the report_sha256",
            ),
            (
                "a confirmation without --supersedes",
                self._superseding_plan(
                    None,
                    approved_by=None,
                    approved_at=None,
                    **self._architect_confirmation(architect),
                ),
                "--carry-architect",
            ),
        ):
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    coordinator.create_batch(self._args(**plan))

                self.assertIn(message, refused.exception.message)
                self.assertTrue(refused.exception.remedy)
                self.assertEqual(self._ledger_bytes(), before)

    def test_a_blocked_architect_report_is_not_carried(self) -> None:
        source = cast(str, self._create_batch()["batch_id"])
        brief = self._dispatch(source, "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                outcome="blocked",
                blockers={"status": "present", "details": "the plan needs a decision"},
            ),
        )
        self._decide(source, "abandon", reason="the architect stopped")
        architect = next(
            item
            for item in self._batch_record(source)["dispatches"]
            if item["role"] == "architect"
        )
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(
                self._args(
                    **self._superseding_plan(
                        source, **self._architect_confirmation(architect)
                    )
                )
            )

        self.assertIn("not completed", refused.exception.message)
        self.assertIn("without --carry-architect", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)

    def test_a_carried_architect_report_is_carried_again_from_the_batch_that_carried_it(
        self,
    ) -> None:
        first, architect, entries = self._abandoned_with_unaccepted_architect()
        second = cast(
            str,
            self._supersede(first, **self._architect_confirmation(architect))[
                "batch_id"
            ],
        )
        coordinator.approve_batch(self._args(batch=second, **self._approval()))
        coordinator.abandon_batch(
            self._args(
                batch=second, reason="the developer cannot start", **self._approval()
            )
        )

        third = self._supersede(second, **self._architect_confirmation(architect))

        carried = third["supersedes"]["architect"]
        self.assertEqual(
            (
                third["supersedes"]["batch_id"],
                carried["batch_id"],
                carried["dispatch_id"],
                carried["report_sha256"],
            ),
            (second, first, architect["dispatch_id"], architect["report_sha256"]),
        )
        self.assertEqual(
            (third["commit_plan"], third["next_action"]), (entries, "developer")
        )

    def test_an_architect_report_is_not_carried_into_another_definition_of_done(
        self,
    ) -> None:
        source, architect, _ = self._abandoned_with_unaccepted_architect()
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(
                self._args(
                    **self._superseding_plan(
                        source,
                        definition_of_done=["route retries by cause", "log the route"],
                        **self._architect_confirmation(architect),
                    )
                )
            )

        self.assertIn("Definition of Done", refused.exception.message)
        self.assertIn("without --carry-architect", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)

    def test_a_carried_plan_must_fit_the_scope_of_the_superseding_batch(self) -> None:
        entries = [
            {
                "id": "route-retries",
                "summary": "implement route-retries",
                "expected_paths": ["services/x.py", "docs/routes.md"],
                "covers": [1],
            }
        ]
        source, architect, _ = self._abandoned_with_unaccepted_architect(
            allowed=["services/**", "docs/**"], entries=entries
        )
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(
                self._args(
                    **self._superseding_plan(
                        source,
                        allowed_path=["services/**"],
                        **self._architect_confirmation(architect),
                    )
                )
            )

        self.assertIn("docs/routes.md", refused.exception.message)
        self.assertIn("--allowed-path", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)

        batch = self._supersede(
            source,
            allowed_path=["services/**", "docs/**", "tests/**"],
            **self._architect_confirmation(architect),
        )

        self.assertEqual(
            (batch["commit_plan"], batch["next_action"]), (entries, "developer")
        )
        self.assertEqual(
            batch["supersedes"]["architect"]["dispatch_id"], architect["dispatch_id"]
        )

    def test_an_accepted_architect_alone_is_carried_and_the_developer_starts_at_the_base(
        self,
    ) -> None:
        source = cast(str, self._create_batch()["batch_id"])
        self._reported_architect(source)
        entries = [self._plan_entry("route-retries", [1])]
        self._decide(source, "accept", commit_plan_file=self._plan_file(entries))
        self._abandon_after_a_blocked_developer(source)
        architect = next(
            item
            for item in self._batch_record(source)["dispatches"]
            if item["role"] == "architect"
        )
        self.assertEqual(
            self._batch_record(source)["abandoned"]["last_accepted"],
            {
                "dispatch_id": architect["dispatch_id"],
                "role": "architect",
                "candidate_commit": None,
            },
        )

        batch = self._supersede(source)
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        link = batch["supersedes"]
        self.assertEqual(
            (
                link["architect"]["dispatch_id"],
                link["architect"]["commit_plan_sha256"],
                link["start_commit"],
                link["rebase_target_commit"],
            ),
            (architect["dispatch_id"], commit_plan.plan_sha256(entries), None, None),
        )
        self.assertEqual(
            (batch["commit_plan"], batch["next_action"]), (entries, "developer")
        )
        routing = batch["coordinator_decisions"][0]["routing"]
        self.assertEqual(
            (routing["next_role"], routing["candidate_commit"]), ("developer", None)
        )
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(
            (
                brief["snapshot_commit"],
                brief["rebase_target_commit"],
                brief["transition"]["next_action"],
                brief["commit_plan"],
            ),
            (stored["base_commit"], None, "developer", entries),
        )
        self.assertEqual([item["role"] for item in stored["dispatches"]], ["developer"])

    def test_a_carried_architect_reference_is_handed_on_by_a_superseding_source(
        self,
    ) -> None:
        reference = {
            "batch_id": "batch-first",
            "dispatch_id": "dispatch-architect",
            "report": "reports/dispatch-architect.json",
            "report_sha256": "0" * 64,
            "commit_plan_sha256": None,
        }
        root = ledger_ops._state_root(self._args(), self.repo)
        source: JsonObject = {
            "batch_id": "batch-second",
            "dispatches": [],
            "supersedes": {"architect": reference},
        }

        carried = supersede._architect_reference(root, source)

        self.assertEqual(carried, reference)
        self.assertIsNone(
            supersede._architect_reference(root, {**source, "supersedes": None})
        )

    def test_a_carried_items_record_edited_after_it_was_attached_is_refused(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept", findings_file=self._findings_file())
        stored = self._batch_record(batch["batch_id"])
        stored["carried_items"][0]["summary"] = "nothing to see"

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "carried_items record failed"
        ):
            history._validate_operational_batch_fields(stored)

    def test_a_brief_whose_carried_items_left_its_transition_is_refused(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        _, candidate, changed = self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept", findings_file=self._findings_file())
        self._assess(batch["batch_id"], candidate, changed)
        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        root = ledger_ops._state_root(self._args(), self.repo)
        stored = ledger_ops._load_dispatch(root, review["dispatch_id"])
        legacy = {key: value for key, value in stored.items() if key != "carried_items"}
        legacy["transition"] = {
            key: value
            for key, value in stored["transition"].items()
            if key != "carried_items_sha256"
        }
        legacy["transition_digest"] = operational_guards.transition_digest(
            legacy["transition"]
        )
        legacy["coordinator_approval"] = {
            **stored["coordinator_approval"],
            "transition_digest": legacy["transition_digest"],
        }
        emptied = {**stored, "carried_items": {}}

        def validate(record: JsonObject) -> None:
            current = ledger_ops._load_batch(root, batch["batch_id"])
            current["dispatches"][-1]["brief_sha256"] = hashlib.sha256(
                utils._canonical(record).encode("utf-8")
            ).hexdigest()
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, current, record
            )

        validate(legacy)
        with self.assertRaisesRegex(coordinator.CoordinatorError, "carried items"):
            validate(emptied)

    def test_a_review_that_leaves_a_carried_item_unclosed_is_not_clean(self) -> None:
        for carried in (
            None,
            {"coordinator-finding-1": "unverified"},
            {"coordinator-finding-1": "open"},
        ):
            with self.subTest(carried=carried):
                self._reset()
                candidate = self._carried_review_candidate()
                self._reported_review(self.batch_id, candidate, carried=carried)

                packet = coordinator.decision_packet(
                    self._args(batch=self.batch_id, dispatch=None)
                )
                status = (
                    "omitted" if carried is None else carried["coordinator-finding-1"]
                )
                self.assertEqual(
                    [
                        (row["item_id"], row["status"])
                        for row in packet["carried_items"]
                    ],
                    [("coordinator-finding-1", status)],
                )
                self.assertEqual(packet["carried_items_gap"], ["coordinator-finding-1"])
                with self.assertRaises(coordinator.CoordinatorError) as plain:
                    self._decide(self.batch_id, "accept")
                self.assertIn("coordinator-finding-1", plain.exception.message)
                self.assertIn("override-warning", plain.exception.remedy)
                for note in (None, "none"):
                    with self.assertRaisesRegex(
                        coordinator.CoordinatorError, "requires a recorded note"
                    ):
                        self._override(note)

                decided = self._override("verified by hand against services/x.py")

                decision = decided["coordinator_decisions"][-1]
                self.assertEqual(decision["decision"], "override-warning")
                self.assertEqual(
                    decision["carried_items_gap"], ["coordinator-finding-1"]
                )
                self.assertEqual(decided["next_action"], "qa")
                root = ledger_ops._state_root(self._args(), self.repo)
                self.assertEqual(
                    carried_items.open_coordinator_findings(root, decided), []
                )

    def test_a_review_closing_every_carried_item_is_clean(self) -> None:
        candidate = self._carried_review_candidate()
        self._reported_review(
            self.batch_id, candidate, carried={"coordinator-finding-1": "closed"}
        )

        packet = coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=None)
        )
        decided = self._decide(self.batch_id, "accept")

        self.assertEqual(packet["carried_items_gap"], [])
        self.assertEqual(packet["carried_items"][0]["status"], "closed")
        self.assertEqual(decided["next_action"], "qa")
        self.assertNotIn("carried_items_gap", decided["coordinator_decisions"][-1])

    def test_a_retry_with_carried_items_records_the_fix_forward_route(self) -> None:
        candidate = self._reported_review_with_items()
        preview = self._packet()["route_preview"]["retry"]

        decided = self._decide(self.batch_id, "retry")

        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=candidate,
            route="fix-forward",
        )
        self.assertEqual(preview["route"], "fix-forward")
        self.assertIn(
            "fix-forward: new commits on top of the candidate close the carried items "
            "coordinator-finding-1, review-finding-1 without rewriting history",
            routing["rationale"],
        )
        self.assertEqual(decided["required_next_role"], "developer")
        self.assertEqual(decisions._developer_retry_count(decided), 1)
        self.assertEqual(
            self._decision_audits(self.batch_id)[-1]["route"], "fix-forward"
        )

    def test_a_retry_without_carried_items_keeps_the_developer_retry_route(
        self,
    ) -> None:
        for stage in ("developer", "code-review"):
            with self.subTest(stage=stage):
                self._reset()
                batch_id = cast(str, self._create_batch()["batch_id"])
                self._accepted_architect(batch_id)
                if stage == "developer":
                    self._reported_developer(batch_id)
                else:
                    reviewed = self._accepted_candidate(batch_id)
                    self._reported_review(batch_id, reviewed)

                decided = self._decide(batch_id, "retry", reason_category="code")

                routing = self._routing(decided)
                self.assertEqual(
                    (routing["route"], routing["retry_item_ids"]),
                    ("developer-retry", []),
                )
                self.assertNotIn("fix-forward", routing["rationale"])

    def test_a_retry_report_closing_every_carried_item_is_clean(self) -> None:
        _, brief = self._fix_forward_brief()
        self._start(brief["dispatch_id"])
        fix, report = self._fix_report(brief)

        self._submit(brief["dispatch_id"], report)
        packet = self._packet()

        self.assertEqual(packet["carried_items_gap"], [])
        self.assertEqual(
            [
                (row["item_id"], row["status"], row["evidence"])
                for row in packet["carried_items"]
            ],
            [(item_id, "closed", fix) for item_id in self.RETRY_ITEMS],
        )
        self.assertEqual(self._pending_auto_policy(), "auto")
        decided = self._decide(self.batch_id, "accept")
        self.assertNotIn("carried_items_gap", decided["coordinator_decisions"][-1])

    def test_a_retry_report_must_map_each_carried_item_once_to_its_own_commits(
        self,
    ) -> None:
        reviewed, brief = self._fix_forward_brief()
        self._start(brief["dispatch_id"])
        fix, report = self._fix_report(brief)
        closed = {"item_id": "coordinator-finding-1", "commits": [fix]}
        review_closed = {"item_id": "review-finding-1", "commits": [fix]}
        for closure, refusal in (
            (None, "carried_item_closure is missing"),
            ({"item_id": "review-finding-1"}, "must be a list"),
            ([closed, {"item_id": "review-finding-1"}], "must be {item_id, commits}"),
            (
                [
                    closed,
                    review_closed,
                    {"item_id": "review-finding-2", "commits": [fix]},
                ],
                "'review-finding-2', which the brief did not carry",
            ),
            ([closed, review_closed, closed], "or the report already mapped"),
            ([closed], r"no record for carried items \['review-finding-1'\]"),
            (
                [closed, {"item_id": "review-finding-1", "not_closed": " "}],
                "review-finding-1 is not_closed without a reason",
            ),
            (
                [closed, {"item_id": "review-finding-1", "commits": []}],
                "non-empty list of commit SHAs",
            ),
            (
                [closed, {"item_id": "review-finding-1", "commits": ["f" * 40]}],
                "not the hexadecimal SHA of a commit",
            ),
            (
                [closed, {"item_id": "review-finding-1", "commits": [reviewed]}],
                "names commits that neither this dispatch nor an earlier attempt",
            ),
        ):
            with self.subTest(refusal=refusal):
                invalid = {**report, "carried_item_closure": closure}
                if closure is None:
                    del invalid["carried_item_closure"]
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, refusal
                ) as raised:
                    self._submit(brief["dispatch_id"], invalid)
                self.assertTrue(raised.exception.remedy.strip())
                if closure == [closed]:
                    self.assertIn("review-finding-1", raised.exception.remedy)

        self.assertEqual(
            self._submit(brief["dispatch_id"], report)["state"], "reported"
        )

    def test_a_closure_belongs_only_to_a_retry_report_whose_brief_carried_items(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        initial = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(initial["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        closure = [{"item_id": "coordinator-finding-1", "commits": [candidate]}]
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "belongs only to a developer-retry report"
        ):
            self._submit(
                initial["dispatch_id"],
                self._developer_report(
                    initial, candidate, changed, carried_item_closure=closure
                ),
            )
        self._submit(
            initial["dispatch_id"], self._developer_report(initial, candidate, changed)
        )
        self._decide(batch["batch_id"], "retry", reason_category="code")
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(retry["carried_items"], {})
        self._start(retry["dispatch_id"])
        fix, report = self._fix_report(retry)

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "belongs only to a developer-retry report"
        ):
            self._submit(
                retry["dispatch_id"],
                {**report, "carried_item_closure": []},
            )
        self.assertEqual(
            self._submit(retry["dispatch_id"], report)["state"], "reported"
        )

    def test_a_retry_report_recorded_without_its_closure_is_decided_as_a_carried_gap(
        self,
    ) -> None:
        """A completed developer-retry report recorded before #503 has no carried_item_closure.
        A new submit of it is refused, but the recorded report is still decided: every carried item
        is an omitted gap, so accept is refused while override-warning and abandon are not."""
        for decision, extra in (
            ("override-warning", {"note": "the items are closed by the fix commit"}),
            ("abandon", {"reason": "superseded by a fresh plan"}),
        ):
            with self.subTest(decision=decision):
                self._reset()
                _, brief = self._fix_forward_brief()
                self._start(brief["dispatch_id"])
                _, report = self._fix_report(brief)
                del report["carried_item_closure"]
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "carried_item_closure is missing"
                ):
                    self._submit(brief["dispatch_id"], report)
                with mock.patch.object(carried_items, "require_closure"):
                    self._submit(brief["dispatch_id"], report)

                packet = self._packet()
                self.assertEqual(packet["carried_items_gap"], self.RETRY_ITEMS)
                self.assertEqual(
                    [
                        (row["status"], row["evidence"])
                        for row in packet["carried_items"]
                    ],
                    [("omitted", None)] * len(self.RETRY_ITEMS),
                )
                self.assertIsNone(self._pending_auto_policy())
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "are not closed"
                ):
                    self._decide(self.batch_id, "accept")
                decided = self._decide(self.batch_id, decision, **extra)

                self.assertEqual(
                    decided["coordinator_decisions"][-1]["decision"], decision
                )
                if decision == "override-warning":
                    self.assertEqual(
                        decided["coordinator_decisions"][-1]["carried_items_gap"],
                        self.RETRY_ITEMS,
                    )
                else:
                    self.assertEqual(decided["state"], "abandoned")

    def test_a_carried_item_left_not_closed_keeps_the_retry_report_unclean(
        self,
    ) -> None:
        _, brief = self._fix_forward_brief()
        self._start(brief["dispatch_id"])
        reason = "the reset path lies outside the approved zone"
        fix, report = self._fix_report(brief)
        report["carried_item_closure"] = [
            {"item_id": "coordinator-finding-1", "commits": [fix]},
            {"item_id": "review-finding-1", "not_closed": reason},
        ]

        self._submit(brief["dispatch_id"], report)
        packet = self._packet()

        self.assertEqual(packet["carried_items_gap"], ["review-finding-1"])
        self.assertEqual(
            [(row["status"], row["evidence"]) for row in packet["carried_items"]],
            [("closed", fix), ("open", reason)],
        )
        self.assertIsNone(self._pending_auto_policy())
        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            r"carried items \['review-finding-1'\] are not closed",
        ):
            self._decide(self.batch_id, "accept")
        for note in (None, "none"):
            with self.subTest(note=note):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "requires a recorded note"
                ):
                    self._decide(self.batch_id, "override-warning", note=note)

        decided = self._decide(
            self.batch_id, "override-warning", note="the reset path moves to #999"
        )

        decision = decided["coordinator_decisions"][-1]
        self.assertEqual(decision["carried_items_gap"], ["review-finding-1"])
        self.assertEqual(decided["next_action"], "risk-assessment")

    def test_a_retry_without_commits_may_record_carried_items_not_closed(
        self,
    ) -> None:
        """Issue #1265: with nothing to commit, the report maps no commit and stays unclean."""
        fix, brief = self._second_retry_brief()
        reason = "the finding needs a product decision"
        closure: list[JsonObject] = [
            {"item_id": "coordinator-finding-1", "commits": [fix]},
            {"item_id": "review-finding-1", "not_closed": reason},
        ]

        submitted = self._submit(
            brief["dispatch_id"], self._no_commit_report(brief, closure)
        )

        self.assertEqual(submitted["state"], "reported")
        self.assertEqual(self._packet()["carried_items_gap"], ["review-finding-1"])
        self.assertIsNone(self._pending_auto_policy())
        with self.assertRaisesRegex(coordinator.CoordinatorError, "are not closed"):
            self._decide(self.batch_id, "accept")

    def test_the_rebase_fix_forward_dispatch_binds_its_target_into_an_explicit_approval(
        self,
    ) -> None:
        batch_id, candidate, _, upstream = self._moved_base_retry()

        proposal = self._propose(batch_id, "developer")
        unbound = {
            key: value
            for key, value in proposal["transition"].items()
            if key != "rebase_target_sha"
        }
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "approval digest does not match"
        ):
            self._dispatch(
                batch_id,
                "developer",
                digest=operational_guards.transition_digest(unbound),
            )
        retry = self._dispatch(
            batch_id, "developer", digest=proposal["transition_digest"]
        )["brief"]

        self.assertEqual(proposal["transition"]["rebase_target_sha"], upstream)
        self.assertEqual(
            (
                retry["rebase_target_commit"],
                retry["transition"]["rebase_target_sha"],
                retry["transition"]["next_action"],
                retry["snapshot_commit"],
                retry["coordinator_approval"]["approved_by"],
            ),
            (upstream, upstream, "developer-retry", candidate, "Malove"),
        )

    def test_a_rebase_fix_forward_dispatch_always_needs_an_explicit_approval(
        self,
    ) -> None:
        args = _ns(approved_by=None, approved_at=None)
        for policy in ("milestone", "low_risk", "auto"):
            # A batch `auto` without the project config approves no transition (#643).
            for route, expected in (
                ("fix-forward", None if policy == "auto" else f"policy:{policy}"),
                ("rebase-fix-forward", None),
            ):
                batch: JsonObject = {
                    "approval_policy": policy,
                    "allowed_paths": ["**"],
                    "dispatches": [
                        {
                            "dispatch_id": "dispatch-1",
                            "role": "developer",
                            "decision": {
                                "decision": "retry",
                                "routing": {"route": route},
                            },
                        }
                    ],
                }
                config_ = {"low_risk_paths": ["**"]}
                with self.subTest(policy=policy, route=route):
                    if expected is not None:
                        self.assertEqual(
                            dispatch._dispatch_approval_mode(
                                args, batch, config_, "developer", "work", None
                            ),
                            expected,
                        )
                        continue
                    with self.assertRaises(coordinator.CoordinatorError) as raised:
                        dispatch._dispatch_approval_mode(
                            args, batch, config_, "developer", "work", None
                        )
                    self.assertIn("--approved-by", raised.exception.remedy)
                    # Only `auto`, chosen by the project config too, approves it (#643).
                    if policy == "auto":
                        self.assertEqual(
                            dispatch._dispatch_approval_mode(
                                args,
                                batch,
                                {"approval_policy": "auto"},
                                "developer",
                                "work",
                                None,
                            ),
                            "policy:auto",
                        )

    def test_a_carried_item_chain_keeps_the_new_commits_of_its_rebase_fix_forward_attempt(
        self,
    ) -> None:
        """A retry of a not yet accepted rebase-fix-forward report that carried items may name the
        fix commits of that attempt: its closure, like its changed_files, is measured from the
        approved target, never from the pre-rebase snapshot or the old base. The rebased copy of a
        commit that existed before the chain is refused like its original (issue #627)."""
        self._patch_config(retry_policy={"max_developer_retries": 2})
        reviewed = self._reported_review_with_items()
        pinned = self._batch_record(self.batch_id)["integration_base_commit"]
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{pinned}..{reviewed}"
        ).splitlines()
        upstream = self._push_upstream()
        self._decide(self.batch_id, "retry")
        first = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(first["dispatch_id"])
        copies = self._rebase_onto(reviewed, upstream)
        fix, _ = self._developer_commit("fix")
        own_report = self._developer_report(
            first,
            fix,
            git_utils._changed_files_between(self.repo, upstream, fix),
            commit_map=[
                *self._rebased_map(originals, copies),
                *self._commit_map([(fix, first["commit_plan"][0])]),
            ],
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "nor an earlier attempt of its retry chain"
        ):
            # The rebase attempt is the first of its chain: a copy of a pre-chain commit is refused.
            self._submit(
                first["dispatch_id"],
                {
                    **own_report,
                    "carried_item_closure": [
                        {"item_id": "coordinator-finding-1", "commits": [fix]},
                        {"item_id": "review-finding-1", "commits": [copies[-1]]},
                    ],
                },
            )
        self._submit(first["dispatch_id"], own_report)
        decided = self._decide(self.batch_id, "retry", reason_category="code")
        second = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(second["dispatch_id"])
        again, _ = self._developer_commit("again")
        report = self._developer_report(
            second,
            again,
            git_utils._changed_files_between(self.repo, upstream, again),
            commit_map=self._commit_map([(again, second["commit_plan"][0])]),
            carried_item_closure=[
                {"item_id": "coordinator-finding-1", "commits": [fix]},
                {"item_id": "review-finding-1", "commits": [again]},
            ],
        )
        root = ledger_ops._state_root(self._args(), self.repo)
        batch = self._batch_record(self.batch_id)

        self.assertEqual(
            (self._routing(decided)["route"], second["rebase_target_commit"]),
            ("fix-forward", None),
        )
        self.assertEqual(second["carried_items"], first["carried_items"])
        self.assertEqual(
            fix_forward._closure_snapshots(root, batch, second), [reviewed, fix]
        )
        self.assertEqual(
            fix_forward._closure_base(self.repo, root, batch, second), upstream
        )
        for foreign in (reviewed, upstream, copies[-1]):
            with self.subTest(foreign=foreign):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError,
                    "nor an earlier attempt of its retry chain",
                ):
                    self._submit(
                        second["dispatch_id"],
                        {
                            **report,
                            "carried_item_closure": [
                                {"item_id": "coordinator-finding-1", "commits": [fix]},
                                {"item_id": "review-finding-1", "commits": [foreign]},
                            ],
                        },
                    )
        self._submit(second["dispatch_id"], report)
        self.assertEqual(self._packet()["carried_items_gap"], [])
        accepted = self._decide(self.batch_id, "accept")
        self.assertEqual(accepted["integration_base_commit"], upstream)

    def test_a_carried_item_chain_keeps_the_rebased_copy_of_a_commit_the_chain_created(
        self,
    ) -> None:
        """A rebase-fix-forward attempt after a fix-forward attempt may close an item with the
        rebased copy of the commit that fix-forward attempt created (its ``rebased_from`` names a
        chain commit), but never with the copy of a commit that existed before the chain (#627)."""
        self._patch_config(retry_policy={"max_developer_retries": 2})
        reviewed = self._reported_review_with_items()
        pinned = self._batch_record(self.batch_id)["integration_base_commit"]
        self._decide(self.batch_id, "retry")
        first = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(first["dispatch_id"])
        chain_commit, changed = self._developer_commit("chain")
        self._submit(
            first["dispatch_id"],
            self._developer_report(first, chain_commit, changed),
        )
        upstream = self._push_upstream()
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{pinned}..{chain_commit}"
        ).splitlines()
        self._decide(self.batch_id, "retry", reason_category="code")
        second = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(second["dispatch_id"])
        copies = self._rebase_onto(chain_commit, upstream)
        fix, _ = self._developer_commit("fix")
        report = self._developer_report(
            second,
            fix,
            git_utils._changed_files_between(self.repo, upstream, fix),
            commit_map=[
                *self._rebased_map(originals, copies),
                *self._commit_map([(fix, second["commit_plan"][0])]),
            ],
            carried_item_closure=[
                {"item_id": "coordinator-finding-1", "commits": [copies[-1]]},
                {"item_id": "review-finding-1", "commits": [fix]},
            ],
        )

        self.assertEqual(second["rebase_target_commit"], upstream)
        self.assertIn(reviewed, originals)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "nor an earlier attempt of its retry chain"
        ):
            self._submit(
                second["dispatch_id"],
                {
                    **report,
                    "carried_item_closure": [
                        {"item_id": "coordinator-finding-1", "commits": [copies[-2]]},
                        {"item_id": "review-finding-1", "commits": [fix]},
                    ],
                },
            )
        self._submit(second["dispatch_id"], report)
        self.assertEqual(self._packet()["carried_items_gap"], [])

    def test_a_carried_item_chain_traces_a_rebased_copy_through_two_rebases(
        self,
    ) -> None:
        """Two rebase-fix-forward attempts in a row: a copy of a copy leads back to its original,
        so the copy of a chain commit is accepted and the copy of a pre-chain commit is refused
        (issue #627)."""
        self._patch_config(retry_policy={"max_developer_retries": 3})
        self._reported_review_with_items()
        pinned = self._batch_record(self.batch_id)["integration_base_commit"]
        self._decide(self.batch_id, "retry")
        first = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(first["dispatch_id"])
        chain_commit, changed = self._developer_commit("chain")
        self._submit(
            first["dispatch_id"], self._developer_report(first, chain_commit, changed)
        )
        upstream = self._push_upstream()
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{pinned}..{chain_commit}"
        ).splitlines()
        self._decide(self.batch_id, "retry", reason_category="code")
        second = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(second["dispatch_id"])
        copies = self._rebase_onto(chain_commit, upstream)
        fix, _ = self._developer_commit("fix")
        self._submit(
            second["dispatch_id"],
            self._developer_report(
                second,
                fix,
                git_utils._changed_files_between(self.repo, upstream, fix),
                commit_map=[
                    *self._rebased_map(originals, copies),
                    *self._commit_map([(fix, second["commit_plan"][0])]),
                ],
            ),
        )
        later = self._push_upstream("later")
        carried = _git(
            self.worktree, "rev-list", "--reverse", f"{upstream}..{fix}"
        ).splitlines()
        self._decide(self.batch_id, "retry", reason_category="code")
        third = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(third["dispatch_id"])
        again = self._rebase_onto(fix, later)
        last, _ = self._developer_commit("last")
        report = self._developer_report(
            third,
            last,
            git_utils._changed_files_between(self.repo, later, last),
            commit_map=[
                *self._rebased_map(carried, again),
                *self._commit_map([(last, third["commit_plan"][0])]),
            ],
            carried_item_closure=[
                {"item_id": "coordinator-finding-1", "commits": [again[-2]]},
                {"item_id": "review-finding-1", "commits": [last]},
            ],
        )

        self.assertEqual(third["rebase_target_commit"], later)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "nor an earlier attempt of its retry chain"
        ):
            self._submit(
                third["dispatch_id"],
                {
                    **report,
                    "carried_item_closure": [
                        {"item_id": "coordinator-finding-1", "commits": [again[-3]]},
                        {"item_id": "review-finding-1", "commits": [last]},
                    ],
                },
            )
        self._submit(third["dispatch_id"], report)
        self.assertEqual(self._packet()["carried_items_gap"], [])

    def test_issue_443_a_defect_in_a_clean_developer_report_is_carried_into_review(
        self,
    ) -> None:
        """Regression for #443: the coordinator found a defect in a clean developer report and
        retried it before review, so the only developer retry was gone when the review found more
        and the batch had to be abandoned. Now the defect rides into review as a carried item and
        the single retry answers the review and the finding together."""
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)

        self._decide(batch_id, "accept", findings_file=self._findings_file())
        self._assess_without_triggers(batch_id, candidate, changed)

        assessed = self._batch_record(batch_id)
        self.assertFalse(assessed["risk_assessments"][-1]["review_required"])
        self.assertEqual(assessed["next_action"], "code-review")
        self.assertEqual(decisions._developer_retry_count(assessed), 0)
        finding = {
            "severity": "warning",
            "summary": "the reset path has no test",
            "evidence": "tests/test_x.py:1",
        }
        review = self._reported_review(
            batch_id,
            candidate,
            standards=("warning", [finding]),
            carried={"coordinator-finding-1": "open"},
        )
        self.assertEqual(
            [item["item_id"] for item in self._carried(review)],
            ["coordinator-finding-1"],
        )

        retried = self._decide(batch_id, "retry")
        retry = self._dispatch(batch_id, "developer")["brief"]

        self.assertEqual(self._routing(retried)["route"], "fix-forward")
        self.assertEqual(
            [item["item_id"] for item in self._carried(retry)],
            ["coordinator-finding-1", "review-finding-1"],
        )
        self._start(retry["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        fixed = git_utils._changed_files_between(
            self.repo, self._batch_record(batch_id)["base_commit"], fix
        )
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                fixed,
                commit_map=self._commit_map([(fix, retry["commit_plan"][0])]),
            ),
        )
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, fix, fixed)
        self.assertEqual(self._batch_record(batch_id)["next_action"], "code-review")
        closing = self._reported_review(
            batch_id, fix, carried={"coordinator-finding-1": "closed"}
        )

        done = self._decide(batch_id, "accept")

        self.assertEqual(
            [item["item_id"] for item in self._carried(closing)],
            ["coordinator-finding-1"],
        )
        self.assertEqual(
            (done["state"], done["next_action"]), ("awaiting-approval", "qa")
        )
        self.assertNotIn("abandoned", done)
        self.assertEqual(decisions._developer_retry_count(done), 1)
        root = ledger_ops._state_root(self._args(), self.repo)
        self.assertEqual(carried_items.open_coordinator_findings(root, done), [])

    def test_issue_443_one_fix_commit_on_top_of_the_candidate_closes_the_items_by_fix_forward(
        self,
    ) -> None:
        """Regression for #443 (issue #503): the review's finding and the open coordinator finding
        need one more commit. The retry is a fix-forward in the same batch: one fix commit on top
        of the reviewed candidate closes both items, with no new batch, cherry-pick or rewrite."""
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)
        self._decide(batch_id, "accept", findings_file=self._findings_file())
        self._assess_without_triggers(batch_id, candidate, changed)
        self._reported_review(
            batch_id,
            candidate,
            standards=("warning", [dict(self.REVIEW_WARNING)]),
            carried={"coordinator-finding-1": "open"},
        )

        retried = self._decide(batch_id, "retry")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        fix, report = self._fix_report(retry)
        self._submit(retry["dispatch_id"], report)
        accepted = self._decide(batch_id, "accept")
        self._assess_without_triggers(
            batch_id,
            fix,
            git_utils._changed_files_between(
                self.repo, self._batch_record(batch_id)["base_commit"], fix
            ),
        )
        closing = self._reported_review(
            batch_id, fix, carried={"coordinator-finding-1": "closed"}
        )
        done = self._decide(batch_id, "accept")

        routing = self._routing(retried)
        self.assertEqual(
            (routing["route"], routing["retry_item_ids"]),
            ("fix-forward", self.RETRY_ITEMS),
        )
        self.assertEqual(
            carried_items.section_item_ids(retry["carried_items"]), self.RETRY_ITEMS
        )
        self.assertEqual(retry["snapshot_commit"], candidate)
        self.assertEqual(_git(self.worktree, "rev-parse", f"{fix}^"), candidate)
        self.assertEqual(
            report["carried_item_closure"],
            [{"item_id": item_id, "commits": [fix]} for item_id in self.RETRY_ITEMS],
        )
        self.assertNotIn("carried_items_gap", accepted["coordinator_decisions"][-1])
        self.assertEqual(closing["candidate_commit"], fix)
        self.assertEqual(
            (done["batch_id"], done["state"], done["next_action"]),
            (batch_id, "awaiting-approval", "qa"),
        )
        self.assertNotIn("abandoned", done)
        self.assertEqual(decisions._developer_retry_count(done), 1)
        tickets = [
            coordinator._read_object(path, "batch")["ticket"]
            for path in (self._records() / "batches").glob("batch-*.json")
        ]
        self.assertEqual(tickets, [done["ticket"]])

    # -- rebaser availability under explicit assignment and pinned snapshots (issue #1158) -----

    def test_an_explicit_assignment_without_the_rebaser_keeps_qa_and_rebase_fix_forward(
        self,
    ) -> None:
        self._reviewed_candidate()
        upstream = self._push_upstream()
        self._patch_config(
            assignment_plans={"developer": {}, "code-review": {}, "qa": {}}
        )

        preview = self._packet()["route_preview"]
        retry = self._packet(reason_category="candidate-change")["route_preview"][
            "retry"
        ]
        decided = self._decide(self.batch_id, "accept")

        self.assertTrue(
            (self.repo / ".harness/orchestration/roles/rebaser.md").is_file()
        )
        self.assertNotIn("accept", preview)
        self.assertEqual(
            (retry["route"], retry["next_role"], retry["rebase_target_commit"]),
            ("rebase-fix-forward", "developer", upstream),
        )
        self.assertEqual(decided["next_action"], "qa")
        self.assertEqual(decisions._developer_retry_count(decided), 0)

    def test_an_explicit_delta_review_of_a_test_only_fix_after_a_fix_forward_is_unchanged(
        self,
    ) -> None:
        """Characterization (issue #625): ``--delta-review-of`` on a test-only fix after a
        fix-forward keeps the test-only delta-review: Spec is re-checked, the Clean Standards axis
        is inherited, and every refusal of that path still applies."""
        review, retry, candidate, fix = self._fix_forward_candidate(
            "tests/test_marker.py", "test: pin the marker value"
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "delta-review-of must reference a code-review dispatch in this batch",
        ):
            self._explicit_delta_review(fix, retry["dispatch_id"])

        brief = self._explicit_delta_review(fix, review["dispatch_id"])

        self.assertEqual(
            (
                brief["delta_review_of"],
                brief["delta_review_axis"],
                brief.get("delta_review_scope"),
                brief["review_scope"],
                brief["carried_items"],
            ),
            (
                review["dispatch_id"],
                "spec",
                None,
                ["services/x.py", "tests/test_marker.py"],
                {},
            ),
        )
        self.assertNotIn("delta_review_sha256", brief["transition"])
        self._start(brief["dispatch_id"], checkout=self.worktree)
        axes = self._axes(("clean", []), ("clean", []))
        inherited = {**axes["standards"], "inherited_from": review["dispatch_id"]}
        report = self._base_report(
            brief,
            "code-review",
            review={
                "candidate_commit": fix,
                "scope": brief["review_scope"],
                **axes,
            },
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "standards evidence has an invalid schema"
        ):
            self._submit(brief["dispatch_id"], report)
        report["review"]["standards"] = inherited
        for field in ("risks", "blockers"):
            with self.subTest(inherited_field=field):
                inherited[field] = "Нет. Предыдущее заключение сохранено"
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError,
                    f"composite review standards {field} must be a status/details object",
                ):
                    self._submit(brief["dispatch_id"], report)
                inherited[field] = {"status": "none", "details": ""}
        self._submit(brief["dispatch_id"], report)
        accepted = self._decide(self.batch_id, "accept")
        qa = self._dispatch(self.batch_id, "qa", candidate=fix)["brief"]
        self.assertEqual(accepted["next_action"], "qa")
        self.assertEqual(
            (qa["candidate_commit"], qa["verification_commands"]),
            (fix, accepted["verification_commands"]),
        )

        root = ledger_ops._state_root(self._args(), self.repo)
        batch = self._batch_record(self.batch_id)
        prior = ledger_ops._load_dispatch(root, review["dispatch_id"])
        prior_entry = next(
            item
            for item in batch["dispatches"]
            if item["dispatch_id"] == review["dispatch_id"]
        )
        prior_report = history._pending_report(root, batch, prior_entry)

        def eligible(report_: JsonObject, commit: str) -> str:
            return dispatch._delta_review_eligibility(
                self.repo,
                coordinator._config(self.repo),
                ["transactions"],
                prior,
                report_,
                commit,
            )

        self.assertEqual(eligible(prior_report, fix), "spec")
        warned = json.loads(json.dumps(prior_report))
        warned["review"]["standards"]["severity"] = "warning"
        triggered = self._commit_file(
            "tests/test_marker.py", "test: wrap the marker in a transaction"
        )
        production = self._commit_file("services/x.py", "fix: tighten the marker")
        for report_, commit, refusal in (
            (warned, fix, "requires prior Standards=Clean"),
            (prior_report, candidate, "descended from the prior reviewed candidate"),
            (prior_report, production, r"touches non-test file\(s\): services/x.py"),
            (prior_report, triggered, r"matches risk trigger\(s\): transactions"),
        ):
            with self.subTest(refusal=refusal):
                with self.assertRaisesRegex(coordinator.CoordinatorError, refusal):
                    eligible(report_, commit)

    def test_a_fix_inside_the_reviewed_files_after_a_fix_forward_gets_a_delta_review(
        self,
    ) -> None:
        """Issue #625: the fix-forward added one commit inside the files the review judged, so the
        coordinator scopes the next review to that commit and the closure of the review's finding,
        with the prior report as evidence. QA then runs on the new SHA."""
        review, retry, candidate, fix = self._fix_forward_candidate(
            "services/x.py", "fix: pin the marker value"
        )
        proposal = coordinator.create_dispatch(
            self._args(propose=True, **self._review_fields(fix, None))
        )
        brief = self._dispatch(
            self.batch_id,
            "code-review",
            candidate=fix,
            digest=proposal["transition_digest"],
        )["brief"]

        scope = brief["delta_review_scope"]
        self.assertEqual(
            scope,
            {
                "mode": "delta",
                "route": "fix-forward",
                "prior_review": {
                    "dispatch_id": review["dispatch_id"],
                    "report_sha256": self._entry(review["dispatch_id"])[
                        "report_sha256"
                    ],
                    "candidate_commit": candidate,
                    "review_base": review["review_base"],
                    "risk_assessment_id": review["risk_assessment_id"],
                },
                "developer_dispatch_id": retry["dispatch_id"],
                "delta_base": candidate,
                "delta_commits": [fix],
                "reviewed_copies": [],
                "closure": [{"item_id": "review-finding-1", "commits": [fix]}],
                "escalations": [],
            },
        )
        self.assertEqual(proposal["delta_review_scope"], scope)
        self.assertEqual(
            brief["transition"]["delta_review_sha256"],
            operational_guards.delta_review_digest(scope),
        )
        self.assertEqual(
            (
                brief["delta_review_of"],
                brief["delta_review_axis"],
                brief["review_scope"],
            ),
            (None, None, ["services/x.py"]),
        )
        self.assertEqual(brief["carried_items"], retry["carried_items"])
        self.assertEqual(
            carried_items.section_item_ids(brief["carried_items"]), ["review-finding-1"]
        )
        self.assertEqual(
            carried_items.carried_gap(self._review_report(brief), brief),
            ["review-finding-1"],
        )

        accepted, qa = self._accept_review_then_qa(
            brief, {"review-finding-1": "closed"}
        )

        self.assertEqual(accepted["next_action"], "qa")
        self.assertEqual(
            (
                qa["candidate_commit"],
                qa["verification_commands"],
                qa["delta_review_scope"],
            ),
            (fix, accepted["verification_commands"], None),
        )

    def test_a_brief_binds_its_delta_review_scope_and_keeps_the_legacy_shape(
        self,
    ) -> None:
        _, _, _, fix = self._fix_forward_candidate(
            "services/x.py", "fix: pin the marker value"
        )
        brief = self._dispatch(self.batch_id, "code-review", candidate=fix)["brief"]
        root = ledger_ops._state_root(self._args(), self.repo)
        stored = ledger_ops._load_dispatch(root, brief["dispatch_id"])
        scope = stored["delta_review_scope"]

        def rebound(record: JsonObject, transition: JsonObject) -> JsonObject:
            digest = operational_guards.transition_digest(transition)
            return {
                **record,
                "transition": transition,
                "transition_digest": digest,
                "coordinator_approval": {
                    **record["coordinator_approval"],
                    "transition_digest": digest,
                },
            }

        def validate(record: JsonObject) -> None:
            current = ledger_ops._load_batch(root, self.batch_id)
            current["dispatches"][-1]["brief_sha256"] = hashlib.sha256(
                utils._canonical(record).encode("utf-8")
            ).hexdigest()
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, current, record
            )

        def rescoped(value: JsonObject) -> JsonObject:
            transition = {
                **stored["transition"],
                "delta_review_sha256": operational_guards.delta_review_digest(value),
            }
            return rebound({**stored, "delta_review_scope": value}, transition)

        validate(stored)
        validate(
            rebound(
                {k: v for k, v in stored.items() if k != "delta_review_scope"},
                {
                    k: v
                    for k, v in stored["transition"].items()
                    if k != "delta_review_sha256"
                },
            )
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "does not match its delta-review scope"
        ):
            validate({**stored, "delta_review_scope": None})
        escalation = {"reason": "no-new-commits", "evidence": [f"{fix}..{fix}"]}
        for malformed in (
            {**scope, "escalations": [escalation]},
            {**scope, "mode": "full"},
            {**scope, "mode": "partial"},
            {**scope, "mode": "full", "escalations": [{**escalation, "reason": "x"}]},
            {**scope, "mode": "full", "escalations": [{**escalation, "evidence": []}]},
        ):
            with self.subTest(malformed=malformed):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "delta_review_scope must be null"
                ):
                    validate(rescoped(malformed))
        validate(rescoped({**scope, "mode": "full", "escalations": [escalation]}))
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "delta_review_scope must be null"
        ):
            validate(
                {
                    **rescoped(scope),
                    "delta_review_of": stored["dispatch_id"],
                    "delta_review_axis": "spec",
                }
            )

    def test_a_fix_forward_chain_of_retried_attempts_is_delta_reviewed_as_one(
        self,
    ) -> None:
        """Issue #625: the first fix-forward attempt was retried and the second, which continued
        it, was accepted. The delta-review spans the commits of both attempts from the reviewed
        candidate and names the accepted attempt and its closure. QA then runs on the new SHA."""
        self._patch_config(retry_policy={"max_developer_retries": 2})
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, candidate, changed)
        review = self._reported_review(
            batch_id, candidate, spec=("warning", [dict(self.SPEC_WARNING)])
        )
        self._decide(batch_id, "retry")
        base = self._batch_record(batch_id)["base_commit"]
        attempts: list[JsonObject] = []
        fixes: list[str] = []
        for message in ("fix: pin the marker value", "fix: pin the marker value again"):
            if attempts:
                retried = self._decide(batch_id, "retry", reason_category="code")
                self.assertEqual(self._routing(retried)["route"], "fix-forward")
            attempt = self._dispatch(batch_id, "developer")["brief"]
            self._start(attempt["dispatch_id"])
            fix = self._commit_file("services/x.py", message)
            fixed = git_utils._changed_files_between(self.repo, base, fix)
            self._submit(
                attempt["dispatch_id"],
                self._developer_report(
                    attempt,
                    fix,
                    fixed,
                    commit_map=self._commit_map([(fix, attempt["commit_plan"][0])]),
                ),
            )
            attempts.append(attempt)
            fixes.append(fix)
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, fixes[-1], fixed)

        brief = self._dispatch(batch_id, "code-review", candidate=fixes[-1])["brief"]

        scope = brief["delta_review_scope"]
        self.assertEqual(attempts[1]["snapshot_commit"], fixes[0])
        self.assertEqual(
            (
                scope["mode"],
                scope["route"],
                scope["prior_review"]["dispatch_id"],
                scope["developer_dispatch_id"],
                scope["delta_base"],
                scope["delta_commits"],
                scope["closure"],
                scope["escalations"],
            ),
            (
                "delta",
                "fix-forward",
                review["dispatch_id"],
                attempts[1]["dispatch_id"],
                candidate,
                fixes,
                [{"item_id": "review-finding-1", "commits": [fixes[1]]}],
                [],
            ),
        )
        self.assertEqual(
            carried_items.section_item_ids(brief["carried_items"]), ["review-finding-1"]
        )
        accepted, qa = self._accept_review_then_qa(
            brief, {"review-finding-1": "closed"}
        )
        self.assertEqual(
            (accepted["next_action"], qa["candidate_commit"]), ("qa", fixes[-1])
        )

    def test_a_qa_retry_after_an_accepted_review_carries_nothing_to_delta_review(
        self,
    ) -> None:
        """Issue #625: a QA retry after an accepted review hands the developer no carried item.
        It is a plain developer-retry, so the next review is an ordinary full review with no
        delta_review_scope; when the integration base moved, it is a rebase-fix-forward whose fix
        lies outside the (empty) carried items, so the coordinator escalates to a full review on
        its own. QA then runs on the new SHA either way."""
        for moved in (False, True):
            with self.subTest(moved=moved):
                self._reset()
                batch_id = cast(
                    str, self._plan_batch(["add simple marker"])["batch_id"]
                )
                self._accepted_architect(batch_id)
                _, candidate, changed = self._reported_developer(batch_id)
                self._decide(batch_id, "accept")
                self._assess_without_triggers(batch_id, candidate, changed)
                review = self._reported_review(batch_id, candidate)
                self._decide(batch_id, "accept")
                self._reported_qa(
                    batch_id, candidate, outcome="failed", check_result="fail"
                )
                origin = (
                    self._push_upstream()
                    if moved
                    else self._batch_record(batch_id)["base_commit"]
                )
                routing = self._routing(
                    self._decide(batch_id, "retry", reason_category="code")
                )
                retry = self._dispatch(batch_id, "developer")["brief"]
                self._start(retry["dispatch_id"])
                copies = self._rebase_onto(candidate, origin) if moved else []
                fix = self._commit_file("services/x.py", "fix: make the QA check pass")
                fixed = git_utils._changed_files_between(self.repo, origin, fix)
                self._submit(
                    retry["dispatch_id"],
                    self._developer_report(
                        retry,
                        fix,
                        fixed,
                        commit_map=[
                            *self._rebased_map([candidate] if moved else [], copies),
                            *self._commit_map([(fix, retry["commit_plan"][0])]),
                        ],
                    ),
                )
                self._decide(batch_id, "accept")
                self._assess_without_triggers(batch_id, fix, fixed)

                brief = self._dispatch(batch_id, "code-review", candidate=fix)["brief"]

                self.assertEqual(
                    (routing["previous_role"], routing["retry_item_ids"]), ("qa", [])
                )
                self.assertEqual(retry["carried_items"], {})
                scope = brief["delta_review_scope"]
                if moved:
                    self.assertEqual(routing["route"], "rebase-fix-forward")
                    self.assertEqual(
                        (
                            scope["mode"],
                            scope["route"],
                            scope["prior_review"]["dispatch_id"],
                            scope["delta_base"],
                            scope["delta_commits"],
                            scope["reviewed_copies"],
                            scope["closure"],
                            scope["escalations"],
                        ),
                        (
                            "full",
                            "rebase-fix-forward",
                            review["dispatch_id"],
                            copies[-1],
                            [fix],
                            [{"commit_sha": copies[0], "rebased_from": candidate}],
                            [],
                            [
                                {
                                    "reason": "file-outside-carried-items",
                                    "evidence": ["services/x.py"],
                                }
                            ],
                        ),
                    )
                else:
                    self.assertEqual(routing["route"], "developer-retry")
                    self.assertIsNone(scope)
                    self.assertNotIn("delta_review_sha256", brief["transition"])
                self.assertEqual(brief["carried_items"], {})
                accepted, qa = self._accept_review_then_qa(brief)
                self.assertEqual(
                    (accepted["next_action"], qa["candidate_commit"]), ("qa", fix)
                )

    def test_a_new_risk_trigger_or_file_after_a_fix_forward_escalates_to_a_full_review(
        self,
    ) -> None:
        """Issue #625: with no manual choice, a fix-forward commit that matches a risk trigger the
        prior review did not see, or changes a file outside the carried items, sends the candidate
        to an ordinary full review; the section stays as audit evidence. QA then runs on the new
        SHA. A review finding names no files, so its files are its review's review_scope: a new
        file, even a new test file that pins the finding, lies outside them and escalates too."""
        for path, message, reason, evidence in (
            (
                "services/x.py",
                "fix: wrap the marker in a transaction",
                "new-risk-trigger",
                ["transactions"],
            ),
            (
                "services/y.py",
                "fix: pin the marker value",
                "file-outside-carried-items",
                ["services/y.py"],
            ),
            (
                "tests/test_marker.py",
                "test: pin the marker value",
                "file-outside-carried-items",
                ["tests/test_marker.py"],
            ),
        ):
            with self.subTest(reason=reason, path=path):
                self._reset()
                _, _, candidate, fix = self._fix_forward_candidate(path, message)
                brief = self._dispatch(self.batch_id, "code-review", candidate=fix)[
                    "brief"
                ]
                scope = brief["delta_review_scope"]
                base = self._batch_record(self.batch_id)["base_commit"]

                self.assertEqual(
                    (
                        scope["mode"],
                        scope["delta_base"],
                        scope["delta_commits"],
                        scope["escalations"],
                    ),
                    (
                        "full",
                        candidate,
                        [fix],
                        [{"reason": reason, "evidence": evidence}],
                    ),
                )
                self.assertEqual(
                    brief["transition"]["delta_review_sha256"],
                    operational_guards.delta_review_digest(scope),
                )
                self.assertEqual(
                    (
                        brief["carried_items"],
                        brief["delta_review_of"],
                        brief["review_scope"],
                    ),
                    ({}, None, git_utils._changed_files_between(self.repo, base, fix)),
                )
                accepted, qa = self._accept_review_then_qa(brief)
                self.assertEqual(
                    (
                        accepted["next_action"],
                        qa["candidate_commit"],
                        qa["verification_commands"],
                    ),
                    ("qa", fix, accepted["verification_commands"]),
                )

    def test_a_rebased_copy_with_a_matching_patch_id_stays_out_of_the_delta_review(
        self,
    ) -> None:
        """Issue #625: after a rebase-fix-forward, the rebased copy of the reviewed commit has the
        patch-id of its original, so it counts as reviewed and only the fix is delta-reviewed."""
        review, candidate, upstream, copies, fix = self._rebased_fix_forward()
        brief = self._dispatch(self.batch_id, "code-review", candidate=fix)["brief"]
        scope = brief["delta_review_scope"]

        self.assertEqual(
            (
                scope["mode"],
                scope["route"],
                scope["prior_review"]["dispatch_id"],
                scope["delta_base"],
                scope["delta_commits"],
                scope["reviewed_copies"],
                scope["escalations"],
            ),
            (
                "delta",
                "rebase-fix-forward",
                review["dispatch_id"],
                copies[-1],
                [fix],
                [{"commit_sha": copies[0], "rebased_from": candidate}],
                [],
            ),
        )
        self.assertEqual(
            self._batch_record(self.batch_id)["integration_base_commit"], upstream
        )
        self.assertEqual(
            carried_items.section_item_ids(brief["carried_items"]), ["review-finding-1"]
        )
        accepted, qa = self._accept_review_then_qa(
            brief, {"review-finding-1": "closed"}
        )
        self.assertEqual((accepted["next_action"], qa["candidate_commit"]), ("qa", fix))

    def test_a_retried_delta_review_hands_its_open_findings_to_the_next_fix_forward(
        self,
    ) -> None:
        """Issue #625: a delta-review that finds the prior review's finding still open hands it on
        with its own finding, numbered after it, to the next developer-retry; the review after that
        fix-forward is a delta-review against this one and carries both items."""
        self._patch_config(retry_policy={"max_developer_retries": 2})
        review, _, _, fix = self._fix_forward_candidate(
            "services/x.py", "fix: pin the marker value"
        )
        delta = self._dispatch(self.batch_id, "code-review", candidate=fix)["brief"]
        self._start(delta["dispatch_id"], checkout=self.worktree)
        report = self._review_report(delta, {"review-finding-1": "open"})
        report["review"]["standards"].update(
            severity="warning", findings=[dict(self.REVIEW_WARNING)]
        )
        self._submit(delta["dispatch_id"], report)

        retried = self._decide(self.batch_id, "retry")
        retry = self._dispatch(self.batch_id, "developer")["brief"]

        routing = self._routing(retried)
        self.assertEqual(
            (routing["route"], routing["retry_item_ids"]),
            ("fix-forward", ["review-finding-1", "review-finding-2"]),
        )
        self.assertEqual(
            carried_items.section_item_ids(retry["carried_items"]),
            routing["retry_item_ids"],
        )
        self.assertEqual(
            [
                (item["source"]["dispatch_id"], item["summary"])
                for item in retry["carried_items"]["review-finding"]
            ],
            [
                (review["dispatch_id"], self.SPEC_WARNING["summary"]),
                (delta["dispatch_id"], self.REVIEW_WARNING["summary"]),
            ],
        )

        self._start(retry["dispatch_id"])
        again = self._commit_file("services/x.py", "fix: pin the marker value again")
        base = self._batch_record(self.batch_id)["base_commit"]
        changed = git_utils._changed_files_between(self.repo, base, again)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                again,
                changed,
                commit_map=self._commit_map([(again, retry["commit_plan"][0])]),
            ),
        )
        self._decide(self.batch_id, "accept")
        self._assess_without_triggers(self.batch_id, again, changed)
        follow_up = self._dispatch(self.batch_id, "code-review", candidate=again)[
            "brief"
        ]

        scope = follow_up["delta_review_scope"]
        self.assertEqual(
            (
                scope["mode"],
                scope["prior_review"]["dispatch_id"],
                scope["delta_base"],
                scope["delta_commits"],
            ),
            ("delta", delta["dispatch_id"], fix, [again]),
        )
        self.assertEqual(
            carried_items.section_item_ids(follow_up["carried_items"]),
            ["review-finding-1", "review-finding-2"],
        )

    def test_carried_items_left_not_closed_stop_the_automatic_path(self) -> None:
        """Issue #1265: a developer-retry that reasons a carried item is not closable by code is
        not retried; the path stops, and a human overrides it with a note."""
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
        self._assess(self.batch_id, candidate, changed)
        review = self._auto_dispatch("code-review", candidate=candidate)
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._submit(
            review["dispatch_id"],
            self._base_report(
                review,
                "code-review",
                review={
                    "candidate_commit": candidate,
                    "scope": review["review_scope"],
                    **self._axes(("clean", []), ("warning", [dict(self.SPEC_WARNING)])),
                },
            ),
        )
        self.assertEqual(self._auto_decide()["route"], "fix-forward")
        retry = self._auto_dispatch("developer")
        self._start(retry["dispatch_id"])
        reason = "the commit boundary lies below snapshot_commit"
        fix = self._commit_file("services/x.py", "fix: test the marker")
        base = self._batch_record(self.batch_id)["base_commit"]
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                git_utils._changed_files_between(self.repo, base, fix),
                commit_map=self._commit_map([(fix, retry["commit_plan"][0])]),
                carried_item_closure=[
                    {"item_id": "review-finding-1", "not_closed": reason}
                ],
            ),
        )
        spent = decisions._developer_retry_count(self._batch_record(self.batch_id))

        result = self._auto_decide()

        self._assert_stopped(result, "no-automatic-route", "carried-items-not-closed")
        stored = self._batch_record(self.batch_id)
        self.assertEqual(
            stored["auto_stop"]["evidence"]["not_closed"], {"review-finding-1": reason}
        )
        self.assertNotIn("decision", stored["dispatches"][-1])
        self.assertEqual(decisions._developer_retry_count(stored), spent)
        coordinator.resume_stopped_batch(
            self._args(batch=self.batch_id, note="read the reasons", **self._approval())
        )
        decided = self._decide(
            self.batch_id, "override-warning", note="the boundary is accepted as is"
        )
        self.assertEqual(
            decided["coordinator_decisions"][-1]["carried_items_gap"],
            ["review-finding-1"],
        )

    def test_a_third_review_with_new_findings_stops_instead_of_a_fix_forward(
        self,
    ) -> None:
        """Issue #1438: each fix-forward review finds a new warning, so the policy stops after
        two review retries in a row instead of spending the developer budget on a third."""
        developer = self._auto_developer_brief()
        self._patch_config(retry_policy={"max_developer_retries": 5})
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
        self._assess(self.batch_id, candidate, changed)
        base = self._batch_record(self.batch_id)["base_commit"]
        reviews = []
        for round_ in range(3):
            review = self._auto_dispatch("code-review", candidate=candidate)
            reviews.append(review["dispatch_id"])
            self._start(review["dispatch_id"], checkout=self.worktree)
            # Each finding names the line the last fix added: a regression of that fix.
            finding = {
                **self.SPEC_WARNING,
                "summary": f"new defect {round_}",
                "evidence": f"services/x.py:{round_ + 1}",
            }
            self._submit(
                review["dispatch_id"],
                self._base_report(
                    review,
                    "code-review",
                    review={
                        "candidate_commit": candidate,
                        "scope": review["review_scope"],
                        **self._axes(("clean", []), ("warning", [finding])),
                    },
                ),
            )
            if round_ == 2:
                break
            decided = self._auto_decide()
            self.assertEqual(decided.get("route"), "fix-forward", (round_, decided))
            retry = self._auto_dispatch("developer")
            self._start(retry["dispatch_id"])
            candidate = self._commit_file(
                "services/x.py", f"fix: close defect {round_}", f"FIXED = {round_}\n"
            )
            changed = git_utils._changed_files_between(self.repo, base, candidate)
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    candidate,
                    changed,
                    commit_map=self._commit_map([(candidate, retry["commit_plan"][0])]),
                    risk_triggers=["transactions"],
                ),
            )
            self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
            self._assess(self.batch_id, candidate, changed)
        spent = decisions._developer_retry_count(self._batch_record(self.batch_id))

        result = self._auto_decide()

        self._assert_stopped(result, "budget-exhausted", "review-retry-repeated")
        stored = self._batch_record(self.batch_id)
        evidence = stored["auto_stop"]["evidence"]
        self.assertEqual([item["dispatch_id"] for item in evidence["reviews"]], reviews)
        self.assertEqual(
            [item["findings"][0]["summary"] for item in evidence["reviews"]],
            ["new defect 0", "new defect 1", "new defect 2"],
        )
        self.assertIn("--to architect", evidence["remedy"])
        self.assertEqual(decisions._developer_retry_count(stored), spent)

    def test_a_delta_review_with_only_late_findings_stops_for_a_human(self) -> None:
        """Issue #1438: after a fix-forward, the delta-review closes the carried finding but
        reports a new warning on a line the fix did not change; it is a late finding, not a
        regression, so the policy stops instead of spending a developer retry on it."""
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
        self._assess(self.batch_id, candidate, changed)
        review = self._auto_dispatch("code-review", candidate=candidate)
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._submit(
            review["dispatch_id"],
            self._base_report(
                review,
                "code-review",
                review={
                    "candidate_commit": candidate,
                    "scope": review["review_scope"],
                    **self._axes(("clean", []), ("warning", [dict(self.SPEC_WARNING)])),
                },
            ),
        )
        self.assertEqual(self._auto_decide()["route"], "fix-forward")
        retry = self._auto_dispatch("developer")
        self._start(retry["dispatch_id"])
        fix = self._commit_file("services/x.py", "fix: pin the marker")
        base = self._batch_record(self.batch_id)["base_commit"]
        fixed = git_utils._changed_files_between(self.repo, base, fix)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                fixed,
                commit_map=self._commit_map([(fix, retry["commit_plan"][0])]),
                risk_triggers=["transactions"],
            ),
        )
        self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
        self._assess(self.batch_id, fix, fixed)
        delta = self._auto_dispatch("code-review", candidate=fix)
        self.assertEqual(delta["delta_review_scope"]["mode"], "delta")
        self._start(delta["dispatch_id"], checkout=self.worktree)
        late = {**self.SPEC_WARNING, "summary": "the value is not validated"}
        report = self._review_report(delta, {"review-finding-1": "closed"})
        report["review"]["spec"] = {
            **report["review"]["spec"],
            "severity": "warning",
            "findings": [late],
        }
        self._submit(delta["dispatch_id"], report)
        spent = decisions._developer_retry_count(self._batch_record(self.batch_id))

        result = self._auto_decide()

        self._assert_stopped(result, "no-automatic-route", "review-late-findings")
        stored = self._batch_record(self.batch_id)
        evidence = stored["auto_stop"]["evidence"]
        self.assertEqual(evidence["findings"], [late])
        self.assertEqual(evidence["changed_lines"], {"services/x.py": [[2, 2]]})
        self.assertEqual(decisions._developer_retry_count(stored), spent)


class CarriedItemsFindingsFileTests(unittest.TestCase):
    """The coordinator findings file (issue #499): validated as plain data, no ledger."""

    FINDING: JsonObject = {
        "summary": "the retry counter is never reset",
        "files": ["services/x.py", "tests/test_x.py"],
        "expected_evidence": "a test that sees the counter at zero",
    }

    def test_a_well_formed_file_yields_its_findings_in_order(self) -> None:
        second = {**self.FINDING, "summary": "a second defect"}

        findings = carried_items.parse_findings({"findings": [self.FINDING, second]})

        self.assertEqual(findings, [self.FINDING, second])

    def test_a_malformed_file_is_refused_with_the_file_shape_as_remedy(
        self,
    ) -> None:
        cases: dict[str, object] = {
            "not an object": ["findings"],
            "an extra key": {"findings": [self.FINDING], "note": "x"},
            "no findings": {"findings": []},
            "a missing field": {"findings": [{"summary": "s", "files": ["a.py"]}]},
            "an extra field": {"findings": [{**self.FINDING, "severity": "x"}]},
            "an empty summary": {"findings": [{**self.FINDING, "summary": " "}]},
            "no expected evidence": {
                "findings": [{**self.FINDING, "expected_evidence": ""}]
            },
            "no files": {"findings": [{**self.FINDING, "files": []}]},
            "an absolute file": {"findings": [{**self.FINDING, "files": ["/x.py"]}]},
            "a parent segment": {
                "findings": [{**self.FINDING, "files": ["a/../../x.py"]}]
            },
            "a backslash": {"findings": [{**self.FINDING, "files": ["a\\x.py"]}]},
            "a repeated file": {
                "findings": [{**self.FINDING, "files": ["x.py", "x.py"]}]
            },
            "non-English text": {
                "findings": [{**self.FINDING, "summary": "счётчик не сброшен"}]
            },
        }
        for label, document in cases.items():
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    carried_items.parse_findings(document)
                self.assertIn("findings", refused.exception.message)
                self.assertIn("--findings-file", refused.exception.remedy)


class CarriedItemsReviewAccountingTests(unittest.TestCase):
    """How a code-review report accounts for the items its brief carried (issue #499)."""

    CANDIDATE = "c" * 40
    ITEM: JsonObject = {
        "item_id": "coordinator-finding-1",
        "source": {"kind": "coordinator-finding"},
        "summary": "the retry counter is never reset",
        "files": ["services/x.py"],
        "expected_evidence": "a test that sees the counter at zero",
    }
    CLOSED: JsonObject = {
        "item_id": "coordinator-finding-1",
        "status": "closed",
        "evidence": "services/x.py:1",
    }

    def _brief(self, *, carried: bool = True) -> JsonObject:
        return {
            "candidate_commit": self.CANDIDATE,
            "review_scope": ["services/x.py"],
            "delta_review_of": None,
            "delta_review_axis": None,
            "carried_items": {"coordinator-finding": [self.ITEM]} if carried else {},
        }

    def _review(self, accounting: object = None) -> JsonObject:
        axis = {
            "severity": "none",
            "findings": [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
        }
        review: JsonObject = {
            "candidate_commit": self.CANDIDATE,
            "scope": ["services/x.py"],
            "standards": dict(axis),
            "spec": dict(axis),
        }
        if accounting is not None:
            review["carried_items"] = accounting
        return review

    def test_the_accounting_is_checked_against_the_brief(self) -> None:
        reports._validate_review(self._review([self.CLOSED]), self._brief())
        reports._validate_review(self._review(), self._brief())
        reports._validate_review(self._review([]), self._brief(carried=False))
        cases: dict[str, tuple[object, bool]] = {
            "not a list": ("closed", True),
            "an unknown item": ([{**self.CLOSED, "item_id": "x-9"}], True),
            "a repeated item": ([self.CLOSED, self.CLOSED], True),
            "an unknown status": ([{**self.CLOSED, "status": "fixed"}], True),
            "no evidence": ([{**self.CLOSED, "evidence": " "}], True),
            "an extra field": ([{**self.CLOSED, "severity": "info"}], True),
            "an item the brief never carried": ([self.CLOSED], False),
        }
        for label, (accounting, carried) in cases.items():
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    reports._validate_review(
                        self._review(accounting), self._brief(carried=carried)
                    )
                self.assertIn("carried_items", refused.exception.message)

    def test_only_a_closed_item_closes_the_gap(self) -> None:
        for accounting, gap in (
            (None, ["coordinator-finding-1"]),
            ([{**self.CLOSED, "status": "unverified"}], ["coordinator-finding-1"]),
            ([{**self.CLOSED, "status": "open"}], ["coordinator-finding-1"]),
            ([self.CLOSED], []),
        ):
            with self.subTest(accounting=accounting):
                report = {"role": "code-review", "review": self._review(accounting)}
                self.assertEqual(carried_items.carried_gap(report, self._brief()), gap)

    def test_an_open_carried_item_is_structured_developer_evidence(self) -> None:
        for status, expected in (
            ("open", ("code", "developer-retry")),
            ("unverified", ("transport", "same-candidate-rerun")),
        ):
            with self.subTest(status=status):
                report = {
                    "outcome": "blocked",
                    "checks_run": [],
                    "review": self._review([{**self.CLOSED, "status": status}]),
                }
                routing = decisions._retry_routing(
                    "code-review",
                    report,
                    dispatch_candidate=self.CANDIDATE,
                    current_candidate=self.CANDIDATE,
                    explicit_category="transport",
                )
                self.assertEqual(
                    (routing["reason_category"], routing["route"]), expected
                )


class ReportedDispatchTests(unittest.TestCase):
    """Which dispatch entries of an abandoned batch hold a report to carry (issue #1685), no ledger."""

    def test_only_a_report_the_abandon_itself_closed_counts_beside_a_reported_one(self) -> None:
        report = "reports/dispatch-1.json"
        for label, state, recorded, closed, expected in (
            ("reported", "reported", report, [], True),
            ("closed by the abandon", "abandoned", report, ["dispatch-1"], True),
            ("closed without a report", "abandoned", None, ["dispatch-1"], False),
            ("retired before the abandon", "abandoned", report, [], False),
            ("cancelled", "cancelled", report, ["dispatch-1"], False),
        ):
            with self.subTest(label):
                entry: JsonObject = {
                    "dispatch_id": "dispatch-1",
                    "state": state,
                    "report": recorded,
                }
                holder: JsonObject = {"abandoned": {"open_dispatches": closed}}

                self.assertIs(supersede._reported(holder, entry), expected)


class CarriedItemsBriefRolesTests(unittest.TestCase):
    """Which work briefs may carry each kind of carried item (issues #499, #501), no ledger."""

    ITEM: JsonObject = {
        "item_id": "item-1",
        "source": {},
        "summary": "s",
        "files": [],
        "expected_evidence": "e",
    }

    def test_a_brief_carries_each_kind_only_on_the_roles_it_reaches(self) -> None:
        for role, purpose, kind, valid in (
            ("architect", "work", "incomplete-item", True),
            ("developer", "work", "incomplete-item", True),
            ("verification", "work", "incomplete-item", True),
            ("code-review", "work", "incomplete-item", True),
            ("qa", "work", "incomplete-item", True),
            ("developer", "work", "coordinator-finding", True),
            ("code-review", "work", "review-finding", True),
            ("qa", "work", "coordinator-finding", False),
            ("architect", "work", "review-finding", False),
            ("developer", "publish", "incomplete-item", False),
        ):
            dispatch = {
                "role": role,
                "purpose": purpose,
                "carried_items": {kind: [dict(self.ITEM)]},
            }
            with self.subTest(role=role, purpose=purpose, kind=kind):
                if valid:
                    history._validate_carried_section(dispatch)
                    continue
                with self.assertRaises(coordinator.CoordinatorError):
                    history._validate_carried_section(dispatch)


class DeltaReviewHelperTests(unittest.TestCase):
    """The delta-review helpers after a fix-forward (issue #625), with no ledger."""

    A, B, C = "a" * 40, "b" * 40, "c" * 40

    def test_a_rebased_copy_resolves_through_the_chain_and_a_cycle_ends_the_walk(
        self,
    ) -> None:
        a, b, c = self.A, self.B, self.C
        chain = {c: (b, True), b: (a, True)}
        self.assertEqual(fix_forward._reviewed_origin(c, chain, {a}), a)
        self.assertIsNone(fix_forward._reviewed_origin(c, {c: (b, False)}, {b}))
        self.assertIsNone(fix_forward._reviewed_origin(c, chain, {b}))
        for name, pairs in {
            "own original": {a: (a, True)},
            "two-step cycle": {a: (b, True), b: (a, True)},
        }.items():
            with self.subTest(name):
                self.assertIsNone(fix_forward._reviewed_origin(a, pairs, {a, b}))

    @staticmethod
    def _item(item_id: str, **source: object) -> JsonObject:
        return {
            "item_id": item_id,
            "source": {"kind": item_id.rsplit("-", 1)[0], **source},
            "summary": f"{item_id} summary",
            "files": [],
            "expected_evidence": f"{item_id} evidence",
        }

    def test_a_delta_brief_adds_the_review_findings_and_developer_items_once(
        self,
    ) -> None:
        """A delta-review carries, on top of its own section, the developer-retry's review
        findings and its incomplete items for the developer, each once; an incomplete item for
        another role and a coordinator finding are not added, and a full or ordinary brief keeps
        its own section."""
        coordinator_finding = self._item("coordinator-finding-1")
        finding = self._item("review-finding-1")
        developer_item = self._item("incomplete-item-1", target_role="developer")
        own = {
            "coordinator-finding": [coordinator_finding],
            "review-finding": [finding],
        }
        retried = {
            "coordinator-finding": [
                coordinator_finding,
                self._item("coordinator-finding-2"),
            ],
            "review-finding": [finding, self._item("review-finding-2")],
            "incomplete-item": [
                developer_item,
                self._item("incomplete-item-2", target_role="qa"),
            ],
        }
        delta = {"mode": "delta", "developer_dispatch_id": "dispatch-retry"}
        with mock.patch.object(
            delta_review,
            "_load_dispatch",
            return_value={"carried_items": retried},
        ) as load:
            merged = delta_review.with_closure_items(own, Path("root"), delta)
            for scope in (None, {**delta, "mode": "full"}):
                with self.subTest(scope=scope):
                    self.assertEqual(
                        delta_review.with_closure_items(own, Path("root"), scope), own
                    )

        load.assert_called_once_with(Path("root"), "dispatch-retry")
        self.assertEqual(
            merged,
            {
                "coordinator-finding": [coordinator_finding],
                "review-finding": [finding, retried["review-finding"][1]],
                "incomplete-item": [developer_item],
            },
        )

    def _accounted(self, *statuses: tuple[str, str]) -> JsonObject:
        """A code-review report whose review accounts for each ``(item_id, status)`` pair and
        found one Standards warning of its own."""
        axis = {
            "severity": "none",
            "findings": [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
        }
        warning = {"severity": "warning", "summary": "new", "evidence": "x.py:1"}
        return {
            "role": "code-review",
            "review": {
                "standards": {**axis, "severity": "warning", "findings": [warning]},
                "spec": dict(axis),
                "carried_items": [
                    {"item_id": item_id, "status": status, "evidence": "x.py:2"}
                    for item_id, status in statuses
                ],
            },
        }

    def test_a_retried_delta_review_hands_on_the_developer_items_it_did_not_close(
        self,
    ) -> None:
        """A retried delta-review hands the next developer-retry the review findings and the
        developer's incomplete items its brief carried and its review did not mark closed, each
        once next to the batch's open developer items; its own findings are numbered after the
        highest carried review finding. An incomplete item for another role stays behind."""
        open_item = self._item("incomplete-item-1", target_role="developer")
        closed_item = self._item("incomplete-item-2", target_role="developer")
        other_role = self._item("incomplete-item-3", target_role="qa")
        batch_item = self._item("incomplete-item-4", target_role="developer")
        findings = [self._item("review-finding-1"), self._item("review-finding-3")]
        dispatch = {
            "carried_items": {
                "review-finding": findings,
                "incomplete-item": [open_item, closed_item, other_role],
            }
        }
        report = self._accounted(
            ("review-finding-1", "closed"),
            ("review-finding-3", "unverified"),
            ("incomplete-item-1", "open"),
            ("incomplete-item-2", "closed"),
        )
        entry = {
            "role": "code-review",
            "dispatch_id": "dispatch-review",
            "report_sha256": "f" * 64,
        }

        self.assertEqual(
            carried_items._review_handoff(dispatch, report),
            ([findings[1]], [open_item], 3),
        )
        self.assertEqual(carried_items._review_handoff({}, report), ([], [], 0))
        with (
            mock.patch.object(
                carried_items, "open_coordinator_findings", return_value=[]
            ),
            mock.patch.object(
                carried_items,
                "open_incomplete_items",
                return_value=[batch_item, open_item],
            ),
            mock.patch.object(carried_items, "_pending_report", return_value=report),
            mock.patch.object(carried_items, "_load_dispatch", return_value=dispatch),
        ):
            section = carried_items.retry_section(Path("root"), {}, entry)

        self.assertEqual(
            [
                (item["item_id"], item["source"]["dispatch_id"])
                for item in section["review-finding"][1:]
            ],
            [("review-finding-4", "dispatch-review")],
        )
        self.assertEqual(
            (section["review-finding"][0], section["incomplete-item"]),
            (findings[1], [batch_item, open_item]),
        )
