"""Coordinator risk assessment, escalation, and scope enforcement tests."""

from __future__ import annotations
import json
from unittest import mock
from harness.orchestration import (
    contract,
    coordinator,
    qa_lane,
)
from harness.orchestration.core.utils import JsonObject
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorRiskScopeTests(CoordinatorRetryRoutingBase):
    def test_none_alias_in_risks_or_blockers_is_rejected_before_recording(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("none-marker")
        before = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file()
        }

        for field in ("risks", "blockers"):
            for marker in (
                "нет",
                {"status": "absent", "details": ""},
                {"status": "present", "details": ""},
            ):
                with self.subTest(field=field, marker=marker):
                    report = self._developer_report(
                        brief, candidate, changed, **{field: marker}
                    )
                    with self.assertRaises(coordinator.CoordinatorError) as caught:
                        self._submit(brief["dispatch_id"], report)

                    self.assertIn(field, caught.exception.message)
                    self.assertIn("none", caught.exception.remedy)
                    self.assertIn("output", caught.exception.remedy)
                    self.assertEqual(
                        before,
                        {
                            path: path.read_bytes()
                            for path in self._records().rglob("*")
                            if path.is_file()
                        },
                    )
        # Russian prose stays valid: only the empty marker is a service literal.
        report = self._developer_report(
            brief,
            candidate,
            changed,
            blockers={
                "status": "present",
                "details": "Нет доступа к сети для проверки",
            },
        )
        self.assertEqual(
            self._submit(brief["dispatch_id"], report)["state"], "reported"
        )

    def test_milestone_report_with_risk_trigger_waits_for_decision(self) -> None:
        self._patch_config(approval_policy="milestone")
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

        result = self._submit(
            developer_id,
            self._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )

        self.assertNotIn("auto_accepted", result)
        stored = self._batch_record(batch["batch_id"])
        self.assertNotIn("decision", stored["dispatches"][-1])
        self.assertEqual(stored["state"], "awaiting-approval")

    def test_low_risk_clean_report_is_accepted_and_routes_to_developer(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                blockers={"status": "none", "details": ""},
            ),
        )

        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["dispatches"][0]["decision"]["decision"], "accept")
        self.assertEqual(stored["next_action"], "developer")
        self.assertEqual(
            stored["coordinator_decisions"][-1]["note"],
            "Auto-accepted due to low_risk policy and clean report",
        )
        self.assertEqual(
            stored["coordinator_decisions"][-1]["approved_by"], "policy:low_risk"
        )
        self.assertEqual(len(stored["dispatches"]), 2)
        self.assertEqual(stored["dispatches"][-1]["role"], "developer")
        self.assertEqual(stored["dispatches"][-1]["state"], "approved")

    def test_low_risk_report_disclosing_risk_waits_for_decision(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        result = self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                risks={"status": "present", "details": "Known alias limitation"},
            ),
        )

        self.assertNotIn("auto_accepted", result)
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["state"], "awaiting-approval")
        self.assertEqual(len(stored["dispatches"]), 1)
        self.assertNotIn("decision", stored["dispatches"][0])

    def test_milestone_report_disclosing_risk_waits_for_decision(self) -> None:
        self._patch_config(approval_policy="milestone")
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        result = self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "architect",
                risks={"status": "present", "details": "Known alias limitation"},
            ),
        )

        self.assertNotIn("auto_accepted", result)
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["state"], "awaiting-approval")
        self.assertNotIn("decision", stored["dispatches"][0])

    def test_low_risk_developer_report_registers_risk_before_next_role(self) -> None:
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
            developer_id,
            self._developer_report(developer, candidate, changed),
        )

        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["dispatches"][1]["decision"]["decision"], "accept")
        self.assertEqual(len(stored["risk_assessments"]), 1)
        self.assertIn(stored["next_action"], {"code-review", "qa"})

    def test_low_risk_candidate_without_triggers_prepares_qa(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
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

    def test_low_risk_report_outside_the_low_risk_zones_waits_for_decision(
        self,
    ) -> None:
        self._patch_config(approval_policy="low_risk")
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])

        result = self._submit(
            brief["dispatch_id"], self._base_report(brief, "architect")
        )

        self.assertNotIn("auto_accepted", result)
        self.assertNotIn(
            "decision", self._batch_record(batch["batch_id"])["dispatches"][0]
        )

    def test_blocked_specialist_resumes_at_its_pinned_sha_and_cannot_report_outside_scope(
        self,
    ) -> None:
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
        role = "messaging-integration"
        code, out, err = self._batch_create_cli(
            "--writer-role", role, allowed_path="services/messages/**"
        )
        self.assertEqual(code, 0, err)
        self.batch_id = batch_id = json.loads(out)["batch_id"]
        coordinator.approve_batch(self._args(batch=batch_id, **self._approval()))
        self._accepted_architect(batch_id)
        initial = self._dispatch(batch_id, role)["brief"]
        self._start(initial["dispatch_id"])
        snapshot = _git(self.worktree, "rev-parse", "HEAD")
        self._submit(
            initial["dispatch_id"],
            self._base_report(
                initial,
                role,
                commit_sha=snapshot,
                outcome="blocked",
                blockers={"status": "present", "details": "worker transport failed"},
            ),
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "planned writer messaging-integration"
        ):
            self._decide(batch_id, "retry", retry_role="developer")
        self._decide(batch_id, "retry", reason_category="transport")

        code, out, err = self._coordinator_cli(
            "recovery", "resume", "--batch", batch_id
        )
        self.assertEqual(code, 0, err)
        self.assertIn(f"--role {role}", json.loads(out)["next"]["command"])
        retry = self._dispatch(batch_id, role)["brief"]
        self.assertEqual(retry["snapshot_commit"], snapshot)
        self.assertEqual(retry["write_paths"], ["services/messages/**"])
        self._start(retry["dispatch_id"])
        outside, _ = self._developer_commit("outside")
        with self.assertRaisesRegex(coordinator.CoordinatorError, "approved scope"):
            self._submit(
                retry["dispatch_id"],
                self._base_report(
                    retry,
                    role,
                    commit_sha=outside,
                    changed_files=["services/outside.py"],
                ),
            )

    def test_a_batch_on_a_branch_with_earlier_commits_shows_no_scope_warning(
        self,
    ) -> None:
        """The decision packet of a developer report that lists only its own file has no scope
        warning, and the diff hint of a review packet starts where the batch started (issue #686)."""
        batch_id, candidate, _ = self._rerun_batch_candidate()

        packet = coordinator.decision_packet(self._args(batch=batch_id, dispatch=None))

        self.assertEqual(packet["scope_warnings"], [])
        self._decide(batch_id, "accept")
        self._assess(batch_id, candidate, ["services/new.py"])
        brief = self._dispatch(batch_id, "code-review", candidate=candidate)["brief"]
        review = coordinator.decision_packet(
            self._args(batch=batch_id, dispatch=brief["dispatch_id"])
        )
        self.assertEqual(
            review["diff"],
            f"git diff {self._batch_record(batch_id)['branch_start_commit']}..{candidate}",
        )

    def test_the_risk_assessment_of_a_batch_on_a_branch_with_earlier_commits_counts_only_its_own_diff(
        self,
    ) -> None:
        batch_id, candidate, changed = self._rerun_batch_candidate()
        self._decide(batch_id, "accept")
        record = self._batch_record(batch_id)

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "changed_files must exactly match"
        ):
            self._assess_with(
                batch_id, candidate, ["services/new.py", "services/old.py"]
            )
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._assess_with(
                batch_id, candidate, changed, record["integration_base_commit"]
            )
        assessed = self._assess_with(
            batch_id, candidate, changed, record["branch_start_commit"]
        )

        self.assertEqual(
            refused.exception.remedy,
            f"omit --base-commit, or pass the batch base commit {record['branch_start_commit']}",
        )
        self.assertEqual(
            (
                assessed["changed_files"],
                assessed["review_scope"],
                assessed["base_commit"],
            ),
            (changed, changed, record["branch_start_commit"]),
        )
        # Only the earlier commit's message carries this trigger.
        self.assertNotIn("transactions", assessed["matched_triggers"])

    def test_developer_retry_still_refuses_a_candidate_without_risk_assessment(
        self,
    ) -> None:
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)

        def assert_refused(candidate: str) -> None:
            before = self._batch_record(batch_id)
            written = {
                kind: sorted(path.name for path in (self._records() / kind).iterdir())
                for kind in ("dispatches", "dispatch-status")
            }
            with self.assertRaises(coordinator.CoordinatorError) as caught:
                self._dispatch(batch_id, "developer", candidate=candidate)
            self.assertEqual(
                caught.exception.message,
                "dispatch candidate is not linked to its immutable risk assessment",
            )
            self.assertIn(
                f"risk assess --batch {batch_id} --candidate-commit {candidate}",
                caught.exception.remedy,
            )
            after = self._batch_record(batch_id)
            self.assertEqual(after["dispatches"], before["dispatches"])
            self.assertEqual(after["state"], "awaiting-approval")
            self.assertEqual(
                {
                    kind: sorted(
                        path.name for path in (self._records() / kind).iterdir()
                    )
                    for kind in written
                },
                written,
            )

        _, (candidate,), changed = self._retried_developer_candidate(batch_id, "x")
        with self.subTest("a developer retry pinned without its risk assessment"):
            assert_refused(candidate)

        self._assess(batch_id, candidate, changed)
        retry = self._dispatch(batch_id, "developer", candidate=candidate)["brief"]

        self.assertIsNotNone(retry["risk_assessment_id"])
        self._start(retry["dispatch_id"])

    def test_a_zone_free_batch_records_its_scope_and_no_zone(self) -> None:
        batch = self._create_batch()
        self.assertEqual(batch["allowed_paths"], ["**"])
        self.assertIsNone(batch["zone"])
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self.assertIsNone(brief["zone"])
        self.assertEqual(brief["write_paths"], [])

    def test_batches_with_overlapping_scope_run_in_parallel_worktrees(self) -> None:
        self._patch_config(concurrency_budget=2)
        first = self._create_batch()
        second = self._second_batch(
            "other", ticket="#245", allowed=["services/**", "docs/**"]
        )
        first_brief = self._dispatch(first["batch_id"], "architect")["brief"]
        second_brief = self._dispatch(second["batch_id"], "architect")["brief"]
        self.assertNotEqual(first_brief["worktree"], second_brief["worktree"])
        self.assertNotEqual(first_brief["branch"], second_brief["branch"])
        self.assertEqual(self._batch_record(first["batch_id"])["zone"], None)
        self.assertEqual(self._batch_record(second["batch_id"])["zone"], None)

    def test_a_writer_brief_pins_the_batch_scope(self) -> None:
        self._patch_config(concurrency_budget=2)
        first = self._create_batch()
        second = self._second_batch("narrow", ticket="#245", allowed=["services/**"])
        self._accepted_architect(second["batch_id"])
        brief = self._dispatch(second["batch_id"], "developer")["brief"]
        self.assertEqual(brief["write_paths"], ["services/**"])
        self.assertEqual(
            {path for step in brief["commit_plan"] for path in step["expected_paths"]},
            {"services/**"},
        )
        self.assertEqual(first["allowed_paths"], ["**"])

    def test_a_batch_planned_before_scopes_existed_stays_valid(self) -> None:
        self._patch_config(concurrency_budget=2)
        legacy = self._legacy_twin(self._create_batch())
        brief = self._dispatch(legacy["batch_id"], "architect")["brief"]
        self.assertEqual(brief["zone"], "repository")
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))
        self._decide(legacy["batch_id"], "accept")
        developer = self._dispatch(legacy["batch_id"], "developer")["brief"]
        self.assertEqual(developer["write_paths"], ["**"])
        self.assertNotIn("allowed_paths", self._batch_record(legacy["batch_id"]))

    def test_a_legacy_zone_batch_keeps_its_low_risk_authority_by_zone(self) -> None:
        legacy = self._legacy_twin(self._create_batch())
        zones = {"repository": {"paths": ["**"]}}
        for extra, expected in (
            ({"low_risk_zones": ["repository"]}, True),
            ({"low_risk_paths": ["**"]}, False),
            ({}, False),
        ):
            with self.subTest(extra=extra):
                self.assertIs(
                    contract.low_risk_eligible(
                        {"backend_zones": zones, **extra}, legacy
                    ),
                    expected,
                )

    @file_ledger_source
    def test_a_scope_added_to_only_one_record_is_refused(self) -> None:
        batch = self._create_batch()
        path = self._records() / "plans" / f"{batch['batch_id']}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        del record["allowed_paths"]
        path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._dispatch(batch["batch_id"], "architect")
        self.assertEqual(caught.exception.message, "batch record is incomplete")

    def test_risk_assessment_for_a_completion_is_refused_once_the_batch_moved_on(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(developer, candidate, changed),
        )
        self._decide(batch["batch_id"], "accept")
        before = self._ledger_files()

        def assess(expected: str) -> JsonObject:
            return coordinator.assess_risk(
                self._args(
                    batch=batch["batch_id"],
                    candidate_commit=candidate,
                    base_commit=None,
                    changed_file=changed,
                    developer_trigger=[],
                    _expected_next_action=expected,
                )
            )

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "no longer awaits the risk assessment"
        ):
            assess("code-review")
        self.assertEqual(self._ledger_files(), before)
        assess("risk-assessment")
        self.assertEqual(
            len(self._batch_record(batch["batch_id"])["risk_assessments"]), 1
        )

    def test_low_risk_report_with_a_not_covered_item_waits_for_a_manual_decision(
        self,
    ) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        brief = self._auto_developer(["one", "two", "three"])

        result = self._submit(brief["dispatch_id"], self._not_covered_report(brief))

        self.assertNotIn("auto_accepted", result)
        self.assertNotIn(
            "decision", self._batch_record(self.batch_id)["dispatches"][-1]
        )

    def test_out_of_scope_developer_report_is_recorded_and_shown_as_a_scope_warning(
        self,
    ) -> None:
        brief = self._manual_developer(["one"], ["services/a.py"])
        report, _ = self._out_of_scope_report(brief)

        submitted = self._submit(brief["dispatch_id"], report)

        self.assertEqual(submitted["state"], "reported")
        packet = coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=None)
        )
        self.assertEqual(packet["scope_warnings"], ["services/b.py"])

    def test_in_scope_developer_report_has_no_scope_warning(self) -> None:
        brief = self._manual_developer(["one"], ["services/**"])
        report, _ = self._out_of_scope_report(brief)
        self._submit(brief["dispatch_id"], report)

        packet = coordinator.decision_packet(
            self._args(batch=self.batch_id, dispatch=None)
        )
        decided = self._decide(self.batch_id, "accept")

        self.assertEqual(packet["scope_warnings"], [])
        self.assertNotIn("scope_warnings", decided["coordinator_decisions"][-1])

    def test_out_of_scope_report_refuses_accept_and_takes_override_with_a_note(
        self,
    ) -> None:
        brief = self._manual_developer(["one"], ["services/a.py"])
        report, candidate = self._out_of_scope_report(brief)
        self._submit(brief["dispatch_id"], report)

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            r"outside the approved scope \['services/b.py'\]",
        ) as caught:
            self._decide(self.batch_id, "accept")
        self.assertIn("override-warning", caught.exception.remedy)
        for note in (None, "none", " "):
            with self.subTest(note=note):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "requires a recorded note"
                ):
                    self._override(note)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "requires approved-by"
        ):
            coordinator.decide_batch(
                self._args(
                    batch=self.batch_id,
                    decision="override-warning",
                    note="b.py is the shared helper",
                    approved_by=None,
                    approved_at=None,
                )
            )

        decided = self._override("b.py is the shared helper")

        decision = decided["coordinator_decisions"][-1]
        self.assertEqual(decision["decision"], "override-warning")
        self.assertEqual(decision["scope_warnings"], ["services/b.py"])
        self.assertEqual(decided["next_action"], "risk-assessment")
        [record] = decided["carried_items"]
        self.assertEqual(record["files"], ["services/b.py"])
        self._assess(self.batch_id, candidate, ["services/b.py"])
        review = self._dispatch(self.batch_id, "code-review", candidate=candidate)
        [item] = review["brief"]["carried_items"]["coordinator-finding"]
        self.assertEqual(item["files"], ["services/b.py"])

    def test_architect_plan_outside_allowed_paths_is_accepted_with_a_scope_warning(
        self,
    ) -> None:
        entries = [self._plan_entry("first", [1, 2]), self._plan_entry("second", [3])]

        packet, decided = self._architect_accept_with_plan(["docs/**"], entries)

        self.assertEqual(packet["scope_warnings"], ["services/**"])
        self.assertEqual(
            decided["coordinator_decisions"][-1]["scope_warnings"], ["services/**"]
        )
        self.assertEqual(decided["commit_plan"], entries)

    def test_architect_plan_inside_allowed_paths_has_no_scope_warning(self) -> None:
        entries = [self._plan_entry("first", [1, 2]), self._plan_entry("second", [3])]

        packet, decided = self._architect_accept_with_plan(["services/**"], entries)

        self.assertEqual(packet["scope_warnings"], [])
        self.assertNotIn("scope_warnings", decided["coordinator_decisions"][-1])

    def test_a_commit_plan_outside_the_scope_stops_on_its_gate(self) -> None:
        """integrity-failure: the architect plan fails the deterministic commit-plan gate."""
        self._auto_batch(allowed_path=["services/**"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "a wide plan"},
            ),
        )
        plan = self._plan_file(
            [{**self._plan_entry("first", [1]), "expected_paths": ["docs/**"]}]
        )

        result = self._auto_decide(commit_plan_file=plan)

        self._assert_stopped(result, "integrity-failure", "deterministic-gate-failed")
        self.assertEqual(
            self._batch_record(self.batch_id)["auto_stop"]["evidence"][
                "paths_outside_scope"
            ],
            ["docs/**"],
        )
        coordinator.resume_stopped_batch(
            self._args(
                batch=self.batch_id,
                note="approve corrected bounded plan",
                **self._approval(),
            )
        )
        self._decide(self.batch_id, "accept")
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._auto_dispatch("developer")
        self.assertIn("--approved-by", refused.exception.remedy)
