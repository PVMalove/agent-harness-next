"""Coordinator QA lane, QA gate, and verification plan tests."""

from __future__ import annotations
import json
import shutil
from unittest import mock
from harness.orchestration import (
    coordinator,
    qa_lane,
)
from harness.orchestration.core import config, git_utils
from harness.orchestration.workflow import (
    decisions,
)
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    INCOMPLETE_ITEM,
    TOOLING_BLOCKER,
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorQaVerificationTests(CoordinatorRetryRoutingBase):
    def test_invalid_check_result_is_rejected_before_recording_and_can_be_corrected(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("check-result")
        report = self._developer_report(
            brief, candidate, changed, checks_run=self._checks(brief, "pass")
        )
        before = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file()
        }

        for result in (
            "failed",
            "passed",
            "not-run",
            "PASS",
            " pass ",
            "unknown",
            "not_run_architect_read_only",
        ):
            with self.subTest(result=result):
                report["checks_run"] = self._checks(brief, result)
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    self._submit(brief["dispatch_id"], report)

                self.assertIn("checks_run[0].result", caught.exception.message)
                self.assertIn(repr(result), caught.exception.message)
                self.assertIn(
                    brief["verification_commands"][0], caught.exception.message
                )
                self.assertIn(
                    "use one of: fail, not_run, pass ", caught.exception.message
                )
                self.assertIn("correct the completion report", caught.exception.remedy)
                self.assertEqual(
                    before,
                    {
                        path: path.read_bytes()
                        for path in self._records().rglob("*")
                        if path.is_file()
                    },
                )
        report["checks_run"] = self._checks(brief, "pass")
        submitted = self._submit(brief["dispatch_id"], report)
        self.assertEqual(submitted["state"], "reported")
        recorded = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(recorded["checks_run"], self._checks(brief, "pass"))

    def test_manual_accept_rejects_a_legacy_invalid_check_result(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        candidate, changed = self._developer_commit("legacy-check-result")
        report = self._developer_report(
            brief, candidate, changed, checks_run=self._checks(brief, "unknown")
        )
        # Stage historical evidence with its normal digest, as if submitted before #669.
        self._stage_report(
            batch["batch_id"], brief["dispatch_id"], report, via_qa_lane=False
        )
        before = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file()
        }

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._decide(batch["batch_id"], "accept")

        self.assertIn("checks_run[0].result", caught.exception.message)
        self.assertIn("unknown", caught.exception.message)
        self.assertIn("not_run", caught.exception.message)
        self.assertEqual(
            before,
            {
                path: path.read_bytes()
                for path in self._records().rglob("*")
                if path.is_file()
            },
        )

    def test_milestone_developer_advances_to_qa_gate_and_qa_report_waits(self) -> None:
        self._patch_config(approval_policy="milestone")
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

        result = self._submit(
            developer_id, self._developer_report(developer, candidate, changed)
        )

        stored = self._batch_record(batch["batch_id"])
        self.assertTrue(result["auto_accepted"])
        self.assertEqual(stored["next_action"], "qa")
        self.assertEqual(len(stored["dispatches"]), 2)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "requires --approved-by"
        ):
            coordinator.create_dispatch(
                self._args(
                    transition_digest=None,
                    **self._proposal_fields(batch["batch_id"], "qa", "work", candidate),
                )
            )
        qa = self._reported_qa(batch["batch_id"], candidate)
        report_path = self._records() / "reports" / f"{qa['dispatch_id']}.json"
        with mock.patch.object(
            qa_lane,
            "run",
            return_value={"state": "reported", "report": str(report_path)},
        ):
            qa_result = coordinator.run_qa(self._args(dispatch=qa["dispatch_id"]))
        self.assertNotIn("auto_accepted", qa_result)
        self.assertNotIn(
            "decision", self._batch_record(batch["batch_id"])["dispatches"][-1]
        )

    def test_developer_code_failure_cannot_register_candidate_for_verification(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("failed-check")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={"status": "present", "details": "tests failed"},
                checks_run=self._checks(developer, "fail"),
            ),
        )

        decided = self._decide(batch["batch_id"], "retry", reason_category="code")

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=None,
            route="developer-retry",
        )
        self.assertNotIn("candidate_registrations", decided)

    # -- QA and publish ------------------------------------------------------------------------

    def test_qa_infrastructure_blocker_retries_a_new_qa_on_the_same_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._reported_review(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "accept")
        first = self._reported_qa(
            batch["batch_id"], candidate, outcome="blocked", check_result="not_run"
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        self._assert_route(
            decided,
            role="qa",
            action="qa",
            category="verification-infrastructure",
            candidate=candidate,
            route="same-candidate-rerun",
        )
        second = self._dispatch(batch["batch_id"], "qa", candidate=candidate)
        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)

    def test_qa_and_publish_briefs_pin_the_operation_plan_and_ignore_role_overrides(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._reported_review(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "accept")
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps(
                {
                    "access_policy": {
                        "defaults": {"mode": "inherit"},
                        "roles": {
                            "qa": {"mode": "sandbox"},
                            "developer": {"mode": "unsandboxed"},
                        },
                        "operations": {
                            "publish": {"network": {"hosts": ["github.com"]}}
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        qa = self._reported_qa(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "accept")
        publish = self._dispatch(
            batch["batch_id"], "developer", purpose="publish", candidate=candidate
        )["brief"]
        for brief, hosts in ((qa, []), (publish, ["github.com"])):
            plan = brief["runtime_access"]
            self.assertEqual(plan["mode"], "inherit")
            self.assertEqual(plan["sources"]["mode"], "defaults")
            self.assertEqual(plan["network"], {"hosts": hosts})
            writes = {
                item["resource"]
                for item in plan["requirements"]
                if item["access"] == "write"
            }
            self.assertTrue({"git_common", "shared_storage"} <= writes)
            self.assertEqual(
                brief["transition"]["runtime_access_sha256"], plan["plan_digest"]
            )
        self.assertEqual(qa["access"], "read-only")

    @file_ledger_source
    def test_qa_and_publish_without_a_plan_take_the_gate_frozen_with_the_pre_qa_checks(
        self,
    ) -> None:
        """Without a verification plan the QA brief, like publish, carries the frozen gate (#1270)."""
        self._configure_specialist_writers()
        path = self.repo / ".harness/orchestration.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["pre_qa_commands"] = ["true pre-qa"]
        path.write_text(json.dumps(config), encoding="utf-8")
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")
        qa = self._reported_qa(batch_id, candidate)
        self._decide(batch_id, "accept")

        publish = self._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]

        for brief in (qa, publish):
            self.assertEqual(brief["verification_commands"], ["true pre-qa", "true"])

    def test_qa_defect_routes_to_developer_retry_even_with_an_infrastructure_category(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._reported_review(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "accept")
        self._reported_qa(
            batch["batch_id"], candidate, outcome="failed", check_result="fail"
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=candidate,
            route="developer-retry",
        )

    def test_a_confirmed_qa_infrastructure_failure_reruns_qa_on_the_same_sha_for_free(
        self,
    ) -> None:
        batch_id, candidate = self._qa_batch()
        first = self._reported_qa_preparation_failure(
            batch_id, candidate, category="infrastructure"
        )

        packet = coordinator.decision_packet(self._args(batch=batch_id, dispatch=None))
        self.assertEqual(packet["qa_stages"]["failed_stage"], "preparation")
        self.assertEqual(packet["options"], ["retry", "block", "abandon"])
        self.assertEqual(
            packet["route_preview"]["retry"]["route"], "same-candidate-rerun"
        )

        decided = self._decide(batch_id, "retry")

        routing = self._assert_route(
            decided,
            role="qa",
            action="qa",
            category="verification-infrastructure",
            candidate=candidate,
            route="same-candidate-rerun",
        )
        self.assertIn("no code check started", routing["rationale"])
        self.assertEqual(decisions._developer_retry_count(decided), 0)
        second = self._dispatch(batch_id, "qa", candidate=candidate)
        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)
        self.assertEqual(
            second["brief"]["verification_commands"], first["verification_commands"]
        )
        entries = {
            item["dispatch_id"]: item
            for item in self._batch_record(batch_id)["dispatches"]
        }
        self.assertEqual(entries[first["dispatch_id"]]["state"], "reported")
        self.assertEqual(entries[first["dispatch_id"]]["decision"]["decision"], "retry")

    def test_a_qa_report_without_stages_is_refused_a_developer_retry_as_unknown(
        self,
    ) -> None:
        with self.assertRaises(decisions.UnprovenFailureError) as refused:
            decisions._retry_routing(
                "qa",
                {"outcome": "blocked", "checks_run": []},
                dispatch_candidate="a",
                current_candidate="a",
                explicit_category=None,
            )
        self.assertEqual(refused.exception.failure.domain, "unknown")
        self.assertEqual(refused.exception.failure.method, "fallback")

    def test_a_tooling_blocked_verification_reruns_on_the_registered_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("infrastructure")
        self._submit(
            developer["dispatch_id"],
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
        self._submit(
            verification["dispatch_id"],
            self._base_report(
                verification,
                "verification",
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "a hook blocked a legitimate check command",
                },
                checks_run=self._checks(verification, "not_run"),
                tooling_blocker=dict(TOOLING_BLOCKER),
            ),
        )

        decided = self._decide(batch["batch_id"], "retry")

        routing = self._routing(decided)
        self.assertEqual(
            (
                routing["next_role"],
                routing["next_action"],
                routing["reason_category"],
                routing["route"],
                routing["candidate_commit"],
            ),
            ("verification", "verification", "tooling", "tooling-retry", candidate),
        )
        self.assertEqual(
            len(decided["candidate_registrations"]),
            1,
            "a tooling re-run registers no new candidate",
        )
        again = self._dispatch(batch["batch_id"], "verification", candidate=candidate)
        self.assertNotEqual(again["dispatch_id"], verification["dispatch_id"])
        self.assertEqual(again["brief"]["candidate_commit"], candidate)

    def test_a_verification_that_worked_around_a_block_reruns_on_the_registered_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("infrastructure")
        self._submit(
            developer["dispatch_id"],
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
        self._submit(
            verification["dispatch_id"], self._base_report(verification, "verification")
        )

        decided = self._decide(
            batch["batch_id"],
            "retry",
            reason_category="block-bypass",
            note="verification split a blocked command",
        )

        routing = self._routing(decided)
        self.assertEqual(
            (routing["next_action"], routing["route"], routing["candidate_commit"]),
            ("verification", "bypass-rerun", candidate),
        )
        self.assertEqual(len(decided["candidate_registrations"]), 1)
        again = self._dispatch(batch["batch_id"], "verification", candidate=candidate)
        self.assertNotEqual(again["dispatch_id"], verification["dispatch_id"])

    def test_parallel_work_is_allowed_while_the_qa_lane_is_occupied(self) -> None:
        self._patch_config(concurrency_budget=2)
        first = self._create_batch()
        second = self._second_batch("busy", ticket="#245")
        lease = self._records() / "qa-lane" / "lease.json"
        lease.parent.mkdir(parents=True, exist_ok=True)
        lease.write_text(
            json.dumps(
                {
                    "dispatch_id": "dispatch-" + "a" * 8,
                    "host": "qa-host",
                    "pid": 1,
                    "acquired_at": self._later(0),
                    "expires_at": self._later(3600),
                }
            ),
            encoding="utf-8",
        )
        self._accepted_architect(first["batch_id"])
        brief = self._dispatch(first["batch_id"], "developer")["brief"]
        other = self._dispatch(second["batch_id"], "architect")["brief"]
        self.assertEqual(brief["role"], "developer")
        self.assertEqual(other["role"], "architect")

    def test_carry_over_names_a_chain_created_qa_dispatch_until_it_is_cancelled(
        self,
    ) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch_id, _, _ = self._auto_accepted_developer()
        qa = self._batch_record(batch_id)["dispatches"][-1]
        self.assertEqual((qa["role"], qa["state"]), ("qa", "approved"))
        before = self._batch_record(batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._carry_over(batch_id)

        self.assertIn(qa["dispatch_id"], refused.exception.message)
        self.assertIn("dispatch cancel", refused.exception.remedy)
        self.assertEqual(self._batch_record(batch_id), before)
        coordinator.cancel_dispatch(
            self._args(
                dispatch=qa["dispatch_id"],
                reason="carry a coordinator finding into review",
                **self._approval(),
            )
        )

        self._carry_over(batch_id)

        self.assertEqual(self._batch_record(batch_id)["next_action"], "code-review")

    def test_a_failed_check_admits_only_the_routes_the_implement_skill_names(
        self,
    ) -> None:
        """Issue #1294: `/implement` → recovery "A failed check the diff may not cause" names the
        routes the coordinator really admits. A failed check is a code_test failure: no accept,
        and every retry is a developer-retry."""
        self._failed_check_report("completed")

        for category in (None, "verification-infrastructure"):
            with self.subTest(category=category):
                preview = self._packet(reason_category=category, retry_role=None)
                self.assertEqual(
                    preview["route_preview"]["retry"]["route"], "developer-retry"
                )
        with self.assertRaisesRegex(coordinator.CoordinatorError, "blocked report"):
            self._decide(
                self.batch_id,
                "accept-conditional",
                infrastructure_failure=True,
                note="the worker sandbox",
            )
        with self.assertRaisesRegex(coordinator.CoordinatorError, "can be overridden"):
            self._decide(self.batch_id, "override-warning", note="the worker sandbox")

    def test_a_blocked_report_without_a_failed_check_reruns_or_carries_the_evidence(
        self,
    ) -> None:
        """Issue #1294: once the environment is fixed, a blocked report with no failed check
        takes the read-only `verification` route under verification-infrastructure, or a human
        accept-conditional after which `batch carry-over` hands the evidence to code-review."""
        self._failed_check_report("blocked")

        preview = self._packet(
            reason_category="verification-infrastructure", retry_role=None
        )
        self._decide(
            self.batch_id,
            "accept-conditional",
            infrastructure_failure=True,
            note="the worker sandbox; evidence in the findings file",
        )
        carried = coordinator.carry_over_findings(
            self._args(batch=self.batch_id, findings_file=self._findings_file())
        )

        self.assertEqual(preview["route_preview"]["retry"]["route"], "verification")
        self.assertEqual(carried["carried_item_ids"], ["coordinator-finding-1"])

    def test_the_assessment_of_a_rebased_candidate_names_qa_as_the_next_action(
        self,
    ) -> None:
        """Issue #1438: the triggers still require a review, but the accepted review of the
        origin covers the rebased copy; the output names the handoff, so a session that reads
        only ``review_required`` does not dispatch a review the batch does not need."""
        brief, _, head = self._run_rebaser(conflict=False)
        self._decide(self.batch_id, "accept")
        changed = git_utils._changed_files_between(
            self.repo, brief["rebase_target_commit"], head
        )

        assessed = self._assess_with(
            self.batch_id, head, changed, triggers=["transactions"]
        )

        self.assertTrue(assessed["review_required"])
        self.assertEqual(assessed["next_action"], "qa")
        self.assertEqual(self._batch_record(self.batch_id)["next_action"], "qa")

    def test_a_rebaser_report_without_rebase_check_or_with_foreign_changes_is_refused(
        self,
    ) -> None:
        candidate = self._reviewed_candidate()
        self._push_conflicting_upstream()
        self._decide(self.batch_id, "accept")
        brief = self._dispatch(self.batch_id, "rebaser")["brief"]
        self._start(brief["dispatch_id"])
        head = self._rebased(brief, conflict=True)
        report = self._rebaser_report(brief, head)
        missing = dict(report)
        missing.pop("rebase_check")
        unlisted = self._rebaser_report(
            brief,
            head,
            rebase_check=self._rebase_check(brief, head, resolved_conflicts=[]),
        )
        no_range_diff = self._rebaser_report(
            brief, head, rebase_check=self._rebase_check(brief, head, range_diff=None)
        )
        wrong_pair = self._rebaser_report(
            brief,
            head,
            rebase_check=self._rebase_check(
                brief,
                head,
                rebased=[
                    {
                        "rebased_from": brief["rebaser"]["previous_commits"][0],
                        "commit_sha": head,
                        "patch_id_match": True,
                    }
                ],
            ),
        )

        for invalid, expected in (
            (missing, "rebase_check"),
            (unlisted, "outside the resolved conflicts"),
            (no_range_diff, "range-diff"),
            (wrong_pair, "patch"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    self._submit(brief["dispatch_id"], invalid)
                self.assertIn(expected, refused.exception.message)
        self._submit(brief["dispatch_id"], report)
        accepted = self._decide(self.batch_id, "accept")
        self.assertEqual(accepted["next_action"], "risk-assessment")
        self.assertEqual(accepted["rebases"][-1]["previous_candidate"], candidate)

    def test_a_rebased_head_without_a_code_change_goes_to_verification_on_the_new_base(
        self,
    ) -> None:
        upstream, head, _, retry = self._retried_rebaser_head()
        changed = git_utils._changed_files_between(self.repo, upstream, head)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                head,
                [],
                outcome="blocked",
                commit_map=[],
                blockers={
                    "status": "present",
                    "details": "no code change is needed; the failed check is environmental",
                },
            ),
        )

        decided = self._decide(
            self.batch_id, "retry", reason_category="verification-infrastructure"
        )
        self.assertEqual(
            (self._routing(decided)["route"], decided["next_action"]),
            ("verification", "verification"),
        )
        verification = self._dispatch(self.batch_id, "verification", candidate=head)[
            "brief"
        ]
        self._start(verification["dispatch_id"], checkout=self.worktree)
        self._submit(
            verification["dispatch_id"],
            self._base_report(verification, "verification"),
        )
        accepted = self._decide(self.batch_id, "accept")
        self._assess(self.batch_id, head, changed)

        self.assertEqual(verification["snapshot_commit"], head)
        self.assertEqual(accepted["next_action"], "risk-assessment")
        self.assertEqual(accepted["integration_base_commit"], upstream)

    def test_an_accepted_rebase_reaches_publish_only_through_qa_of_the_new_candidate(
        self,
    ) -> None:
        brief, candidate, head = self._run_rebaser(conflict=False)
        self._decide(self.batch_id, "accept")
        changed = git_utils._changed_files_between(
            self.repo, brief["rebase_target_commit"], head
        )
        self._assess(self.batch_id, head, changed)

        for stale in (candidate, head):
            with self.subTest(candidate=stale):
                with self.assertRaises(coordinator.CoordinatorError):
                    self._dispatch(
                        self.batch_id, "developer", purpose="publish", candidate=stale
                    )
        self.assertEqual(self._batch_record(self.batch_id)["next_action"], "qa")

    def test_a_pinned_snapshot_without_the_rebaser_keeps_qa_on_a_moved_base(
        self,
    ) -> None:
        self._reviewed_candidate()
        self._push_upstream()
        installed = self.repo / ".harness" / "orchestration" / "roles"
        pinned = self.tmp / "pinned-roles"
        shutil.copytree(installed, pinned)
        (pinned / "rebaser.md").unlink()
        patcher = mock.patch.object(config, "_roles_dir", lambda repo: pinned)
        patcher.start()
        self.addCleanup(patcher.stop)

        preview = self._packet()["route_preview"]
        decided = self._decide(self.batch_id, "accept")

        self.assertTrue((installed / "rebaser.md").is_file())
        self.assertNotIn("accept", preview)
        self.assertEqual(decided["next_action"], "qa")
        self.assertFalse((pinned / "rebaser.md").exists())

    def test_a_narrowed_verification_retry_reruns_on_the_registered_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("infrastructure")
        self._submit(
            developer["dispatch_id"],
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
        self._submit(
            verification["dispatch_id"],
            self._base_report(
                verification,
                "verification",
                incomplete_items=[{**INCOMPLETE_ITEM, "target_role": "verification"}],
            ),
        )

        decided = self._decide(batch["batch_id"], "retry", narrowed=True)

        routing = self._routing(decided)
        self.assertEqual(
            (
                routing["next_action"],
                routing["reason_category"],
                routing["route"],
                routing["candidate_commit"],
            ),
            ("verification", None, "narrowed-retry", candidate),
        )
        self.assertEqual(len(decided["candidate_registrations"]), 1)
        again = self._dispatch(batch["batch_id"], "verification", candidate=candidate)
        self.assertEqual(again["brief"]["candidate_commit"], candidate)
        self.assertEqual(
            [item["item_id"] for item in self._carried(again["brief"])],
            ["incomplete-item-1"],
        )
