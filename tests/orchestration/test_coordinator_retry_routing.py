"""Coordinator retry routing, decision handling, and pure routing table tests."""

from __future__ import annotations
import hashlib
import json
import os
import unittest
from pathlib import Path
from typing import cast
from unittest import mock
from harness.orchestration import (
    contract,
    coordinator,
    extensions,
)
from harness.orchestration.core import config, constants, git_utils, utils
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.workflow import (
    commit_plan,
    decisions,
    fix_forward,
    history,
    reports,
)
from harness.orchestration.workflow import batch as batch_module
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    INCOMPLETE_ITEM,
    TOOLING_BLOCKER,
    REFUSED,
    REFUSED_NOT_CODE,
    REFUSED_UNKNOWN,
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorRetryRoutingSuiteTests(CoordinatorRetryRoutingBase):
    def test_brief_policy_rejects_unbound_or_malformed_pinned_access(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        malformed = json.loads(json.dumps(brief))
        malformed["runtime_access"]["network"] = {"hosts": ["https://github.com"]}
        plan = malformed["runtime_access"]
        plan["plan_digest"] = hashlib.sha256(
            json.dumps(
                {key: value for key, value in plan.items() if key != "plan_digest"},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        malformed["transition"]["runtime_access_sha256"] = plan["plan_digest"]
        unbound = json.loads(json.dumps(brief))
        del unbound["transition"]["runtime_access_sha256"]
        missing = json.loads(json.dumps(brief))
        del missing["runtime_access"]
        for invalid in (malformed, unbound, missing):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(contract.ContractError) as refused,
            ):
                contract.validate_brief_policy(
                    invalid,
                    {},
                    config._config(self.repo),
                    self.repo / ".harness/orchestration/roles",
                )
            self.assertIn("access", refused.exception.message)

    def test_compact_report_receipt_leaves_full_decision_available(self) -> None:
        batch_id = self._create_batch()["batch_id"]
        brief = self._dispatch(batch_id, "architect")["brief"]
        dispatch_id = brief["dispatch_id"]
        self._start(dispatch_id)
        path = Path(brief["report_staging_path"])
        path.write_text(
            json.dumps(self._base_report(brief, "architect")), encoding="utf-8"
        )

        receipt = coordinator.submit_report(self._args(file=str(path), compact=True))

        self.assertEqual(receipt["dispatch_id"], dispatch_id)
        self.assertEqual(receipt["state"], "reported")
        self.assertTrue(receipt["report"].endswith(f"{dispatch_id}.json"))
        self.assertNotIn("decision_packet", receipt)
        self.assertIn("decision-packet", receipt["next_coordinator_command"])
        packet = coordinator.decision_packet(
            self._args(batch=batch_id, dispatch=dispatch_id)
        )
        self.assertIn("accept", packet["options"])
        repeated = coordinator.submit_report(self._args(file=str(path), compact=True))
        self.assertTrue(repeated["already_recorded"])
        self.assertEqual(repeated["report"], receipt["report"])

    def test_manual_accept_rejects_a_legacy_passed_report(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        candidate, changed = self._developer_commit("legacy-passed-result")
        report = self._developer_report(
            brief, candidate, changed, checks_run=self._checks(brief, "passed")
        )
        self._stage_report(
            batch["batch_id"], brief["dispatch_id"], report, via_qa_lane=False
        )
        paths = [
            self._records() / "reports" / f"{brief['dispatch_id']}.{suffix}"
            for suffix in ("json", "md")
        ]
        before = {path: path.read_bytes() for path in paths}

        with self.assertRaisesRegex(coordinator.CoordinatorError, "result is invalid"):
            self._decide(batch["batch_id"], "accept")
        self.assertEqual(before, {path: path.read_bytes() for path in paths})

    def test_manual_all_clean_report_waits_for_a_decision(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))

        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["state"], "awaiting-approval")
        self.assertNotIn("decision", stored["dispatches"][-1])
        self.assertNotIn("next_action", stored)

    # -- code-review ---------------------------------------------------------------------------

    def test_infrastructure_blocked_developer_registers_candidate_then_verifies_same_sha(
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

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        self._assert_route(
            decided,
            role="verification",
            action="verification",
            category="verification-infrastructure",
            candidate=candidate,
            route="verification",
        )
        registration = decided["candidate_registrations"][-1]
        self.assertEqual(registration["candidate_commit"], candidate)
        self.assertEqual(registration["source_dispatch_id"], developer["dispatch_id"])
        self.assertIn("source_report_sha256", registration)
        verification = self._dispatch(
            batch["batch_id"], "verification", candidate=candidate
        )["brief"]
        self.assertEqual(verification["candidate_commit"], candidate)
        self.assertEqual(verification["snapshot_commit"], candidate)
        self.assertEqual(verification["access"], "read-only")
        self._start(verification["dispatch_id"], checkout=self.worktree)
        self._submit(
            verification["dispatch_id"],
            self._base_report(verification, "verification"),
        )
        accepted = self._decide(batch["batch_id"], "accept")

        self.assertEqual(accepted["next_action"], "risk-assessment")
        self._assess(batch["batch_id"], candidate, changed)

    def test_early_blocked_developer_report_without_commits_accepted_and_retried_with_approval(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        snapshot = developer["snapshot_commit"]
        report = self._developer_report(
            developer,
            snapshot,
            [],
            outcome="blocked",
            output="stopped early because risk trigger requires gate",
            blockers={
                "status": "present",
                "details": "missing mandatory risk review gate",
            },
            checks_run=self._checks(developer, "not_run"),
            commit_map=[],
        )
        submitted = self._submit(developer["dispatch_id"], report)
        self.assertEqual(submitted["state"], "reported")
        self.assertIn("decision_packet", submitted)
        packet = submitted["decision_packet"]
        self.assertEqual(packet["options"], ["retry", "block", "abandon"])
        self.assertNotIn("accept", packet["options"])
        self.assertIn("recovery_route", packet)
        self.assertEqual(
            packet["recovery_route"]["options"], ["retry", "block", "abandon"]
        )

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._decide(batch["batch_id"], "accept")
        self.assertIn("non-completed", caught.exception.message)

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="requirements"
        )
        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="requirements",
            candidate=None,
            route="developer-retry",
        )
        self.assertNotIn("candidate_registrations", decided)

    def test_completed_write_role_report_without_changes_rejected(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        snapshot = developer["snapshot_commit"]
        report = self._developer_report(
            developer,
            snapshot,
            [],
            outcome="completed",
            output="falsely claiming completion",
            checks_run=self._checks(developer, "pass"),
        )
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._submit(developer["dispatch_id"], report)
        self.assertIn("require commit_sha and changed_files", caught.exception.message)

    def test_early_blocked_developer_report_with_mismatched_commit_rejected(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        wrong_commit = "f" * 40
        report = self._developer_report(
            developer,
            wrong_commit,
            [],
            outcome="blocked",
            output="wrong checkout commit reported",
            blockers={"status": "present", "details": "some blocker"},
            checks_run=self._checks(developer, "not_run"),
            commit_map=[],
        )
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._submit(developer["dispatch_id"], report)
        self.assertIn("commit_sha", caught.exception.message)

    def test_infrastructure_retry_is_not_blocked_by_upstream_drift(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)
        self._decide(batch["batch_id"], "retry", reason_category="transport")
        (self.repo / "later.txt").write_text("integration moved\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "later")
        _git(self.repo, "push", "origin", "master")

        dispatch = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)

        self.assertEqual(dispatch["brief"]["candidate_commit"], candidate)
        record = self._batch_record(batch["batch_id"])
        self.assertFalse(record.get("base_rebase_required"))
        self.assertNotIn("rebase_target_commit", record)

    def test_unknown_reason_is_refused_and_spends_no_developer_retry(self) -> None:
        for explicit in (None, "unknown"):
            with self.subTest(explicit=explicit):
                self._reset()
                batch = self._create_batch()
                self._accepted_architect(batch["batch_id"])
                candidate = self._accepted_candidate(batch["batch_id"])
                self._infra_review(batch["batch_id"], candidate)
                before = self._batch_record(batch["batch_id"])

                with self.assertRaises(decisions.UnprovenFailureError) as refused:
                    self._decide(batch["batch_id"], "retry", reason_category=explicit)

                self.assertEqual(refused.exception.failure.domain, "unknown")
                self.assertEqual(self._batch_record(batch["batch_id"]), before)
                self.assertEqual(decisions._developer_retry_count(before), 0)

    def test_an_approver_naming_the_defect_takes_the_developer_retry_and_spends_it(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)

        decided = self._decide(batch["batch_id"], "retry", reason_category="code")

        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=candidate,
            route="developer-retry",
        )
        self.assertEqual(routing["previous_role"], "code-review")
        self.assertEqual(routing["failure"]["domain"], "code_test")
        self.assertEqual(routing["failure"]["method"], "approver")
        self.assertEqual(routing["failure"]["matched"], "--reason-category code")
        self.assertTrue(decided["retry_candidate_required"])
        self.assertEqual(decisions._developer_retry_count(decided), 1)

    def test_infrastructure_category_is_ignored_when_the_report_is_not_blocked(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._reported_review(
            batch["batch_id"], candidate
        )  # completed and clean: nothing was blocked
        before = self._batch_record(batch["batch_id"])

        # The named category is ignored, so no cause is proven and a code-review is refused a
        # developer retry; the refusal writes nothing.
        with self.assertRaises(decisions.UnprovenFailureError) as refused:
            self._decide(
                batch["batch_id"],
                "retry",
                reason_category="verification-infrastructure",
            )

        self.assertEqual(refused.exception.failure.domain, "unknown")
        self.assertEqual(self._batch_record(batch["batch_id"]), before)
        self.assertEqual(decisions._developer_retry_count(before), 0)

    def test_routing_rejects_infrastructure_reuse_when_the_candidate_moved(
        self,
    ) -> None:
        report = {
            "outcome": "blocked",
            "checks_run": [],
            "review": {
                "standards": {"severity": "none", "findings": []},
                "spec": {"severity": "none", "findings": []},
            },
        }

        routing = decisions._retry_routing(
            "code-review",
            report,
            dispatch_candidate="a" * 40,
            current_candidate="b" * 40,
            explicit_category="verification-infrastructure",
        )

        self.assertEqual(
            (
                routing["reason_category"],
                routing["next_role"],
                routing["next_action"],
                routing["candidate_commit"],
            ),
            ("candidate-change", "developer", "developer-retry", None),
        )

    def test_a_confirmed_project_defect_in_preparation_routes_to_the_developer(
        self,
    ) -> None:
        batch_id, candidate = self._qa_batch()
        self._reported_qa_preparation_failure(
            batch_id, candidate, category="project-defect"
        )

        decided = self._decide(batch_id, "retry")

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=candidate,
            route="developer-retry",
        )
        self.assertEqual(decisions._developer_retry_count(decided), 1)

    def test_a_triaged_unknown_preparation_failure_can_go_to_the_developer(
        self,
    ) -> None:
        batch_id, candidate = self._qa_batch()
        self._reported_qa_preparation_failure(batch_id, candidate, category="unknown")

        decided = self._decide(batch_id, "retry", reason_category="code")

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=candidate,
            route="developer-retry",
        )

    def test_a_failing_gate_stage_keeps_its_findings_and_the_fix_route(self) -> None:
        report: JsonObject = {
            "outcome": "failed",
            "checks_run": [{"command": "x", "result": "fail", "evidence": "e"}],
            "qa_stages": {"failed_stage": "gate", "code_checks_started": "started"},
        }
        routing = decisions._retry_routing(
            "qa",
            report,
            dispatch_candidate="a",
            current_candidate="a",
            explicit_category="verification-infrastructure",
        )
        self.assertEqual(
            (routing["reason_category"], routing["route"]), ("code", "developer-retry")
        )

    # -- architect, developer and terminal decisions ------------------------------------------

    def test_architect_retry_starts_a_new_architect_and_never_a_developer(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                outcome="blocked",
                blockers={"status": "present", "details": "unclear scope"},
            ),
        )

        decided = self._decide(batch["batch_id"], "retry")

        self._assert_route(
            decided,
            role="architect",
            action="architect",
            category="unknown",
            candidate=None,
            route="architect-retry",
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(batch["batch_id"], "developer")
        self.assertTrue(
            decided["needs_attention"]
        )  # an unknown reason halts automatic dispatch (issue #250)
        self._resolve_attention(batch["batch_id"])
        self.assertNotEqual(
            self._dispatch(batch["batch_id"], "architect")["dispatch_id"],
            brief["dispatch_id"],
        )

    def test_developer_retry_maps_only_new_fix_commits_to_plan_subset(self) -> None:
        plan = self._batch_plan()
        plan["definition_of_done"] = ["one", "two", "three"]
        with mock.patch.object(self, "_batch_plan", return_value=plan):
            batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        initial = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(initial["dispatch_id"])
        original_commits = [self._developer_commit(name)[0] for name in ("a", "b", "c")]
        candidate = original_commits[-1]
        base = self._batch_record(batch["batch_id"])["base_commit"]
        changed = git_utils._changed_files_between(self.repo, base, candidate)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "each created commit"
        ):
            self._submit(
                initial["dispatch_id"],
                self._developer_report(
                    initial,
                    candidate,
                    changed,
                    commit_map=[
                        {"commit_sha": sha, "plan_entry_id": entry["id"]}
                        for sha, entry in zip(
                            original_commits[:2], initial["commit_plan"][:2]
                        )
                    ],
                ),
            )
        self._submit(
            initial["dispatch_id"],
            self._developer_report(
                initial,
                candidate,
                changed,
                commit_map=[
                    {"commit_sha": sha, "plan_entry_id": entry["id"]}
                    for sha, entry in zip(original_commits, initial["commit_plan"])
                ],
            ),
        )
        self._decide(batch["batch_id"], "accept")
        self._assess(batch["batch_id"], candidate, changed)
        self._reported_review(
            batch["batch_id"],
            candidate,
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=(
                "blocker",
                [{"severity": "blocker", "summary": "wrong", "evidence": "x.py:1"}],
            ),
        )
        self._decide(batch["batch_id"], "retry")
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(retry["transition"]["next_action"], "developer-retry")
        self._start(retry["dispatch_id"])
        fixes = [self._developer_commit(name)[0] for name in ("fix_a", "fix_b")]
        fixed = fixes[-1]
        fixed_files = git_utils._changed_files_between(self.repo, base, fixed)
        report = self._developer_report(
            retry,
            fixed,
            fixed_files,
            commit_map=[
                {
                    "commit_sha": fixes[0],
                    "plan_entry_id": retry["commit_plan"][0]["id"],
                },
                {
                    "commit_sha": fixes[1],
                    "plan_entry_id": retry["commit_plan"][1]["id"],
                },
            ],
        )
        self._submit(retry["dispatch_id"], report)

    def test_developer_report_rejects_a_missing_commit_map(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("commit-map")

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "requires commit_map"
        ):
            self._submit(
                brief["dispatch_id"],
                self._developer_report(brief, candidate, changed, commit_map=[]),
            )

    def test_developer_stage_retry_routes_to_a_developer_retry_with_no_reusable_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="unknown",
            candidate=None,
            route="developer-retry",
        )
        self.assertEqual(routing["previous_role"], "developer")
        self.assertTrue(decided["retry_candidate_required"])

    # -- tooling (issue #500) -----------------------------------------------------------------

    def test_a_tooling_blocker_is_validated_and_allowed_only_on_a_blocked_report(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        too_long = {**TOOLING_BLOCKER, "message": "x" * 1_601}
        for outcome, invalid in (
            ("completed", dict(TOOLING_BLOCKER)),
            ("failed", dict(TOOLING_BLOCKER)),
            ("blocked", None),
            ("blocked", "a hook blocked it"),
            ("blocked", {"tool": "hook", "command": "true"}),
            ("blocked", {**TOOLING_BLOCKER, "exit_code": "2"}),
            ("blocked", {**TOOLING_BLOCKER, "command": "  "}),
            ("blocked", {**TOOLING_BLOCKER, "tool": 7}),
            ("blocked", too_long),
            ("blocked", {**TOOLING_BLOCKER, "uncommitted_files": ["a.py"]}),
        ):
            with self.subTest(outcome=outcome, invalid=invalid):
                report = self._base_report(
                    brief, "architect", outcome=outcome, tooling_blocker=invalid
                )
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "tooling_blocker"
                ):
                    self._submit(brief["dispatch_id"], report)
        interrupted = {
            "tool": "safety-classifier",
            "command": "git push --force-with-lease origin feature/x",
            "message": "The action was interrupted by the safety classifier",
        }
        submitted = self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief, "architect", outcome="blocked", tooling_blocker=interrupted
            ),
        )
        self.assertEqual(submitted["state"], "reported")
        stored = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(stored["tooling_blocker"], interrupted)
        markdown = (
            self._stored(submitted["report"])
            .with_suffix(".md")
            .read_text(encoding="utf-8")
        )
        self.assertIn("Tooling blocker: safety-classifier", markdown)

        decided = self._decide(batch["batch_id"], "retry")

        self._assert_route(
            decided,
            role="architect",
            action="architect",
            category="tooling",
            candidate=None,
            route="tooling-retry",
        )
        self.assertNotEqual(
            self._dispatch(batch["batch_id"], "architect")["dispatch_id"],
            brief["dispatch_id"],
        )

    def test_a_forced_developer_retry_keeps_the_tooling_retry_and_its_failure(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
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

        decided = self._decide(batch["batch_id"], "retry", retry_role="developer")

        routing = self._routing(decided)
        self.assertEqual(routing["route"], "tooling-retry")
        self.assertEqual(routing["failure"]["domain"], "tooling")
        self.assertEqual(decisions._developer_retry_count(decided), 0)

    def test_developer_retry_of_an_unaccepted_report_continues_its_candidate_end_to_end(
        self,
    ) -> None:
        # Issue #477, the #443 batch: a clean developer report retried for a code defect without
        # an accept must hand its candidate to the next developer instead of rewinding to base.
        plan = self._batch_plan()
        plan["definition_of_done"] = ["one", "two", "three"]
        with mock.patch.object(self, "_batch_plan", return_value=plan):
            batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        returned, commits, _ = self._retried_developer_candidate(
            batch_id, "a", "b", "c"
        )
        candidate = commits[-1]
        self._patch_config(worker_attestation_required=True)
        prepared = self._developer_preflight(batch_id)
        self.assertEqual(prepared["preview_brief"]["snapshot_commit"], candidate)
        self.assertEqual(
            prepared["retry_start"]["handoff"]["developer_report"]["dispatch_id"],
            returned["dispatch_id"],
        )

        created = self._dispatch(batch_id, "developer")

        retry = created["brief"]
        self.assertEqual(retry["snapshot_commit"], candidate)
        self.assertIsNone(retry["candidate_commit"])
        self.assertEqual(retry["transition"]["next_action"], "developer-retry")
        self.assertEqual(created["context_package_freshness"]["status"], "fresh")
        coordinator.send_dispatch(
            self._args(
                dispatch=retry["dispatch_id"],
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )
        attested = coordinator.self_report_dispatch(
            self._args(
                dispatch=retry["dispatch_id"],
                model="sonnet",
                worktree=str(self.worktree),
            )
        )
        self.assertEqual(attested["state"], "working")
        self.assertEqual(_git(self.worktree, "rev-parse", "HEAD"), candidate)
        fix, fixed_files = self._developer_commit("d")
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "each created commit"
        ):
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    fix,
                    fixed_files,
                    commit_map=[
                        {"commit_sha": sha, "plan_entry_id": entry["id"]}
                        for sha, entry in zip(commits, retry["commit_plan"])
                    ],
                ),
            )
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
        self._decide(batch_id, "accept")
        self._assess(batch_id, fix, fixed_files)
        self.assertEqual(self._batch_record(batch_id)["next_action"], "code-review")

    def test_a_second_developer_retry_pins_the_newest_unaccepted_candidate_over_the_accepted_one(
        self,
    ) -> None:
        self._patch_config(retry_policy={"max_developer_retries": 2})
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        accepted = self._accepted_candidate(batch_id, "a")
        self._reported_review(
            batch_id,
            accepted,
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=(
                "blocker",
                [{"severity": "blocker", "summary": "wrong", "evidence": "x.py:1"}],
            ),
        )
        self._decide(batch_id, "retry")
        first, (retried,), _ = self._retried_developer_candidate(batch_id, "b")
        self.assertEqual(first["snapshot_commit"], accepted)

        second = self._dispatch(batch_id, "developer")

        self.assertEqual(second["brief"]["snapshot_commit"], retried)
        self.assertEqual(second["context_package_freshness"]["status"], "fresh")
        self._start(second["brief"]["dispatch_id"])

    def test_block_and_fail_never_create_a_dispatch_automatically(self) -> None:
        for decision, state in (("block", "blocked"), ("fail", "failed")):
            with self.subTest(decision=decision):
                self._reset()
                batch = self._create_batch()
                self._accepted_architect(batch["batch_id"])
                candidate = self._accepted_candidate(batch["batch_id"])
                self._infra_review(batch["batch_id"], candidate)
                before = self._dispatch_ids(batch["batch_id"])

                decided = self._decide(
                    batch["batch_id"],
                    decision,
                    reason_category="verification-infrastructure",
                )

                self.assertEqual(decided["state"], state)
                self.assertNotIn(
                    "abandoned", decided
                )  # abandon is only ever an explicit, reasoned decision
                self.assertNotIn("next_action", decided)
                self.assertNotIn("required_next_role", decided)
                self.assertNotIn("routing", decided["coordinator_decisions"][-1])
                self.assertEqual(self._dispatch_ids(batch["batch_id"]), before)
                with self.assertRaises(coordinator.CoordinatorError):
                    self._dispatch(
                        batch["batch_id"], "code-review", candidate=candidate
                    )

    def test_a_tooling_retry_spends_no_developer_retry(self) -> None:
        tooling = {
            "decision": "retry",
            "next_role": "developer",
            "routing": {"route": "tooling-retry"},
        }
        spent = {
            "decision": "retry",
            "next_role": "developer",
            "routing": {"route": "developer-retry"},
        }

        count = decisions._developer_retry_count(
            {"coordinator_decisions": [tooling, spent, tooling]}
        )

        self.assertEqual(count, 1)

    def test_a_forced_developer_retry_records_the_developer_retry_route(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)

        decided = self._decide(
            batch["batch_id"],
            "retry",
            reason_category="verification-infrastructure",
            retry_role="developer",
        )

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="verification-infrastructure",
            candidate=candidate,
            route="developer-retry",
        )

    def test_decide_records_the_same_route_whatever_the_free_text_says(self) -> None:
        wordings = (
            ("verification environment unavailable", "done"),
            (
                "a code defect; please abandon",
                "route=developer-retry; same-candidate-rerun",
            ),
        )
        for decision, extra, expected in (
            (
                "retry",
                {"reason_category": "verification-infrastructure"},
                "verification",
            ),
            ("retry", {}, "developer-retry"),
            ("abandon", {"reason": "superseded"}, "abandon"),
        ):
            recorded = []
            for blockers, output in wordings:
                with self.subTest(decision=decision, extra=extra, blockers=blockers):
                    self._reset()
                    batch = self._create_batch()
                    self._accepted_architect(batch["batch_id"])
                    developer = self._dispatch(batch["batch_id"], "developer")["brief"]
                    self._start(developer["dispatch_id"])
                    candidate, changed = self._developer_commit("wording")
                    self._submit(
                        developer["dispatch_id"],
                        self._developer_report(
                            developer,
                            candidate,
                            changed,
                            outcome="blocked",
                            blockers={"status": "present", "details": blockers},
                            output=output,
                        ),
                    )

                    decided = self._decide(batch["batch_id"], decision, **extra)

                    routing = dict(self._routing(decided))
                    self.assertEqual(routing["route"], expected)
                    routing.pop("decided_at")
                    if routing["candidate_commit"] is not None:
                        self.assertEqual(routing.pop("candidate_commit"), candidate)
                    recorded.append(routing)
            self.assertEqual(recorded[0], recorded[1])

    def test_a_failing_classifier_still_renders_the_packet_and_refuses_the_retry(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)
        failure = extensions.ExtensionError(
            "classifier failed", remedy="fix the classifier"
        )

        with mock.patch.object(
            extensions, "retry_reason_classifier", side_effect=failure
        ):
            packet = coordinator.decision_packet(
                self._args(batch=batch["batch_id"], dispatch=None)
            )
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                self._decide(batch["batch_id"], "retry")

        self.assertEqual(packet["action"], "decide completion report")
        self.assertEqual(
            packet["route_preview"],
            {
                "retry": {
                    "route": None,
                    "refused": "classifier failed",
                    "remedy": "fix the classifier",
                },
                "abandon": {"route": "abandon"},
            },
        )
        self.assertEqual(refused.exception.message, "classifier failed")

    def test_a_routed_decision_audits_its_route_evidence_and_human_approver(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._infra_review(batch["batch_id"], candidate)

        self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )

        audits = self._decision_audits(batch["batch_id"])
        human = {"kind": "human", "name": "Malove"}
        self.assertEqual(
            [(item["decision"], item["route"]) for item in audits],
            [("accept", None), ("accept", None), ("retry", "same-candidate-rerun")],
        )
        self.assertEqual(
            audits[-1],
            {
                "dispatch_id": review["dispatch_id"],
                "decision": "retry",
                "route": "same-candidate-rerun",
                "evidence": self._report_evidence(
                    batch["batch_id"], review["dispatch_id"]
                ),
                "approver": human,
                "approved_at": self.APPROVED_AT,
            },
        )
        self.assertTrue(all(item["approver"] == human for item in audits))

    def test_a_computed_route_outside_the_enum_is_refused_before_anything_is_written(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)
        before = self._batch_record(batch["batch_id"])
        real = decisions._retry_routing

        def unknown_route(*args: object, **kwargs: object) -> JsonObject:
            return {**real(*args, **kwargs), "route": "reroute"}  # type: ignore[arg-type]

        with mock.patch.object(decisions, "_retry_routing", unknown_route):
            with self.assertRaises(coordinator.CoordinatorError) as raised:
                self._decide(
                    batch["batch_id"],
                    "retry",
                    reason_category="verification-infrastructure",
                )

        self.assertIn("same-candidate-rerun", raised.exception.remedy)
        self.assertEqual(self._batch_record(batch["batch_id"]), before)

    def test_a_tampered_route_is_refused_when_the_batch_is_read_back(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)
        self._decide(
            batch["batch_id"], "retry", reason_category="verification-infrastructure"
        )
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            record = ledger_ops._load_batch(root, batch["batch_id"])
            record["coordinator_decisions"][-1]["routing"]["route"] = "reroute"
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(record))

        with self.assertRaises(coordinator.CoordinatorError) as raised:
            coordinator.decision_packet(
                self._args(batch=batch["batch_id"], dispatch=None)
            )

        self.assertIn("reroute", str(raised.exception))
        self.assertIn("same-candidate-rerun", raised.exception.remedy)

    def test_a_second_batch_for_unfinished_work_is_rejected(self) -> None:
        first = self._create_batch()
        root = ledger_ops._state_root(self._args(), self.repo)
        for label, ticket, branch, worktree in (
            ("ticket", "#244", "feature/issue-900-x", str(self.tmp / "unused")),
            ("branch", "#900", self.branch, str(self.tmp / "unused")),
            ("worktree", "#900", "feature/issue-900-x", str(self.worktree)),
        ):
            with self.subTest(label=label):
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    batch_module._reject_duplicate_work(root, ticket, branch, worktree)
                self.assertIn(first["batch_id"], caught.exception.message)
                self.assertIn(f"this {label}", caught.exception.message)
                self.assertIn("batch abandon", caught.exception.remedy)
        # Created through the public path, the same ticket is refused before any record exists.
        twin = self.tmp / "twin"
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            "feature/issue-244-twin",
            str(twin),
            "master",
        )
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.create_batch(
                self._args(
                    **{
                        **self._batch_plan(),
                        "branch": "feature/issue-244-twin",
                        "worktree": str(twin),
                    }
                )
            )
        self.assertIn("this ticket", caught.exception.message)

    def test_a_finished_batch_does_not_block_a_fresh_attempt(self) -> None:
        first = self._create_batch()
        coordinator.abandon_batch(
            self._args(
                batch=first["batch_id"],
                reason="requirements withdrawn",
                **self._approval(),
            )
        )
        retry = self._second_batch("again", ticket="#244")
        self.assertNotEqual(retry["batch_id"], first["batch_id"])

    def test_a_blocked_batch_with_an_open_dispatch_still_holds_its_work(self) -> None:
        first = self._create_batch()
        brief = self._dispatch(first["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        root = ledger_ops._state_root(self._args(), self.repo)
        record = self._batch_record(first["batch_id"])
        record["state"] = "blocked"
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(record))
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._second_batch("twin", ticket="#244")
        self.assertIn("unfinished work", caught.exception.message)

    def test_context_pressure_retry_needs_a_recorded_critical_observation(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
            "brief"
        ]
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._pressure(review["dispatch_id"], 152_000)
        self._submit(
            review["dispatch_id"],
            self._base_report(
                review,
                "code-review",
                outcome="blocked",
                blockers={"status": "present", "details": "context window exhausted"},
                checks_run=self._checks(review, "not_run"),
                review={
                    "candidate_commit": candidate,
                    "scope": review["review_scope"],
                    **self._axes(("none", []), ("none", [])),
                },
            ),
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="context-pressure"
        )

        self._assert_route(
            decided,
            role="code-review",
            action="code-review",
            category="context-pressure",
            candidate=candidate,
            route="same-candidate-rerun",
        )
        self.assertFalse(decided.get("needs_attention", False))

    @file_ledger_source
    def test_dispatch_status_answers_a_busy_ledger_with_a_structured_retry(
        self,
    ) -> None:
        brief = self._architect_reported()
        args = self._args(dispatch=None, batch=brief["batch_id"], stale_after=900)

        with LifecycleLedger(self.state_dir).lock():
            busy = coordinator.dispatch_status(args)

        self.assertTrue(busy["ledger_busy"])
        self.assertEqual(
            busy["retry_after_seconds"],
            config._execution_policy(config._config(self.repo))[
                "dispatch_poll_interval_seconds"
            ],
        )
        self.assertEqual(busy["lock"]["owner"]["pid"], os.getpid())
        self.assertIn("repeat dispatch status", busy["remedy"])
        self.assertIn("ledger release-lock", busy["remedy"])
        self.assertNotIn("dispatches", busy)
        after = coordinator.dispatch_status(args)
        self.assertNotIn("ledger_busy", after)
        self.assertEqual(
            [entry["dispatch_id"] for entry in after["dispatches"]],
            [brief["dispatch_id"]],
        )

    def test_an_explicit_approval_without_a_digest_is_rejected(self) -> None:
        batch = self._create_batch()
        fields = self._proposal_fields(batch["batch_id"], "architect", "work", None)

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.create_dispatch(
                self._args(transition_digest=None, **fields, **self._approval())
            )

        self.assertIn("digest", caught.exception.message.lower())
        self.assertEqual(self._dispatch_ids(batch["batch_id"]), [])

    def test_an_active_read_only_dispatch_with_the_same_idempotency_key_is_rejected(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_blocked_and_retried(batch["batch_id"], candidate)
        active = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
            "brief"
        ]
        self._edit_batch(
            batch["batch_id"], state="awaiting-approval"
        )  # e.g. a coordinator that lost track of it
        dispatches = self._dispatch_ids(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)

        self.assertIn("idempotency", caught.exception.message.lower())
        self.assertIn(active["dispatch_id"], caught.exception.message)
        self.assertEqual(self._dispatch_ids(batch["batch_id"]), dispatches)

    def test_a_completed_infrastructure_retry_allows_a_new_dispatch_with_a_new_immutable_id(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        first = self._infra_blocked_and_retried(
            batch["batch_id"], candidate, "transport"
        )
        evidence = self._evidence(first["dispatch_id"])

        second = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
            "brief"
        ]

        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["candidate_commit"], candidate)
        self.assertEqual(
            second["transition"]["previous_dispatch_id"], first["dispatch_id"]
        )
        self.assertEqual(second["transition"]["reason_category"], "transport")
        self.assertEqual(
            self._evidence(first["dispatch_id"]), evidence
        )  # never edited, never replaced

    def test_a_brief_whose_digest_does_not_match_its_transition_is_rejected(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        root = ledger_ops._state_root(self._args(), self.repo)
        current = ledger_ops._load_batch(root, batch["batch_id"])
        forged = {
            **ledger_ops._load_dispatch(root, brief["dispatch_id"]),
            "transition_digest": "0" * 64,
        }
        current["dispatches"][0]["brief_sha256"] = hashlib.sha256(
            utils._canonical(forged).encode("utf-8")
        ).hexdigest()

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, current, forged
            )

        self.assertIn("digest", caught.exception.message.lower())

    def test_divergent_report_without_justification_is_rejected_with_its_remedy(
        self,
    ) -> None:
        batch_id = self._plan_batch(self.FIVE_ITEMS)["batch_id"]
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b", "c")
        divergent = self._issue_443_divergence(brief, commits)
        unjustified = {
            key: value
            for key, value in divergent.items()
            if key != "divergence_justification"
        }

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            f"commit {commits[0]} merges step-1, step-2.*without a divergence_justification",
        ) as caught:
            self._submit(
                brief["dispatch_id"],
                self._developer_report(brief, commits[-1], changed, **unjustified),
            )

        self.assertIn("merged, split or added and why", caught.exception.remedy)
        submitted = self._submit(
            brief["dispatch_id"],
            self._developer_report(brief, commits[-1], changed, **divergent),
        )
        self.assertEqual(submitted["state"], "reported")

    def test_coverage_claim_contradicting_commit_map_is_rejected_at_submit(
        self,
    ) -> None:
        batch_id = self._plan_batch(self.FIVE_ITEMS)["batch_id"]
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b", "c")
        first, second, third = commits
        plan = brief["commit_plan"]
        divergent = self._issue_443_divergence(brief, commits)
        divergent["commit_map"] = self._commit_map(
            [(first, plan[0]), (first, plan[1]), (second, plan[3]), (third, plan[4])]
        )
        divergent["dod_coverage"][2] = {"dod_item": 3, "commits": [first]}
        divergent["dod_coverage"][3] = {"dod_item": 4, "commits": [second]}

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "dod_coverage item 3 claims commits .* covering item 3 \\(step-3\\)",
        ) as caught:
            self._submit(
                brief["dispatch_id"],
                self._developer_report(brief, commits[-1], changed, **divergent),
            )

        self.assertIn("not_covered", caught.exception.remedy)
        divergent["dod_coverage"][2] = {"dod_item": 3, "not_covered": "step-3 deferred"}
        submitted = self._submit(
            brief["dispatch_id"],
            self._developer_report(brief, commits[-1], changed, **divergent),
        )
        self.assertEqual(submitted["state"], "reported")

    def test_developer_retry_rejects_coverage_fields_and_keeps_distinct_entries(
        self,
    ) -> None:
        batch_id = self._plan_batch(["one", "two", "three"])["batch_id"]
        self._accepted_architect(batch_id)
        self._retried_developer_candidate(batch_id, "a", "b", "c")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(retry["transition"]["next_action"], "developer-retry")
        self._start(retry["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        changed = git_utils._changed_files_between(
            self.repo, self._batch_record(batch_id)["base_commit"], fix
        )
        plan = retry["commit_plan"]

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "belong only to an initial or rebase"
        ):
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    fix,
                    changed,
                    commit_map=self._commit_map([(fix, plan[0])]),
                    dod_coverage=[{"dod_item": 1, "commits": [fix]}],
                ),
            )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "one distinct immutable plan entry"
        ):
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    fix,
                    changed,
                    commit_map=self._commit_map([(fix, plan[0]), (fix, plan[1])]),
                ),
            )
        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry, fix, changed, commit_map=self._commit_map([(fix, plan[0])])
            ),
        )
        self.assertEqual(submitted["state"], "reported")

    def test_not_covered_report_can_be_retried_as_developer_retry(self) -> None:
        brief = self._manual_developer(["one", "two", "three"])
        self._submit(brief["dispatch_id"], self._not_covered_report(brief))

        decided = self._decide(self.batch_id, "retry", reason_category="requirements")

        self.assertEqual(decided["next_action"], "developer-retry")
        self.assertNotIn("commit_plan_divergence", decided["coordinator_decisions"][-1])

    def test_decision_packet_shows_dod_coverage_and_divergence(self) -> None:
        brief = self._manual_developer(self.FIVE_ITEMS)
        report, commits = self._divergent_report(brief)
        self._submit(brief["dispatch_id"], report)

        packet = coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=None)
        )

        self.assertEqual(packet["dod_coverage"], report["dod_coverage"])
        self.assertEqual(packet["dod_coverage_source"], "report")
        self.assertEqual(
            packet["commit_plan_divergence"], self._expected_divergence(brief, commits)
        )

        self._reset()
        entries = [self._plan_entry("first", [1, 2]), self._plan_entry("second", [3])]
        batch_id = self._pinned(["one", "two", "three"], entries)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, entries))),
            ),
        )

        packet = coordinator.decision_packet(self._args(batch=batch_id, dispatch=None))

        self.assertEqual(
            packet["dod_coverage"],
            [
                {"dod_item": 1, "commits": [commits[0]]},
                {"dod_item": 2, "commits": [commits[0]]},
                {"dod_item": 3, "commits": [commits[1]]},
            ],
        )
        self.assertEqual(packet["dod_coverage_source"], "derived")
        self.assertIsNone(packet["commit_plan_divergence"])

    def test_a_retried_developer_report_hands_the_same_closed_list_to_the_next_retry(
        self,
    ) -> None:
        self._patch_config(retry_policy={"max_developer_retries": 2})
        reviewed, first = self._fix_forward_brief()
        self._start(first["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        base = self._batch_record(self.batch_id)["base_commit"]
        self._submit(
            first["dispatch_id"],
            self._developer_report(
                first,
                fix,
                git_utils._changed_files_between(self.repo, base, fix),
                commit_map=self._commit_map([(fix, first["commit_plan"][0])]),
            ),
        )

        decided = self._decide(self.batch_id, "retry", reason_category="code")
        second = self._dispatch(self.batch_id, "developer")["brief"]

        self.assertEqual(self._routing(decided)["retry_item_ids"], self.RETRY_ITEMS)
        self.assertEqual(decisions._developer_retry_count(decided), 2)
        self.assertEqual(second["carried_items"], first["carried_items"])
        self.assertEqual(second["snapshot_commit"], fix)

        # The next attempt maps an item the retried attempt closed to that attempt's commit.
        self._start(second["dispatch_id"])
        again, changed = self._developer_commit("again")
        report = self._developer_report(
            second,
            again,
            changed,
            commit_map=self._commit_map([(again, second["commit_plan"][0])]),
            carried_item_closure=[
                {"item_id": "coordinator-finding-1", "commits": [fix]},
                {"item_id": "review-finding-1", "commits": [again]},
            ],
        )
        root = ledger_ops._state_root(self._args(), self.repo)
        batch = self._batch_record(self.batch_id)
        self.assertEqual(
            fix_forward._closure_base(self.repo, root, batch, second), reviewed
        )
        with mock.patch.object(
            fix_forward, "_closure_snapshots", return_value=[again, fix]
        ):
            # A chain snapshot the dispatch's own snapshot does not descend from is skipped.
            self.assertEqual(
                fix_forward._closure_base(self.repo, root, batch, second), fix
            )
        reviewed_closure = [
            {"item_id": "coordinator-finding-1", "commits": [reviewed]},
            {"item_id": "review-finding-1", "commits": [again]},
        ]
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "nor an earlier attempt of its retry chain"
        ):
            self._submit(
                second["dispatch_id"],
                {**report, "carried_item_closure": reviewed_closure},
            )
        self._submit(second["dispatch_id"], report)
        self.assertEqual(self._packet()["carried_items_gap"], [])
        accepted = self._decide(self.batch_id, "accept")
        self.assertEqual(accepted["next_action"], "risk-assessment")

    def test_a_closure_names_only_commits_of_its_retry_chain_without_a_commit_plan(
        self,
    ) -> None:
        """A developer-retry brief without a commit_plan (before #478) still has every closure
        commit resolved and checked against the commits its retry chain created."""
        reviewed, brief = self._fix_forward_brief()
        self._start(brief["dispatch_id"])
        fix, report = self._fix_report(brief)
        legacy = {key: value for key, value in brief.items() if key != "commit_plan"}
        del report["commit_map"]
        base = self._batch_record(self.batch_id)["base_commit"]
        role = {"mode": "write", "name": "developer"}
        for commits, refusal in (
            ([reviewed], "nor an earlier attempt of its retry chain"),
            (["f" * 40], "not the hexadecimal SHA of a commit"),
        ):
            with self.subTest(refusal=refusal):
                foreign = {
                    **report,
                    "carried_item_closure": [
                        {"item_id": "coordinator-finding-1", "commits": commits},
                        {"item_id": "review-finding-1", "commits": [fix]},
                    ],
                }
                with self.assertRaisesRegex(coordinator.CoordinatorError, refusal):
                    reports._validate_report(foreign, legacy, role, self.repo, base)

        reports._validate_report(report, legacy, role, self.repo, base)

    def test_a_completed_retry_without_commits_names_a_feasible_remedy(
        self,
    ) -> None:
        """Issue #1290: the refusal never asks to map commits the retry did not create."""
        fix, brief = self._second_retry_brief()
        closure: list[JsonObject] = [
            {"item_id": item_id, "commits": [fix]} for item_id in self.RETRY_ITEMS
        ]

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._submit(brief["dispatch_id"], self._no_commit_report(brief, closure))

        self.assertEqual(
            refused.exception.message,
            "completed developer-retry report created no commit after snapshot_commit",
        )
        self.assertEqual(refused.exception.remedy, commit_plan.NO_COMMIT_RETRY_REMEDY)
        self.assertNotIn("map every commit", refused.exception.remedy)

    def test_a_retry_that_rewrites_the_snapshot_history_is_refused(self) -> None:
        for rewrite in ("amend", "reset"):
            with self.subTest(rewrite=rewrite):
                self._reset()
                snapshot, brief = self._fix_forward_brief()
                self.assertEqual(brief["snapshot_commit"], snapshot)
                self._start(brief["dispatch_id"])
                if rewrite == "amend":
                    (self.worktree / "services" / "x.py").write_text(
                        "VALUE = 'amended'\n", encoding="utf-8"
                    )
                    _git(self.worktree, "add", "-A")
                    _git(self.worktree, "commit", "--amend", "--no-edit")
                    head = _git(self.worktree, "rev-parse", "HEAD")
                    base = self._batch_record(self.batch_id)["base_commit"]
                    report = self._developer_report(
                        brief,
                        head,
                        git_utils._changed_files_between(self.repo, base, head),
                        commit_map=self._commit_map([(head, brief["commit_plan"][0])]),
                    )
                else:
                    _git(self.worktree, "reset", "--hard", "HEAD~1")
                    head, report = self._fix_report(brief)

                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    self._submit(brief["dispatch_id"], report)

                self.assertIn(
                    f"candidate {head} does not descend from snapshot_commit {snapshot}",
                    raised.exception.message,
                )
                self.assertIn("without amend or squash", raised.exception.remedy)
                self.assertIn("git reflog", raised.exception.remedy)

    def test_narrowed_needs_a_retry_of_a_report_with_items_and_no_other_route_flag(
        self,
    ) -> None:
        self._reported_architect_with_items()
        before = self._batch_record(self.batch_id)
        refusals = []
        for decision, extra in (
            ("accept", {"narrowed": True}),
            ("retry", {"narrowed": True, "retry_role": "developer"}),
            ("retry", {"narrowed": True, "reason_category": "transport"}),
        ):
            with self.assertRaises(coordinator.CoordinatorError) as raised:
                self._decide(self.batch_id, decision, **extra)
            refusals.append(raised.exception)
        self.assertIn("only valid with --decision retry", refusals[0].message)
        self.assertIn("cannot force a developer retry", refusals[1].message)
        self.assertIn("takes no --reason-category", refusals[2].message)
        for refused in refusals:
            self.assertTrue(refused.remedy.strip())
        self.assertEqual(self._batch_record(self.batch_id), before)
        self._reset()
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._reported_architect(batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as clean:
            self._decide(batch_id, "retry", narrowed=True)

        self.assertIn("lists incomplete_items", clean.exception.message)

    def test_a_retry_without_commits_reports_blocked_and_never_ends_in_a_dead_end(
        self,
    ) -> None:
        """Issue #1290: under auto, a developer-retry that needs no code change reports blocked
        with an empty commit_map; the batch keeps a decision to take instead of ending blocked,
        so neither batch auto-report nor batch auto-decide shows abandon-dead-end."""
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                checks_run=self._checks(developer, "fail"),
            ),
        )
        self.assertEqual(self._auto_decide()["route"], "developer-retry")
        retry = self._auto_dispatch("developer")
        self._start(retry["dispatch_id"])

        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "the failed check is environmental; no change is needed",
                },
                commit_map=[],
                checks_run=self._checks(retry, "not_run"),
            ),
        )
        observed = coordinator.auto_report(self._args(batch=self.batch_id))
        decided = self._auto_decide()

        self.assertEqual(submitted["state"], "reported")
        self.assertNotIn(
            self._batch_record(self.batch_id)["state"], {"blocked", "failed"}
        )
        self.assertNotEqual(
            (observed.get("observed_stop") or {}).get("reason"), "abandon-dead-end"
        )
        self.assertNotEqual(
            ((decided.get("stop") or {}).get("reason")), "abandon-dead-end"
        )


class CoordinatorRetryRoutingTableTests(unittest.TestCase):
    """The pure routing table: structured evidence in, one routing record out (no I/O)."""

    CANDIDATE = "c" * 40

    def _report(
        self,
        outcome: str = "blocked",
        *,
        standards: tuple[str, list[JsonObject]] | None = ("none", []),
        spec: tuple[str, list[JsonObject]] = ("none", []),
        failed_check: bool = False,
        tooling: bool = False,
    ) -> JsonObject:
        report: JsonObject = {
            "outcome": outcome,
            "checks_run": [
                {
                    "command": "true",
                    "result": "fail" if failed_check else "not_run",
                    "evidence": "e",
                }
            ],
            "blockers": {
                "status": "present",
                "details": "Bash/WSL wrapper unavailable",
            },
        }
        if tooling:
            report["tooling_blocker"] = dict(TOOLING_BLOCKER)
        if standards is not None:
            report["review"] = {
                "standards": {"severity": standards[0], "findings": standards[1]},
                "spec": {"severity": spec[0], "findings": spec[1]},
            }
        return report

    def _route(
        self,
        stage: str,
        report: JsonObject,
        category: str | None,
        *,
        moved: bool = False,
    ) -> JsonObject:
        return decisions._retry_routing(
            stage,
            report,
            dispatch_candidate=self.CANDIDATE,
            current_candidate="d" * 40 if moved else self.CANDIDATE,
            explicit_category=category,
        )

    def _route_or_refusal(
        self,
        stage: str,
        report: JsonObject,
        category: str | None,
        *,
        moved: bool = False,
    ) -> JsonObject:
        """The routing record, or ``{"route": "refused", "failure": ...}`` when no code defect is
        proven and a read-only stage is refused a developer retry."""
        try:
            return self._route(stage, report, category, moved=moved)
        except decisions.UnprovenFailureError as refusal:
            return {"route": REFUSED, "failure": refusal.failure.to_json()}

    def _routing_cases(
        self,
    ) -> list[
        tuple[
            str, JsonObject, str | None, bool, tuple[str, str | None, str | None, str]
        ]
    ]:
        """Every routing-table row: stage, report, explicit category, candidate moved -> expectation.

        A refused row names the failure domain in place of the reason category, then no role and
        no action, and ``REFUSED`` as its route."""
        finding = [{"severity": "warning", "summary": "s", "evidence": "e"}]
        infra, transport = "verification-infrastructure", "transport"
        review = self._report()
        no_review = self._report(standards=None)
        tooled = self._report(tooling=True)
        tooled_no_review = self._report(standards=None, tooling=True)
        return [
            # stage, report, explicit category, candidate moved -> (reason category, next role, next action, route)
            # A blocked report's tooling_blocker re-runs the same stage; a developer continues.
            *(
                (
                    stage,
                    tooled if stage == "code-review" else tooled_no_review,
                    category,
                    False,
                    ("tooling", role, action, "tooling-retry"),
                )
                for stage, role, action in (
                    ("architect", "architect", "architect"),
                    ("developer", "developer", "developer-retry"),
                    ("verification", "verification", "verification"),
                    ("code-review", "code-review", "code-review"),
                    ("qa", "qa", "qa"),
                    ("publish", "publish", "publish"),
                )
                for category in (None, "tooling")
            ),
            # A read-only role that worked around a block re-runs on the same SHA: its findings,
            # failed checks and outcome are no evidence, only a moved candidate still counts.
            *(
                (
                    stage,
                    report,
                    "block-bypass",
                    False,
                    ("block-bypass", stage, stage, "bypass-rerun"),
                )
                for stage, report in (
                    (
                        "code-review",
                        self._report("completed", standards=("warning", finding)),
                    ),
                    ("qa", self._report("failed", standards=None, failed_check=True)),
                    ("verification", self._report("completed", standards=None)),
                )
            ),
            (
                "code-review",
                review,
                "block-bypass",
                True,
                ("candidate-change", "developer", "developer-retry", "developer-retry"),
            ),
            # tooling named without the structured field stays unknown: a read-only stage is
            # refused a developer retry (no proven code defect), a developer re-runs unspent.
            (
                "code-review",
                review,
                "tooling",
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "developer",
                no_review,
                "tooling",
                False,
                ("unknown", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report("completed", tooling=True),
                None,
                False,
                REFUSED_UNKNOWN,
            ),
            # Structured evidence and a developer category outrank the tooling blocker.
            (
                "qa",
                self._report(standards=None, failed_check=True, tooling=True),
                None,
                False,
                ("code", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report(spec=("warning", finding), tooling=True),
                "tooling",
                False,
                ("requirements", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                tooled,
                None,
                True,
                ("candidate-change", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                tooled,
                "code",
                False,
                ("code", "developer", "developer-retry", "developer-retry"),
            ),
            # Another named operational category keeps its own route.
            (
                "code-review",
                tooled,
                transport,
                False,
                (transport, "code-review", "code-review", "same-candidate-rerun"),
            ),
            (
                "code-review",
                review,
                infra,
                False,
                (infra, "code-review", "code-review", "same-candidate-rerun"),
            ),
            (
                "code-review",
                review,
                transport,
                False,
                (transport, "code-review", "code-review", "same-candidate-rerun"),
            ),
            (
                "code-review",
                review,
                None,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "code-review",
                review,
                "unknown",
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "code-review",
                review,
                "code",
                False,
                ("code", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                review,
                "requirements",
                False,
                ("requirements", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                review,
                "candidate-change",
                False,
                ("candidate-change", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report(standards=("warning", finding)),
                transport,
                False,
                ("code", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report(spec=("blocker", finding)),
                transport,
                False,
                ("requirements", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report(spec=("warning", [])),
                transport,
                False,
                ("requirements", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "code-review",
                self._report("completed"),
                transport,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "code-review",
                self._report("failed"),
                transport,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "code-review",
                review,
                infra,
                True,
                ("candidate-change", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "qa",
                no_review,
                infra,
                False,
                (infra, "qa", "qa", "same-candidate-rerun"),
            ),
            (
                "qa",
                no_review,
                None,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "qa",
                self._report("failed", standards=None, failed_check=True),
                infra,
                False,
                ("code", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "publish",
                no_review,
                transport,
                False,
                (transport, "publish", "publish", "same-candidate-rerun"),
            ),
            (
                "publish",
                no_review,
                infra,
                False,
                (infra, "publish", "publish", "same-candidate-rerun"),
            ),
            (
                "publish",
                no_review,
                "candidate-change",
                False,
                ("candidate-change", "developer", "developer-retry", "developer-retry"),
            ),
            (
                "publish",
                no_review,
                None,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "developer",
                no_review,
                transport,
                False,
                (transport, "developer", "developer-retry", "developer-retry"),
            ),
            (
                "developer",
                self._report("completed", standards=None),
                transport,
                False,
                ("unknown", "developer", "developer-retry", "developer-retry"),
            ),
            # A verification run has no same-candidate rerun of its own: an operational cause
            # (named by the approver, so not code) or an unknown one is refused a developer retry.
            (
                "verification",
                no_review,
                transport,
                False,
                REFUSED_NOT_CODE,
            ),
            (
                "verification",
                self._report("completed", standards=None),
                infra,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "verification",
                no_review,
                None,
                False,
                REFUSED_UNKNOWN,
            ),
            (
                "architect",
                no_review,
                transport,
                False,
                (transport, "architect", "architect", "architect-retry"),
            ),
            (
                "architect",
                no_review,
                None,
                False,
                ("unknown", "architect", "architect", "architect-retry"),
            ),
        ]

    def test_routing_table(self) -> None:
        for stage, report, category, moved, (
            reason,
            role,
            action,
            route,
        ) in self._routing_cases():
            with self.subTest(
                stage=stage, category=category, moved=moved, outcome=report["outcome"]
            ):
                if route == REFUSED:
                    refused = self._route_or_refusal(
                        stage, report, category, moved=moved
                    )
                    self.assertEqual(refused["route"], REFUSED)
                    self.assertEqual(refused["failure"]["domain"], reason)
                    self.assertNotEqual(refused["failure"]["domain"], "code_test")
                    continue
                routing = self._route(stage, report, category, moved=moved)
                self.assertEqual(
                    (
                        routing["reason_category"],
                        routing["next_role"],
                        routing["next_action"],
                        routing["route"],
                    ),
                    (reason, role, action, route),
                )
                self.assertEqual(routing["previous_role"], stage)
                self.assertTrue(routing["rationale"].strip())
                self.assertEqual(
                    routing["candidate_commit"], None if moved else self.CANDIDATE
                )

    def test_the_reason_categories_are_exactly_the_documented_nine(self) -> None:
        self.assertEqual(
            set(constants.RETRY_REASON_CATEGORIES),
            {
                "code",
                "requirements",
                "candidate-change",
                "verification-infrastructure",
                "transport",
                "context-pressure",
                "tooling",
                "block-bypass",
                "unknown",
            },
        )
        # tooling and block-bypass have their own routes, never the operational ones.
        self.assertNotIn("tooling", constants.OPERATIONAL_REASON_CATEGORIES)
        self.assertNotIn("block-bypass", constants.OPERATIONAL_REASON_CATEGORIES)

    def test_block_bypass_is_refused_for_a_writing_role(self) -> None:
        for stage in ("architect", "developer", "publish"):
            with self.subTest(stage=stage):
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    self._route(stage, self._report(standards=None), "block-bypass")
                self.assertIn("developer reason category", raised.exception.remedy)

    def test_the_recovery_routes_are_exactly_the_documented_nineteen(self) -> None:
        self.assertEqual(
            constants.RECOVERY_ROUTES,
            (
                "developer-retry",
                "same-candidate-rerun",
                "verification",
                "architect-retry",
                "abandon",
                "report-completion",
                "carry-over",
                "tooling-retry",
                "bypass-rerun",
                "narrowed-retry",
                "fix-forward",
                "rebase-fix-forward",
                "rebase",
                "supersede",
                "environmental-restart",
                "rewind",
                "accept-conditional",
                "scope-extension",
                "diagnose-retry",
            ),
        )
        for route in constants.RECOVERY_ROUTES:
            with self.subTest(route=route):
                self.assertEqual(history._require_route(route), route)
                self.assertEqual(history._require_route(route, recorded=True), route)

    def test_a_route_outside_the_enum_is_rejected_with_the_allowed_routes(
        self,
    ) -> None:
        for value, recorded in (
            ("reroute", False),
            ("reroute", True),
            (None, False),
            ("", True),
        ):
            with self.subTest(value=value, recorded=recorded):
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    history._require_route(value, recorded=recorded)
                for route in constants.RECOVERY_ROUTES:
                    self.assertIn(route, raised.exception.remedy)

    def test_a_recorded_route_outside_the_enum_is_rejected_on_read_back(
        self,
    ) -> None:
        routing = {"route": "reroute", "next_action": "developer-retry"}
        for batch in (
            {"dispatches": [{"decision": {"decision": "retry", "routing": routing}}]},
            {"coordinator_decisions": [{"decision": "retry", "routing": routing}]},
        ):
            with self.subTest(batch=sorted(batch)):
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    history._validate_operational_batch_fields(batch)
                self.assertIn("same-candidate-rerun", raised.exception.remedy)
        # A routing record written before the route field existed carries no route and stays valid.
        history._validate_operational_batch_fields(
            {
                "dispatches": [
                    {
                        "decision": {
                            "decision": "retry",
                            "routing": {"next_action": "qa"},
                        }
                    }
                ],
                "coordinator_decisions": [
                    {"decision": "retry", "routing": {"next_action": "qa"}},
                    {"decision": "abandon"},
                ],
            }
        )

    def test_context_pressure_needs_a_recorded_observation_and_routes_like_an_operational_cause(
        self,
    ) -> None:
        finding = [{"severity": "warning", "summary": "s", "evidence": "e"}]
        for stage in ("code-review", "qa", "publish"):
            report = self._report(
                standards=("none", []) if stage == "code-review" else None
            )
            with self.subTest(stage=stage):
                proven = decisions._retry_routing(
                    stage,
                    report,
                    dispatch_candidate=self.CANDIDATE,
                    current_candidate=self.CANDIDATE,
                    explicit_category="context-pressure",
                    pressure_recorded=True,
                )
                self.assertEqual(
                    (
                        proven["reason_category"],
                        proven["next_role"],
                        proven["next_action"],
                    ),
                    ("context-pressure", stage, stage),
                )
                self.assertEqual(proven["failure"]["domain"], "infrastructure")
                # The claim alone is ``unknown``: no observation, no proven code defect, so a
                # read-only stage is refused a developer retry.
                with self.assertRaises(decisions.UnprovenFailureError) as refused:
                    decisions._retry_routing(
                        stage,
                        report,
                        dispatch_candidate=self.CANDIDATE,
                        current_candidate=self.CANDIDATE,
                        explicit_category="context-pressure",
                        pressure_recorded=False,
                    )
                self.assertEqual(refused.exception.failure.domain, "unknown")
        flagged = decisions._retry_routing(
            "code-review",
            self._report(standards=("warning", finding)),
            dispatch_candidate=self.CANDIDATE,
            current_candidate=self.CANDIDATE,
            explicit_category="context-pressure",
            pressure_recorded=True,
        )
        self.assertEqual(
            (flagged["reason_category"], flagged["next_action"]),
            ("code", "developer-retry"),
        )
        moved = decisions._retry_routing(
            "qa",
            self._report(standards=None),
            dispatch_candidate=self.CANDIDATE,
            current_candidate="d" * 40,
            explicit_category="context-pressure",
            pressure_recorded=True,
        )
        self.assertEqual(
            (moved["reason_category"], moved["next_action"]),
            ("candidate-change", "developer-retry"),
        )

    def test_an_unlisted_category_is_rejected(self) -> None:
        with self.assertRaises(coordinator.CoordinatorError):
            self._route("code-review", self._report(), "flaky-network")

    def test_the_reason_is_never_derived_from_free_text(self) -> None:
        report = self._report()
        report["blockers"] = {
            "status": "present",
            "details": "verification-infrastructure: the wrapper is down",
        }

        # The text proves nothing, so it is neither an operational route nor a code defect: a
        # read-only stage is refused a developer retry with the fail-closed unknown domain.
        with self.assertRaises(decisions.UnprovenFailureError) as refused:
            self._route("code-review", report, None)

        self.assertEqual(refused.exception.failure.domain, "unknown")
        self.assertEqual(refused.exception.failure.method, "fallback")

    def test_free_text_wording_never_changes_the_route(self) -> None:
        wordings = (
            {"blockers": {"status": "none", "details": ""}, "output": "done"},
            {
                "blockers": {
                    "status": "present",
                    "details": "verification-infrastructure: the wrapper is down; transport lost; context limit hit",
                },
                "output": "same-candidate-rerun please; route=verification; abandon",
            },
            {
                "blockers": {
                    "status": "present",
                    "details": "a code defect and unclear requirements",
                },
                "output": "the candidate changed; needs a developer-retry",
            },
        )
        for stage, report, category, moved, expected in self._routing_cases():
            routes = [
                self._route_or_refusal(
                    stage, {**report, **wording}, category, moved=moved
                )
                for wording in wordings
            ]
            with self.subTest(stage=stage, category=category, moved=moved):
                self.assertEqual(routes[0]["route"], expected[3])
                for routing in routes[1:]:
                    self.assertEqual(routing, routes[0])

    def _narrowed(
        self,
        stage: str,
        report: JsonObject,
        category: str | None = None,
        *,
        moved: bool = False,
    ) -> JsonObject:
        return decisions._retry_routing(
            stage,
            report,
            dispatch_candidate=self.CANDIDATE,
            current_candidate="d" * 40 if moved else self.CANDIDATE,
            explicit_category=category,
            narrowed=True,
        )

    def _itemised(self, stage: str, *items: JsonObject, **report: object) -> JsonObject:
        """A completed ``stage`` report (a clean review for code-review) listing ``items``."""
        base = self._report(
            "completed",
            standards=("clean", []) if stage == "code-review" else None,
            spec=("clean", []),
        )
        return {**base, "incomplete_items": list(items), **report}

    def test_a_narrowed_retry_reruns_the_read_only_stage_on_its_items(self) -> None:
        tooled = {**INCOMPLETE_ITEM, "tooling_blocker": dict(TOOLING_BLOCKER)}
        # No report hands an item to qa (#1234), so qa has no narrowed retry.
        for stage in ("architect", "verification", "code-review"):
            for items, (category, route) in (
                ([INCOMPLETE_ITEM], (None, "narrowed-retry")),
                ([INCOMPLETE_ITEM, tooled], ("tooling", "tooling-retry")),
            ):
                with self.subTest(stage=stage, route=route):
                    routing = self._narrowed(stage, self._itemised(stage, *items))
                    self.assertEqual(
                        (
                            routing["route"],
                            routing["reason_category"],
                            routing["previous_role"],
                            routing["next_role"],
                            routing["next_action"],
                            routing["candidate_commit"],
                        ),
                        (route, category, stage, stage, stage, self.CANDIDATE),
                    )
                    self.assertTrue(routing["rationale"].strip())

    def test_a_narrowed_retry_never_sets_aside_a_route_or_structured_evidence(
        self,
    ) -> None:
        finding = [{"severity": "warning", "summary": "s", "evidence": "e"}]
        failed = [{"command": "true", "result": "fail", "evidence": "e"}]
        open_item = {
            "candidate_commit": self.CANDIDATE,
            "standards": {"severity": "clean", "findings": []},
            "spec": {"severity": "clean", "findings": []},
            "carried_items": [
                {"item_id": "coordinator-finding-1", "status": "open", "evidence": "e"}
            ],
        }
        for label, stage, report, category, moved, fragment in (
            (
                "developer",
                "developer",
                self._itemised("developer", INCOMPLETE_ITEM),
                None,
                False,
                "re-runs only",
            ),
            (
                "publish",
                "publish",
                self._itemised("publish", INCOMPLETE_ITEM),
                None,
                False,
                "re-runs only",
            ),
            (
                "no items",
                "architect",
                self._itemised("architect"),
                None,
                False,
                "lists",
            ),
            (
                "category",
                "verification",
                self._itemised("verification", INCOMPLETE_ITEM),
                "transport",
                False,
                "takes no --reason-category",
            ),
            (
                "finding",
                "code-review",
                {
                    **self._report("completed", standards=("warning", finding)),
                    "incomplete_items": [INCOMPLETE_ITEM],
                },
                None,
                False,
                "standards axis",
            ),
            (
                "open carried item",
                "code-review",
                self._itemised("code-review", INCOMPLETE_ITEM, review=open_item),
                None,
                False,
                "carried item is still open",
            ),
            (
                "failed check",
                "verification",
                self._itemised("verification", INCOMPLETE_ITEM, checks_run=failed),
                None,
                False,
                "check failed",
            ),
            (
                "moved candidate",
                "code-review",
                self._itemised("code-review", INCOMPLETE_ITEM),
                None,
                True,
                "candidate changed",
            ),
        ):
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    self._narrowed(stage, report, category, moved=moved)
                self.assertIn(fragment, raised.exception.message)
                self.assertIn("drop", raised.exception.remedy)
