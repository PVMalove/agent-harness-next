"""Coordinator review, spec criteria, and standards verification tests."""

from __future__ import annotations
import argparse
import hashlib
import json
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
    decisions,
    history,
)

from tests.orchestration._coordinator_harness import (
    INCOMPLETE_ITEM,
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorReviewTests(CoordinatorRetryRoutingBase):
    def test_review_summary_check_accepts_a_pre_existing_dispatch_and_refuses_an_edit(
        self,
    ) -> None:
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        dispatch_id = self._dispatch(batch_id, "code-review", candidate=candidate)[
            "brief"
        ]["dispatch_id"]
        root = ledger_ops._state_root(self._args(), self.repo)
        current = ledger_ops._load_batch(root, batch_id)
        recorded = ledger_ops._load_dispatch(root, dispatch_id)
        package = ledger_ops._load_context_package(root, recorded["context_package_id"])
        focus = recorded["context_package_summary"]
        self.assertIs(focus["review_focus"], True)

        def validate(summary: JsonObject) -> None:
            dispatch = {**recorded, "context_package_summary": summary}
            batch = json.loads(json.dumps(current))
            for entry in batch["dispatches"]:
                if entry["dispatch_id"] == dispatch_id:
                    entry["brief_sha256"] = hashlib.sha256(
                        utils._canonical(dispatch).encode("utf-8")
                    ).hexdigest()
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, batch, dispatch
            )

        validate(focus)
        # A review dispatch created before the review focus carries the whole-package summary.
        validate(history._context_package_summary(package))
        edited = {
            **focus,
            "related_tests": [*focus["related_tests"], "tests/forged.py"],
        }
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "summary does not match its immutable package"
        ):
            validate(edited)

    def test_first_review_starts_with_changed_paths_and_can_read_the_shared_package(
        self,
    ) -> None:
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)

        brief = self._dispatch(batch_id, "code-review", candidate=candidate)["brief"]
        focus = brief["context_package_summary"]

        self.assertIn(
            "services/x.py", [file["path"] for file in focus["starting_files"]]
        )
        self.assertNotIn(
            "README.md", [file["path"] for file in focus["starting_files"]]
        )
        self.assertNotIn("definition_of_done", focus)
        self.assertTrue(brief["definition_of_done"])
        self.assertEqual(focus["candidate_commit"], candidate)
        full = coordinator.show_context_package(
            self._args(dispatch=brief["dispatch_id"], section=None)
        )
        self.assertEqual(full["context_package_id"], brief["context_package_id"])
        self.assertEqual(full["definition_of_done"], brief["definition_of_done"])
        self.assertIn("services/x.py", full["diff"])
        section = coordinator.show_context_package(
            self._args(dispatch=brief["dispatch_id"], section="related_tests")
        )
        self.assertEqual(
            section,
            {
                "context_package_id": brief["context_package_id"],
                "related_tests": full["related_tests"],
            },
        )
        with self.assertRaisesRegex(coordinator.CoordinatorError, "no section named"):
            coordinator.show_context_package(
                self._args(dispatch=brief["dispatch_id"], section="missing")
            )

    def test_review_axis_none_alias_is_rejected_and_corrected_report_is_accepted(
        self,
    ) -> None:
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        brief = self._dispatch(batch_id, "code-review", candidate=candidate)["brief"]
        self._start(brief["dispatch_id"], checkout=self.worktree)
        report = self._base_report(
            brief,
            "code-review",
            review={
                "candidate_commit": candidate,
                "scope": brief["review_scope"],
                **self._axes(("clean", []), ("clean", [])),
            },
        )
        before = self._batch_record(batch_id)
        for axis in ("standards", "spec"):
            for field in ("risks", "blockers"):
                for marker in ("нет",):
                    with self.subTest(axis=axis, field=field, marker=marker):
                        report["review"][axis][field] = marker
                        with self.assertRaises(coordinator.CoordinatorError) as caught:
                            self._submit(brief["dispatch_id"], report)
                        self.assertIn(axis, caught.exception.message)
                        self.assertIn(field, caught.exception.message)
                        self.assertIn("none", caught.exception.remedy)
                        self.assertEqual(self._batch_record(batch_id), before)
                        for suffix in ("json", "md"):
                            self.assertFalse(
                                (
                                    self._records()
                                    / "reports"
                                    / f"{brief['dispatch_id']}.{suffix}"
                                ).exists()
                            )
                        report["review"][axis][field] = {
                            "status": "none",
                            "details": "",
                        }

        self._submit(brief["dispatch_id"], report)
        self.assertEqual(self._decide(batch_id, "accept")["next_action"], "qa")

    def test_low_risk_review_with_findings_still_waits_for_decision(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(batch["batch_id"])["dispatches"][-1][
            "dispatch_id"
        ]
        developer = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer_id, self._developer_report(developer, candidate, changed)
        )
        self.assertEqual(
            self._batch_record(batch["batch_id"])["next_action"], "code-review"
        )
        review = self._reported_review(
            batch["batch_id"],
            candidate,
            standards=(
                "warning",
                [{"severity": "warning", "summary": "style", "evidence": "file line"}],
            ),
        )

        stored = self._batch_record(batch["batch_id"])
        entry = next(
            item
            for item in stored["dispatches"]
            if item["dispatch_id"] == review["dispatch_id"]
        )
        self.assertEqual(stored["state"], "awaiting-approval")
        self.assertNotIn("decision", entry)

    def test_specialist_candidate_reaches_publish_through_independent_review_and_qa(
        self,
    ) -> None:
        for role, trigger in (
            ("database-migrations", "schema-change"),
            ("messaging-integration", "outbox"),
        ):
            with self.subTest(role=role):
                self._reset()
                self._configure_specialist_writers()
                _git(
                    self.repo,
                    "worktree",
                    "add",
                    "-b",
                    self.branch,
                    str(self.worktree),
                    "master",
                )
                code, out, err = self._batch_create_cli("--writer-role", role)
                self.assertEqual(code, 0, err)
                self.batch_id = batch_id = json.loads(out)["batch_id"]
                coordinator.approve_batch(
                    self._args(batch=batch_id, **self._approval())
                )
                self._accepted_architect(batch_id)

                brief = self._dispatch(batch_id, role)["brief"]
                self._start(brief["dispatch_id"])
                candidate, _ = self._developer_commit("specialist")
                changed = ["services/specialist.py"]
                self._submit(
                    brief["dispatch_id"],
                    self._base_report(
                        brief,
                        role,
                        commit_sha=candidate,
                        changed_files=changed,
                        risk_triggers=[trigger],
                    ),
                )
                self._decide(batch_id, "accept")
                risk = coordinator.assess_risk(
                    self._args(
                        batch=batch_id,
                        candidate_commit=candidate,
                        base_commit=None,
                        changed_file=changed,
                        developer_trigger=[],
                    )
                )
                self.assertIn(trigger, risk["matched_triggers"])
                with self.assertRaises(coordinator.CoordinatorError):
                    self._propose(
                        batch_id, role, purpose="publish", candidate=candidate
                    )

                self._reported_review(batch_id, candidate)
                self._decide(batch_id, "accept")
                qa = self._dispatch(batch_id, "qa", candidate=candidate)["brief"]
                coordinator.run_qa(
                    argparse.Namespace(
                        repo=str(self.repo),
                        dispatch=qa["dispatch_id"],
                        lease_seconds=None,
                    )
                )
                self._decide(batch_id, "accept")
                qa_proof = coordinator.qa_evidence(
                    argparse.Namespace(
                        repo=str(self.repo),
                        ticket="#244",
                        branch=self.branch,
                        candidate_commit=candidate,
                    )
                )
                self.assertEqual(qa_proof["candidate_commit"], candidate)
                publish = self._dispatch(
                    batch_id, role, purpose="publish", candidate=candidate
                )["brief"]
                result = coordinator.publish_dispatch(
                    self._args(dispatch=publish["dispatch_id"], remote="origin")
                )

                self.assertEqual(result["candidate_commit"], candidate)
                self.assertEqual(
                    _git(self.repo, "ls-remote", "origin", self.branch).split()[0],
                    candidate,
                )
                self.assertEqual(self._decide(batch_id, "accept")["state"], "completed")

    def test_infrastructure_blocked_review_retries_a_new_review_on_the_same_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        first = self._infra_review(batch["batch_id"], candidate)
        evidence_files = [
            self._records() / "dispatches" / f"{first['dispatch_id']}.json",
            self._records() / "reports" / f"{first['dispatch_id']}.json",
            self._records() / "reports" / f"{first['dispatch_id']}.md",
        ]
        prior_evidence = [path.read_bytes() for path in evidence_files]
        freshness_checks = len(
            self._batch_record(batch["batch_id"])["context_package_freshness_checks"]
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        routing = self._assert_route(
            decided,
            role="code-review",
            action="code-review",
            category="verification-infrastructure",
            candidate=candidate,
            route="same-candidate-rerun",
        )
        self.assertEqual(routing["previous_role"], "code-review")
        self.assertFalse(decided.get("retry_candidate_required"))
        self.assertEqual(decided["state"], "awaiting-approval")
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(batch["batch_id"], "developer")
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.create_dispatch(
                self._args(
                    batch=batch["batch_id"],
                    role="code-review",
                    runtime="claude",
                    purpose="work",
                    candidate_commit=candidate,
                    delta_review_of=None,
                    model="sonnet",
                    effort="high",
                )
            )  # manual_all: every dispatch needs its own fresh human approval

        second = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)

        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)
        self.assertEqual(
            second["brief"]["risk_assessment_id"], first["risk_assessment_id"]
        )
        self.assertEqual(second["context_package_freshness"]["status"], "fresh")
        self.assertGreater(
            len(
                self._batch_record(batch["batch_id"])[
                    "context_package_freshness_checks"
                ]
            ),
            freshness_checks,
            "the new review must re-check Context Package freshness",
        )
        self.assertEqual([path.read_bytes() for path in evidence_files], prior_evidence)

    def test_review_code_findings_route_to_developer_retry(self) -> None:
        warning = {"severity": "warning", "summary": "off-by-one", "evidence": "x.py:3"}
        blocker = {"severity": "blocker", "summary": "data loss", "evidence": "x.py:9"}
        info = {"severity": "info", "summary": "naming", "evidence": "x.py:1"}
        cases: dict[
            str, tuple[dict[str, tuple[str, list[JsonObject]]], str | None]
        ] = {  # the full matrix lives in CoordinatorRetryRoutingTableTests; these prove the wiring
            "standards blocker finding": (
                {"standards": ("blocker", [blocker])},
                "verification-infrastructure",
            ),
            "spec warning finding": ({"spec": ("warning", [warning])}, "transport"),
            "spec warning severity alone": ({"spec": ("warning", [])}, "transport"),
            "an info finding still counts as a finding": (
                {"spec": ("clean", [info])},
                None,
            ),
        }
        for name, (axes, category) in cases.items():
            with self.subTest(case=name, explicit=category):
                self._reset()
                batch = self._create_batch()
                self._accepted_architect(batch["batch_id"])
                candidate = self._accepted_candidate(batch["batch_id"])
                self._reported_review(
                    batch["batch_id"],
                    candidate,
                    outcome="blocked",
                    blockers={"status": "present", "details": "reviewer stopped"},
                    **axes,
                )

                decided = self._decide(
                    batch["batch_id"], "retry", reason_category=category
                )

                routing = self._routing(decided)
                self.assertEqual(
                    (routing["next_role"], routing["next_action"]),
                    ("developer", "developer-retry"),
                )
                self.assertIn(routing["reason_category"], {"code", "requirements"})
                self.assertTrue(decided["retry_candidate_required"])

    def test_changed_candidate_cannot_reuse_prior_review_evidence(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        first_candidate = self._accepted_candidate(batch["batch_id"], "a")
        blocker = {"severity": "blocker", "summary": "wrong", "evidence": "a.py:1"}
        first_review = self._reported_review(
            batch["batch_id"],
            first_candidate,
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=("blocker", [blocker]),
        )
        self._decide(batch["batch_id"], "retry")
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(retry["dispatch_id"])
        second_candidate, changed = self._developer_commit("b")
        self._submit(
            retry["dispatch_id"],
            self._developer_report(retry, second_candidate, changed),
        )
        self._decide(batch["batch_id"], "accept")

        self.assertEqual(
            self._batch_record(batch["batch_id"])["next_action"], "risk-assessment"
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(
                batch["batch_id"], "code-review", candidate=second_candidate
            )  # no risk assessment yet
        self._assess(batch["batch_id"], second_candidate, changed)
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(
                batch["batch_id"], "qa", candidate=second_candidate
            )  # first candidate's review does not count

        second = self._dispatch(
            batch["batch_id"], "code-review", candidate=second_candidate
        )["brief"]

        self.assertEqual(second["candidate_commit"], second_candidate)
        self.assertNotEqual(
            second["risk_assessment_id"], first_review["risk_assessment_id"]
        )
        self.assertNotEqual(second["dispatch_id"], first_review["dispatch_id"])

    def test_developer_retry_after_review_needs_a_new_candidate_and_never_reuses_the_reviewed_one(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        blocker = {"severity": "blocker", "summary": "wrong", "evidence": "x.py:1"}
        self._reported_review(
            batch["batch_id"],
            candidate,
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=("blocker", [blocker]),
        )

        decided = self._decide(batch["batch_id"], "retry")

        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="requirements",
            candidate=candidate,
            route="fix-forward",
        )
        self.assertEqual(routing["previous_role"], "code-review")
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(retry["snapshot_commit"], candidate)
        self._start(retry["dispatch_id"])
        changed = git_utils._changed_files_between(
            self.repo, self._batch_record(batch["batch_id"])["base_commit"], candidate
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._submit(
                retry["dispatch_id"], self._developer_report(retry, candidate, changed)
            )  # no fictitious re-report

    def test_a_forced_developer_retry_of_a_tooling_blocked_review_spends_the_budget(
        self,
    ) -> None:
        # Only a developer's own tooling-retry spends nothing. A human who sends a tooling-blocked
        # read-only stage back to the developer takes a developer retry: it is approver evidence
        # of a code defect, spends the budget and is refused once the budget is exhausted.
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._tooling_review(batch["batch_id"], candidate)

        with mock.patch.object(
            decisions, "_retry_policy", return_value={"max_developer_retries": 0}
        ):
            with self.assertRaisesRegex(
                coordinator.CoordinatorError, "budget is exhausted"
            ):
                self._decide(batch["batch_id"], "retry", retry_role="developer")

        decided = self._decide(batch["batch_id"], "retry", retry_role="developer")

        routing = self._routing(decided)
        self.assertEqual(routing["route"], "developer-retry")
        self.assertEqual(
            (routing["failure"]["domain"], routing["failure"]["method"]),
            ("code_test", "approver"),
        )
        self.assertEqual(routing["failure"]["matched"], "--retry-role developer")
        self.assertEqual(decisions._developer_retry_count(decided), 1)

    def test_a_tooling_blocked_review_retries_a_new_review_on_the_same_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        first = self._tooling_review(batch["batch_id"], candidate)

        decided = self._decide(batch["batch_id"], "retry")

        self._assert_route(
            decided,
            role="code-review",
            action="code-review",
            category="tooling",
            candidate=candidate,
            route="tooling-retry",
        )
        self.assertFalse(decided.get("retry_candidate_required"))
        self.assertFalse(decided.get("needs_attention", False))
        second = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)

    def test_a_review_that_worked_around_a_block_reruns_without_a_new_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        finding = [{"severity": "warning", "summary": "s", "evidence": "e"}]
        first = self._reported_review(
            batch["batch_id"], candidate, standards=("warning", finding)
        )

        with self.assertRaises(coordinator.CoordinatorError) as unnoted:
            self._decide(batch["batch_id"], "retry", reason_category="block-bypass")
        self.assertIn("--note", unnoted.exception.remedy)
        decided = self._decide(
            batch["batch_id"],
            "retry",
            reason_category="block-bypass",
            note="the review ran the blocked check through a script file",
        )

        self._assert_route(
            decided,
            role="code-review",
            action="code-review",
            category="block-bypass",
            candidate=candidate,
            route="bypass-rerun",
        )
        self.assertEqual(
            decided["dispatches"][-1]["decision"]["decision"],
            "retry",
            "the bypassing report is neither accepted nor overridden",
        )
        self.assertEqual(decisions._developer_retry_count(decided), 0)
        second = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)
        self.assertEqual(
            second["brief"]["transition"]["reason_category"], "block-bypass"
        )

    def test_risk_assessment_registers_the_retry_pinned_candidate_without_unlocking_review(
        self,
    ) -> None:
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        _, (candidate,), changed = self._retried_developer_candidate(batch_id, "x")
        # Same diff, different commit: only the retried report's own candidate may be assessed.
        other = _git(
            self.repo,
            "commit-tree",
            f"{candidate}^{{tree}}",
            "-p",
            candidate,
            "-m",
            "y",
        )
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._assess(batch_id, other, changed)
        self.assertEqual(
            caught.exception.message,
            "candidate commit does not match the developer report the pending retry continues",
        )
        self.assertIn(f"--candidate-commit {candidate}", caught.exception.remedy)

        self._assess(batch_id, candidate, changed)

        record = self._batch_record(batch_id)
        self.assertEqual(
            (
                record["next_action"],
                record["required_next_role"],
                record["retry_candidate_required"],
            ),
            ("developer-retry", "developer", True),
        )
        self.assertEqual(
            [item["candidate_commit"] for item in record["risk_assessments"]],
            [candidate],
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "coordinator-prepared next action"
        ):
            self._dispatch(batch_id, "code-review", candidate=candidate)
        retry = self._dispatch(batch_id, "developer", candidate=candidate)["brief"]
        self.assertEqual(retry["snapshot_commit"], candidate)
        self.assertEqual(
            retry["risk_assessment_id"],
            record["risk_assessments"][0]["risk_assessment_id"],
        )
        self._start(retry["dispatch_id"])
        with self.assertRaises(coordinator.CoordinatorError):
            self._submit(
                retry["dispatch_id"], self._developer_report(retry, candidate, changed)
            )  # the retry must produce a new candidate
        fix, fixed_files = self._developer_commit("fix")
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                fixed_files,
                commit_map=[
                    {"commit_sha": fix, "plan_entry_id": retry["commit_plan"][0]["id"]}
                ],
            ),
        )

    def test_review_blocker_can_be_blocked_only_once_the_developer_retry_budget_is_exhausted(
        self,
    ) -> None:
        blocker = {"severity": "blocker", "summary": "data loss", "evidence": "x.py:9"}
        for exhausted in (False, True):
            with self.subTest(exhausted=exhausted):
                self._reset()
                batch = self._create_batch()
                self._accepted_architect(batch["batch_id"])
                candidate = self._accepted_candidate(batch["batch_id"])
                self._reported_review(
                    batch["batch_id"], candidate, standards=("blocker", [blocker])
                )
                budget = {"max_developer_retries": 0 if exhausted else 1}
                with mock.patch.object(decisions, "_retry_policy", return_value=budget):
                    refused = "retry" if exhausted else "block"
                    with self.assertRaises(coordinator.CoordinatorError) as caught:
                        self._decide(batch["batch_id"], refused)
                    self.assertIn("abandon", caught.exception.remedy)
                    self.assertEqual(
                        self._batch_record(batch["batch_id"])["state"],
                        "awaiting-approval",
                    )
                    if exhausted:
                        self.assertIn("block", caught.exception.remedy)
                        decided = self._decide(batch["batch_id"], "block")
                        self.assertEqual(decided["state"], "blocked")

    def test_the_decision_packet_previews_the_route_the_decision_records(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)
        before = self._batch_record(batch["batch_id"])

        def packet(**flags: object) -> JsonObject:
            return coordinator.decision_packet(
                self._args(batch=batch["batch_id"], dispatch=None, **flags)
            )

        unflagged = packet()
        forced = packet(
            reason_category="verification-infrastructure", retry_role="developer"
        )
        preview = packet(reason_category="verification-infrastructure")

        self.assertEqual(unflagged["action"], "decide completion report")
        # No proven code defect: the unflagged preview shows the refusal ``batch decide`` gives.
        self.assertIsNone(unflagged["route_preview"]["retry"]["route"])
        self.assertEqual(
            unflagged["route_preview"]["retry"]["failure"]["domain"], "unknown"
        )
        self.assertEqual(unflagged["route_preview"]["abandon"], {"route": "abandon"})
        self.assertEqual(forced["route_preview"]["retry"]["route"], "developer-retry")
        self.assertEqual(
            forced["route_preview"]["retry"]["failure"]["method"], "approver"
        )
        retry = preview["route_preview"]["retry"]
        self.assertEqual(retry["route"], "same-candidate-rerun")
        self.assertNotIn("decided_at", retry)
        self.assertEqual(
            self._batch_record(batch["batch_id"]), before, "a preview writes nothing"
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        recorded = dict(self._routing(decided))
        recorded.pop("decided_at")
        self.assertEqual(retry, recorded)
        self.assertIsNone(packet()["route_preview"])

    def test_the_decision_packet_previews_the_tooling_retry_route(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._tooling_review(batch["batch_id"], candidate)

        preview = coordinator.decision_packet(
            self._args(batch=batch["batch_id"], dispatch=None)
        )["route_preview"]["retry"]

        self.assertEqual(
            (preview["route"], preview["reason_category"], preview["next_action"]),
            ("tooling-retry", "tooling", "code-review"),
        )
        decided = self._decide(batch["batch_id"], "retry")
        recorded = dict(self._routing(decided))
        recorded.pop("decided_at")
        self.assertEqual(preview, recorded)

    def test_a_new_candidate_cannot_reuse_an_old_approval_context_package_or_review_evidence(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        first_candidate = self._accepted_candidate(batch["batch_id"], "a")
        first_proposal = self._propose(
            batch["batch_id"], "code-review", candidate=first_candidate
        )
        blocker = {"severity": "blocker", "summary": "wrong", "evidence": "a.py:1"}
        first = self._dispatch(
            batch["batch_id"],
            "code-review",
            candidate=first_candidate,
            digest=first_proposal["transition_digest"],
        )["brief"]
        self._start(first["dispatch_id"], checkout=self.worktree)
        self._submit(
            first["dispatch_id"],
            self._base_report(
                first,
                "code-review",
                outcome="blocked",
                blockers={"status": "present", "details": "fix needed"},
                checks_run=self._checks(first, "not_run"),
                review={
                    "candidate_commit": first_candidate,
                    "scope": first["review_scope"],
                    **self._axes(("none", []), ("blocker", [blocker])),
                },
            ),
        )
        self._decide(batch["batch_id"], "retry")
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(retry["dispatch_id"])
        second_candidate, changed = self._developer_commit("b")
        self._submit(
            retry["dispatch_id"],
            self._developer_report(retry, second_candidate, changed),
        )
        self._decide(batch["batch_id"], "accept")
        self._assess(batch["batch_id"], second_candidate, changed)

        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(
                batch["batch_id"],
                "code-review",
                candidate=second_candidate,
                digest=first_proposal["transition_digest"],
            )
        second_proposal = self._propose(
            batch["batch_id"], "code-review", candidate=second_candidate
        )
        second = self._dispatch(
            batch["batch_id"],
            "code-review",
            candidate=second_candidate,
            digest=second_proposal["transition_digest"],
        )["brief"]

        self.assertNotEqual(
            second_proposal["transition_digest"], first_proposal["transition_digest"]
        )
        self.assertNotEqual(second["context_package_id"], first["context_package_id"])
        self.assertNotEqual(second["risk_assessment_id"], first["risk_assessment_id"])
        self.assertNotEqual(
            second["retry_idempotency_key"], first["retry_idempotency_key"]
        )
        self.assertEqual(
            (
                second["transition"]["previous_role"],
                second["transition"]["reason_category"],
            ),
            ("developer", None),
        )

    def test_code_review_brief_carries_the_accepted_divergence(self) -> None:
        brief = self._manual_developer(self.FIVE_ITEMS)
        self.assertIsNone(brief["commit_plan_divergence"])
        report, commits = self._divergent_report(brief)
        self._submit(brief["dispatch_id"], report)
        self._decide(self.batch_id, "accept")
        changed = report["changed_files"]
        self._assess(self.batch_id, commits[-1], changed)

        review = self._dispatch(self.batch_id, "code-review", candidate=commits[-1])

        expected = self._expected_divergence(brief, commits)
        self.assertEqual(review["brief"]["commit_plan_divergence"], expected)
        packet = coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=review["dispatch_id"])
        )
        self.assertEqual(packet["commit_plan_divergence"], expected)
        self.assertIsNone(packet["dod_coverage"])

        self._reset()
        self._create_batch()
        self._accepted_architect(self.batch_id)
        candidate = self._accepted_candidate(self.batch_id)

        review = self._dispatch(self.batch_id, "code-review", candidate=candidate)

        self.assertIsNone(review["brief"]["commit_plan_divergence"])

    def test_code_review_brief_skips_a_developer_retry_for_the_initial_divergence(
        self,
    ) -> None:
        brief = self._manual_developer(self.FIVE_ITEMS)
        report, commits = self._divergent_report(brief)
        self._submit(brief["dispatch_id"], report)
        self._decide(self.batch_id, "accept")
        self._assess(self.batch_id, commits[-1], report["changed_files"])
        self._reported_review(
            self.batch_id,
            commits[-1],
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=(
                "blocker",
                [{"severity": "blocker", "summary": "wrong", "evidence": "x.py:1"}],
            ),
        )
        self._decide(self.batch_id, "retry")
        retry = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        changed = git_utils._changed_files_between(
            self.repo, self._batch_record(self.batch_id)["base_commit"], fix
        )
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                changed,
                commit_map=self._commit_map([(fix, retry["commit_plan"][0])]),
            ),
        )
        self._decide(self.batch_id, "accept")
        self._assess(self.batch_id, fix, changed)

        review = self._dispatch(self.batch_id, "code-review", candidate=fix)

        self.assertEqual(
            review["brief"]["commit_plan_divergence"],
            self._expected_divergence(brief, commits),
        )

    def test_accept_with_findings_carries_them_into_the_code_review_brief(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer, candidate, changed = self._reported_developer(batch["batch_id"])
        report_sha256 = self._report_evidence(
            batch["batch_id"], developer["dispatch_id"]
        )["report_sha256"]

        decided = self._decide(
            batch["batch_id"], "accept", findings_file=self._findings_file()
        )

        [record] = decided["carried_items"]
        self.assertEqual(record["item_id"], "coordinator-finding-1")
        self.assertEqual(
            record["source"],
            {
                "kind": "coordinator-finding",
                "dispatch_id": developer["dispatch_id"],
                "report_sha256": report_sha256,
                "candidate_commit": candidate,
            },
        )
        self.assertEqual(
            {key: record[key] for key in ("summary", "files", "expected_evidence")},
            self.FINDING,
        )
        self.assertEqual(record["attached_by"], "Malove")
        self.assertEqual(decided["next_action"], "risk-assessment")
        self._assess(batch["batch_id"], candidate, changed)

        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)

        item = {
            "item_id": "coordinator-finding-1",
            "source": record["source"],
            **self.FINDING,
        }
        brief = review["brief"]
        self.assertEqual(brief["carried_items"], {"coordinator-finding": [item]})
        self.assertEqual(
            brief["transition"]["carried_items_sha256"],
            operational_guards.carried_items_digest(brief["carried_items"]),
        )
        architect = self._batch_record(batch["batch_id"])["dispatches"][0]
        architect_brief = ledger_ops._load_dispatch(
            ledger_ops._state_root(self._args(), self.repo), architect["dispatch_id"]
        )
        self.assertEqual(architect_brief["carried_items"], {})
        self.assertNotIn("carried_items_sha256", architect_brief["transition"])

    def test_an_open_coordinator_finding_sends_a_trigger_free_candidate_to_review(
        self,
    ) -> None:
        for carried in (False, True):
            with self.subTest(carried=carried):
                self._reset()
                batch_id = cast(
                    str, self._plan_batch(["add simple marker"])["batch_id"]
                )
                self._accepted_architect(batch_id)
                _, candidate, changed = self._reported_developer(batch_id)
                extra = {"findings_file": self._findings_file()} if carried else {}
                self._decide(batch_id, "accept", **extra)

                self._assess_without_triggers(batch_id, candidate, changed)

                stored = self._batch_record(batch_id)
                self.assertFalse(stored["risk_assessments"][-1]["review_required"])
                self.assertEqual(
                    stored["next_action"], "code-review" if carried else "qa"
                )

    def test_carry_over_is_refused_once_the_code_review_dispatch_exists(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        _, candidate, changed = self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept")
        self._assess(batch["batch_id"], candidate, changed)
        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        before = self._batch_record(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as unsent:
            self._carry_over(batch["batch_id"])
        self._start(review["dispatch_id"], checkout=self.worktree)
        with self.assertRaises(coordinator.CoordinatorError) as running:
            self._carry_over(batch["batch_id"])

        for refused in (unsent, running):
            self.assertIn(review["dispatch_id"], refused.exception.message)
            self.assertIn(candidate, refused.exception.message)
        self.assertIn("dispatch cancel", unsent.exception.remedy)
        self.assertIn("retry", running.exception.remedy)
        self.assertNotIn("dispatch cancel", running.exception.remedy)
        self.assertNotIn("carried_items", self._batch_record(batch["batch_id"]))
        self.assertEqual(
            before["coordinator_decisions"],
            self._batch_record(batch["batch_id"])["coordinator_decisions"],
        )

    def test_carry_over_after_a_batch_resume_reaches_the_next_review_brief(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        _, candidate, changed = self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept")
        self._assess(batch["batch_id"], candidate, changed)
        stalled = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self._start(stalled["dispatch_id"], checkout=self.worktree)
        self._age_heartbeat(stalled["dispatch_id"], 7200)
        event = coordinator.wait_dispatch(
            self._args(
                dispatch=stalled["dispatch_id"],
                timeout=1,
                poll_interval=1,
                stale_after=900,
            )
        )
        self.assertEqual(event["event"], "stale")
        coordinator.resume_batch(
            self._args(
                batch=batch["batch_id"],
                reason="runtime stopped after timeout",
                runtime_stopped=True,
                **self._approval(),
            )
        )
        self.assertEqual(
            self._batch_record(batch["batch_id"])["dispatches"][-1]["state"],
            "abandoned",
        )

        carried = self._carry_over(batch["batch_id"])

        self.assertEqual(carried["carried_item_ids"], ["coordinator-finding-1"])
        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertNotEqual(review["dispatch_id"], stalled["dispatch_id"])
        self.assertEqual(
            [item["item_id"] for item in self._carried(review["brief"])],
            ["coordinator-finding-1"],
        )

    def test_carry_over_after_a_decided_review_points_at_the_next_developer_accept(
        self,
    ) -> None:
        candidate = self._carried_review_candidate()
        review = self._reported_review(
            self.batch_id, candidate, carried={"coordinator-finding-1": "open"}
        )
        self._decide(self.batch_id, "retry")
        before = self._batch_record(self.batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._carry_over(self.batch_id)

        self.assertIn(review["dispatch_id"], refused.exception.message)
        self.assertIn("batch decide --findings-file", refused.exception.remedy)
        self.assertIn("next developer report", refused.exception.remedy)
        self.assertNotIn("deciding that dispatch", refused.exception.remedy)
        self.assertNotIn("dispatch cancel", refused.exception.remedy)
        self.assertEqual(self._batch_record(self.batch_id), before)

    def test_a_developer_retry_after_review_carries_both_kinds_for_one_retry(
        self,
    ) -> None:
        candidate = self._carried_review_candidate()
        self.assertEqual(
            decisions._developer_retry_count(self._batch_record(self.batch_id)), 0
        )
        finding = {
            "severity": "warning",
            "summary": "the reset path has no test",
            "evidence": "tests/test_x.py:1",
        }
        review = self._reported_review(
            self.batch_id,
            candidate,
            standards=("warning", [finding]),
            carried={"coordinator-finding-1": "open"},
        )

        decided = self._decide(self.batch_id, "retry")
        retry = self._dispatch(self.batch_id, "developer")["brief"]

        self.assertEqual(self._routing(decided)["route"], "fix-forward")
        self.assertEqual(decisions._developer_retry_count(decided), 1)
        section = retry["carried_items"]
        self.assertEqual(
            [item["item_id"] for item in section["coordinator-finding"]],
            ["coordinator-finding-1"],
        )
        self.assertEqual(
            section["review-finding"],
            [
                {
                    "item_id": "review-finding-1",
                    "source": {
                        "kind": "review-finding",
                        "dispatch_id": review["dispatch_id"],
                        "report_sha256": self._report_evidence(
                            self.batch_id, review["dispatch_id"]
                        )["report_sha256"],
                        "axis": "standards",
                        "severity": "warning",
                    },
                    "summary": "the reset path has no test",
                    "files": [],
                    "expected_evidence": "tests/test_x.py:1",
                }
            ],
        )
        self.assertEqual(
            retry["transition"]["carried_items_sha256"],
            operational_guards.carried_items_digest(section),
        )

    def test_a_developer_retry_before_review_carries_no_review_findings(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        self._retried_developer_candidate(batch["batch_id"], "x")

        retry = self._dispatch(batch["batch_id"], "developer")["brief"]

        self.assertEqual(retry["carried_items"], {})

    def test_a_review_retry_records_the_closed_item_list_its_developer_brief_carries(
        self,
    ) -> None:
        self._reported_review_with_items()
        preview = self._packet()["route_preview"]["retry"]

        decided = self._decide(self.batch_id, "retry")
        retry = self._dispatch(self.batch_id, "developer")["brief"]

        routing = dict(self._routing(decided))
        routing.pop("decided_at")
        self.assertEqual(routing, preview)
        self.assertEqual(routing["retry_item_ids"], self.RETRY_ITEMS)
        self.assertEqual(
            carried_items.section_item_ids(retry["carried_items"]), self.RETRY_ITEMS
        )
        self.assertEqual(
            [item["source"]["kind"] for item in self._carried(retry)],
            ["coordinator-finding", "review-finding"],
        )

    def test_a_review_retry_on_a_moved_base_rebases_the_reviewed_candidate_with_its_items(
        self,
    ) -> None:
        self._reported_review_with_items()
        upstream = self._push_upstream()

        decided = self._decide(self.batch_id, "retry")

        routing = self._routing(decided)
        self.assertEqual(
            (
                routing["route"],
                routing["retry_item_ids"],
                routing["rebase_target_commit"],
            ),
            ("rebase-fix-forward", self.RETRY_ITEMS, upstream),
        )
        self.assertIn("It is a fix-forward", routing["rationale"])

    def test_an_accept_with_findings_records_the_carry_over_route_it_previewed(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer, candidate, _ = self._reported_developer(batch["batch_id"])
        findings_file = self._findings_file()
        before = self._batch_record(self.batch_id)

        plain = self._packet()
        preview = self._packet(findings_file=findings_file)["route_preview"]

        self.assertEqual(set(plain["route_preview"]), {"retry", "abandon"})
        self.assertEqual(self._batch_record(self.batch_id), before)
        self.assertEqual(
            preview["carry-over"],
            {
                "route": "carry-over",
                "previous_role": "developer",
                "reason_category": None,
                "next_role": "code-review",
                "next_action": "code-review",
                "candidate_commit": candidate,
                "carried_item_ids": ["coordinator-finding-1"],
                "rationale": preview["carry-over"]["rationale"],
            },
        )
        self.assertEqual(preview["retry"], plain["route_preview"]["retry"])

        decided = self._decide(self.batch_id, "accept", findings_file=findings_file)

        decision = decided["coordinator_decisions"][-1]
        self.assertEqual(decision["routing"], preview["carry-over"])
        self.assertNotIn("next_role", decision)
        self.assertEqual(decided["next_action"], "risk-assessment")
        audit = self._decision_audits(self.batch_id)[-1]
        self.assertEqual(
            (audit["decision"], audit["route"], audit["dispatch_id"]),
            ("accept", "carry-over", developer["dispatch_id"]),
        )

    def test_a_carry_over_records_the_route_it_previewed_with_a_policy_approver(
        self,
    ) -> None:
        self._patch_config(approval_policy="milestone")
        batch_id, developer, candidate = self._auto_accepted_developer()
        findings_file = self._findings_file()

        preview = self._packet(findings_file=findings_file)["route_preview"]
        coordinator.carry_over_findings(
            self._args(batch=batch_id, findings_file=findings_file)
        )

        self.assertEqual(set(preview), {"carry-over"})
        self.assertEqual(preview["carry-over"]["candidate_commit"], candidate)
        decision = self._batch_record(batch_id)["coordinator_decisions"][-1]
        self.assertEqual(decision["routing"], preview["carry-over"])
        audit = self._decision_audits(batch_id)[-1]
        self.assertEqual(
            (audit["decision"], audit["route"], audit["approver"]),
            ("carry-over", "carry-over", {"kind": "policy", "name": "carry-over"}),
        )
        self.assertEqual(
            audit["evidence"], self._report_evidence(batch_id, developer["dispatch_id"])
        )

    def test_a_carry_over_preview_that_would_be_refused_says_why(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))
        findings_file = self._findings_file()

        architect = self._packet(findings_file=findings_file)["route_preview"]
        self._decide(self.batch_id, "accept")
        _, candidate, changed = self._reported_developer(self.batch_id)
        self._decide(self.batch_id, "accept")
        self._assess(self.batch_id, candidate, changed)
        review = self._dispatch(self.batch_id, "code-review", candidate=candidate)
        created = self._packet(findings_file=findings_file)["route_preview"]

        refusals = (architect["carry-over"], created["carry-over"])
        for refused in refusals:
            self.assertIsNone(refused["route"])
            self.assertTrue(refused["remedy"].strip())
        self.assertIn("--findings-file", refusals[0]["refused"])
        self.assertIn(review["dispatch_id"], refusals[1]["refused"])
        self.assertIn("route", architect["retry"])

    def test_an_accepted_review_on_a_moved_base_routes_to_the_rebaser(self) -> None:
        candidate = self._reviewed_candidate()
        pinned = self._batch_record(self.batch_id)["integration_base_commit"]
        unmoved = self._packet()["route_preview"]
        upstream = self._push_upstream()

        preview = self._packet()["route_preview"]["accept"]
        decided = self._decide(self.batch_id, "accept")

        self.assertNotIn("accept", unmoved)
        routing = self._routing(decided)
        recorded = dict(routing)
        recorded.pop("decided_at")
        self.assertEqual(recorded, preview)
        self.assertEqual(
            (
                routing["route"],
                routing["next_role"],
                routing["next_action"],
                routing["candidate_commit"],
                routing["rebase_target_commit"],
                routing["integration_base_commit"],
            ),
            ("rebase", "rebaser", "rebase", candidate, upstream, pinned),
        )
        self.assertEqual(
            (decided["next_action"], decided["required_next_role"]),
            ("rebase", "rebaser"),
        )
        self.assertEqual(decisions._developer_retry_count(decided), 0)
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(self.batch_id, "qa", candidate=candidate)

    def test_without_the_rebaser_role_an_accepted_review_keeps_qa(self) -> None:
        self._reviewed_candidate(rebaser=False)
        self._push_upstream()

        preview = self._packet()["route_preview"]
        decided = self._decide(self.batch_id, "accept")

        self.assertNotIn("accept", preview)
        self.assertEqual(decided["next_action"], "qa")

    def test_a_clean_rebase_goes_to_qa_without_a_new_review(self) -> None:
        brief, candidate, head = self._run_rebaser(conflict=False)

        accepted = self._decide(self.batch_id, "accept")
        changed = git_utils._changed_files_between(
            self.repo, brief["rebase_target_commit"], head
        )
        self._assess(self.batch_id, head, changed)
        assessed = self._batch_record(self.batch_id)
        qa = self._dispatch(self.batch_id, "qa", candidate=head)["brief"]

        self.assertEqual(brief["verification_commands"], ["true"])
        self.assertEqual(
            brief["transition"]["rebase_target_sha"], brief["rebase_target_commit"]
        )
        self.assertEqual(
            accepted["integration_base_commit"], brief["rebase_target_commit"]
        )
        link = accepted["rebases"][-1]
        self.assertEqual(
            (link["dispatch_id"], link["previous_candidate"], link["candidate"]),
            (brief["dispatch_id"], candidate, head),
        )
        self.assertTrue(
            accepted["coordinator_decisions"][-1]["rebase_check"]["rebased"][0][
                "patch_id_match"
            ]
        )
        self.assertEqual(assessed["next_action"], "qa")
        self.assertEqual(qa["candidate_commit"], head)
        roles = [item["role"] for item in assessed["dispatches"]]
        self.assertEqual(roles.count("code-review"), 1)
        self.assertEqual(decisions._developer_retry_count(assessed), 0)

    def test_a_rebase_with_resolved_conflicts_goes_to_qa_without_a_new_review(
        self,
    ) -> None:
        brief, _, head = self._run_rebaser(conflict=True)

        accepted = self._decide(self.batch_id, "accept")
        changed = git_utils._changed_files_between(
            self.repo, brief["rebase_target_commit"], head
        )
        self._assess(self.batch_id, head, changed)
        assessed = self._batch_record(self.batch_id)

        check = accepted["coordinator_decisions"][-1]["rebase_check"]
        self.assertEqual(len(check["patch_id_mismatches"]), 1)
        self.assertTrue(check["range_diff"])
        self.assertEqual(assessed["next_action"], "qa")
        self.assertEqual(
            self._dispatch(self.batch_id, "qa", candidate=head)["brief"][
                "candidate_commit"
            ],
            head,
        )
        roles = [item["role"] for item in assessed["dispatches"]]
        self.assertEqual(roles.count("code-review"), 1)

    def test_a_candidate_change_retry_of_a_review_routes_to_the_rebaser(self) -> None:
        candidate = self._reviewed_candidate()
        upstream = self._push_upstream()

        preview = self._packet(reason_category="candidate-change")["route_preview"][
            "retry"
        ]
        forced = self._packet(
            reason_category="candidate-change", retry_role="developer"
        )["route_preview"]["retry"]
        decided = self._decide(
            self.batch_id, "retry", reason_category="candidate-change"
        )

        self.assertEqual(forced["route"], "rebase-fix-forward")
        routing = self._routing(decided)
        self.assertEqual(preview["route"], "rebase")
        self.assertEqual(
            (
                routing["route"],
                routing["next_action"],
                routing["candidate_commit"],
                routing["rebase_target_commit"],
            ),
            ("rebase", "rebase", candidate, upstream),
        )
        self.assertEqual(decisions._developer_retry_count(decided), 0)
        self.assertEqual(
            self._dispatch(self.batch_id, "rebaser")["brief"]["rebase_target_commit"],
            upstream,
        )

    def test_an_explicit_assignment_of_the_rebaser_routes_an_accepted_review_to_it(
        self,
    ) -> None:
        candidate = self._reviewed_candidate()
        upstream = self._push_upstream()
        self._patch_config(
            assignment_plans={
                "developer": {},
                "code-review": {},
                "qa": {},
                "rebaser": {},
            }
        )

        decided = self._decide(self.batch_id, "accept")

        routing = self._routing(decided)
        self.assertEqual(
            (
                routing["route"],
                routing["next_role"],
                routing["candidate_commit"],
                routing["rebase_target_commit"],
            ),
            ("rebase", "rebaser", candidate, upstream),
        )
        self.assertEqual(decided["next_action"], "rebase")

    def test_a_rebase_without_a_new_commit_or_with_a_patch_id_mismatch_gets_a_full_review(
        self,
    ) -> None:
        """Issue #625: a rebase-fix-forward that adds no commit leaves nothing to delta-review, and
        a rebased copy changed by a conflict differs from its original by patch-id; both escalate
        to a full review without a manual choice."""
        with self.subTest(reason="no-new-commits"):
            _, candidate, upstream, copies, _ = self._rebased_fix_forward(fixed=False)
            brief = self._dispatch(self.batch_id, "code-review", candidate=copies[-1])[
                "brief"
            ]
            scope = brief["delta_review_scope"]
            self.assertEqual(
                (
                    scope["mode"],
                    scope["delta_base"],
                    scope["delta_commits"],
                    scope["reviewed_copies"],
                    scope["escalations"],
                    brief["carried_items"],
                ),
                (
                    "full",
                    None,
                    [],
                    [{"commit_sha": copies[0], "rebased_from": candidate}],
                    [
                        {
                            "reason": "no-new-commits",
                            "evidence": [f"{upstream}..{copies[-1]}"],
                        }
                    ],
                    {},
                ),
            )
        with self.subTest(reason="patch-id-mismatch"):
            self._reset()
            _, candidate, upstream, copies, fix = self._rebased_fix_forward(
                conflict=True
            )
            brief = self._dispatch(self.batch_id, "code-review", candidate=fix)["brief"]
            scope = brief["delta_review_scope"]
            mismatch = {"rebased_from": candidate, "commit_sha": copies[0]}
            self.assertEqual(
                (
                    scope["mode"],
                    scope["delta_base"],
                    scope["delta_commits"],
                    scope["reviewed_copies"],
                    scope["escalations"],
                    brief["carried_items"],
                ),
                (
                    "full",
                    upstream,
                    [copies[0], fix],
                    [],
                    [{"reason": "patch-id-mismatch", "evidence": [mismatch]}],
                    {},
                ),
            )

    def test_a_previous_candidate_commit_the_rebase_dropped_gets_a_full_review(
        self,
    ) -> None:
        """Issue #625: a rebase-fix-forward that drops a commit of the reviewed candidate leaves the
        candidate without a change the prior review judged, though the fix alone stays inside the
        carried items; the dropped commit escalates to a full review without a manual choice."""
        _, candidate, upstream, copies, fix = self._rebased_fix_forward(dropped=True)
        brief = self._dispatch(self.batch_id, "code-review", candidate=fix)["brief"]
        scope = brief["delta_review_scope"]

        self.assertEqual(
            (
                copies,
                scope["mode"],
                scope["delta_base"],
                scope["delta_commits"],
                scope["reviewed_copies"],
                scope["escalations"],
                brief["carried_items"],
            ),
            (
                [],
                "full",
                upstream,
                [fix],
                [],
                [
                    {
                        "reason": "dropped-commit",
                        "evidence": [
                            {
                                "rebased_from": candidate,
                                "dropped": "the fix replaces the marker",
                            }
                        ],
                    }
                ],
                {},
            ),
        )
        accepted, qa = self._accept_review_then_qa(brief)
        self.assertEqual((accepted["next_action"], qa["candidate_commit"]), ("qa", fix))

    def test_an_incomplete_item_for_code_review_sends_a_trigger_free_candidate_to_review(
        self,
    ) -> None:
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._reported_architect_with_items(
            {**INCOMPLETE_ITEM, "target_role": "code-review"}, batch_id=batch_id
        )
        self._decide(batch_id, "accept", carry_incomplete=True)
        developer, candidate, changed = self._reported_developer(batch_id)
        self.assertEqual(developer["carried_items"], {})
        self._decide(batch_id, "accept")

        self._assess_without_triggers(batch_id, candidate, changed)

        assessed = self._batch_record(batch_id)
        self.assertFalse(assessed["risk_assessments"][-1]["review_required"])
        self.assertEqual(assessed["next_action"], "code-review")
        review = self._reported_review(
            batch_id, candidate, carried={"incomplete-item-1": "closed"}
        )
        self.assertEqual(
            [item["item_id"] for item in self._carried(review)], ["incomplete-item-1"]
        )
        done = self._decide(batch_id, "accept")
        self.assertEqual(done["next_action"], "qa")
        self.assertEqual(
            carried_items.open_incomplete_items(self._root(), done, "code-review"), []
        )

    def test_the_decision_packet_shows_incomplete_items_and_previews_their_carry_over(
        self,
    ) -> None:
        self._reported_architect_with_items()
        before = self._batch_record(self.batch_id)

        packet = self._packet()

        self.assertEqual(packet["incomplete_items"], [INCOMPLETE_ITEM])
        self.assertEqual(
            set(packet["route_preview"]), {"retry", "abandon", "carry-over"}
        )
        self.assertEqual(self._batch_record(self.batch_id), before)
        decided = self._decide(self.batch_id, "accept", carry_incomplete=True)
        self.assertEqual(
            decided["coordinator_decisions"][-1]["routing"],
            packet["route_preview"]["carry-over"],
        )
        self._reset()
        self._reported_architect_with_items(
            {**INCOMPLETE_ITEM, "target_role": "architect"}
        )

        refused = self._packet()["route_preview"]["carry-over"]

        self.assertIsNone(refused["route"])
        self.assertIn("target the architect role itself", refused["refused"])
        self.assertIn("--narrowed", refused["remedy"])

    def test_a_narrowed_review_retry_reruns_on_the_same_candidate_with_its_items_only(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._reported_review(
            batch["batch_id"],
            candidate,
            incomplete_items=[{**INCOMPLETE_ITEM, "target_role": "code-review"}],
        )
        before = self._batch_record(self.batch_id)

        plain = self._packet()["route_preview"]["retry"]
        preview = self._packet(narrowed=True)["route_preview"]["retry"]
        self.assertEqual(self._batch_record(self.batch_id), before)

        decided = self._decide(self.batch_id, "retry", narrowed=True)

        # Unflagged, the incomplete items prove no code defect, so the retry is refused a
        # developer instead of routing to one; narrowing is the route that stays.
        self.assertIsNone(plain["route"])
        self.assertEqual(plain["failure"]["domain"], "unknown")
        self.assertIn("proves no code defect", plain["refused"])
        routing = self._routing(decided)
        self.assertEqual(
            (
                routing["next_role"],
                routing["next_action"],
                routing["reason_category"],
                routing["candidate_commit"],
                routing["route"],
                routing["carried_item_ids"],
            ),
            (
                "code-review",
                "code-review",
                None,
                candidate,
                "narrowed-retry",
                ["incomplete-item-1"],
            ),
        )
        self.assertEqual(decided["next_action"], "code-review")
        recorded = dict(routing)
        recorded.pop("decided_at")
        self.assertEqual(recorded, preview)
        self.assertEqual(decisions._developer_retry_count(decided), 0)
        self.assertFalse(decided.get("needs_attention", False))
        expected = self._incomplete(
            review,
            {
                "item_id": "incomplete-item-1",
                "target_role": "code-review",
                "route": "narrowed-retry",
            },
        )
        narrowed = self._reported_review(
            self.batch_id, candidate, carried={"incomplete-item-1": "closed"}
        )
        self.assertEqual(narrowed["candidate_commit"], candidate)
        self.assertEqual(narrowed["carried_items"], expected)

        done = self._decide(self.batch_id, "accept")

        self.assertEqual(done["next_action"], "qa")
        self.assertEqual(
            carried_items.brief_section(self._root(), done, "code-review", "work"),
            {},
            "the narrowed items reach only the retry's brief",
        )
