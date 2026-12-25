"""Public local integration QA, with real Git and terminal ledger history."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from harness.gate_runner import stage_evidence
from harness.gate_runner.gate_runner import (
    EvidenceContext,
    ExecutionPolicy,
    GateResult,
    GateRunnerError,
    LocalPolicy,
    parse_evidence_trailer,
    run_gate,
)

from harness.orchestration import coordinator, qa_lane
from harness.orchestration.contract import ticket_diff_plan_commands
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import LifecycleLedger
from harness.orchestration.ledger.lifecycle import LedgerError
from harness.orchestration.workflow import integration, local_qa
from tests.orchestration import runtime_store_support as support
from tests.orchestration import test_verification_plan_dispatch as plan_dispatch
from tests.orchestration.legacy_state import seed_file_ledger
from tests.orchestration.test_integration_record import PublishedBranch, _git


class LocalQaContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.branch = PublishedBranch()
        self.branch.fixture.state_dir = (
            self.branch.repo / ".harness/orchestration/state"
        )
        # Publish needs runtime QA evidence: a 1.x ledger (ADR 0036, section 5).
        seed_file_ledger(self.branch.fixture.state_dir)
        self.branch.publish()
        self.record = self.branch.prepare()["integration_record_id"]

    def tearDown(self) -> None:
        self.branch.close()

    def args(self, **changes: object) -> argparse.Namespace:
        values = dict(
            record=self.record,
            ci_condition="absent",
            reason="No combined CI",
            request=None,
            retry=False,
            lease_seconds=None,
        )
        values.update(changes)
        return self.branch.args(**values)

    def assert_history_unchanged(self, before: JsonObject) -> None:
        after = self.branch.snapshot()
        self.assertEqual(after["git"], before["git"])
        for path, checksum in before["ledger_files"].items():
            if not path.startswith("qa-lane/"):
                self.assertEqual(after["ledger_files"][path], checksum)

    def test_public_request_records_all_fallback_conditions_without_rewriting_history(
        self,
    ) -> None:
        before = self.branch.snapshot()
        for condition in ("absent", "unavailable", "unusable"):
            result = coordinator.integration_local_qa(self.args(ci_condition=condition))
            self.assertEqual(result["state"], "completed")
            self.assertEqual(result["ci_condition"], condition)
            self.assertEqual(result["verification_commands"], ["true"])
            self.assertEqual(
                coordinator.integration_local_qa(self.args(ci_condition=condition))[
                    "request_id"
                ],
                result["request_id"],
            )
        self.assert_history_unchanged(before)

    def test_gate_uses_exact_detached_candidate_and_leaves_live_work_unchanged(
        self,
    ) -> None:
        config = self.branch.repo / ".harness/project.json"
        value = json.loads(config.read_text(encoding="utf-8"))
        value["qa_gate_commands"] = [
            "git rev-parse HEAD",
            "git symbolic-ref -q HEAD && exit 1 || exit 0",
        ]
        config.write_text(json.dumps(value), encoding="utf-8")
        before = self.branch.snapshot()
        result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["state"], "completed")
        self.assertEqual(
            [check["result"] for check in result["checks_run"]], ["pass", "pass"]
        )
        self.assertIn(result["candidate_sha"], result["checks_run"][0]["evidence"])
        self.assert_history_unchanged(before)

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        "a privileged process is not denied by file permissions",
    )
    @unittest.skipIf(os.name == "nt", "Windows does not deny writes by POSIX mode bits")
    def test_a_read_only_git_worktrees_directory_keeps_local_qa_working_and_unchanged(
        self,
    ) -> None:
        common = Path(
            _git(
                self.branch.repo,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            )
        )
        registry = common / "worktrees"
        registry.mkdir(exist_ok=True)
        listing = sorted(path.name for path in registry.iterdir())
        registry.chmod(0o555)
        try:
            result = coordinator.integration_local_qa(self.args())
            after = sorted(path.name for path in registry.iterdir())
        finally:
            registry.chmod(0o755)
        self.assertEqual(result["state"], "completed")
        self.assertEqual([check["result"] for check in result["checks_run"]], ["pass"])
        self.assertEqual(after, listing)

    def test_missing_reason_or_invalid_ci_assertion_is_rejected(self) -> None:
        for changes in ({"reason": " "}, {"ci_condition": "available"}):
            with self.subTest(changes=changes), self.assertRaises(CoordinatorError):
                coordinator.integration_local_qa(self.args(**changes))

    def test_refreshed_pair_requires_verified_generated_evidence_and_rechecks_artifact(
        self,
    ) -> None:
        self.branch.advance_integration_ref()
        refreshed = coordinator.integration_refresh(
            self.branch.args(record=self.record)
        )
        pair = coordinator.integration_status(self.branch.args(record=self.record))
        self.assertFalse(pair["verification"]["satisfied"])
        coordinator.integration_link_evidence(
            self.branch.args(
                record=self.record,
                kind="local-qa",
                result="passed",
                reference="manual-local-log",
                artifact_sha256=None,
                candidate_commit=pair["candidate_sha"],
                target_commit=pair["target_sha"],
            )
        )
        self.assertFalse(
            coordinator.integration_status(self.branch.args(record=self.record))[
                "verification"
            ]["satisfied"]
        )
        result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["verification"], "verified")
        self.assertEqual(result["candidate_sha"], refreshed["new_candidate_sha"])
        self.assertTrue(
            coordinator.integration_status(self.branch.args(record=self.record))[
                "verification"
            ]["satisfied"]
        )
        with mock.patch.object(
            local_qa, "run_gate", side_effect=AssertionError("gate reran")
        ):
            self.assertEqual(
                coordinator.integration_local_qa(self.args())["request_id"],
                result["request_id"],
            )
        Path(result["artifact"]).write_text("altered", encoding="utf-8")
        self.assertFalse(
            coordinator.integration_status(self.branch.args(record=self.record))[
                "verification"
            ]["satisfied"]
        )

        self.assertEqual(
            coordinator.integration_local_qa(self.args())["verification"], "unverified"
        )

    def test_target_movement_during_execution_keeps_historical_evidence_unverified(
        self,
    ) -> None:
        original = run_gate

        def gate(
            commands: list[str | list[str]],
            policy: ExecutionPolicy,
            *,
            stop_on_failure: bool,
            evidence: EvidenceContext | None = None,
        ) -> GateResult:
            result = original(
                commands, policy, stop_on_failure=stop_on_failure, evidence=evidence
            )
            self.branch.advance_integration_ref()
            return result

        with mock.patch.object(local_qa, "run_gate", side_effect=gate):
            result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["verification"], "unverified")
        self.assertTrue(Path(result["artifact"]).is_file())
        self.assertEqual(
            coordinator.integration_local_qa(self.args())["verification"], "unverified"
        )
        self.assertFalse(
            coordinator.integration_status(self.branch.args(record=self.record))[
                "pair_checks"
            ][0]["applies_to_current_pair"]
        )

    def test_the_qa_log_trailer_links_the_stage_evidence_and_its_streams(self) -> None:
        result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["verification"], "verified")

        log = Path(result["artifact"])
        linked = parse_evidence_trailer(log.read_text(encoding="utf-8").splitlines())
        self.assertIsNotNone(linked)
        assert linked is not None
        relative, checksum = linked
        document_path = log.parent.parent / relative
        text = document_path.read_text(encoding="utf-8")
        self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), checksum)
        document = stage_evidence.parse(text)
        self.assertEqual(
            {stage.candidate_sha for stage in document.stages},
            {result["candidate_sha"]},
        )
        self.assertTrue(document.stages)
        for stage in document.stages:
            self.assertEqual((stage.result, stage.exit_code), ("pass", 0))
            for ref in (stage.stdout, stage.stderr):
                assert ref is not None
                data = (log.parent.parent / ref.path).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), ref.sha256)

    def test_incomplete_command_coverage_cannot_verify_or_reuse_different_inputs(
        self,
    ) -> None:
        gate = GateResult([], "", 0.0)
        with mock.patch.object(local_qa, "run_gate", return_value=gate):
            result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["verification"], "unverified")
        with self.assertRaises(CoordinatorError):
            coordinator.integration_local_qa(
                self.args(request=result["request_id"], reason="Different CI assertion")
            )

    def test_local_qa_applicability_requires_both_candidate_and_target(self) -> None:
        pair = coordinator.integration_status(self.branch.args(record=self.record))
        linked = coordinator.integration_link_evidence(
            self.branch.args(
                record=self.record,
                kind="local-qa",
                result="passed",
                reference="wrong-candidate",
                artifact_sha256=None,
                candidate_commit="3" * 40,
                target_commit=pair["target_sha"],
            )
        )
        checks = coordinator.integration_status(self.branch.args(record=self.record))[
            "pair_checks"
        ]
        self.assertFalse(
            next(
                check
                for check in checks
                if check["evidence_id"] == linked["evidence_id"]
            )["applies_to_current_pair"]
        )

    def test_failures_are_retained_and_operational_retries_are_explicit_and_bounded(
        self,
    ) -> None:
        failure = GateRunnerError(
            "checkout unavailable password=private", remedy="restore checkout"
        )
        with mock.patch.object(local_qa, "run_gate", side_effect=failure) as runner:
            first = coordinator.integration_local_qa(self.args())
            self.assertEqual(first["state"], "unavailable")
            self.assertEqual(first["findings"], [])
            repeated = coordinator.integration_local_qa(self.args())
            self.assertEqual(repeated["state"], "unavailable")
            self.assertEqual(runner.call_count, 1)
            for _ in range(2):
                self.assertEqual(
                    coordinator.integration_local_qa(self.args(retry=True))["state"],
                    "unavailable",
                )
            self.assertEqual(
                coordinator.integration_local_qa(self.args(retry=True))["state"],
                "exhausted",
            )
            self.assertEqual(runner.call_count, 3)
        config = self.branch.repo / ".harness/project.json"
        value = json.loads(config.read_text(encoding="utf-8"))
        value["qa_gate_commands"] = ["printf 'password=private' && exit 1"]
        config.write_text(json.dumps(value), encoding="utf-8")
        failed = coordinator.integration_local_qa(self.args())
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(len(failed["findings"]), 1)
        self.assertEqual(failed["findings"][0]["command"], value["qa_gate_commands"][0])
        self.assertNotIn(
            "private", Path(failed["artifact"]).read_text(encoding="utf-8")
        )
        with mock.patch.object(
            local_qa, "run_gate", side_effect=AssertionError("failed gate retried")
        ):
            self.assertEqual(
                coordinator.integration_local_qa(self.args(retry=True))["state"],
                "failed",
            )
        self.assertIsNone(
            coordinator.qa_status(
                argparse.Namespace(repo=str(self.branch.repo), state_dir=None)
            )["lease"]
        )

    def test_finalization_persistence_failure_resumes_without_rerunning_gate(
        self,
    ) -> None:
        with mock.patch.object(
            integration,
            "_store_evidence",
            side_effect=CoordinatorError(
                "link persistence unavailable", remedy="restore ledger"
            ),
        ):
            first = coordinator.integration_local_qa(self.args())
        self.assertEqual(first["state"], "unavailable")
        self.assertEqual(first["checks_run"][0]["result"], "pass")
        self.assertTrue(Path(first["artifact"]).exists())
        with mock.patch.object(
            local_qa,
            "run_gate",
            side_effect=AssertionError("gate reran after finalization"),
        ):
            finished = coordinator.integration_local_qa(self.args())
        self.assertEqual(finished["verification"], "verified")
        self.assertIsNone(
            coordinator.qa_status(
                argparse.Namespace(repo=str(self.branch.repo), state_dir=None)
            )["lease"]
        )

    def test_command_launch_unavailability_preserves_completed_checks(self) -> None:
        with self.assertRaises(GateRunnerError) as caught:
            run_gate(
                [["git", "--version"], ["harness-test-command-does-not-exist"]],
                LocalPolicy(self.branch.repo),
                stop_on_failure=True,
            )
        failure = caught.exception
        self.assertIsNotNone(failure.partial_result)
        with mock.patch.object(local_qa, "run_gate", side_effect=failure):
            result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["checks_run"][0]["result"], "pass")
        self.assertEqual(result["findings"], [])
        self.assertTrue(Path(result["artifact"]).exists())

    def test_remote_unavailability_does_not_execute_or_report_a_failed_check(
        self,
    ) -> None:
        remote = _git(self.branch.repo, "remote", "get-url", "origin")
        _git(
            self.branch.repo,
            "remote",
            "set-url",
            "origin",
            "/nonexistent/local-qa-test-origin.git",
        )
        with mock.patch.object(
            local_qa,
            "run_gate",
            side_effect=AssertionError("gate ran without pair observation"),
        ):
            result = coordinator.integration_local_qa(self.args())
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["stage"], "pair-observation")
        self.assertEqual(result["checks_run"], [])
        self.assertEqual(result["findings"], [])
        _git(self.branch.repo, "remote", "set-url", "origin", remote)
        self.assertEqual(
            coordinator.integration_local_qa(self.args(retry=True))["verification"],
            "verified",
        )

    def test_blocked_gate_releases_ledger_lock_and_excludes_other_qa_owners(
        self,
    ) -> None:
        entered, finish = threading.Event(), threading.Event()
        results: list[JsonObject] = []
        errors: list[BaseException] = []

        def gate(*args: object, **kwargs: object) -> GateResult:
            entered.set()
            if not finish.wait(10):
                raise RuntimeError("test gate was not released")
            return GateResult(
                [{"command": "true", "result": "pass", "evidence": "exit 0"}],
                "$ true\nexit_code=0\n",
                0.0,
            )

        def run() -> None:
            try:
                results.append(coordinator.integration_local_qa(self.args()))
            except BaseException as exc:
                errors.append(exc)

        with mock.patch(
            "harness.orchestration.workflow.local_qa.run_gate", side_effect=gate
        ) as runner:
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(10))
                self.assertTrue(
                    coordinator.integration_local_qa(self.args())["running"]
                )
                # Ordinary ledger operations can proceed while the heavy gate is blocked.
                status = coordinator.integration_status(
                    self.branch.args(record=self.record)
                )
                self.assertEqual(status["state"], "current")
                queued = coordinator.integration_local_qa(
                    self.args(reason="CI unavailable for another request")
                )
                self.assertEqual(queued["state"], "queued")
                ledger = LifecycleLedger(self.branch.state_root())
                with ledger.lock():
                    ordinary = qa_lane.acquire(
                        ledger, "dispatch-abc123", lease_seconds=1800
                    )
                self.assertEqual(ordinary["state"], "queued")
                self.assertEqual(ordinary["position"], 3)
                self.assertEqual(runner.call_count, 1)
            finally:
                finish.set()
                thread.join(10)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(results[0]["state"], "completed")

    def configure(self, **changes: object) -> None:
        """An authored orchestration config with the fixture's gate and ``changes``."""
        config: JsonObject = {
            "provider_profiles": {},
            "assignment_plans": {},
            "concurrency_budget": 1,
            "verification_commands": ["true"],
            **changes,
        }
        (self.branch.repo / ".harness/orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )

    def test_a_passed_preparation_precedes_the_gate_in_one_verified_log(
        self,
    ) -> None:
        self.configure(qa_preparation=["true"])

        result = coordinator.integration_local_qa(self.args())

        self.assertEqual(
            (result["state"], result["verification"]), ("completed", "verified")
        )
        self.assertEqual(
            [stage["stage"] for stage in result["qa_stages"]["stages"]],
            ["preparation", "gate"],
        )

    def test_a_failed_preparation_is_an_environment_preparation_failure(
        self,
    ) -> None:
        self.configure(qa_preparation=['sh -c "exit 2"'])

        result = coordinator.integration_local_qa(self.args())

        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["stage"], "environment-preparation")
        self.assertEqual((result["checks_run"], result["findings"]), ([], []))
        stages = result["qa_stages"]
        self.assertEqual(stages["failed_stage"], "preparation")
        self.assertEqual(stages["code_checks_started"], "not_started")
        self.assertIn("diagnosis", stages)
        self.assertIn("QA environment", result["remedy"])
        self.assertTrue(Path(result["artifact"]).is_file())

    def test_an_unwritable_log_is_an_artifact_persistence_failure(self) -> None:
        refusal = LedgerError("the store refused the artifact", remedy="restore it")
        with mock.patch.object(LifecycleLedger, "write_artifact", side_effect=refusal):
            result = coordinator.integration_local_qa(self.args())

        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["stage"], "artifact-persistence")
        self.assertEqual(result["checks_run"][0]["result"], "pass")
        self.assertIn("runtime store", result["remedy"])
        self.assertNotIn("QA environment", result["remedy"])

    def checkout_root(self) -> JsonObject:
        """The entries of the checkout root and the full Git status outside the harness state.

        Local QA writes only its ledger records and its clean room under ``.harness``."""
        status = _git(
            self.branch.repo,
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignored",
        )
        return {
            "root": sorted(path.name for path in self.branch.repo.iterdir()),
            "status": [line for line in status.splitlines() if ".harness/" not in line],
        }

    def test_local_qa_leaves_the_checkout_root_unchanged(self) -> None:
        cases = (
            ("passed", ["true"], "completed"),
            ("failed", ["exit 2"], "unavailable"),
        )
        for name, preparation, state in cases:
            with self.subTest(preparation=name):
                self.configure(qa_preparation=preparation)
                before = self.checkout_root()

                result = coordinator.integration_local_qa(
                    self.args(reason=f"No combined CI, preparation {name}")
                )

                self.assertEqual(result["state"], state)
                self.assertEqual(self.checkout_root(), before)

    def test_public_cli_requires_ci_assertion_and_has_no_partial_command_option(
        self,
    ) -> None:
        parsed = coordinator.parser().parse_args(
            [
                "integration",
                "local-qa",
                "--record",
                self.record,
                "--ci-condition",
                "absent",
                "--reason",
                "No combined CI",
            ]
        )
        self.assertIs(parsed.handler, coordinator.integration_local_qa)
        with self.assertRaises(SystemExit):
            coordinator.parser().parse_args(
                [
                    "integration",
                    "local-qa",
                    "--record",
                    self.record,
                    "--ci-condition",
                    "absent",
                    "--reason",
                    "No CI",
                    "--command",
                    "true",
                ]
            )


# Stages that pass in the clean room of the fixture repository: the plan's own commands, never
# the configured ``make verify``, which has no Makefile there.
PASSING_STAGES = [
    {"stage_id": "lint", "kind": "lint", "argv": ["true"], "timeout_seconds": 60},
    {
        "stage_id": "tests",
        "kind": "pytest",
        "argv": ["echo", "pytest"],
        "timeout_seconds": 60,
    },
]


class PlanLocalQaFixture(plan_dispatch.TicketDiffFixture):
    """A ticket branch published with ``ticket_diff_selection`` on and prepared into ``ref``."""

    ref: str | None = "integration/it"

    # Publish needs runtime QA evidence: a 1.x ledger (ADR 0036, section 5).
    file_ledger = True

    def setUp(self) -> None:
        super().setUp()
        self._configure(self._on(stages=PASSING_STAGES))
        self.branch = PublishedBranch(self.fx, self.ref)
        self.fx.state_dir = self.fx.repo / ".harness/orchestration/state"
        seed_file_ledger(self.fx.state_dir)
        self.branch.publish("test_y")
        self.record = self.branch.prepare()["integration_record_id"]

    def local_qa(self) -> JsonObject:
        return coordinator.integration_local_qa(
            self.branch.args(
                record=self.record,
                ci_condition="absent",
                reason="No combined CI",
                request=None,
                retry=False,
                lease_seconds=None,
            )
        )


class TicketDiffLocalQaTests(PlanLocalQaFixture):
    """Local QA runs the verification plan its pair requires (ADR 0023, section 7)."""

    def test_a_ticket_diff_pair_runs_the_ticket_diff_plan_and_not_make_verify(
        self,
    ) -> None:
        result = self.local_qa()

        self.assertEqual(result["selection"], "ticket-diff")
        request = json.loads(
            (
                self.branch.records()
                / "reports/integration-local-qa"
                / f"{result['request_id']}.json"
            ).read_text(encoding="utf-8")
        )
        commands = ticket_diff_plan_commands(request["verification_plan"])
        self.assertEqual(commands, ["true", "echo pytest services/test_y.py"])
        self.assertEqual([check["command"] for check in result["checks_run"]], commands)
        self.assertNotIn("make verify", result["verification_commands"])
        self.assertEqual(
            (result["state"], result["verification"]), ("completed", "verified")
        )

    def test_the_runtime_confirms_the_ticket_diff_run_of_the_pair(self) -> None:
        support.runtime_binary()
        migrated = support.migrate(self.fx.repo)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        runtime = support.ServingRuntime(self.fx.repo)
        self.addCleanup(runtime.stop)

        with mock.patch.dict(os.environ, support.cli_environ(runtime)):
            result = self.local_qa()

        self.assertEqual(result["verification"], "verified")
        self.assertEqual(
            result["pair_verdict"],
            {
                "verdict": "ok",
                "confirmed_by": {
                    "source": "local-qa",
                    "evidence": f"reports/integration-local-qa/{result['local_qa_id']}.json",
                },
                "violations": [],
            },
        )


class FullLocalQaTests(PlanLocalQaFixture):
    """A pair into the default branch requires the full commands, whatever the flag."""

    ref = None

    def test_a_full_pair_runs_the_full_commands(self) -> None:
        result = self.local_qa()

        self.assertEqual(result["selection"], "full")
        self.assertIsNone(result["verification_plan_sha256"])
        self.assertEqual(result["verification_commands"], ["make verify"])
        self.assertEqual(
            [check["command"] for check in result["checks_run"]], ["make verify"]
        )
