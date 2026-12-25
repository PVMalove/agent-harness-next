"""The verification plan in dispatch briefs and approvals (ADR 0023, sections 2 and 6).

With `verification_plan_policy` frozen in the batch, `dispatch propose` builds a plan for a
developer-retry, a code-review and a QA brief, puts it into the brief and binds its digest to the
approval as `verification_plan_sha256`. A batch without the policy keeps the brief it always had.
Everything runs through the real coordinator, ledger and git repository; only the offline parser
bundle, which the suite does not install, is replaced by a regex parser.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import subprocess
import sys
import unittest
from unittest import mock

from harness.orchestration import (
    contract,
    coordinator,
    operational_guards,
    runtime_access,
    verification_plan,
)
from harness.orchestration.core.utils import JsonObject
from harness.repo_map import change_impact
from tests.orchestration import test_coordinator as coordinator_tests
from tests.orchestration.legacy_state import file_ledger_source, runs_on_file_ledger
from tests.repo_map.test_change_impact import RegexBackend

POLICY: JsonObject = {
    "max_related_tests": 5,
    "stages": [
        {
            "stage_id": "lint",
            "kind": "lint",
            "argv": ["make", "lint"],
            "timeout_seconds": 600,
        },
        {
            "stage_id": "tests",
            "kind": "pytest",
            "argv": ["python", "-m", "pytest", "-q"],
            "timeout_seconds": 1800,
        },
    ],
}
OTHER_POLICY: JsonObject = {
    "max_related_tests": 9,
    "stages": [
        {
            "stage_id": "everything",
            "kind": "pytest",
            "argv": ["make", "verify"],
            "timeout_seconds": 60,
        }
    ],
}


def _stage(plan: JsonObject, stage_id: str) -> JsonObject:
    return next(item for item in plan["stages"] if item["stage_id"] == stage_id)


class PlanFixture(unittest.TestCase):
    """A coordinator fixture with a related test and a regex parser in place of the bundle."""

    def setUp(self) -> None:
        self.fx = coordinator_tests.CoordinatorRetryRoutingTests()
        # A subclass or test that reaches publish asks for a 1.x ledger (ADR 0036, section 5).
        self.fx.file_ledger = runs_on_file_ledger(self)
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self._write_test()
        # The suite installs no parser bundle: a regex parser stands in for it.
        parser = mock.patch.object(
            change_impact,
            "BundleParserBackend",
            side_effect=lambda repo, _policy: RegexBackend(repo),
        )
        parser.start()
        self.addCleanup(parser.stop)

    def _write_test(self) -> None:
        tests = self.fx.repo / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "test_x.py").write_text(
            "import services.x\n\n\ndef test_value():\n    assert services.x.VALUE\n",
            encoding="utf-8",
            newline="\n",
        )
        for arguments in (
            ("add", "-A"),
            ("commit", "-m", "test: related test"),
            ("push", "origin", "master"),
        ):
            subprocess.run(
                ["git", "-C", str(self.fx.repo), *arguments],
                check=True,
                capture_output=True,
            )

    def _configure(
        self,
        policy: JsonObject | None,
        repo_map_policy: JsonObject | None = None,
        developer: list[str] | None = None,
    ) -> None:
        config: JsonObject = {
            "provider_profiles": {},
            "assignment_plans": {},
            "concurrency_budget": 1,
            "verification_commands": ["make verify"],
            "developer_verification_commands": developer or ["make dev"],
            "review_verification_commands": ["make review"],
            "auto_retry_min_severity": "info",
        }
        if policy is not None:
            config["verification_plan_policy"] = policy
        if repo_map_policy is not None:
            config["repo_map_policy"] = repo_map_policy
        (self.fx.repo / ".harness" / "orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )

    integration_ref = "master"

    def _assessed_candidate(self) -> tuple[str, str]:
        fx = self.fx
        batch_id = fx._create_batch(integration_ref=self.integration_ref)["batch_id"]
        fx._accepted_architect(batch_id)
        first = fx._dispatch(batch_id, "developer")["brief"]
        fx._start(first["dispatch_id"])
        candidate, changed = fx._developer_commit("x")
        fx._submit(
            first["dispatch_id"], fx._developer_report(first, candidate, changed)
        )
        fx._decide(batch_id, "accept")
        fx._assess(batch_id, candidate, changed)
        return batch_id, candidate

    def _briefs(
        self,
        first_commit: str = "x",
        fix_commit: str = "y",
        expected_files: list[str] | None = None,
    ) -> JsonObject:
        """First developer, review (with a finding), developer-retry, then QA briefs."""
        fx = self.fx
        batch_id = fx._create_batch(
            integration_ref=self.integration_ref, expected_files=expected_files
        )["batch_id"]
        fx._accepted_architect(batch_id)
        first = fx._dispatch(batch_id, "developer")["brief"]
        fx._start(first["dispatch_id"])
        candidate, changed = fx._developer_commit(first_commit)
        fx._submit(
            first["dispatch_id"], fx._developer_report(first, candidate, changed)
        )
        fx._decide(batch_id, "accept")
        fx._assess(batch_id, candidate, changed)
        finding = [
            {"severity": "warning", "summary": "off-by-one", "evidence": "x.py:1"}
        ]
        review = fx._reported_review(
            batch_id, candidate, standards=("warning", finding)
        )
        fx._decide(batch_id, "retry", reason_category="code")
        retry = fx._dispatch(batch_id, "developer")["brief"]
        fx._start(retry["dispatch_id"])
        fixed, fixed_files = fx._developer_commit(fix_commit)
        fx._submit(
            retry["dispatch_id"], fx._developer_report(retry, fixed, fixed_files)
        )
        fx._decide(batch_id, "accept")
        fx._assess(batch_id, fixed, fixed_files)
        clean = fx._reported_review(batch_id, fixed)
        fx._decide(batch_id, "accept")
        qa = fx._dispatch(batch_id, "qa", candidate=fixed)["brief"]
        return {
            "batch_id": batch_id,
            "first": first,
            "review": review,
            "retry": retry,
            "clean_review": clean,
            "qa": qa,
        }

    def _cli(self, *argv: str) -> tuple[int, str, str]:
        fx = self.fx
        out, err = io.StringIO(), io.StringIO()
        command = [
            "coordinator.py",
            "--repo",
            str(fx.repo),
            "--state-dir",
            str(fx.state_dir),
            *argv,
        ]
        with (
            mock.patch.object(sys, "argv", command),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = coordinator.main()
        return code, out.getvalue(), err.getvalue()

    def _propose_cli(
        self, batch_id: str, role: str, candidate: str
    ) -> tuple[int, str, str]:
        return self._cli(
            "dispatch", "propose", "--batch", batch_id, "--role", role,
            "--candidate-commit", candidate, "--runtime", "claude",
            "--model", "sonnet", "--effort", "high",
        )  # fmt: skip

    def _create_cli(
        self, batch_id: str, role: str, candidate: str
    ) -> tuple[int, str, str]:
        return self._cli(
            "dispatch", "create", "--batch", batch_id, "--role", role,
            "--candidate-commit", candidate, "--runtime", "claude",
            "--model", "sonnet", "--effort", "high",
            "--approved-by", "Malove", "--approved-at", self.fx.APPROVED_AT,
            "--transition-digest", "0" * 64,
        )  # fmt: skip


class VerificationPlanDispatchTests(PlanFixture):
    def test_the_developer_retry_review_and_qa_briefs_carry_a_plan(self) -> None:
        self._configure(POLICY)

        briefs = self._briefs()

        retry, review, qa = briefs["retry"], briefs["clean_review"], briefs["qa"]
        self.assertEqual(retry["verification_plan"]["role"], "developer")
        self.assertEqual(
            retry["verification_plan"]["candidate_sha"], retry["snapshot_commit"]
        )
        self.assertEqual(
            _stage(retry["verification_plan"], "tests")["selection"], "focused"
        )
        self.assertEqual(
            _stage(retry["verification_plan"], "tests")["nodeids"], ["tests/test_x.py"]
        )
        self.assertEqual(review["verification_plan"]["role"], "code-review")
        self.assertEqual(
            review["verification_plan"]["candidate_sha"], review["candidate_commit"]
        )
        self.assertEqual(
            _stage(review["verification_plan"], "tests")["selection"], "focused"
        )
        self.assertEqual(qa["verification_plan"]["role"], "qa")
        self.assertEqual(_stage(qa["verification_plan"], "tests")["selection"], "full")

    def test_the_plan_digest_is_bound_to_the_approval(self) -> None:
        self._configure(POLICY)

        briefs = self._briefs()

        for name in ("retry", "clean_review", "qa"):
            with self.subTest(brief=name):
                brief = briefs[name]
                self.assertEqual(
                    brief["transition"]["verification_plan_sha256"],
                    verification_plan.plan_sha256(brief["verification_plan"]),
                )
                self.assertEqual(
                    brief["coordinator_approval"]["transition_digest"],
                    brief["transition_digest"],
                )

    def test_the_commands_the_role_reports_stay_the_brief_commands(self) -> None:
        self._configure(POLICY)

        briefs = self._briefs()

        self.assertEqual(
            briefs["clean_review"]["verification_commands"], ["make review"]
        )
        self.assertEqual(briefs["qa"]["verification_commands"], ["make verify"])

    def test_the_first_developer_brief_has_no_diff_and_no_plan(self) -> None:
        self._configure(POLICY)

        briefs = self._briefs()

        self.assertNotIn("verification_plan", briefs["first"])
        self.assertNotIn("verification_plan_sha256", briefs["first"]["transition"])

    def test_a_batch_without_the_policy_keeps_its_briefs_unchanged(self) -> None:
        self._configure(None)

        briefs = self._briefs()

        for name in ("first", "retry", "clean_review", "qa"):
            with self.subTest(brief=name):
                self.assertNotIn("verification_plan", briefs[name])
                self.assertNotIn("verification_plan_sha256", briefs[name]["transition"])

    def test_a_proposal_shows_the_plan_its_digest_binds(self) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()

        proposal = self.fx._propose(batch_id, "code-review", candidate=candidate)

        plan = proposal["verification_plan"]
        self.assertEqual(plan["candidate_sha"], candidate)
        self.assertEqual(
            proposal["transition"]["verification_plan_sha256"],
            verification_plan.plan_sha256(plan),
        )

    def test_a_proposal_without_the_policy_has_no_plan(self) -> None:
        self._configure(None)
        batch_id, candidate = self._assessed_candidate()

        proposal = self.fx._propose(batch_id, "code-review", candidate=candidate)

        self.assertNotIn("verification_plan", proposal)
        self.assertNotIn("verification_plan_sha256", proposal["transition"])

    def test_a_config_edit_after_batch_create_does_not_change_the_plan(self) -> None:
        self._configure(POLICY)
        fx = self.fx
        batch_id, candidate = self._assessed_candidate()
        self._configure(OTHER_POLICY)

        review = fx._reported_review(batch_id, candidate)

        self.assertEqual(
            [stage["stage_id"] for stage in review["verification_plan"]["stages"]],
            ["lint", "tests"],
        )
        self.assertEqual(review["verification_plan"]["max_related_tests"], 5)

    def test_a_repo_map_policy_edit_after_batch_create_does_not_change_the_plan(
        self,
    ) -> None:
        # The Repo Map policy shapes the import graph, so it is frozen with the plan policy.
        self._configure(POLICY, repo_map_policy={"deny_paths": ["tests/*"]})
        fx = self.fx
        batch_id, candidate = self._assessed_candidate()
        self._configure(POLICY)

        review = fx._reported_review(batch_id, candidate)

        self.assertEqual(review["verification_plan"]["impact"]["related_tests"], [])

    def test_a_docker_proposal_pins_the_images_in_the_plan_fingerprint(self) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()
        plain = self.fx._propose(batch_id, "code-review", candidate=candidate)
        images = {"worker": "sha256:" + "a" * 64, "proxy": None}

        with mock.patch.object(runtime_access, "pin_images", return_value=images):
            pinned = self.fx._propose(batch_id, "code-review", candidate=candidate)

        self.assertEqual(pinned["runtime_images"], images)
        for name in ("lint", "tests"):
            self.assertNotEqual(
                _stage(pinned["verification_plan"], name)["environment_fingerprint"],
                _stage(plain["verification_plan"], name)["environment_fingerprint"],
            )

    def test_a_tampered_plan_no_longer_matches_its_approval(self) -> None:
        self._configure(POLICY)
        briefs = self._briefs()
        brief = briefs["clean_review"]
        batch_id = briefs["batch_id"]

        operational_guards.validate_binding(brief, batch_id)
        tampered = copy.deepcopy(brief)
        _stage(tampered["verification_plan"], "tests")["selection"] = "failed-only"

        with self.assertRaises(operational_guards.GuardError) as refused:
            operational_guards.validate_binding(tampered, batch_id)
        self.assertIn("verification plan", refused.exception.message)

    def test_a_brief_whose_plan_is_missing_from_the_transition_is_refused(self) -> None:
        self._configure(POLICY)
        briefs = self._briefs()
        brief = copy.deepcopy(briefs["qa"])
        del brief["transition"]["verification_plan_sha256"]
        brief["transition_digest"] = operational_guards.transition_digest(
            brief["transition"]
        )
        brief["coordinator_approval"]["transition_digest"] = brief["transition_digest"]

        with self.assertRaises(operational_guards.GuardError):
            operational_guards.validate_binding(brief, briefs["batch_id"])


class TicketDiffFixture(PlanFixture):
    """A batch whose integration target is ``integration/*`` (ADR 0023, section 7)."""

    integration_ref = "integration/it"

    def setUp(self) -> None:
        super().setUp()
        self._publish_integration_ref()

    def _publish_integration_ref(self) -> None:
        subprocess.run(
            [
                "git", "-C", str(self.fx.repo), "push", "origin",
                "master:refs/heads/integration/it",
            ],
            check=True,
            capture_output=True,
        )  # fmt: skip

    def _on(self, **changes: object) -> JsonObject:
        return {**POLICY, "ticket_diff_selection": True, **changes}

    def _assessed_candidate_with_test(self) -> tuple[str, str]:
        fx = self.fx
        batch_id = fx._create_batch(integration_ref=self.integration_ref)["batch_id"]
        fx._accepted_architect(batch_id)
        first = fx._dispatch(batch_id, "developer")["brief"]
        fx._start(first["dispatch_id"])
        candidate, changed = fx._developer_commit("test_y")
        fx._submit(
            first["dispatch_id"], fx._developer_report(first, candidate, changed)
        )
        fx._decide(batch_id, "accept")
        fx._assess(batch_id, candidate, changed)
        return batch_id, candidate


class TicketDiffDispatchTests(TicketDiffFixture):
    """Briefs of a batch on an ``integration/*`` target."""

    def test_the_retry_review_and_qa_plans_select_the_tests_of_the_diff(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        for name in ("retry", "clean_review", "qa"):
            with self.subTest(brief=name):
                plan = briefs[name]["verification_plan"]
                tests = _stage(plan, "tests")
                self.assertEqual(tests["selection"], "ticket-diff")
                self.assertEqual(tests["nodeids"], ["services/test_y.py"])
                self.assertEqual(_stage(plan, "lint")["selection"], "full")
                self.assertEqual(
                    plan["ticket_diff"]["python_tests"], ["services/test_y.py"]
                )

    def test_the_brief_commands_are_derived_from_the_plan(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        derived = ["make lint", "python -m pytest -q services/test_y.py"]
        for name in ("retry", "clean_review", "qa"):
            with self.subTest(brief=name):
                self.assertEqual(briefs[name]["verification_commands"], derived)
                self.assertEqual(
                    briefs[name]["transition"]["verification_commands"], derived
                )
        # The first developer's expected file services/x.py holds no test (issue #1292).
        self.assertEqual(briefs["first"]["verification_commands"], ["make lint"])

    def test_the_first_developer_plan_selects_the_tests_of_its_expected_files(
        self,
    ) -> None:
        """Issue #1617: expected_files must not add speculative tests to the first developer's
        plan or verification_commands; only static policy stages and committed base..snapshot tests
        apply, while diff_source keeps the recorded expected_files."""
        self._configure(self._on())

        briefs = self._briefs(
            "test_y", "z", expected_files=["services/test_y.py", "services/x.py"]
        )

        first = briefs["first"]
        plan = first["verification_plan"]
        self.assertEqual(plan["role"], "developer")
        self.assertEqual(
            plan["diff_source"],
            {
                "kind": "expected_files",
                "expected_files": ["services/test_y.py", "services/x.py"],
            },
        )
        self.assertEqual(_stage(plan, "tests")["selection"], "ticket-diff")
        self.assertEqual(_stage(plan, "tests")["nodeids"], [])
        self.assertEqual(
            plan["not_run_stages"],
            [{"stage_id": "tests", "reason": "no-tests-in-diff"}],
        )
        derived = ["make lint"]
        self.assertEqual(first["verification_commands"], derived)
        self.assertEqual(first["transition"]["verification_commands"], derived)
        self.assertEqual(
            first["transition"]["verification_plan_sha256"],
            verification_plan.plan_sha256(plan),
        )

    def test_first_developer_succeeds_when_expected_files_differ_from_actual_diff(
        self,
    ) -> None:
        """Issue #1617: a guessed test in expected_files that never appears in the actual diff
        does not enter brief.verification_commands, so the first developer reports pass and
        code-review/qa select the actual test from base..candidate."""
        self._configure(self._on())

        briefs = self._briefs(
            "test_actual",
            "z",
            expected_files=["services/test_guessed.py", "services/x.py"],
        )

        first = briefs["first"]
        self.assertEqual(first["verification_commands"], ["make lint"])
        self.assertEqual(_stage(first["verification_plan"], "tests")["nodeids"], [])
        self.assertEqual(
            first["verification_plan"]["not_run_stages"],
            [{"stage_id": "tests", "reason": "no-tests-in-diff"}],
        )
        for name in ("clean_review", "qa"):
            with self.subTest(brief=name):
                self.assertEqual(
                    _stage(briefs[name]["verification_plan"], "tests")["nodeids"],
                    ["services/test_actual.py"],
                )
                self.assertEqual(
                    briefs[name]["verification_commands"],
                    ["make lint", "python -m pytest -q services/test_actual.py"],
                )

    def test_first_developer_plan_keeps_committed_tests_but_skips_expected_files(
        self,
    ) -> None:
        """Issue #1617: when base != snapshot, committed tests in base..snapshot remain in the
        first developer's plan, while speculative tests from expected_files are ignored."""
        self._configure(self._on())
        fx = self.fx
        batch_id = fx._create_batch(
            integration_ref=self.integration_ref,
            expected_files=["services/test_guessed.py", "services/x.py"],
        )["batch_id"]
        fx._accepted_architect(batch_id)
        candidate, _changed = fx._developer_commit("test_existing")

        plan = verification_plan.build_expected_plan(
            fx.repo,
            self._on(),
            base=fx._batch_record(batch_id)["base_commit"],
            snapshot=candidate,
            expected_files=["services/test_guessed.py", "services/x.py"],
        )

        self.assertEqual(
            _stage(plan, "tests")["nodeids"], ["services/test_existing.py"]
        )
        self.assertNotIn("not_run_stages", plan)
        self.assertEqual(
            plan["diff_source"],
            {
                "kind": "expected_files",
                "expected_files": ["services/test_guessed.py", "services/x.py"],
            },
        )

    def test_a_first_developer_of_skill_files_runs_no_pytest_and_says_why(
        self,
    ) -> None:
        """Issue #1292: a ticket that changes only skill Markdown runs lint, not the suite."""
        suite = (
            ".harness/.venv/bin/python -m pytest -q tests/orchestration tests/memory"
        )
        self._configure(self._on(), developer=["make lint", suite])

        briefs = self._briefs(
            expected_files=["skills/first-party/engineering/x/SKILL.md"]
        )

        first = briefs["first"]
        self.assertEqual(first["verification_commands"], ["make lint"])
        self.assertNotIn(suite, first["verification_commands"])
        self.assertEqual(
            first["verification_plan"]["not_run_stages"],
            [{"stage_id": "tests", "reason": "no-tests-in-diff"}],
        )

    def test_a_review_of_a_diff_without_tests_says_why_no_pytest_runs(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("x", "z")

        for name in ("first", "retry", "clean_review", "qa"):
            with self.subTest(brief=name):
                self.assertEqual(
                    briefs[name]["verification_plan"]["not_run_stages"],
                    [{"stage_id": "tests", "reason": "no-tests-in-diff"}],
                )

    def test_a_mandatory_static_stage_stays_in_the_first_developer_brief(
        self,
    ) -> None:
        """Issue #1292: the diff selects only the tests; every static stage of the policy, such
        as a project's mandatory ``scripts/verify.py``, stays in the derived list."""
        verify: JsonObject = {
            "stage_id": "verify",
            "kind": "custom",
            "argv": ["python", "scripts/verify.py"],
            "timeout_seconds": 1800,
        }
        self._configure(self._on(stages=[*POLICY["stages"], verify]))

        briefs = self._briefs(
            expected_files=["skills/first-party/engineering/x/SKILL.md"]
        )

        self.assertEqual(
            briefs["first"]["verification_commands"],
            ["make lint", "python scripts/verify.py"],
        )

    def test_a_batch_without_the_policy_keeps_the_first_developer_commands(
        self,
    ) -> None:
        self._configure(None)

        briefs = self._briefs("test_y", "z", expected_files=["services/test_y.py"])

        self.assertNotIn("verification_plan", briefs["first"])
        self.assertEqual(briefs["first"]["verification_commands"], ["make dev"])

    def test_the_flag_off_keeps_the_first_developer_brief_unchanged(self) -> None:
        self._configure(self._on(ticket_diff_selection=False))

        briefs = self._briefs("test_y", "z", expected_files=["services/test_y.py"])

        self.assertNotIn("verification_plan", briefs["first"])
        self.assertNotIn("verification_plan_sha256", briefs["first"]["transition"])
        self.assertEqual(briefs["first"]["verification_commands"], ["make dev"])

    def test_a_default_branch_target_keeps_the_first_developer_brief_unchanged(
        self,
    ) -> None:
        self.integration_ref = "master"
        self._configure(self._on())

        briefs = self._briefs("test_y", "z", expected_files=["services/test_y.py"])

        self.assertNotIn("verification_plan", briefs["first"])
        self.assertEqual(briefs["first"]["verification_commands"], ["make dev"])

    def test_a_diff_without_tests_reports_only_the_static_commands(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("x", "z")

        for name in ("retry", "clean_review", "qa"):
            self.assertEqual(briefs[name]["verification_commands"], ["make lint"])

    def test_the_flag_off_keeps_the_role_commands(self) -> None:
        self._configure(self._on(ticket_diff_selection=False))

        briefs = self._briefs("test_y", "z")

        self.assertEqual(
            briefs["clean_review"]["verification_commands"], ["make review"]
        )
        self.assertEqual(briefs["qa"]["verification_commands"], ["make verify"])

    def test_the_plan_digest_is_bound_to_the_approval(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        qa = briefs["qa"]
        self.assertEqual(
            qa["transition"]["verification_plan_sha256"],
            verification_plan.plan_sha256(qa["verification_plan"]),
        )

    def test_a_diff_without_tests_selects_nothing_and_is_not_widened(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("x", "z")

        tests = _stage(briefs["qa"]["verification_plan"], "tests")
        self.assertEqual(tests["selection"], "ticket-diff")
        self.assertEqual(tests["nodeids"], [])
        self.assertEqual(tests["argv"], POLICY["stages"][1]["argv"])

    def test_the_flag_off_keeps_the_plans_of_a_batch_on_an_integration_target(
        self,
    ) -> None:
        self._configure(self._on(ticket_diff_selection=False))

        briefs = self._briefs("test_y", "z")

        review = briefs["clean_review"]["verification_plan"]
        qa = briefs["qa"]["verification_plan"]
        self.assertEqual(_stage(review, "tests")["selection"], "focused")
        self.assertEqual(_stage(qa, "tests")["selection"], "full")
        for name in ("retry", "clean_review", "qa"):
            self.assertNotIn("ticket_diff", briefs[name]["verification_plan"])

    def test_a_default_branch_target_keeps_the_full_qa_plan(self) -> None:
        self.integration_ref = "master"
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        qa = briefs["qa"]["verification_plan"]
        self.assertEqual(_stage(qa, "tests")["selection"], "full")
        self.assertNotIn("ticket_diff", qa)

    def test_a_config_edit_after_batch_create_does_not_switch_the_selection(
        self,
    ) -> None:
        self._configure(self._on())
        batch_id, candidate = self._assessed_candidate()
        self._configure(self._on(ticket_diff_selection=False))

        review = self.fx._reported_review(batch_id, candidate)

        self.assertEqual(
            _stage(review["verification_plan"], "tests")["selection"], "ticket-diff"
        )


class PublishUnderPreQaChecksTests(TicketDiffFixture):
    """Publish of a configured batch whose QA gate starts with pre-QA checks (#1270)."""

    def _qa_accepted_under_pre_qa_checks(self) -> tuple[str, str]:
        """A batch of a configured project with pre-QA checks, its candidate accepted by a planned QA."""
        fx = self.fx
        fx._configure_specialist_writers()
        path = fx.repo / ".harness" / "orchestration.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["pre_qa_commands"] = ["true pre-qa"]
        config["verification_plan_policy"] = self._on()
        path.write_text(json.dumps(config), encoding="utf-8")
        batch_id, candidate = self._assessed_candidate_with_test()
        fx._accepted_review_and_qa(batch_id, candidate)
        return batch_id, candidate

    def _preflight_and_create(
        self, batch_id: str, candidate: str
    ) -> tuple[JsonObject | str, JsonObject | str]:
        """What publish preflight and publish create give for the same arguments: a result or a refusal."""
        fx = self.fx
        outcomes: list[JsonObject | str] = []
        for step in (
            lambda: coordinator.preflight_dispatch(
                fx._args(
                    batch=batch_id,
                    role="developer",
                    purpose="publish",
                    runtime="claude",
                    candidate_commit=candidate,
                )
            ),
            lambda: fx._dispatch(
                batch_id, "developer", purpose="publish", candidate=candidate
            )["brief"],
        ):
            try:
                outcomes.append(step())
            except coordinator.CoordinatorError as exc:
                outcomes.append(exc.message)
        return outcomes[0], outcomes[1]

    @file_ledger_source
    def test_publish_after_a_planned_qa_takes_the_gate_frozen_with_the_pre_qa_checks(
        self,
    ) -> None:
        batch_id, candidate = self._qa_accepted_under_pre_qa_checks()

        brief = self.fx._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]

        self.assertEqual(brief["verification_commands"], ["true pre-qa", "true"])

    @file_ledger_source
    def test_publish_preflight_refuses_exactly_where_publish_create_does(
        self,
    ) -> None:
        batch_id, candidate = self._qa_accepted_under_pre_qa_checks()
        path = self.fx.repo / ".harness" / "orchestration.json"
        frozen = path.read_text(encoding="utf-8")
        edited = json.loads(frozen)
        edited["verification_commands"] = ["true edited after batch create"]
        path.write_text(json.dumps(edited), encoding="utf-8")

        refused = self._preflight_and_create(batch_id, candidate)

        message = "dispatch brief verification_commands must exactly match its project role configuration"
        self.assertEqual(refused, (message, message))

        path.write_text(frozen, encoding="utf-8")
        preview, brief = self._preflight_and_create(batch_id, candidate)

        assert isinstance(preview, dict) and isinstance(brief, dict)
        self.assertEqual(preview["mandatory_checks"], brief["verification_commands"])

    @file_ledger_source
    def test_publish_refuses_a_brief_with_other_commands(self) -> None:
        batch_id, candidate = self._qa_accepted_under_pre_qa_checks()
        brief = self.fx._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]
        config = json.loads(
            (self.fx.repo / ".harness" / "orchestration.json").read_text(
                encoding="utf-8"
            )
        )

        for commands in (["rm -rf /"], ["true pre-qa", "true", "rm -rf /"], []):
            with self.subTest(commands=commands):
                with self.assertRaisesRegex(
                    contract.ContractError, "must exactly match its project role"
                ):
                    contract.require_accepted_verification_commands(
                        commands, config, "developer", "publish", brief=brief
                    )


class ImpactGateTests(PlanFixture):
    """`dispatch propose` and `dispatch create` refuse a review or QA plan that misses a test.

    The real `build_plan` always covers its impact set, so the plan the coordinator builds is
    replaced, at the `verification_plan.build_plan` seam, by one whose pytest stage selects nothing.
    The command runs through the CLI entry point, the real ledger and the real git repository.
    """

    def _uncovered(self) -> mock._patch[mock.MagicMock]:
        real = verification_plan.build_plan

        def build(*args: object, **kwargs: object) -> JsonObject:
            plan = real(*args, **kwargs)  # type: ignore[arg-type]
            tests = next(item for item in plan["stages"] if item["kind"] == "pytest")
            tests["selection"], tests["nodeids"] = "focused", []
            return plan

        return mock.patch.object(verification_plan, "build_plan", side_effect=build)

    def _accepted_review(self) -> tuple[str, str]:
        batch_id, candidate = self._assessed_candidate()
        self.fx._reported_review(batch_id, candidate)
        self.fx._decide(batch_id, "accept")
        return batch_id, candidate

    def test_a_review_proposal_that_misses_a_related_test_is_refused_with_exit_code_2(
        self,
    ) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()
        before = self.fx._batch_record(batch_id)

        with self._uncovered():
            code, out, err = self._propose_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("impact_not_covered", err)
        self.assertIn("tests/test_x.py", err)
        self.assertEqual(self.fx._batch_record(batch_id), before)

    def test_a_qa_proposal_that_misses_a_related_test_is_refused_with_exit_code_2(
        self,
    ) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._accepted_review()

        with self._uncovered():
            code, _, err = self._propose_cli(batch_id, "qa", candidate)

        self.assertEqual(code, 2)
        self.assertIn("impact_not_covered", err)
        self.assertIn("tests/test_x.py", err)

    def test_creating_a_review_dispatch_is_refused_too_and_writes_no_brief(
        self,
    ) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()
        before = self.fx._batch_record(batch_id)["dispatches"]

        with self._uncovered():
            code, _, err = self._create_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 2)
        self.assertIn("impact_not_covered", err)
        self.assertEqual(self.fx._batch_record(batch_id)["dispatches"], before)

    def test_a_real_plan_is_proposed_with_exit_code_0(self) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()

        code, out, _ = self._propose_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 0)
        self.assertEqual(
            _stage(json.loads(out)["verification_plan"], "tests")["nodeids"],
            ["tests/test_x.py"],
        )

    def test_a_full_pytest_stage_covers_every_related_test(self) -> None:
        self._configure(POLICY)
        batch_id, candidate = self._assessed_candidate()
        real = verification_plan.build_plan

        def build(*args: object, **kwargs: object) -> JsonObject:
            plan = real(*args, **kwargs)  # type: ignore[arg-type]
            tests = next(item for item in plan["stages"] if item["kind"] == "pytest")
            tests["selection"], tests["nodeids"] = "full", []
            return plan

        with mock.patch.object(verification_plan, "build_plan", side_effect=build):
            code, _, _ = self._propose_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 0)

    def test_a_developer_retry_proposal_is_not_gated(self) -> None:
        self._configure(POLICY)
        fx = self.fx
        batch_id, candidate = self._assessed_candidate()
        finding = [
            {"severity": "warning", "summary": "off-by-one", "evidence": "x.py:1"}
        ]
        fx._reported_review(batch_id, candidate, standards=("warning", finding))
        fx._decide(batch_id, "retry", reason_category="code")

        with self._uncovered():
            code, _, _ = self._cli(
                "dispatch", "propose", "--batch", batch_id, "--role", "developer",
                "--runtime", "claude", "--model", "sonnet", "--effort", "high",
            )  # fmt: skip

        self.assertEqual(code, 0)


class TicketDiffGateTests(TicketDiffFixture):
    """The impact gate of a ticket-diff plan lists every skipped test of the diff selection."""

    def _skipping(self, *skipped: str) -> mock._patch[mock.MagicMock]:
        """Replace the built plan by one whose stages do not select the named tests."""
        real = verification_plan.build_plan

        def build(*args: object, **kwargs: object) -> JsonObject:
            plan = real(*args, **kwargs)  # type: ignore[arg-type]
            for stage in plan["stages"]:
                stage["nodeids"] = [n for n in stage["nodeids"] if n not in skipped]
            return plan

        return mock.patch.object(verification_plan, "build_plan", side_effect=build)

    def _reviewed(self) -> tuple[str, str]:
        self._configure({**POLICY, "ticket_diff_selection": True})
        batch_id, candidate = self._assessed_candidate_with_test()
        return batch_id, candidate

    def test_a_review_plan_that_skips_a_diff_test_is_refused_with_exit_code_2(
        self,
    ) -> None:
        batch_id, candidate = self._reviewed()
        before = self.fx._batch_record(batch_id)

        with self._skipping("services/test_y.py"):
            code, out, err = self._propose_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("impact_not_covered", err)
        self.assertIn("services/test_y.py", err)
        self.assertEqual(self.fx._batch_record(batch_id), before)

    def test_creating_a_review_dispatch_is_refused_too_and_writes_no_brief(
        self,
    ) -> None:
        batch_id, candidate = self._reviewed()
        before = self.fx._batch_record(batch_id)["dispatches"]

        with self._skipping("services/test_y.py"):
            code, _, err = self._create_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 2)
        self.assertIn("services/test_y.py", err)
        self.assertEqual(self.fx._batch_record(batch_id)["dispatches"], before)

    def test_the_real_ticket_diff_plan_is_proposed_with_exit_code_0(self) -> None:
        batch_id, candidate = self._reviewed()

        code, out, _ = self._propose_cli(batch_id, "code-review", candidate)

        self.assertEqual(code, 0)
        plan = json.loads(out)["verification_plan"]
        self.assertEqual(_stage(plan, "tests")["nodeids"], ["services/test_y.py"])

    def test_a_qa_plan_that_skips_a_diff_test_is_refused_with_exit_code_2(
        self,
    ) -> None:
        batch_id, candidate = self._reviewed()
        self.fx._reported_review(batch_id, candidate)
        self.fx._decide(batch_id, "accept")

        with self._skipping("services/test_y.py"):
            code, _, err = self._propose_cli(batch_id, "qa", candidate)

        self.assertEqual(code, 2)
        self.assertIn("services/test_y.py", err)


class UncoveredTestsTests(unittest.TestCase):
    @staticmethod
    def _plan(*stages: tuple[str, str, list[str]], related: list[str]) -> JsonObject:
        return {
            "role": "qa",
            "impact": {"related_tests": related},
            "stages": [
                {"kind": kind, "selection": selection, "nodeids": nodeids}
                for kind, selection, nodeids in stages
            ],
        }

    def test_a_full_pytest_stage_leaves_nothing_uncovered(self) -> None:
        plan = self._plan(("pytest", "full", []), related=["tests/a.py"])

        self.assertEqual(verification_plan.uncovered_tests(plan), [])

    def test_a_focused_stage_covers_exactly_its_node_ids(self) -> None:
        plan = self._plan(
            ("pytest", "focused", ["tests/a.py"]), related=["tests/a.py", "tests/b.py"]
        )

        self.assertEqual(verification_plan.uncovered_tests(plan), ["tests/b.py"])

    def test_a_node_id_inside_a_file_does_not_cover_the_whole_file(self) -> None:
        plan = self._plan(
            ("pytest", "focused", ["tests/a.py::test_one"]), related=["tests/a.py"]
        )

        self.assertEqual(verification_plan.uncovered_tests(plan), ["tests/a.py"])

    def test_a_plan_without_a_pytest_stage_covers_nothing(self) -> None:
        plan = self._plan(("lint", "full", []), related=["tests/a.py"])

        self.assertEqual(verification_plan.uncovered_tests(plan), ["tests/a.py"])

    def test_no_related_tests_leave_nothing_uncovered(self) -> None:
        plan = self._plan(("pytest", "focused", []), related=[])

        self.assertEqual(verification_plan.uncovered_tests(plan), [])


class TicketDiffUncoveredTests(unittest.TestCase):
    @staticmethod
    def _plan(
        *stages: tuple[str, str, list[str]],
        python: list[str],
        cargo: list[str] = (),  # type: ignore[assignment]
        related: list[str] | None = None,
    ) -> JsonObject:
        return {
            "role": "qa",
            "impact": {"related_tests": related or []},
            "ticket_diff": {
                "python_tests": python,
                "cargo_targets": [
                    {"target_id": target, "argv": []} for target in cargo
                ],
            },
            "stages": [
                {"kind": kind, "selection": selection, "nodeids": nodeids}
                for kind, selection, nodeids in stages
            ],
        }

    def test_a_plan_selecting_every_diff_test_leaves_nothing_uncovered(self) -> None:
        plan = self._plan(
            ("pytest", "ticket-diff", ["tests/a.py", "tests/b.py"]),
            ("custom", "ticket-diff", ["state::lib"]),
            python=["tests/a.py", "tests/b.py"],
            cargo=["state::lib"],
        )

        self.assertEqual(verification_plan.uncovered_tests(plan), [])

    def test_every_skipped_python_and_cargo_test_is_listed(self) -> None:
        plan = self._plan(
            ("pytest", "ticket-diff", ["tests/a.py"]),
            python=["tests/a.py", "tests/b.py"],
            cargo=["state::lib", "state::test::x"],
        )

        self.assertEqual(
            verification_plan.uncovered_tests(plan),
            ["tests/b.py", "state::lib", "state::test::x"],
        )

    def test_a_full_pytest_stage_covers_python_tests_but_not_cargo_targets(
        self,
    ) -> None:
        plan = self._plan(
            ("pytest", "full", []), python=["tests/a.py"], cargo=["state::lib"]
        )

        self.assertEqual(verification_plan.uncovered_tests(plan), ["state::lib"])

    def test_the_import_graph_related_tests_are_not_required(self) -> None:
        plan = self._plan(
            ("pytest", "ticket-diff", []), python=[], related=["tests/other.py"]
        )

        self.assertEqual(verification_plan.uncovered_tests(plan), [])

    def test_a_diff_without_tests_requires_nothing(self) -> None:
        plan = self._plan(("pytest", "ticket-diff", []), python=[])

        self.assertEqual(verification_plan.uncovered_tests(plan), [])


class VerificationPlanShapeTests(unittest.TestCase):
    PLAN: JsonObject = {
        "role": "qa",
        "stages": [
            {
                "stage_id": "tests",
                "kind": "pytest",
                "argv": ["pytest"],
                "timeout_seconds": 60,
                "selection": "full",
                "nodeids": [],
                "environment_fingerprint": "0" * 64,
            }
        ],
    }

    def test_a_well_formed_plan_has_no_problems(self) -> None:
        self.assertEqual(verification_plan.plan_problems(self.PLAN), [])

    def test_a_malformed_plan_is_named(self) -> None:
        def broken(**changes: object) -> JsonObject:
            plan = copy.deepcopy(self.PLAN)
            plan["stages"][0].update(changes)
            return plan

        cases: dict[str, object] = {
            "not an object": ["tests"],
            "unknown role": {**self.PLAN, "role": "architect"},
            "no stages": {**self.PLAN, "stages": []},
            "unregistered selection": broken(selection="partial"),
            "unregistered kind": broken(kind="docs"),
            "nodeids not strings": broken(nodeids=[1]),
            "missing field": {
                **self.PLAN,
                "stages": [{"stage_id": "tests", "kind": "pytest"}],
            },
        }
        for case, plan in cases.items():
            with self.subTest(case=case):
                self.assertNotEqual(verification_plan.plan_problems(plan), [])


if __name__ == "__main__":
    unittest.main()
