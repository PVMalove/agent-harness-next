"""Coordinator auto-policy, auto-decision, auto-stop, and auto-report tests."""

from __future__ import annotations
import hashlib
import json
from unittest import mock
from harness.orchestration import (
    coordinator,
    qa_lane,
)
from harness.orchestration.core import git_utils, utils, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    ledger_ops,
)
from harness.orchestration.workflow import (
    decisions,
    history,
)
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    INCOMPLETE_ITEM,
    TOOLING_BLOCKER,
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorAutoPolicyTests(CoordinatorRetryRoutingBase):
    def test_structured_empty_evidence_is_auto_accepted(self) -> None:
        self._patch_config(approval_policy="auto")
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        report = self._base_report(
            brief,
            "architect",
            blockers={"status": "none", "details": ""},
            risks={"status": "none", "details": ""},
        )
        self.assertTrue(self._submit(brief["dispatch_id"], report)["auto_accepted"])

    def test_correcting_a_none_alias_keeps_auto_policy_active(self) -> None:
        self._patch_config(approval_policy="auto")
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        report = self._base_report(
            brief, "architect", blockers={"status": "нет", "details": ""}
        )
        before = self._batch_record(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError):
            self._submit(brief["dispatch_id"], report)
        self.assertEqual(self._batch_record(batch["batch_id"]), before)

        report["blockers"] = {"status": "none", "details": ""}
        submitted = self._submit(brief["dispatch_id"], report)
        self.assertTrue(submitted["auto_accepted"])
        stored = self._batch_record(batch["batch_id"])
        self.assertNotIn("auto_stop", stored)
        self.assertNotIn("needs_attention", stored)
        self.assertEqual(stored["dispatches"][0]["decision"]["decision"], "accept")
        self.assertEqual(stored["next_action"], "developer")

    def test_correcting_an_invalid_check_result_keeps_auto_policy_active(self) -> None:
        self._patch_config(approval_policy="auto")
        batch = self._create_batch()
        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(batch["batch_id"])["dispatches"][-1][
            "dispatch_id"
        ]
        brief = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        candidate, changed = self._developer_commit("auto-check-result")
        report = self._developer_report(
            brief, candidate, changed, checks_run=self._checks(brief, "unknown")
        )
        before = self._batch_record(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._submit(developer_id, report)

        self.assertIn("checks_run[0].result", caught.exception.message)
        self.assertEqual(self._batch_record(batch["batch_id"]), before)
        for suffix in ("json", "md"):
            self.assertFalse(
                (self._records() / "reports" / f"{developer_id}.{suffix}").exists()
            )
        report["checks_run"] = self._checks(brief, "pass")
        submitted = self._submit(developer_id, report)
        self.assertTrue(submitted["auto_accepted"])
        recorded = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(recorded["checks_run"], self._checks(brief, "pass"))
        stored = self._batch_record(batch["batch_id"])
        self.assertNotIn("auto_stop", stored)
        self.assertNotIn("needs_attention", stored)
        self.assertEqual(stored["dispatches"][1]["decision"]["decision"], "accept")
        self.assertIn(stored["next_action"], {"code-review", "qa"})

    def test_auto_clean_report_is_accepted_outside_the_low_risk_zones(self) -> None:
        self._patch_config(approval_policy="auto")
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        result = self._submit(
            brief["dispatch_id"], self._base_report(brief, "architect")
        )

        stored = self._batch_record(batch["batch_id"])
        self.assertTrue(result["auto_accepted"])
        self.assertEqual(
            stored["coordinator_decisions"][-1]["approved_by"], "policy:auto"
        )
        self.assertEqual(stored["next_action"], "developer")
        self.assertEqual(stored["dispatches"][-1]["state"], "approved")

    def test_auto_accepts_a_clean_qa_report_outside_the_low_risk_zones(self) -> None:
        self._patch_config(approval_policy="auto")
        plan = self._batch_plan()
        plan["definition_of_done"] = ["add simple marker"]
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        batch = coordinator.create_batch(self._args(**plan))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = batch["batch_id"]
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

        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["risk_assessments"][0]["review_required"], False)
        self.assertEqual(stored["dispatches"][-1]["role"], "qa")
        self.assertEqual(stored["dispatches"][-1]["state"], "approved")

        qa_id = stored["dispatches"][-1]["dispatch_id"]
        qa = coordinator._read_object(
            self._records() / "dispatches" / f"{qa_id}.json", "dispatch"
        )
        self._stage_report(
            batch["batch_id"],
            qa_id,
            self._base_report(
                qa,
                "qa",
                checks_run=self._checks(qa, "pass"),
                blockers={"status": "none", "details": ""},
            ),
            via_qa_lane=True,
        )
        report_path = self._records() / "reports" / f"{qa_id}.json"
        with mock.patch.object(
            qa_lane,
            "run",
            return_value={"state": "reported", "report": str(report_path)},
        ):
            result = coordinator.run_qa(self._args(dispatch=qa_id))

        stored = self._batch_record(batch["batch_id"])
        self.assertTrue(result["auto_accepted"])
        self.assertEqual(stored["dispatches"][-1]["decision"]["decision"], "accept")
        self.assertEqual(stored["next_action"], "publish")
        self.assertEqual(
            stored["dispatches"][-1]["decision"]["approved_by"], "policy:auto"
        )

    def test_auto_stops_on_a_qa_gate_that_failed_on_its_environment(self) -> None:
        batch_id, result = self._auto_failed_qa(
            "FAILED tests/a.py::t - OSError: [Errno 30] Read-only file system: "
            "'/tmp/harness-db-1'\n1 failed, 9 passed in 1.00s"
        )

        stored = self._batch_record(batch_id)
        self.assertEqual(result["outcome"], "stopped")
        self.assertEqual(
            (stored["auto_stop"]["category"], stored["auto_stop"]["reason"]),
            ("no-automatic-route", "qa-environment-failure"),
        )
        self.assertIn("batch rewind --to qa", stored["auto_stop"]["evidence"]["remedy"])
        self.assertNotIn("decision", stored["dispatches"][-1])
        self.assertEqual(decisions._developer_retry_count(stored), 0)
        self.assertTrue(coordinator.validate_ledger(self._args())["valid"])

    def test_auto_retries_the_developer_on_a_qa_gate_that_failed_on_the_code(
        self,
    ) -> None:
        batch_id, result = self._auto_failed_qa(
            "FAILED tests/a.py::t - AssertionError: assert 1 == 2\n1 failed in 1.00s"
        )

        stored = self._batch_record(batch_id)
        self.assertEqual(result["outcome"], "decided")
        self.assertNotIn("auto_stop", stored)
        routing = stored["coordinator_decisions"][-1]["routing"]
        self.assertEqual(routing["next_action"], "developer-retry")

    def test_a_policy_auto_accept_audits_a_policy_approver(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief, "architect", blockers={"status": "none", "details": ""}
            ),
        )

        audit = self._decision_audits(batch["batch_id"])[-1]
        self.assertEqual(
            audit,
            {
                "dispatch_id": brief["dispatch_id"],
                "decision": "accept",
                "route": None,
                "evidence": self._report_evidence(
                    batch["batch_id"], brief["dispatch_id"]
                ),
                "approver": {"kind": "policy", "name": "low_risk"},
                "approved_at": audit["approved_at"],
            },
        )
        self.assertTrue(audit["approved_at"])

    def test_an_auto_accepted_verification_report_is_assessed_on_its_pinned_candidate(
        self,
    ) -> None:
        """A verification report is read-only and has no commit of its own: its policy chain
        assesses the candidate its dispatch pinned and hands that candidate to QA, so the chain
        completes and report complete has nothing left to run."""
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        plan = self._batch_plan()
        plan["definition_of_done"] = ["add simple marker"]
        with mock.patch.object(self, "_batch_plan", return_value=plan):
            batch = self._create_batch()
        architect = self._live_architect(batch["batch_id"])
        developer_id = self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )["next_dispatch_id"]
        developer = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        candidate, changed = self._developer_commit("marker")
        self._submit(
            developer_id,
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "verification environment unavailable",
                },
            ),
        )
        self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )
        verification = self._dispatch(
            batch["batch_id"], "verification", candidate=candidate
        )["brief"]
        self._start(verification["dispatch_id"], checkout=self.worktree)

        submitted = self._submit(
            verification["dispatch_id"],
            self._base_report(verification, "verification"),
        )

        self.assertTrue(submitted["auto_accepted"])
        self.assertNotIn("completion", submitted)
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(
            [item["candidate_commit"] for item in stored["risk_assessments"]],
            [candidate],
        )
        self.assertEqual(submitted["next_action"], "qa")
        qa = stored["dispatches"][-1]
        self.assertEqual(
            (qa["role"], qa["dispatch_id"]), ("qa", submitted["next_dispatch_id"])
        )
        self.assertEqual(
            coordinator._read_object(
                self._records() / "dispatches" / f"{qa['dispatch_id']}.json",
                "dispatch",
            )["candidate_commit"],
            candidate,
        )
        before = self._ledger_files()

        repeated = self._complete(verification["dispatch_id"])

        self.assertEqual(
            repeated["steps"],
            dict.fromkeys(
                ("policy-decide", "risk-assess", "next-dispatch"), "already-done"
            ),
        )
        self.assertEqual(self._ledger_files(), before)

    def test_low_risk_divergent_report_with_full_coverage_is_auto_accepted_with_an_audit_record(
        self,
    ) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        brief = self._auto_developer(self.FIVE_ITEMS)
        report, commits = self._divergent_report(brief)

        result = self._submit(brief["dispatch_id"], report)

        self.assertTrue(result["auto_accepted"])
        stored = self._batch_record(self.batch_id)
        decision = stored["coordinator_decisions"][-1]
        self.assertEqual(decision["dispatch_id"], brief["dispatch_id"])
        self.assertEqual(decision["approved_by"], "policy:low_risk")
        self.assertEqual(decision["note"], decisions.AUTO_ACCEPT_RATIONALE)
        self.assertEqual(
            decision["commit_plan_divergence"],
            self._expected_divergence(brief, commits),
        )
        self.assertEqual(
            stored["dispatches"][1]["decision"]["commit_plan_divergence"],
            decision["commit_plan_divergence"],
        )

    def test_milestone_report_with_a_not_covered_item_is_not_auto_accepted(
        self,
    ) -> None:
        self._patch_config(approval_policy="milestone")
        brief = self._auto_developer(["one", "two", "three"])

        result = self._submit(brief["dispatch_id"], self._not_covered_report(brief))

        self.assertNotIn("auto_accepted", result)
        self.assertNotIn(
            "decision", self._batch_record(self.batch_id)["dispatches"][-1]
        )

    def test_policy_never_auto_accepts_an_out_of_scope_developer_report(self) -> None:
        for policy in ("low_risk", "milestone", "auto"):
            with self.subTest(policy=policy):
                self._reset()
                self._patch_config(approval_policy=policy, low_risk_paths=["**"])
                batch_id = self._plan_batch(["one"], ["services/a.py"])["batch_id"]
                architect = self._dispatch(batch_id, "architect")["brief"]
                self._start(architect["dispatch_id"])
                self._submit(
                    architect["dispatch_id"],
                    self._base_report(architect, "architect"),
                )
                developer_id = self._batch_record(batch_id)["dispatches"][-1][
                    "dispatch_id"
                ]
                brief = coordinator._read_object(
                    self._records() / "dispatches" / f"{developer_id}.json",
                    "dispatch",
                )
                self._start(developer_id)
                report, _ = self._out_of_scope_report(brief)

                result = self._submit(developer_id, report)

                self.assertNotIn("auto_accepted", result)
                self.assertNotIn(
                    "decision", self._batch_record(batch_id)["dispatches"][-1]
                )

    def test_carry_over_attaches_findings_after_a_policy_auto_accept(self) -> None:
        self._patch_config(approval_policy="milestone")
        batch_id, developer, candidate = self._auto_accepted_developer()
        self.assertEqual(self._batch_record(batch_id)["next_action"], "qa")

        carried = self._carry_over(batch_id)

        stored = self._batch_record(batch_id)
        self.assertEqual(carried["carried_item_ids"], ["coordinator-finding-1"])
        self.assertEqual(stored["next_action"], "code-review")
        [record] = stored["carried_items"]
        self.assertEqual(record["source"]["dispatch_id"], developer["dispatch_id"])
        self.assertEqual(record["source"]["candidate_commit"], candidate)
        self.assertEqual(record["attached_by"], "policy:carry-over")
        decision = stored["coordinator_decisions"][-1]
        self.assertEqual(
            (decision["decision"], decision["dispatch_id"], decision["approved_by"]),
            ("carry-over", developer["dispatch_id"], "policy:carry-over"),
        )
        self.assertEqual(decisions._developer_retry_count(stored), 0)
        review = self._dispatch(batch_id, "code-review", candidate=candidate)
        self.assertEqual(
            [item["item_id"] for item in self._carried(review["brief"])],
            ["coordinator-finding-1"],
        )

    def test_only_a_review_closing_every_carried_item_is_auto_accepted(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        for carried, auto in (
            (None, False),
            ({"coordinator-finding-1": "unverified"}, False),
            ({"coordinator-finding-1": "closed"}, True),
        ):
            with self.subTest(carried=carried):
                self._reset()
                brief = self._auto_developer(["route retries by cause"])
                candidate, changed = self._developer_commit("x")
                self._submit(
                    brief["dispatch_id"],
                    self._developer_report(brief, candidate, changed),
                )
                self._carry_over(self.batch_id)

                review = self._reported_review(
                    self.batch_id, candidate, carried=carried
                )

                entry = self._batch_record(self.batch_id)["dispatches"][-1]
                self.assertEqual(entry["dispatch_id"], review["dispatch_id"])
                if auto:
                    self.assertEqual(
                        entry["decision"]["approved_by"], "policy:low_risk"
                    )
                else:
                    self.assertNotIn("decision", entry)

    def test_auto_carries_a_moved_base_after_qa_through_the_rebaser_back_to_qa(
        self,
    ) -> None:
        self._install_rebaser()
        self._patch_config(approval_policy="auto")
        plan = self._batch_plan()
        plan["definition_of_done"] = ["add simple marker"]
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        batch = coordinator.create_batch(self._args(**plan))
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.batch_id = batch_id = batch["batch_id"]
        architect = self._dispatch(batch_id, "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(batch_id)["dispatches"][-1]["dispatch_id"]
        developer = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer_id, self._developer_report(developer, candidate, changed)
        )
        qa_id = self._batch_record(batch_id)["dispatches"][-1]["dispatch_id"]
        qa = coordinator._read_object(
            self._records() / "dispatches" / f"{qa_id}.json", "dispatch"
        )
        self._stage_report(
            batch_id,
            qa_id,
            self._base_report(qa, "qa", checks_run=self._checks(qa, "pass")),
            via_qa_lane=True,
        )
        upstream = self._push_upstream()
        report_path = self._records() / "reports" / f"{qa_id}.json"
        with mock.patch.object(
            qa_lane,
            "run",
            return_value={"state": "reported", "report": str(report_path)},
        ):
            coordinator.run_qa(self._args(dispatch=qa_id))

        moved = self._batch_record(batch_id)
        decision = moved["dispatches"][-1]["decision"]
        self.assertEqual(
            (
                decision["approved_by"],
                decision["routing"]["route"],
                decision["routing"]["rebase_target_commit"],
                moved["next_action"],
            ),
            ("policy:auto", "rebase", upstream, "rebase"),
        )
        self.assertNotIn("auto_stop", moved)
        self.assertFalse(moved.get("manual_recovery"))
        # The coordinator session creates the next dispatch without an approval of its own.
        brief = coordinator.create_dispatch(
            self._args(
                transition_digest=None,
                approved_by=None,
                approved_at=None,
                **self._proposal_fields(batch_id, "rebaser", "work", None),
            )
        )["brief"]
        self.assertEqual(brief["coordinator_approval"]["approved_by"], "policy:auto")
        self.assertIn(
            "rebase",
            self._batch_record(batch_id)["auto_decisions"][-1]["evidence"][
                "lifted_milestones"
            ],
        )
        self._start(brief["dispatch_id"])
        head = self._rebased(brief, conflict=False)
        result = self._submit(brief["dispatch_id"], self._rebaser_report(brief, head))

        done = self._batch_record(batch_id)
        self.assertTrue(result["auto_accepted"])
        self.assertEqual(done["integration_base_commit"], upstream)
        self.assertEqual(
            (done["dispatches"][-1]["role"], done["dispatches"][-1]["state"]),
            ("qa", "approved"),
        )
        qa_again = coordinator._read_object(
            self._records()
            / "dispatches"
            / f"{done['dispatches'][-1]['dispatch_id']}.json",
            "dispatch",
        )
        self.assertEqual(qa_again["candidate_commit"], head)
        self.assertNotIn("auto_stop", done)

    def test_a_rebaser_dispatch_outside_auto_needs_the_explicit_approval_of_its_target(
        self,
    ) -> None:
        self._reviewed_candidate()
        upstream = self._push_upstream()
        self._decide(self.batch_id, "accept")

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_dispatch(
                self._args(
                    transition_digest=None,
                    approved_by=None,
                    approved_at=None,
                    **self._proposal_fields(self.batch_id, "rebaser", "work", None),
                )
            )
        proposal = self._propose(self.batch_id, "rebaser")
        brief = self._dispatch(
            self.batch_id, "rebaser", digest=proposal["transition_digest"]
        )["brief"]

        self.assertIn("--approved-by", refused.exception.remedy)
        self.assertEqual(proposal["transition"]["rebase_target_sha"], upstream)
        self.assertEqual(
            (
                brief["rebase_target_commit"],
                brief["transition"]["next_action"],
                brief["coordinator_approval"]["approved_by"],
            ),
            (upstream, "rebase", "Malove"),
        )

    def test_a_report_with_incomplete_items_is_never_auto_accepted(self) -> None:
        clean: JsonObject = {
            "outcome": "completed",
            "blockers": {"status": "none", "details": ""},
            "risks": {"status": "none", "details": ""},
            "checks_run": [],
        }
        for policy in ("low_risk", "milestone", "auto"):
            with self.subTest(policy=policy, path="policy"):
                config_ = {"approval_policy": policy, "low_risk_paths": ["**"]}
                batch = {"approval_policy": policy, "allowed_paths": ["services/a.py"]}
                architect = {"role": "architect", "purpose": "work"}
                self.assertEqual(
                    decisions._auto_accept_policy(config_, batch, architect, clean),
                    policy,
                )
                self.assertIsNone(
                    decisions._auto_accept_policy(
                        config_,
                        batch,
                        architect,
                        {**clean, "incomplete_items": [dict(INCOMPLETE_ITEM)]},
                    )
                )
            with self.subTest(policy=policy, path="report submit"):
                self._reset()
                self._patch_config(approval_policy=policy, low_risk_paths=["**"])
                brief = self._reported_architect_with_items()
                stored = self._batch_record(self.batch_id)
                self.assertNotIn("decision", stored["dispatches"][0])
                self.assertEqual(stored["state"], "awaiting-approval")
                self.assertEqual(
                    stored["dispatches"][-1]["dispatch_id"], brief["dispatch_id"]
                )

    def test_auto_approves_the_batch_plan_by_policy(self) -> None:
        batch_id = self._auto_batch()

        stored = self._batch_record(batch_id)
        plan = self._records() / "plans" / f"{batch_id}.json"
        self.assertEqual(stored["state"], "awaiting-approval")
        self.assertEqual(stored["coordinator_approval"]["approved_by"], "policy:auto")
        [record] = self._auto_records()
        self.assertEqual(record["kind"], "batch-approve")
        self.assertEqual(
            record["evidence"],
            {
                "plan_sha256": hashlib.sha256(
                    utils._canonical(json.loads(plan.read_text())).encode("utf-8")
                ).hexdigest(),
                "scope_preflight_status": "pass",
                "definition_of_done_items": 1,
            },
        )
        history._validate_batch_integrity(
            ledger_ops._state_root(self._args(), self.repo), stored
        )

    def test_batch_approve_without_auto_still_needs_a_human(self) -> None:
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        batch = coordinator.create_batch(self._args(**self._batch_plan()))
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.approve_batch(
                self._args(batch=batch["batch_id"], approved_by=None, approved_at=None)
            )
        self.assertIn("approved-by", refused.exception.message)
        self.assertEqual(self._batch_record(batch["batch_id"])["state"], "planned")

    def test_auto_approves_a_dispatch_and_records_its_evidence(self) -> None:
        self._auto_batch()

        brief = self._auto_dispatch("architect")

        self.assertEqual(brief["coordinator_approval"]["approved_by"], "policy:auto")
        [record] = self._auto_records("dispatch")
        entry = self._batch_record(self.batch_id)["dispatches"][-1]
        self.assertEqual(record["dispatch_id"], brief["dispatch_id"])
        self.assertEqual(
            record["evidence"],
            {
                "transition_digest": brief["transition_digest"],
                "brief_sha256": entry["brief_sha256"],
                "lifted_milestones": [],
                "route_preview": None,
                "reason_category": None,
                "report_sha256": None,
            },
        )

    def test_auto_approves_a_planned_continuation_by_policy(self) -> None:
        self._auto_batch(definition_of_done=["first slice", "remaining slice"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        developer_id = self._batch_record(self.batch_id)["dispatches"][-1][
            "dispatch_id"
        ]
        brief = coordinator._read_object(
            self._records() / "dispatches" / f"{developer_id}.json", "dispatch"
        )
        self._start(developer_id)
        first, changed = self._developer_commit("first")
        checkpoint = self._checkpoint_writer(brief, first, changed)
        facts = workspace._prepare_agent_inbox(self.repo) / "continuation-facts.json"
        facts.write_text(
            json.dumps(
                {
                    "dispatch_id": developer_id,
                    "remaining_definition_of_done": checkpoint[
                        "remaining_definition_of_done"
                    ],
                    "risks": checkpoint["risks"],
                    "dependencies": brief["dependencies"],
                }
            ),
            encoding="utf-8",
        )

        coordinator.resume_dispatch(
            self._args(
                dispatch=developer_id,
                termination_reason=None,
                trigger="vertical-slice",
                measured_value=None,
                file=str(facts),
                note=None,
                approved_by=None,
                approved_at=None,
            )
        )

        stored = self._batch_record(self.batch_id)
        self.assertEqual(
            stored["coordinator_decisions"][-1]["approved_by"], "policy:auto"
        )
        [record] = self._auto_records("continuation")
        self.assertEqual(
            (record["dispatch_id"], record["evidence"]["trigger"]),
            (developer_id, "vertical-slice"),
        )

    def test_auto_decide_accepts_an_architect_report_with_risks_and_pins_its_plan(
        self,
    ) -> None:
        self._auto_batch(definition_of_done=["one", "two"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        submitted = self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "the schema grows"},
            ),
        )
        self.assertIn("batch auto-decide", submitted["next_coordinator_command"])
        plan = self._plan_file(
            [self._plan_entry("first", [1]), self._plan_entry("second", [2])]
        )

        decided = self._auto_decide(commit_plan_file=plan)

        stored = self._batch_record(self.batch_id)
        decision = stored["dispatches"][0]["decision"]
        self.assertEqual(
            (decided["decision"], decision["approved_by"], stored["next_action"]),
            ("accept", "policy:auto", "developer"),
        )
        self.assertEqual(
            [entry["id"] for entry in stored["commit_plan"]], ["first", "second"]
        )
        evidence = decided["auto_decision"]["evidence"]
        self.assertEqual(
            evidence["accepted_risks"],
            [
                {
                    "source": "report",
                    "risks": {"status": "present", "details": "the schema grows"},
                }
            ],
        )
        self.assertEqual(evidence["commit_plan_sha256"], decision["commit_plan_sha256"])
        self.assertEqual(
            evidence["report_sha256"], stored["dispatches"][0]["report_sha256"]
        )
        audit = self._decision_audits(self.batch_id)[-1]
        self.assertEqual(audit["approver"], {"kind": "policy", "name": "auto"})

    def test_auto_decide_carries_findings_with_a_developer_accept(self) -> None:
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )

        decided = self._auto_decide(findings_file=self._findings_file())

        routing = decided["auto_decision"]["evidence"]["route_preview"]
        self.assertEqual(
            (decided["decision"], routing["route"], decided["next_action"]),
            ("accept", "carry-over", "risk-assessment"),
        )
        self.assertEqual(
            decided["auto_decision"]["evidence"]["carried_item_ids"],
            ["coordinator-finding-1"],
        )
        self.assertIn(
            {"source": "risk_triggers", "triggers": ["transactions"]},
            decided["auto_decision"]["evidence"]["accepted_risks"],
        )

    def test_batch_carry_over_under_auto_is_recorded_as_policy_auto(self) -> None:
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        self._auto_decide()

        carried = self._carry_over(self.batch_id)

        stored = self._batch_record(self.batch_id)
        self.assertEqual(
            stored["coordinator_decisions"][-1]["approved_by"], "policy:auto"
        )
        [record] = self._auto_records("carry-over")
        self.assertEqual(
            record["evidence"]["carried_item_ids"], carried["carried_item_ids"]
        )

    def test_auto_decide_needs_a_bug_ticket_for_a_tooling_retry(self) -> None:
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("tooled")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "a hook blocked a legitimate check command",
                },
                checks_run=self._checks(developer, "not_run"),
                tooling_blocker=dict(TOOLING_BLOCKER),
            ),
        )
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._auto_decide()
        self.assertIn("--bug-ticket", refused.exception.remedy)
        self.assertNotIn(
            "decision", self._batch_record(self.batch_id)["dispatches"][-1]
        )

        decided = self._auto_decide(bug_ticket="#700")

        self.assertEqual(decided["route"], "tooling-retry")
        self.assertEqual(decided["auto_decision"]["evidence"]["bug_ticket"], "#700")
        retry = self._auto_dispatch("developer")
        self.assertEqual(retry["coordinator_approval"]["approved_by"], "policy:auto")

    def test_auto_decide_narrows_a_retry_to_the_architect_items(self) -> None:
        self._auto_batch()
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        item = {**INCOMPLETE_ITEM, "target_role": "architect"}
        self._submit(
            architect["dispatch_id"],
            self._base_report(architect, "architect", incomplete_items=[item]),
        )

        decided = self._auto_decide()

        self.assertEqual(
            (decided["decision"], decided["route"]), ("retry", "narrowed-retry")
        )
        self.assertEqual(decided["next_action"], "architect")

    def test_auto_decide_stops_a_narrowed_retry_that_repeats_its_items(self) -> None:
        """Issue #1434: two narrowed-retry reports in a row repeat the same incomplete items
        with the same evidence, so a third narrowed retry would loop; the policy stops."""
        self._auto_batch()
        item = {**INCOMPLETE_ITEM, "target_role": "architect"}
        for _ in range(2):
            self.assertEqual(
                self._narrowed_architect_round(item)["route"], "narrowed-retry"
            )
        first_retry = self._batch_record(self.batch_id)["dispatches"][-1]["dispatch_id"]

        stopped = self._narrowed_architect_round(item)

        self._assert_stopped(stopped, "budget-exhausted", "narrowed-retry-repeated")
        evidence = self._batch_record(self.batch_id)["auto_stop"]["evidence"]
        self.assertEqual(evidence["previous_dispatch_id"], first_retry)
        self.assertEqual(
            [entry["brief_item"] for entry in evidence["incomplete_items"]],
            [item["brief_item"]],
        )
        self.assertIn("batch decide", evidence["remedy"])

    def test_auto_decide_keeps_narrowing_when_the_evidence_changes(self) -> None:
        self._auto_batch()
        item = {**INCOMPLETE_ITEM, "target_role": "architect"}
        for reason in ("first reason", "second reason", "third reason"):
            decided = self._narrowed_architect_round({**item, "reason": reason})
            self.assertEqual(decided["route"], "narrowed-retry")

    def test_auto_decide_reruns_a_review_that_bypassed_a_block(self) -> None:
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        self._auto_decide()
        self._assess(self.batch_id, candidate, changed)
        review = self._auto_dispatch("code-review", candidate=candidate)
        self.assertEqual(
            self._auto_records("dispatch")[-1]["evidence"]["lifted_milestones"],
            ["risk-trigger"],
        )
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._submit(
            review["dispatch_id"],
            self._base_report(
                review,
                "code-review",
                review={
                    "candidate_commit": candidate,
                    "scope": review["review_scope"],
                    **self._axes(("clean", []), ("clean", [])),
                },
            ),
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._auto_decide(block_bypass=True)

        decided = self._auto_decide(
            block_bypass=True, note="the review ran pytest outside the hook wrapper"
        )

        self.assertEqual(decided["route"], "bypass-rerun")
        rerun = self._auto_dispatch("code-review", candidate=candidate)
        self.assertEqual(rerun["coordinator_approval"]["approved_by"], "policy:auto")
        self.assertEqual(
            self._auto_records("dispatch")[-1]["evidence"]["lifted_milestones"],
            ["risk-trigger", "bypass-rerun"],
        )

    def test_auto_decide_pins_the_commit_plan_of_the_architect_report(self) -> None:
        self._auto_batch(definition_of_done=["one", "two"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        plan = [self._plan_entry("first", [1]), self._plan_entry("second", [2])]
        self._submit(
            architect["dispatch_id"],
            {
                **self._base_report(
                    architect,
                    "architect",
                    risks={"status": "present", "details": "an own plan"},
                ),
                "commit_plan": plan,
            },
        )

        decided = self._auto_decide()

        stored = self._batch_record(self.batch_id)
        self.assertEqual(decided["decision"], "accept")
        self.assertEqual(
            [entry["id"] for entry in stored["commit_plan"]], ["first", "second"]
        )

    def test_auto_report_renders_a_live_report_until_one_is_recorded(self) -> None:
        self._auto_batch()
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "the schema grows"},
            ),
        )

        live = coordinator.auto_report(self._args(batch=self.batch_id))

        self.assertFalse(live["recorded"])
        self.assertEqual(live["report"]["outcome"], "in-progress")
        self.assertIsNone(live["report"]["recorded_at"])
        self.assertNotIn("auto_report", self._batch_record(self.batch_id))

    def test_auto_report_refuses_a_batch_outside_the_auto_policy(self) -> None:
        batch = self._create_batch()
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.auto_report(self._args(batch=batch["batch_id"]))
        self.assertIn("approval_policy auto", refused.exception.message)

    def test_auto_report_observes_until_auto_decide_records_pause(self) -> None:
        self._auto_batch()
        architect = self._auto_dispatch("architect")
        coordinator.send_dispatch(
            self._args(
                dispatch=architect["dispatch_id"],
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=architect["dispatch_id"],
                    model="another-model",
                    worktree=str(self.worktree),
                )
            )

        rendered = coordinator.auto_report(self._args(batch=self.batch_id))

        self.assertFalse(rendered["recorded"])
        self.assertNotIn("auto_stop", self._batch_record(self.batch_id))
        coordinator.auto_decide(self._args(batch=self.batch_id))
        rendered = coordinator.auto_report(self._args(batch=self.batch_id))
        self.assertTrue(rendered["recorded"])
        self.assertEqual(
            (rendered["report"]["stop"]["reason"], rendered["report"]["outcome"]),
            ("model-mismatch", "stopped"),
        )
        self.assertEqual(
            self._batch_record(self.batch_id)["auto_stop"]["detected_by"],
            "batch auto-decide",
        )

    def test_an_abandoned_batch_is_terminal_and_auto_report_is_read_only(self) -> None:
        self._auto_architect_report()
        self._decide(self.batch_id, "abandon", reason="the plan is obsolete")
        before = self._batch_record(self.batch_id)
        rendered = coordinator.auto_report(self._args(batch=self.batch_id))
        self.assertEqual(self._batch_record(self.batch_id), before)
        self.assertNotIn("auto_stop", before)
        self.assertEqual(rendered["state"], "abandoned")
        self.assertEqual(rendered["observed_stop"]["reason"], "supersede-dead-end")
        self.assertEqual(rendered["abandoned"], before["abandoned"])
        self.assertEqual(rendered["abandoned"]["reason"], "the plan is obsolete")

    @file_ledger_source
    def test_auto_runs_from_batch_create_to_accepted_publish_without_a_human(
        self,
    ) -> None:
        """End to end on real Git and a real ledger (issue #643): the architect report carries
        risks and its own commit plan, the review findings lead to a fix-forward, QA runs through
        the QA lane, and the publish is accepted -- every approval and decision is policy:auto."""
        batch_id = self._auto_batch(definition_of_done=["add the marker", "pin it"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "the marker is public"},
            ),
        )
        plan = self._plan_file(
            [self._plan_entry("marker", [1]), self._plan_entry("pin", [2])]
        )
        self.assertEqual(
            self._auto_decide(commit_plan_file=plan)["next_action"], "developer"
        )

        developer = self._auto_dispatch("developer")
        self.assertEqual(
            [entry["id"] for entry in developer["commit_plan"]], ["marker", "pin"]
        )
        self._start(developer["dispatch_id"])
        first = self._commit_file(
            "services/x.py", "feat: add the marker", "MARKER = 1\n"
        )
        second = self._commit_file("services/x.py", "feat: pin the marker", "PIN = 1\n")
        base = self._batch_record(batch_id)["base_commit"]
        changed = git_utils._changed_files_between(self.repo, base, second)
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                second,
                changed,
                commit_map=self._commit_map(
                    [
                        (first, developer["commit_plan"][0]),
                        (second, developer["commit_plan"][1]),
                    ]
                ),
                risk_triggers=["transactions"],
            ),
        )
        self.assertEqual(self._auto_decide()["next_action"], "risk-assessment")
        self._assess(batch_id, second, changed)

        review = self._auto_dispatch("code-review", candidate=second)
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._submit(
            review["dispatch_id"],
            self._base_report(
                review,
                "code-review",
                review={
                    "candidate_commit": second,
                    "scope": review["review_scope"],
                    **self._axes(("clean", []), ("warning", [dict(self.SPEC_WARNING)])),
                },
            ),
        )
        self.assertEqual(self._auto_decide()["route"], "fix-forward")

        retry = self._auto_dispatch("developer")
        self._start(retry["dispatch_id"])
        fix = self._commit_file("services/x.py", "fix: test the pinned marker")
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
        self._assess(batch_id, fix, fixed)

        delta = self._auto_dispatch("code-review", candidate=fix)
        self.assertEqual(delta["delta_review_scope"]["mode"], "delta")
        self._start(delta["dispatch_id"], checkout=self.worktree)
        reviewed = self._submit(
            delta["dispatch_id"],
            self._review_report(delta, {"review-finding-1": "closed"}),
        )
        self.assertNotIn("auto_accepted", reviewed)
        self.assertEqual(self._auto_decide()["next_action"], "qa")

        qa = self._auto_dispatch("qa", candidate=fix)
        self._stage_report(
            batch_id,
            qa["dispatch_id"],
            self._base_report(qa, "qa", checks_run=self._checks(qa, "pass")),
            via_qa_lane=True,
        )
        report_path = self._records() / "reports" / f"{qa['dispatch_id']}.json"
        with mock.patch.object(
            qa_lane,
            "run",
            return_value={"state": "reported", "report": str(report_path)},
        ):
            ran = coordinator.run_qa(self._args(dispatch=qa["dispatch_id"]))
        # The candidate matched a risk trigger, so the chain leaves QA to the policy table.
        self.assertNotIn("auto_accepted", ran)
        self.assertEqual(self._auto_decide()["next_action"], "publish")

        publish = self._auto_dispatch("developer", purpose="publish", candidate=fix)
        coordinator.publish_dispatch(
            self._args(dispatch=publish["dispatch_id"], remote="origin")
        )
        finished = self._auto_decide()

        stored = self._batch_record(batch_id)
        self.assertEqual(
            (finished["decision"], stored["state"]), ("accept", "completed")
        )
        self.assertEqual(stored["coordinator_approval"]["approved_by"], "policy:auto")
        self.assertEqual(
            {item["approved_by"] for item in stored["coordinator_decisions"]},
            {"policy:auto"},
        )
        briefs = [
            coordinator._read_object(
                self._records() / "dispatches" / f"{entry['dispatch_id']}.json",
                "dispatch",
            )
            for entry in stored["dispatches"]
        ]
        self.assertEqual(
            {brief["coordinator_approval"]["approved_by"] for brief in briefs},
            {"policy:auto"},
        )
        self.assertEqual(
            {entry["decision"]["approved_by"] for entry in stored["dispatches"]},
            {"policy:auto"},
        )
        self.assertEqual(
            self._auto_records("dispatch")[-1]["evidence"]["lifted_milestones"],
            ["publish", "risk-trigger"],
        )
        report = stored["auto_report"]
        self.assertEqual(
            (report["outcome"], report["stop"], report["candidate_commit"]),
            ("completed", None, fix),
        )
        self.assertEqual(len(report["decisions"]), len(stored["auto_decisions"]))
        self.assertIn(
            {
                "dispatch_id": architect["dispatch_id"],
                "source": "report",
                "risks": {"status": "present", "details": "the marker is public"},
            },
            report["accepted_risks"],
        )
        self.assertEqual(
            [(item["route"], item["reason_category"]) for item in report["retries"]],
            [("fix-forward", "requirements")],
        )
        self.assertEqual(
            [item["covered"] for item in report["dod_coverage"]], [True, True]
        )
        self.assertEqual(
            [item["decision"] for item in report["review"]], ["retry", "accept"]
        )
        self.assertEqual([item["decision"] for item in report["qa"]], ["accept"])
        history._validate_batch_integrity(
            ledger_ops._state_root(self._args(), self.repo), stored
        )
        self.assertEqual(
            coordinator.auto_report(self._args(batch=batch_id))["report"], report
        )

    def test_auto_decide_refuses_a_batch_outside_the_auto_policy(self) -> None:
        batch = self._create_batch()
        self._reported_architect(batch["batch_id"])
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._auto_decide()
        self.assertIn("approval_policy auto", refused.exception.message)
