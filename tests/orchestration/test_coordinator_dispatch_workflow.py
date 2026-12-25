"""Coordinator dispatch creation, worker runtime, and core workflow tests."""

from __future__ import annotations
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest import mock
from harness.orchestration.ledger import JsonValue
from harness.orchestration import (
    coordinator,
    extensions,
    operational_guards,
    worktree_lifecycle,
)
from harness.orchestration.core import config, git_utils, utils, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.workflow import (
    approval,
    auto_policy,
    carried_items,
    commit_plan,
    decisions,
    dispatch,
    history,
    reports,
)
from harness.orchestration.workflow import delivery
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    INCOMPLETE_ITEM,
    TOOLING_BLOCKER,
    ORCHESTRATION_ROOT,
    CoordinatorRetryRoutingBase,
    _git,
    _ns,
)


class CoordinatorDispatchWorkflowTests(CoordinatorRetryRoutingBase):
    def test_access_config_change_requires_a_new_approval_and_pins_the_plan(
        self,
    ) -> None:
        path = self.repo / ".harness/orchestration.json"
        path.write_text(
            json.dumps({"access_policy": {"defaults": {"mode": "sandbox"}}})
        )
        batch = self._create_batch()
        proposal = self._propose(batch["batch_id"], "architect")
        path.write_text(
            json.dumps({"access_policy": {"defaults": {"mode": "unsandboxed"}}})
        )
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._dispatch(
                batch["batch_id"], "architect", digest=proposal["transition_digest"]
            )
        self.assertIn("digest", refused.exception.message)
        created = self._dispatch(batch["batch_id"], "architect")
        brief = created["brief"]
        self.assertEqual(brief["runtime_access"]["mode"], "unsandboxed")
        self.assertEqual(
            brief["transition"]["runtime_access_sha256"],
            brief["runtime_access"]["plan_digest"],
        )

    def test_send_refuses_access_application_without_native_handoff_binding(
        self,
    ) -> None:
        from dataclasses import replace
        from harness.orchestration.runtime_access import AccessError

        class ApplyOnly:
            def observe(
                self, plan: JsonObject, transport: str
            ) -> extensions.RuntimeAccessObservation:
                return extensions.RuntimeAccessObservation(
                    plan_digest=plan["plan_digest"],
                    transport=transport,
                    supported_modes=("sandbox",),
                    effective_mode="sandbox",
                    mechanism="native-apply",
                    environment_id="worker",
                    launch_id="launch",
                    source="native-runtime",
                    observed_at=datetime.now(UTC).isoformat(),
                    hosts=(),
                    filesystem=tuple(
                        (item["path"], item["access"]) for item in plan["requirements"]
                    ),
                )

            def apply(
                self,
                brief: JsonObject,
                observation: extensions.RuntimeAccessObservation,
            ) -> extensions.RuntimeAccessObservation:
                return replace(observation, applied=True)

        extensions.register("runtime_access", "test-apply-only", ApplyOnly())
        self.addCleanup(extensions.unregister, "runtime_access", "test-apply-only")
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps(
                {
                    "access_policy": {"defaults": {"mode": "sandbox"}},
                    "extensions": {"runtime_access": "test-apply-only"},
                }
            )
        )
        brief = self._dispatch(self._create_batch()["batch_id"], "architect")["brief"]
        with self.assertRaises(AccessError) as refused:
            coordinator.send_dispatch(
                self._args(
                    dispatch=brief["dispatch_id"],
                    adapter=None,
                    adapter_arg=None,
                    checkout=None,
                )
            )
        self.assertIn("handoff", refused.exception.message)
        status = coordinator.dispatch_status(
            self._args(dispatch=brief["dispatch_id"], batch=None, stale_after=None)
        )
        self.assertEqual(status["dispatches"][0]["state"], "approved")

    def test_access_only_public_lifecycle_keeps_pinned_worker_proof(self) -> None:
        from dataclasses import replace

        launches: list[str] = []

        class ControlledNative:
            def observe(
                self, plan: JsonObject, transport: str
            ) -> extensions.RuntimeAccessObservation:
                return extensions.RuntimeAccessObservation(
                    plan_digest=plan["plan_digest"],
                    transport=transport,
                    supported_modes=("sandbox", "inherit"),
                    effective_mode="sandbox",
                    mechanism="native-apply",
                    environment_id="worker",
                    launch_id="reserved-launch",
                    source="native-runtime",
                    observed_at=datetime.now(UTC).isoformat(),
                    hosts=tuple(plan["network"]["hosts"]),
                    filesystem=tuple(
                        (item["path"], item["access"]) for item in plan["requirements"]
                    ),
                )

            def apply(
                self,
                brief: JsonObject,
                observation: extensions.RuntimeAccessObservation,
            ) -> extensions.RuntimeAccessObservation:
                return replace(observation, applied=True)

            def handoff(
                self,
                brief: JsonObject,
                observation: extensions.RuntimeAccessObservation,
                command: tuple[str, ...] | None,
            ) -> extensions.RuntimeAccessObservation:
                assert command is None
                launches.append(brief["dispatch_id"])
                return replace(
                    observation, dispatch_id=brief["dispatch_id"], handed_off=True
                )

        extensions.register("runtime_access", "test-worker-launch", ControlledNative())
        self.addCleanup(extensions.unregister, "runtime_access", "test-worker-launch")
        path = self.repo / ".harness/orchestration.json"
        authored: JsonObject = {
            "access_policy": {
                "defaults": {"mode": "sandbox", "network": {"hosts": ["github.com"]}}
            },
            "extensions": {"runtime_access": "test-worker-launch"},
        }
        path.write_text(json.dumps(authored))
        batch = self._create_batch()
        preview = coordinator.preflight_dispatch(
            self._args(
                batch=batch["batch_id"],
                role="architect",
                purpose="work",
                runtime="claude",
                candidate_commit=None,
            )
        )
        self.assertEqual(
            preview["decision_packet"]["runtime_access"]["verification"]["status"],
            "verified",
        )
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        authored["access_policy"]["defaults"]["network"]["hosts"].append("pypi.org")
        path.write_text(json.dumps(authored))
        self._start(brief["dispatch_id"])
        coordinator.heartbeat_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                note=None,
                context_tokens=None,
                context_source=None,
            )
        )
        status = coordinator.dispatch_status(
            self._args(dispatch=brief["dispatch_id"], batch=None, stale_after=None)
        )["dispatches"][0]
        proof = status["runtime_access"]
        self.assertEqual(proof["plan_digest"], brief["runtime_access"]["plan_digest"])
        self.assertEqual(proof["dispatch_id"], brief["dispatch_id"])
        self.assertTrue(proof["evidence"]["handed_off"])
        self.assertEqual(proof["evidence"]["hosts"], ["github.com"])
        self.assertEqual(launches, [brief["dispatch_id"]])

    # The runtime of the test commits for a writer: these refusals hold where it does not.
    @mock.patch.object(
        worktree_lifecycle, "runtime_commits", mock.Mock(return_value=False)
    )
    def test_batch_create_refuses_a_worktree_the_session_cannot_write(self) -> None:
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        git_metadata = (self.repo / ".git" / "worktrees" / self.worktree.name).resolve()
        for read_only in (self.worktree.resolve(), git_metadata):
            with self.subTest(read_only=read_only), self._read_only(read_only):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    coordinator.create_batch(self._args(**self._batch_plan()))
                self._assert_write_refusal(refused.exception, read_only)
                self.assertEqual(list(self._records().glob("batches/*.json")), [])

        before = sorted(os.listdir(self.worktree))
        batch = coordinator.create_batch(self._args(**self._batch_plan()))
        self.assertEqual(batch["state"], "planned")
        self.assertEqual(sorted(os.listdir(self.worktree)), before)

    @mock.patch.object(
        worktree_lifecycle, "runtime_commits", mock.Mock(return_value=False)
    )
    def test_writer_preflight_and_send_refuse_a_read_only_git_metadata_directory(
        self,
    ) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"concurrency_budget": 99})
        )
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        git_metadata = (self.repo / ".git" / "worktrees" / self.worktree.name).resolve()

        def preflight(role: str) -> JsonObject:
            return coordinator.preflight_dispatch(
                self._args(
                    batch=batch["batch_id"],
                    role=role,
                    purpose="work",
                    runtime="claude",
                    candidate_commit=None,
                )
            )

        with self._read_only(git_metadata):
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                preflight("developer")
            self._assert_write_refusal(refused.exception, git_metadata)
            # A read-only role never writes the git metadata, so it is not probed.
            self.assertEqual(preflight("architect")["role"], "architect")
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                coordinator.send_dispatch(
                    self._args(
                        dispatch=brief["dispatch_id"],
                        adapter=None,
                        adapter_arg=None,
                        checkout=None,
                    )
                )
            self._assert_write_refusal(refused.exception, git_metadata)

        status = coordinator.dispatch_status(
            self._args(dispatch=brief["dispatch_id"], batch=None, stale_after=None)
        )
        self.assertEqual(status["dispatches"][0]["state"], "approved")
        self._start(brief["dispatch_id"])

    def test_writer_preflight_passes_read_only_git_metadata_when_the_runtime_commits(
        self,
    ) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"concurrency_budget": 99})
        )
        self.worktree = self.repo / ".harness/.sandboxes/worktrees" / self.worktree.name
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        git_metadata = (self.repo / ".git" / "worktrees" / self.worktree.name).resolve()
        args = self._args(
            batch=batch["batch_id"],
            role="developer",
            purpose="work",
            runtime="claude",
            candidate_commit=None,
        )

        with (
            self._read_only(git_metadata),
            mock.patch.object(
                worktree_lifecycle, "runtime_commits", return_value=True
            ) as probe,
        ):
            prepared = coordinator.preflight_dispatch(args)

        self.assertEqual(prepared["role"], "developer")
        probe.assert_called_once()

    def test_in_process_send_refuses_a_read_only_artifact_directory(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        inbox = self.repo / ".harness/.sandboxes/scratch/inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        args = self._args(
            dispatch=brief["dispatch_id"], adapter=None, adapter_arg=None, checkout=None
        )

        with self._read_only(inbox.resolve()):
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                coordinator.send_dispatch(args)

        self.assertIn(str(inbox), refused.exception.message)
        status = coordinator.dispatch_status(
            self._args(dispatch=brief["dispatch_id"], batch=None, stale_after=None)
        )
        self.assertEqual(status["dispatches"][0]["state"], "approved")
        self._start(brief["dispatch_id"])

    def test_in_process_send_probes_the_directories_of_the_dispatched_role(
        self,
    ) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"concurrency_budget": 99})
        )
        batch = self._create_batch()
        shared = self.repo / ".harness/.sandboxes"
        runs, logs, npm = (shared / "runs/tests", shared / "logs", shared / "cache/npm")
        for directory in (runs, logs, npm):
            directory.mkdir(parents=True, exist_ok=True)

        def unwritable(directory: Path) -> contextlib.AbstractContextManager[None]:
            return self._read_only(directory.resolve())

        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        # Only a developer needs runs/tests; logs and caches help but never block.
        with unwritable(runs), unwritable(logs), unwritable(npm):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                launched = self._send(architect["dispatch_id"])
        for directory in (runs, logs, npm):
            self.assertIn(
                f"warning: unwritable path not granted: {directory}", err.getvalue()
            )
        self._accept_architect_report(batch["batch_id"], architect, launched)

        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        with unwritable(runs):
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                self._send(developer["dispatch_id"])
        self.assertIn(str(runs), refused.exception.message)
        self.assertIn("cannot write", refused.exception.message)
        with unwritable(logs), unwritable(npm):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self._start(developer["dispatch_id"])
        self.assertIn(f"unwritable path not granted: {logs}", err.getvalue())
        self.assertIn(f"unwritable path not granted: {npm}", err.getvalue())

    def test_in_process_send_skips_an_optional_symlink_and_refuses_a_required_one(
        self,
    ) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"concurrency_budget": 99})
        )
        batch = self._create_batch()
        shared = self.repo / ".harness/.sandboxes"
        (shared / "cache").mkdir(parents=True, exist_ok=True)
        (shared / "runs").mkdir(parents=True, exist_ok=True)
        outside = self.tmp / "outside"
        outside.mkdir()
        playwright, tests = shared / "cache/ms-playwright", shared / "runs/tests"
        try:
            playwright.symlink_to(outside, target_is_directory=True)
            tests.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")

        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        # A read-only role does not need runs/tests: both symlinks are only skipped.
        with contextlib.redirect_stderr(io.StringIO()) as err:
            launched = self._send(architect["dispatch_id"])
        for directory in (tests, playwright):
            self.assertIn(f"warning: symlink not granted: {directory}", err.getvalue())
        self._accept_architect_report(batch["batch_id"], architect, launched)

        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._send(developer["dispatch_id"])
        self.assertIn(f"required path is a symlink: {tests}", refused.exception.message)
        tests.unlink()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self._start(developer["dispatch_id"])
        self.assertIn(f"warning: symlink not granted: {playwright}", err.getvalue())
        self.assertEqual(list(outside.iterdir()), [])

    def test_report_submit_refuses_context_seeds_over_the_starting_file_ceiling(
        self,
    ) -> None:
        brief = self._live_architect_brief()
        paths = [f"pkg/module_{index:02}.py" for index in range(31)]

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "31 .*max_starting_files=30"
        ):
            self._submit(brief["dispatch_id"], self._context_seeds_report(brief, paths))

    def test_report_submit_refuses_an_untracked_context_seed(self) -> None:
        brief = self._live_architect_brief()

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "missing.py.*not tracked"
        ):
            self._submit(
                brief["dispatch_id"],
                self._context_seeds_report(brief, ["README.md", "missing.py"]),
            )

    def test_report_submit_refuses_malformed_or_foreign_context_seeds(self) -> None:
        brief = self._live_architect_brief()
        for seeds, message in (
            ({"paths": ["README.md"]}, "context_seeds must be"),
            ({"paths": [], "reason": "why"}, "context_seeds.paths"),
            ({"paths": ["docs/*.md"], "reason": "why"}, "literal"),
            ({"paths": ["../README.md"], "reason": "why"}, "literal"),
        ):
            with (
                self.subTest(seeds=seeds),
                self.assertRaisesRegex(coordinator.CoordinatorError, message),
            ):
                self._submit(
                    brief["dispatch_id"],
                    self._base_report(brief, "architect", context_seeds=seeds),
                )

    def test_report_submit_accepts_valid_context_seeds(self) -> None:
        brief = self._live_architect_brief()

        receipt = self._submit(
            brief["dispatch_id"], self._context_seeds_report(brief, ["README.md"])
        )

        self.assertEqual(receipt["dispatch_id"], brief["dispatch_id"])

    def test_accepted_context_seeds_give_the_developer_a_package_of_its_own(
        self,
    ) -> None:
        architect, developer = self._developer_after_accepted_plan(
            {"paths": ["README.md"], "reason": "the developer reads the readme"}
        )

        self.assertNotEqual(
            developer["context_package_id"], architect["context_package_id"]
        )
        root = ledger_ops._state_root(self._args(), self.repo)
        package = ledger_ops._load_context_package(
            root, developer["context_package_id"]
        )
        self.assertEqual(package["candidate_commit"], architect["snapshot_commit"])
        self.assertEqual(
            package["map_selection"]["seed_paths"][:2],
            [".harness/orchestration/roles/architect.md", "README.md"],
        )

    def test_without_context_seeds_the_developer_reuses_the_architect_package(
        self,
    ) -> None:
        architect, developer = self._developer_after_accepted_plan(None)

        self.assertEqual(
            developer["context_package_id"], architect["context_package_id"]
        )

    def test_compact_cli_submission_is_recorded_once_in_the_store(self) -> None:
        self.assertIsNotNone(self._store_records, "this case runs on the runtime store")
        batch_id = self._create_batch()["batch_id"]
        brief = self._dispatch(batch_id, "architect")["brief"]
        self._start(brief["dispatch_id"])
        path = Path(brief["report_staging_path"])
        report = self._base_report(brief, "architect")
        path.write_text(json.dumps(report), encoding="utf-8")
        submit = ("report", "submit", "--compact", "--file", str(path))

        code, first, error = self._coordinator_cli(*submit)
        self.assertEqual(code, 0, error)
        code, second, error = self._coordinator_cli(*submit)
        self.assertEqual(code, 0, error)

        receipt, repeated = json.loads(first), json.loads(second)
        self.assertNotIn("decision_packet", receipt)
        self.assertNotIn("already_recorded", receipt)
        self.assertTrue(self._stored(receipt["report"]).is_file())
        self.assertTrue(repeated["already_recorded"])
        self.assertEqual(repeated["report"], receipt["report"])
        self.assertNotIn("decision_packet", repeated)
        entry = self._batch_record(batch_id)["dispatches"][0]
        self.assertEqual(entry["state"], "reported")
        path.write_text(json.dumps({**report, "output": "changed"}), encoding="utf-8")
        code, out, error = self._coordinator_cli(*submit)
        self.assertNotEqual(code, 0)
        self.assertIn("a different worker report is already recorded", out + error)
        self.assertEqual(self._batch_record(batch_id)["dispatches"][0], entry)

    def test_invalid_outcome_enum_is_refused_without_ledger_writes(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        report = self._base_report(brief, "architect")
        before = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file()
        }
        invalid: list[JsonValue] = [
            "готово",
            "Completed",
            "completed ",
            [],
            {},
            None,
            True,
        ]
        for value in invalid:
            with self.subTest(value=value):
                report["outcome"] = value
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    self._submit(brief["dispatch_id"], report)
                self.assertIn("completed", raised.exception.message)
                self.assertEqual(
                    before,
                    {
                        path: path.read_bytes()
                        for path in self._records().rglob("*")
                        if path.is_file()
                    },
                )

    def test_not_run_is_recorded_as_a_skipped_check(self) -> None:
        self._assert_skipped_check_is_recorded("not_run")

    def test_milestone_clean_architect_report_prepares_developer(self) -> None:
        self._patch_config(approval_policy="milestone")
        batch = self._create_batch()
        architect = coordinator.create_dispatch(
            self._args(
                transition_digest=None,
                **self._proposal_fields(batch["batch_id"], "architect", "work", None),
            )
        )["brief"]
        self._start(architect["dispatch_id"])

        result = self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )

        stored = self._batch_record(batch["batch_id"])
        self.assertTrue(result["auto_accepted"])
        self.assertEqual(
            stored["dispatches"][0]["decision"]["approved_by"], "policy:milestone"
        )
        self.assertEqual(stored["next_action"], "developer")
        self.assertEqual(stored["dispatches"][-1]["role"], "developer")
        self.assertEqual(stored["dispatches"][-1]["state"], "approved")

    def test_only_the_planned_specialist_can_propose_work_after_architect_acceptance(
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
        code, out, err = self._batch_create_cli("--writer-role", "database-migrations")
        self.assertEqual(code, 0, err)
        plan = json.loads(out)
        self.assertEqual(plan["writer_role"], "database-migrations")
        batch_id = plan["batch_id"]
        coordinator.approve_batch(self._args(batch=batch_id, **self._approval()))

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "accepted architect report"
        ):
            self._propose(batch_id, "database-migrations")

        self._accepted_architect(batch_id)

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "coordinator-prepared next action"
        ):
            self._propose(batch_id, "developer")
        spare = self.tmp / "unrelated-checkout"
        _git(self.repo, "worktree", "add", "--detach", str(spare), "master")
        preflight = (
            "dispatch",
            "preflight",
            "--batch",
            batch_id,
            "--role",
            "database-migrations",
        )
        code, _, err = self._coordinator_cli(*preflight, "--worktree", str(spare))
        self.assertEqual(code, 2)
        self.assertIn("does not match the expected worker checkout", err)
        code, _, err = self._coordinator_cli(
            *preflight, "--worktree", str(self.worktree)
        )
        self.assertEqual(code, 0, err)

        brief = self._dispatch(batch_id, "database-migrations")["brief"]
        self.assertEqual(brief["role"], "database-migrations")
        self.assertEqual(brief["write_paths"], ["**"])
        self.assertEqual(
            brief["snapshot_commit"], _git(self.worktree, "rev-parse", "HEAD")
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "awaiting explicit approval"
        ):
            self._propose(batch_id, "database-migrations")

    def test_a_specialist_batch_uses_the_selected_roles_write_ceiling(self) -> None:
        self._configure_specialist_writers(
            {"developer": ["services/**"], "database-migrations": ["migrations/**"]}
        )
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        owner = ("--writer-role", "database-migrations")

        code, _, err = self._batch_create_cli(*owner, allowed_path="services/**")
        self.assertEqual(code, 2)
        self.assertIn("exceed the database-migrations write ceiling", err)

        code, out, err = self._batch_create_cli(*owner, allowed_path="migrations/**")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["allowed_paths"], ["migrations/**"])

    def test_an_unknown_preparation_cause_needs_triage_and_never_retries_by_itself(
        self,
    ) -> None:
        batch_id, candidate = self._qa_batch()
        self._reported_qa_preparation_failure(batch_id, candidate, category="unknown")
        before = self._batch_record(batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as raised:
            self._decide(batch_id, "retry")

        self.assertIn("needs triage", raised.exception.message)
        self.assertIn("--reason-category", raised.exception.remedy)
        self.assertEqual(self._batch_record(batch_id), before)
        packet = coordinator.decision_packet(self._args(batch=batch_id, dispatch=None))
        self.assertIn("needs triage", packet["route_preview"]["retry"]["refused"])
        # Triage names the cause: an environment confirmed ready reruns QA on the same SHA.
        decided = self._decide(
            batch_id, "retry", reason_category="verification-infrastructure"
        )
        self._assert_route(
            decided,
            role="qa",
            action="qa",
            category="verification-infrastructure",
            candidate=candidate,
            route="same-candidate-rerun",
        )

    def test_an_infrastructure_diagnosis_without_the_not_started_fact_is_not_confirmed(
        self,
    ) -> None:
        report: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "failed_stage": "preparation",
                "code_checks_started": "unknown",
                "diagnosis": {"category": "infrastructure"},
            },
        }
        with self.assertRaises(coordinator.CoordinatorError) as raised:
            decisions._retry_routing(
                "qa",
                report,
                dispatch_candidate="a",
                current_candidate="a",
                explicit_category=None,
            )
        self.assertIn("needs triage", raised.exception.message)

    def test_an_infrastructure_category_without_independent_facts_is_not_confirmed(
        self,
    ) -> None:
        report: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "stages": [
                    {"stage": "preparation", "result": "fail"},
                    {"stage": "environment-probe", "result": "fail"},
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "infrastructure"},
            },
        }
        with self.assertRaises(coordinator.CoordinatorError) as raised:
            decisions._retry_routing(
                "qa",
                report,
                dispatch_candidate="a",
                current_candidate="a",
                explicit_category=None,
            )
        self.assertIn("needs triage", raised.exception.message)

    def test_a_bypass_rerun_dispatch_always_needs_an_explicit_approval(self) -> None:
        args = _ns(approved_by=None, approved_at=None)
        for policy in ("milestone", "low_risk"):
            for route, expected in (
                ("tooling-retry", f"policy:{policy}"),
                ("bypass-rerun", None),
            ):
                batch: JsonObject = {
                    "approval_policy": policy,
                    "allowed_paths": ["**"],
                    "dispatches": [
                        {
                            "dispatch_id": "dispatch-1",
                            "role": "code-review",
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
                                args, batch, config_, "code-review", "work", None
                            ),
                            expected,
                        )
                        continue
                    with self.assertRaises(coordinator.CoordinatorError) as raised:
                        dispatch._dispatch_approval_mode(
                            args, batch, config_, "code-review", "work", None
                        )
                    self.assertIn("--approved-by", raised.exception.remedy)

    def test_the_same_definition_of_done_carries_the_architect_and_its_pinned_plan(
        self,
    ) -> None:
        source, _, entries = self._abandoned_with_pinned_plan()
        architect = next(
            item
            for item in self._batch_record(source)["dispatches"]
            if item["role"] == "architect"
        )
        source_bytes = (self._records() / "batches" / f"{source}.json").read_bytes()

        batch = self._supersede(source)
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        digest = commit_plan.plan_sha256(entries)
        reference = {
            "batch_id": source,
            "dispatch_id": architect["dispatch_id"],
            "report": architect["report"],
            "report_sha256": architect["report_sha256"],
            "commit_plan_sha256": digest,
        }
        self.assertEqual(batch["supersedes"]["architect"], reference)
        self.assertEqual(
            (batch["commit_plan"], batch["next_action"]), (entries, "developer")
        )
        routing = batch["coordinator_decisions"][0]["routing"]
        self.assertEqual(
            (routing["next_role"], routing["next_action"]), ("developer", "developer")
        )
        (audit,) = self._decision_audits(batch["batch_id"])
        self.assertEqual(audit["evidence"]["architect"], reference)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "coordinator-prepared next action"
        ):
            self._propose(batch["batch_id"], "architect")
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(brief["commit_plan"], entries)
        stored = self._batch_record(batch["batch_id"])
        self.assertTrue(history._accepted_architect(stored))
        self.assertEqual(commit_plan.accepted_plan_sha256(stored), digest)
        self.assertEqual(
            [item["role"] for item in stored["dispatches"]],
            ["developer"],
            "no architect dispatch runs in the superseding batch",
        )
        self.assertEqual(
            (self._records() / "batches" / f"{source}.json").read_bytes(), source_bytes
        )

    def test_another_definition_of_done_carries_nothing_and_needs_a_new_architect(
        self,
    ) -> None:
        source, _, _ = self._abandoned_with_pinned_plan()
        batch = self._supersede(
            source,
            definition_of_done=["route retries by cause", "log the chosen route"],
        )
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        link = batch["supersedes"]
        self.assertEqual(
            (link["definition_of_done_matches"], link["architect"]), (False, None)
        )
        for field in ("commit_plan", "next_action"):
            self.assertNotIn(field, batch)
        routing = batch["coordinator_decisions"][0]["routing"]
        self.assertEqual(
            (routing["next_role"], routing["next_action"]), ("architect", None)
        )
        stored = self._batch_record(batch["batch_id"])
        self.assertFalse(history._accepted_architect(stored))
        self.assertIsNone(commit_plan.accepted_plan_sha256(stored))
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "requires an accepted architect report"
        ):
            self._propose(batch["batch_id"], "developer")
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self.assertEqual(brief["role"], "architect")

    def test_issue_1042_a_superseding_batch_starts_at_the_branch_head_over_unaccepted_commits(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        unaccepted, _ = self._developer_commit("retry")

        batch = self._supersede(source)
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        link = batch["supersedes"]
        self.assertEqual(
            (link["start_commit"], link["last_accepted"]["candidate_commit"]),
            (unaccepted, candidate),
        )
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(brief["snapshot_commit"], unaccepted)

    def test_issue_1042_a_superseding_batch_keeps_the_candidate_when_the_head_does_not_descend_from_it(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        _git(self.worktree, "reset", "--hard", "HEAD~1")

        link = self._supersede(source)["supersedes"]

        self.assertEqual(link["start_commit"], candidate)

    def test_a_superseding_batch_with_only_its_architect_accepted_hands_on_its_start_commit(
        self,
    ) -> None:
        first, candidate = self._abandoned_batch()
        other = ["route retries by cause", "log the chosen route"]
        second = cast(str, self._supersede(first, definition_of_done=other)["batch_id"])
        coordinator.approve_batch(self._args(batch=second, **self._approval()))
        self._accepted_architect(second)
        blocked = self._abandon_after_a_blocked_developer(second)
        self.assertEqual(blocked["snapshot_commit"], candidate)
        architect = next(
            item
            for item in self._batch_record(second)["dispatches"]
            if item["role"] == "architect"
        )
        self.assertEqual(
            self._batch_record(second)["abandoned"]["last_accepted"],
            {
                "dispatch_id": architect["dispatch_id"],
                "role": "architect",
                "candidate_commit": candidate,
            },
        )

        third = self._supersede(second, definition_of_done=other)
        coordinator.approve_batch(
            self._args(batch=third["batch_id"], **self._approval())
        )

        link = third["supersedes"]
        self.assertEqual(
            (
                link["start_commit"],
                link["rebase_target_commit"],
                link["architect"]["batch_id"],
                third["next_action"],
            ),
            (candidate, None, second, "developer"),
        )
        brief = self._dispatch(third["batch_id"], "developer")["brief"]
        self.assertEqual(
            (brief["snapshot_commit"], brief["transition"]["next_action"]),
            (candidate, "developer"),
        )

    def test_context_pressure_never_accepts_a_model_self_report_as_telemetry(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])

        for source in ("model-self-report", "self-report", "estimate", ""):
            with (
                self.subTest(source=source),
                self.assertRaises(coordinator.CoordinatorError),
            ):
                self._pressure(brief["dispatch_id"], 160_000, source)

        self.assertNotIn("context_pressure", self._batch_record(batch["batch_id"]))

    def test_context_pressure_is_read_from_the_configured_telemetry_provider_when_no_count_is_given(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])

        class Provider:
            def observe(self, dispatch_id: str) -> extensions.ContextObservation | None:
                return extensions.ContextObservation(155_000, "runtime-adapter")

        extensions.register("context_telemetry_provider", "test-provider", Provider())
        self.addCleanup(
            extensions.unregister, "context_telemetry_provider", "test-provider"
        )
        self._patch_config(extensions={"context_telemetry_provider": "test-provider"})

        entry = coordinator.record_context_pressure(
            self._args(dispatch=brief["dispatch_id"], observed_tokens=None, source=None)
        )

        self.assertEqual(
            (entry["observed_tokens"], entry["level"], entry["source"]),
            (155_000, "critical", "runtime-adapter"),
        )

    def test_an_unrecognized_termination_reason_takes_the_planned_trigger_path(
        self,
    ) -> None:
        batch = self._create_batch(
            definition_of_done=["first slice", "remaining slice"]
        )
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        first, changed = self._developer_commit("first")
        checkpoint = self._checkpoint_writer(brief, first, changed)
        facts = {
            "dispatch_id": brief["dispatch_id"],
            "remaining_definition_of_done": checkpoint["remaining_definition_of_done"],
            "risks": checkpoint["risks"],
            "dependencies": brief["dependencies"],
        }
        path = workspace._prepare_agent_inbox(self.repo) / "continuation-facts.json"
        path.write_text(json.dumps(facts), encoding="utf-8")
        resume = {
            "dispatch": brief["dispatch_id"],
            "trigger": "vertical-slice",
            "measured_value": None,
            "file": str(path),
            "note": "resume the recorded green slice",
            **self._approval(),
        }
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.resume_dispatch(
                self._args(termination_reason="Rate_Limit", **resume)
            )
        self.assertIn(
            "write exactly 'rate-limit' or 'rate_limit'", caught.exception.message
        )
        self.assertIn("or pass --trigger", caught.exception.remedy)
        self.assertEqual(before, self._ledger_bytes())

        resumed = coordinator.resume_dispatch(
            self._args(termination_reason="worker-exited", **resume)
        )

        self.assertEqual(resumed["authorization"], "continue")
        decision = self._batch_record(batch["batch_id"])["coordinator_decisions"][-1]
        self.assertEqual(decision["decision"], "continue")
        self.assertEqual(decision["note"], "resume the recorded green slice")

    def test_initial_writer_cannot_pin_history_outside_the_batch_base(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        unrelated = _git(
            self.worktree, "commit-tree", "HEAD^{tree}", "-m", "unrelated history"
        )
        # Simulate an orphaned issue branch in this disposable Git fixture.
        _git(self.worktree, "update-ref", f"refs/heads/{self.branch}", unrelated)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "contain the batch base"
        ):
            self._dispatch(batch["batch_id"], "developer", candidate=unrelated)

    def test_architect_cannot_pin_history_outside_the_batch_base(self) -> None:
        batch = self._create_batch()
        unrelated = _git(
            self.worktree, "commit-tree", "HEAD^{tree}", "-m", "unrelated history"
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "contain the batch base"
        ):
            self._dispatch(batch["batch_id"], "architect", candidate=unrelated)

    @file_ledger_source
    def test_dispatch_wait_polls_through_a_busy_ledger_and_returns_the_report_once_released(
        self,
    ) -> None:
        brief = self._architect_reported()
        release = threading.Event()
        busy_observed = threading.Event()
        real_lock = ledger_ops._ledger_lock

        @contextlib.contextmanager
        def release_after_busy(ledger: LifecycleLedger) -> Iterator[None]:
            try:
                with real_lock(ledger):
                    yield
            except ledger_ops.LedgerBusyError:
                busy_observed.set()
                release.set()
                raise

        with (
            self._ledger_held(release),
            mock.patch.object(delivery, "_ledger_lock", release_after_busy),
        ):
            event = self._wait_busy(brief["dispatch_id"], timeout=10)

        self.assertTrue(busy_observed.is_set())
        self.assertEqual(
            event, {"dispatch_id": brief["dispatch_id"], "event": "reported"}
        )

    @file_ledger_source
    def test_dispatch_wait_times_out_normally_while_the_ledger_stays_busy(
        self,
    ) -> None:
        brief = self._architect_reported()

        with self._ledger_held(threading.Event()):
            event = self._wait_busy(brief["dispatch_id"], timeout=2)

        self.assertEqual(
            event, {"dispatch_id": brief["dispatch_id"], "event": "timeout"}
        )

    @file_ledger_source
    def test_the_dispatch_status_cli_exits_zero_on_a_busy_ledger(self) -> None:
        brief = self._architect_reported()

        with self._ledger_held(threading.Event()):
            result = subprocess.run(
                [
                    sys.executable,
                    str(ORCHESTRATION_ROOT / "coordinator.py"),
                    "--repo",
                    str(self.repo),
                    "--state-dir",
                    str(self.state_dir),
                    "dispatch",
                    "status",
                    "--batch",
                    brief["batch_id"],
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        answer = json.loads(result.stdout)
        self.assertTrue(answer["ledger_busy"])
        self.assertEqual(answer["lock"]["owner"]["pid"], os.getpid())

    def test_a_stopped_policy_chain_reports_the_recorded_report_and_its_completion(
        self,
    ) -> None:
        brief, submitted = self._architect_report_under_attention()

        stored = self._batch_record(brief["batch_id"])
        self.assertEqual(submitted["state"], "reported")
        self.assertEqual(submitted["dispatch_id"], brief["dispatch_id"])
        self.assertTrue(self._stored(submitted["report"]).is_file())
        self.assertEqual(
            submitted["report_sha256"], stored["dispatches"][0]["report_sha256"]
        )
        self.assertTrue(submitted["auto_accepted"])
        self.assertEqual(submitted["next_action"], "developer")
        self.assertIsNone(submitted["next_dispatch_id"])
        completion = submitted["completion"]
        self.assertEqual(completion["route"], "report-completion")
        self.assertEqual(completion["failed_step"], "next-dispatch")
        self.assertEqual(
            completion["steps"],
            {
                "policy-decide": "done",
                "risk-assess": "not-applicable",
                "next-dispatch": "failed",
            },
        )
        self.assertIn("attention", completion["error"]["message"])
        self.assertEqual(
            completion["command"], self._completion_command(brief["dispatch_id"])
        )
        self.assertEqual(completion["run_by"], "coordinator")
        self.assertIn("never submit it again", completion["remedy"])
        self.assertEqual(len(stored["coordinator_decisions"]), 1)
        self.assertEqual(
            stored["coordinator_decisions"][0]["approved_by"], "policy:low_risk"
        )
        self.assertEqual(len(stored["dispatches"]), 1)
        status = ledger_ops._load_dispatch_status(
            ledger_ops._state_root(self._args(), self.repo), brief["dispatch_id"]
        )
        self.assertEqual(status["auto_accept_policy"], "low_risk")

    def test_report_complete_finishes_the_chain_once_and_a_rerun_changes_nothing(
        self,
    ) -> None:
        brief, submitted = self._architect_report_under_attention()
        self._resolve_attention(brief["batch_id"])

        completed = self._complete(brief["dispatch_id"])

        stored = self._batch_record(brief["batch_id"])
        self.assertEqual(
            completed["steps"],
            {
                "policy-decide": "already-done",
                "risk-assess": "not-applicable",
                "next-dispatch": "done",
            },
        )
        self.assertEqual(completed["route"], "report-completion")
        self.assertEqual(completed["report"], submitted["report"])
        self.assertEqual(completed["report_sha256"], submitted["report_sha256"])
        self.assertEqual(completed["auto_accept_policy"], "low_risk")
        self.assertEqual(completed["next_action"], "developer")
        self.assertEqual(
            [entry["role"] for entry in stored["dispatches"]],
            ["architect", "developer"],
        )
        self.assertEqual(
            completed["next_dispatch_id"], stored["dispatches"][1]["dispatch_id"]
        )
        self.assertEqual(stored["dispatches"][1]["state"], "approved")
        self.assertEqual(len(stored["coordinator_decisions"]), 1)
        before = self._ledger_files()

        repeated = self._complete(brief["dispatch_id"])

        self.assertEqual(
            repeated["steps"],
            {
                "policy-decide": "already-done",
                "risk-assess": "not-applicable",
                "next-dispatch": "already-done",
            },
        )
        self.assertEqual(repeated["next_dispatch_id"], completed["next_dispatch_id"])
        self.assertEqual(self._ledger_files(), before)

    @file_ledger_source
    def test_report_complete_on_a_busy_ledger_names_the_step_and_writes_nothing(
        self,
    ) -> None:
        brief, _ = self._architect_report_under_attention()
        self._resolve_attention(brief["batch_id"])
        before = self._ledger_files()

        with LifecycleLedger(self.state_dir).lock():
            with self.assertRaises(coordinator.CoordinatorError) as stopped:
                self._complete(brief["dispatch_id"])

        self.assertIn("policy-decide", stopped.exception.message)
        self.assertIn(
            "ledger is locked by another operation", stopped.exception.message
        )
        self.assertIn(
            self._completion_command(brief["dispatch_id"]), stopped.exception.remedy
        )
        self.assertEqual(self._ledger_files(), before)

    def test_report_complete_has_nothing_to_run_for_a_report_left_for_a_human(
        self,
    ) -> None:
        brief = self._architect_reported()  # manual_all: no policy decides it
        before = self._ledger_files()

        completed = self._complete(brief["dispatch_id"])

        self.assertEqual(
            completed["steps"],
            dict.fromkeys(
                ("policy-decide", "risk-assess", "next-dispatch"), "not-applicable"
            ),
        )
        self.assertIsNone(completed["auto_accept_policy"])
        self.assertIsNone(completed["next_dispatch_id"])
        self.assertEqual(self._ledger_files(), before)

    def test_a_completed_policy_chain_keeps_the_submit_response(self) -> None:
        self._patch_config(approval_policy="low_risk", low_risk_paths=["**"])
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])

        submitted = self._submit(
            brief["dispatch_id"], self._base_report(brief, "architect")
        )

        self.assertEqual(
            set(submitted),
            {
                "dispatch_id",
                "state",
                "report",
                "auto_accepted",
                "next_action",
                "next_dispatch_id",
            },
        )
        self.assertTrue(submitted["auto_accepted"])
        self.assertEqual(
            submitted["next_dispatch_id"],
            self._batch_record(batch["batch_id"])["dispatches"][1]["dispatch_id"],
        )

    def test_the_cli_wires_report_complete(self) -> None:
        args = coordinator.parser().parse_args(
            ["report", "complete", "--dispatch", "dispatch-1"]
        )

        self.assertIs(args.handler, coordinator.complete_report)
        self.assertEqual(args.dispatch, "dispatch-1")

    # 3. approvals bound to the transition digest

    def test_the_proposal_is_a_dry_run_that_binds_the_canonical_transition(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        dispatches = self._dispatch_ids(batch["batch_id"])

        proposal = self._propose(batch["batch_id"], "code-review", candidate=candidate)

        self.assertEqual(
            self._dispatch_ids(batch["batch_id"]), dispatches
        )  # nothing was created
        transition = proposal["transition"]
        self.assertEqual(
            set(transition),
            set(operational_guards.TRANSITION_FIELDS)
            | {
                "runtime_access_sha256",
                "infrastructure_retry_sha256",
                "configuration_sha256",
                "hook_policy_sha256",
                "allowed_tools_sha256",
            },
        )
        self.assertEqual(
            proposal["transition_digest"],
            operational_guards.transition_digest(transition),
        )
        self.assertEqual(
            (
                transition["batch_id"],
                transition["previous_role"],
                transition["next_role"],
                transition["candidate_sha"],
            ),
            (batch["batch_id"], "developer", "code-review", candidate),
        )
        created = self._dispatch(
            batch["batch_id"],
            "code-review",
            candidate=candidate,
            digest=proposal["transition_digest"],
        )
        brief = created["brief"]
        self.assertEqual(brief["transition_digest"], proposal["transition_digest"])
        self.assertEqual(
            brief["coordinator_approval"]["transition_digest"],
            proposal["transition_digest"],
        )
        self.assertEqual(brief["transition"], transition)
        self.assertEqual(
            brief["transition"]["context_package_id"], brief["context_package_id"]
        )

    def test_selected_enabled_identity_stays_fresh_after_index_only_write(self) -> None:
        import sqlite3
        from harness.memory import build

        fields, _ = self._memory_dispatch_fixture()
        enabled = coordinator.create_dispatch(
            self._args(propose=True, no_memory=False, **fields)
        )
        coordinator.create_dispatch(self._args(propose=True, no_memory=True, **fields))
        build(self.repo)
        with mock.patch.object(
            sqlite3,
            "connect",
            side_effect=AssertionError("reuse freshness cannot open index"),
        ):
            proposal = coordinator.create_dispatch(
                self._args(propose=True, no_memory=False, **fields)
            )
        self.assertEqual(
            proposal["context_package_freshness"]["context_package_id"],
            enabled["transition"]["context_package_id"],
        )
        self.assertEqual(proposal["context_package_freshness"]["status"], "fresh")

    def test_an_approval_is_valid_only_for_the_exact_transition_digest(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        proposal = self._propose(batch["batch_id"], "code-review", candidate=candidate)
        changes = {
            "batch_id": "batch-other",
            "previous_dispatch_id": "dispatch-other",
            "previous_role": "qa",
            "reason_category": "transport",
            "next_role": "qa",
            "next_action": "qa",
            "purpose": "publish",
            "candidate_sha": "e" * 40,
            "base_sha": "d" * 40,
            "review_scope": ["services/other.py"],
            "verification_commands": ["make anything-else"],
            "context_package_id": "context-package-other",
            "required_gates": ["everything"],
        }

        for field, value in changes.items():
            altered = operational_guards.transition_digest(
                {**proposal["transition"], field: value}
            )
            with (
                self.subTest(field=field),
                self.assertRaises(coordinator.CoordinatorError) as caught,
            ):
                self._dispatch(
                    batch["batch_id"],
                    "code-review",
                    candidate=candidate,
                    digest=altered,
                )
            self.assertIn("digest", caught.exception.message.lower())

        self.assertEqual(
            len(self._batch_record(batch["batch_id"])["dispatches"]), 2
        )  # architect + developer only

    def test_a_policy_approval_is_bound_to_its_own_transition_digest(self) -> None:
        self._patch_config(approval_policy="milestone")
        batch = self._create_batch()
        fields = self._proposal_fields(batch["batch_id"], "architect", "work", None)

        brief = coordinator.create_dispatch(
            self._args(transition_digest=None, **fields)
        )["brief"]

        self.assertEqual(
            brief["coordinator_approval"]["approved_by"], "policy:milestone"
        )
        self.assertEqual(
            brief["coordinator_approval"]["transition_digest"],
            brief["transition_digest"],
        )

    def test_an_expired_or_future_dated_approval_fails_closed(self) -> None:
        batch = (
            self._create_batch()
        )  # its own approval predates the TTL policy set below
        self._patch_config(approval_ttl_seconds=600)
        proposal = self._propose(batch["batch_id"], "architect")
        fields = self._proposal_fields(batch["batch_id"], "architect", "work", None)

        for label, approved_at in (
            ("expired", self.APPROVED_AT),
            ("future", self._later(7200)),
        ):
            with (
                self.subTest(label),
                self.assertRaises(coordinator.CoordinatorError) as caught,
            ):
                coordinator.create_dispatch(
                    self._args(
                        transition_digest=proposal["transition_digest"],
                        approved_by="Malove",
                        approved_at=approved_at,
                        **fields,
                    )
                )
            self.assertIn("approval", caught.exception.message.lower())

        self.assertEqual(self._dispatch_ids(batch["batch_id"]), [])
        fresh = coordinator.create_dispatch(
            self._args(
                transition_digest=proposal["transition_digest"],
                approved_by="Malove",
                approved_at=self._later(-30),
                **fields,
            )
        )
        self.assertEqual(fresh["state"], "approved")

    def test_a_denied_terminal_approval_is_not_retried_and_advances_nothing(
        self,
    ) -> None:
        batch = self._create_batch()
        self._patch_config(
            human_approval_gate="tty"
        )  # after the batch: approving it would prompt a real terminal
        proposal = self._propose(batch["batch_id"], "architect")
        fields = self._proposal_fields(batch["batch_id"], "architect", "work", None)
        denied = coordinator.CoordinatorError(
            "human approval was not confirmed on the terminal", remedy="ask again"
        )

        with (
            mock.patch.object(
                approval, "_confirm_on_terminal", side_effect=denied
            ) as confirm,
            self.assertRaises(coordinator.CoordinatorError),
        ):
            coordinator.create_dispatch(
                self._args(
                    transition_digest=proposal["transition_digest"],
                    **fields,
                    **self._approval(),
                )
            )

        self.assertEqual(confirm.call_count, 1)
        self.assertEqual(self._dispatch_ids(batch["batch_id"]), [])

    # 6. the narrow waist: the selected policy is frozen in the brief

    def test_the_brief_freezes_the_selected_policy_and_adds_no_model_tool(self) -> None:
        batch = self._create_batch()
        self._patch_config(
            attention_policy={
                "retry_queue_seconds": 1800,
                "max_infrastructure_retries": 3,
                "stale_dispatch_seconds": 600,
                "heartbeat_interval_seconds": 90,
            },
            approval_ttl_seconds=900,
            extensions={"transport_health": "none"},
        )
        proposal = self._propose(batch["batch_id"], "architect")

        brief = coordinator.create_dispatch(
            self._args(
                transition_digest=proposal["transition_digest"],
                approved_by="Malove",
                approved_at=self._later(-5),
                **self._proposal_fields(batch["batch_id"], "architect", "work", None),
            )
        )["brief"]

        policy = brief["orchestration_policy"]
        self.assertEqual(
            policy["attention"],
            {
                "retry_queue_seconds": 1800,
                "max_infrastructure_retries": 3,
                "stale_dispatch_seconds": 600,
                "heartbeat_interval_seconds": 90,
            },
        )
        self.assertEqual(brief["liveness"]["heartbeat_every_seconds"], 90)
        self.assertEqual(policy["approval_ttl_seconds"], 900)
        self.assertEqual(
            policy["context_pressure"], {"context_limit": 150_000, "warning_ratio": 0.8}
        )
        self.assertEqual(
            policy["extensions"], {kind: "none" for kind in extensions.EXTENSION_KINDS}
        )
        self.assertEqual(
            brief["allowed_tools"], ["Read", "Grep", "Glob", "Bash"]
        )  # no capability adds a model tool

    # 9. ledger integrity of every new record

    def test_new_records_pass_ledger_and_batch_integrity_validation(self) -> None:
        self._patch_config(attention_policy={"retry_queue_seconds": 3600})
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
            "brief"
        ]
        self._start(review["dispatch_id"], checkout=self.worktree)
        self._pressure(review["dispatch_id"], 160_000)
        self._age_heartbeat(review["dispatch_id"], 7200)
        self._attention(batch["batch_id"])
        root = ledger_ops._state_root(self._args(), self.repo)

        LifecycleLedger(root).records_root()  # full generation validation
        current = ledger_ops._load_batch(root, batch["batch_id"])
        coordinator._validate_batch_integrity(root, current)
        coordinator._validate_dispatch(
            self.repo,
            coordinator._config(self.repo),
            root,
            current,
            ledger_ops._load_dispatch(root, review["dispatch_id"]),
        )

        tampered: dict[str, JsonObject] = {
            "context level does not match its numbers": {
                "context_pressure": [{**current["context_pressure"][0], "level": "ok"}]
            },
            "context record was edited": {
                "context_pressure": [
                    {**current["context_pressure"][0], "observed_tokens": 1}
                ]
            },
            "attention without a reason": {
                "needs_attention": True,
                "attention_reason": "",
            },
            "attention flag is not a boolean": {"needs_attention": "yes"},
        }
        for label, fields in tampered.items():
            with self.subTest(label), self.assertRaises(coordinator.CoordinatorError):
                coordinator._validate_batch_integrity(root, {**current, **fields})

    def test_architect_accept_pins_the_commit_plan_into_the_developer_brief(
        self,
    ) -> None:
        entries = [self._plan_entry("first", [1, 2]), self._plan_entry("second", [3])]
        batch_id = self._pinned(["one", "two", "three"], entries)

        record = self._batch_record(batch_id)
        self.assertEqual(record["commit_plan"], entries)
        self.assertEqual(
            record["coordinator_decisions"][-1]["commit_plan_sha256"],
            commit_plan.plan_sha256(entries),
        )
        brief = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(brief["commit_plan"], entries)

        self._start(brief["dispatch_id"])
        commits = [self._developer_commit(name)[0] for name in ("a", "b")]
        changed = git_utils._changed_files_between(
            self.repo, record["base_commit"], commits[-1]
        )
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, entries))),
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(retry["transition"]["next_action"], "developer-retry")
        self.assertEqual(retry["commit_plan"], entries)

    def test_architect_accept_refuses_a_plan_that_leaves_an_item_uncovered(
        self,
    ) -> None:
        self._assert_plan_refused(
            [self._plan_entry("first", [1]), self._plan_entry("second", [3])],
            r"no entry covers definition-of-done items \[2\]",
            "so every definition-of-done item 1..3 is covered",
        )

    def test_architect_accept_refuses_a_plan_naming_an_unknown_item(self) -> None:
        self._assert_plan_refused(
            [self._plan_entry("first", [1, 2]), self._plan_entry("second", [3, 4])],
            r"covers unknown definition-of-done items \[4\]",
            "name only definition-of-done items 1..3",
        )

    def test_developer_brief_without_a_pinned_plan_keeps_one_entry_per_item(
        self,
    ) -> None:
        items = ["one", "two", "three"]
        batch_id = self._plan_batch(items)["batch_id"]
        self._accepted_architect(batch_id)

        brief = self._dispatch(batch_id, "developer")["brief"]

        self.assertNotIn("commit_plan", self._batch_record(batch_id))
        self.assertEqual(
            brief["commit_plan"],
            [
                {
                    "id": f"step-{index}",
                    "summary": item,
                    "expected_paths": brief["write_paths"],
                    "covers": [index],
                }
                for index, item in enumerate(items, start=1)
            ],
        )

    def test_commit_plan_file_is_refused_outside_an_architect_accept(self) -> None:
        batch_id = self._plan_batch(["one"])["batch_id"]
        self._reported_architect(batch_id)
        plan_file = self._plan_file([self._plan_entry("only", [1])])
        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "only valid when accepting an architect report",
        ):
            self._decide(
                batch_id, "retry", reason_category="code", commit_plan_file=plan_file
            )
        self._decide(batch_id, "accept")
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("only")
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "only valid when accepting an architect report",
        ):
            self._decide(batch_id, "accept", commit_plan_file=plan_file)

        self.assertNotIn("commit_plan", self._batch_record(batch_id))

    def test_tampered_pinned_plan_is_refused(self) -> None:
        entries = [self._plan_entry("first", [1]), self._plan_entry("second", [2])]
        forged = {
            "edited after the accept": [{**entries[0], "covers": [1, 2]}],
            "never pinned": commit_plan.default_plan(["one", "two"], ["**"]),
        }
        for label, plan in forged.items():
            with self.subTest(label):
                self._reset()
                if label == "never pinned":
                    batch_id = self._plan_batch(["one", "two"])["batch_id"]
                    self._accepted_architect(batch_id)
                else:
                    batch_id = self._pinned(["one", "two"], entries)
                self._edit_batch(batch_id, commit_plan=plan)

                with self.assertRaisesRegex(
                    coordinator.CoordinatorError,
                    "does not match the plan pinned on the architect accept",
                ):
                    self._dispatch(batch_id, "developer")

    def test_issue_443_three_commits_with_a_pinned_three_entry_plan_are_accepted(
        self,
    ) -> None:
        entries = [
            self._plan_entry("contract", [1, 2]),
            self._plan_entry("rules", [3]),
            self._plan_entry("evidence", [4, 5]),
        ]
        batch_id = self._pinned(self.FIVE_ITEMS, entries)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b", "c")
        history = self._history()

        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, entries))),
            ),
        )
        decided = self._decide(batch_id, "accept")

        self.assertEqual(decided["next_action"], "risk-assessment")
        self.assertEqual(self._history(), history)

    def test_issue_443_three_commits_with_the_default_plan_and_a_justified_divergence_are_accepted(
        self,
    ) -> None:
        batch_id = self._plan_batch(self.FIVE_ITEMS)["batch_id"]
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(len(brief["commit_plan"]), 5)
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b", "c")
        history = self._history()

        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                **self._issue_443_divergence(brief, commits),
            ),
        )
        decided = self._decide(batch_id, "accept")

        self.assertEqual(decided["next_action"], "risk-assessment")
        self.assertEqual(self._history(), history)

    def test_manual_all_divergent_report_still_waits_for_a_human(self) -> None:
        brief = self._manual_developer(self.FIVE_ITEMS)
        report, commits = self._divergent_report(brief)

        result = self._submit(brief["dispatch_id"], report)

        self.assertNotIn("auto_accepted", result)
        self.assertNotIn(
            "decision", self._batch_record(self.batch_id)["dispatches"][-1]
        )
        decided = self._decide(self.batch_id, "accept")
        decision = decided["coordinator_decisions"][-1]
        self.assertEqual(decision["approved_by"], "Malove")
        self.assertEqual(
            decision["commit_plan_divergence"],
            self._expected_divergence(brief, commits),
        )
        self.assertNotIn("dod_not_covered", decision)

    def test_not_covered_report_refuses_accept_and_takes_override_with_a_note(
        self,
    ) -> None:
        brief = self._manual_developer(["one", "two", "three"])
        self._submit(brief["dispatch_id"], self._not_covered_report(brief))

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            r"definition-of-done items \[3\] are not covered",
        ) as caught:
            self._decide(self.batch_id, "accept")
        self.assertIn("override-warning", caught.exception.remedy)
        self.assertIn("retry", caught.exception.remedy)
        for note in (None, "none", " "):
            with self.subTest(note=note):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "requires a recorded note"
                ):
                    self._override(note)

        decided = self._override("item 3 is split into a follow-up issue")

        decision = decided["coordinator_decisions"][-1]
        self.assertEqual(decision["decision"], "override-warning")
        self.assertEqual(decision["note"], "item 3 is split into a follow-up issue")
        self.assertEqual(
            decision["dod_not_covered"],
            [{"dod_item": 3, "reason": "needs a product decision first"}],
        )
        self.assertEqual(
            decision["commit_plan_divergence"]["unclosed_entries"], ["step-3"]
        )
        self.assertEqual(decided["next_action"], "risk-assessment")

    def test_override_warning_without_a_warning_or_an_uncovered_item_is_refused(
        self,
    ) -> None:
        brief = self._manual_developer(self.FIVE_ITEMS)
        report, _ = self._divergent_report(brief)
        self._submit(brief["dispatch_id"], report)

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "only a recorded review warning, a not-covered definition-of-done item",
        ):
            self._override("looks fine")

    def test_absolute_or_parent_changed_files_are_still_refused_on_submit(self) -> None:
        brief = self._manual_developer(["one"], ["**"])
        report, _ = self._out_of_scope_report(brief)
        report["changed_files"] = ["../escape.py"]

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "must remain inside the repository"
        ):
            self._submit(brief["dispatch_id"], report)

    def test_brief_without_commit_plan_divergence_still_validates(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        root = ledger_ops._state_root(self._args(), self.repo)
        stored = ledger_ops._load_dispatch(root, brief["dispatch_id"])
        legacy = {
            key: value
            for key, value in stored.items()
            if key != "commit_plan_divergence"
        }
        forged = {**stored, "commit_plan_divergence": {"split_entries": []}}

        def validate(record: JsonObject) -> None:
            current = ledger_ops._load_batch(root, batch["batch_id"])
            current["dispatches"][0]["brief_sha256"] = hashlib.sha256(
                utils._canonical(record).encode("utf-8")
            ).hexdigest()
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, current, record
            )

        validate(legacy)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "commit_plan_divergence must be null"
        ):
            validate(forged)

    def test_a_findings_file_is_refused_outside_a_developer_accept(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))

        with self.assertRaises(coordinator.CoordinatorError) as architect:
            self._decide(
                batch["batch_id"], "accept", findings_file=self._findings_file()
            )
        self._decide(batch["batch_id"], "accept")
        self._reported_developer(batch["batch_id"])
        with self.assertRaises(coordinator.CoordinatorError) as retry:
            self._decide(
                batch["batch_id"],
                "retry",
                reason_category="code",
                findings_file=self._findings_file(),
            )

        for refused in (architect, retry):
            self.assertIn("--findings-file", refused.exception.message)
            self.assertIn("batch carry-over", refused.exception.remedy)
        self.assertNotIn("carried_items", self._batch_record(batch["batch_id"]))

    def test_a_malformed_findings_file_is_refused_before_anything_is_written(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        self._reported_developer(batch["batch_id"])
        before = self._batch_record(batch["batch_id"])

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "findings file is invalid"
        ):
            self._decide(
                batch["batch_id"],
                "accept",
                findings_file=self._findings_file({**self.FINDING, "files": []}),
            )

        self.assertEqual(self._batch_record(batch["batch_id"]), before)

    def test_a_carry_over_after_a_proposal_invalidates_its_approved_digest(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        _, candidate, changed = self._reported_developer(batch["batch_id"])
        self._decide(batch["batch_id"], "accept")
        self._assess(batch["batch_id"], candidate, changed)
        approved = self._propose(batch["batch_id"], "code-review", candidate=candidate)
        self.assertNotIn("carried_items_sha256", approved["transition"])

        self._carry_over(batch["batch_id"])

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "approval digest does not match"
        ):
            self._dispatch(
                batch["batch_id"],
                "code-review",
                candidate=candidate,
                digest=approved["transition_digest"],
            )
        self.assertEqual(
            [
                item["role"]
                for item in self._batch_record(batch["batch_id"])["dispatches"]
            ],
            ["architect", "developer"],
        )
        brief = self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
            "brief"
        ]
        self.assertNotEqual(brief["transition_digest"], approved["transition_digest"])
        self.assertEqual(
            [item["item_id"] for item in self._carried(brief)],
            ["coordinator-finding-1"],
        )
        self.assertEqual(
            brief["transition"]["carried_items_sha256"],
            operational_guards.carried_items_digest(brief["carried_items"]),
        )

    def test_carry_over_needs_an_accepted_developer_report_and_no_pending_one(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as unaccepted:
            self._carry_over(batch["batch_id"])
        self._reported_developer(batch["batch_id"])
        with self.assertRaises(coordinator.CoordinatorError) as pending:
            self._carry_over(batch["batch_id"])

        self.assertIn("accepted developer", unaccepted.exception.message)
        self.assertIn("--findings-file", pending.exception.remedy)
        self.assertNotIn("carried_items", self._batch_record(batch["batch_id"]))

    def test_a_patch_id_ignores_the_diff_configuration_and_skips_every_merge(
        self,
    ) -> None:
        def commit(name: str, text: str | None = None) -> str:
            (self.repo / f"{name}.txt").write_text(
                text or f"{name}\n", encoding="utf-8"
            )
            _git(self.repo, "add", f"{name}.txt")
            _git(self.repo, "commit", "-m", name)
            return _git(self.repo, "rev-parse", "HEAD")

        base = _git(self.repo, "rev-parse", "HEAD")
        change = commit("change")
        _git(self.repo, "checkout", "-b", "copy", base)
        _git(self.repo, "commit", "--allow-empty", "-m", "empty")
        empty = _git(self.repo, "rev-parse", "HEAD")
        copy = commit("change")
        _git(self.repo, "merge", "--no-commit", "--no-ff", change)
        evil = commit("change", "change\nevil\n")

        plain = git_utils._patch_id(self.repo, change)
        _git(self.repo, "config", "diff.noprefix", "true")

        self.assertIsNotNone(plain)
        self.assertEqual(
            (
                git_utils._patch_id(self.repo, change),
                git_utils._patch_id(self.repo, copy),
            ),
            (plain, plain),
        )
        self.assertIsNone(git_utils._patch_id(self.repo, empty))
        # An evil merge carries its own change, yet a merge never gets a patch-id.
        self.assertEqual(
            len(_git(self.repo, "show", "--format=%P", "-s", evil).split()), 2
        )
        self.assertIsNone(git_utils._patch_id(self.repo, evil))

    def test_incomplete_items_are_validated_with_a_remedy(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        item = dict(INCOMPLETE_ITEM)
        for invalid, fragment in (
            ("one item", "must be a list"),
            (["text"], "invalid schema"),
            ([{"brief_item": "b", "target_role": "developer"}], "invalid schema"),
            ([{**item, "severity": "high"}], "invalid schema"),
            ([{**item, "reason": "  "}], "reason must be a non-empty string"),
            ([{**item, "brief_item": "x" * 1_601}], "brief_item exceeds"),
            ([{**item, "reason": "не успел"}], "must be written in English"),
            ([{**item, "target_role": "designer"}], "target_role 'designer'"),
            ([{**item, "target_role": "verification"}], "target_role 'verification'"),
            (
                [{**item, "tooling_blocker": {"tool": "hook"}}],
                "entry 1 tooling_blocker must carry exactly",
            ),
            (
                [{**item, "tooling_blocker": {**TOOLING_BLOCKER, "command": " "}}],
                "entry 1 tooling_blocker command must be a non-empty string",
            ),
        ):
            with self.subTest(invalid=invalid):
                report = self._base_report(brief, "architect", incomplete_items=invalid)
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    self._submit(brief["dispatch_id"], report)
                self.assertIn("incomplete_items", raised.exception.message)
                self.assertIn(fragment, raised.exception.message)
                self.assertTrue(raised.exception.remedy.strip())
        with self.assertRaises(coordinator.CoordinatorError) as unknown:
            self._submit(
                brief["dispatch_id"],
                self._base_report(
                    brief,
                    "architect",
                    incomplete_items=[{**item, "target_role": "designer"}],
                ),
            )
        self.assertIn("architect, developer, code-review", unknown.exception.remedy)
        self.assertNotIn("qa", unknown.exception.remedy)
        tooled = {
            **item,
            "target_role": "architect",
            "tooling_blocker": {
                "tool": "safety-classifier",
                "command": "rg -n rollback services/",
                "message": "The action was interrupted by the safety classifier",
            },
        }

        submitted = self._submit(
            brief["dispatch_id"],
            self._base_report(brief, "architect", incomplete_items=[item, tooled]),
        )

        self.assertEqual(submitted["state"], "reported")
        stored = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(stored["incomplete_items"], [item, tooled])
        markdown = (
            self._stored(submitted["report"])
            .with_suffix(".md")
            .read_text(encoding="utf-8")
        )
        self.assertIn(f"[developer] {item['brief_item']}: {item['reason']}", markdown)
        self.assertIn("tooling blocker: safety-classifier", markdown)

    def test_incomplete_items_are_limited_to_read_only_stages_and_their_targets(
        self,
    ) -> None:
        read_only = {"mode": "read-only"}
        for stage, role, target, allowed in (
            ("architect", read_only, "code-review", True),
            ("verification", read_only, "code-review", True),
            ("code-review", read_only, "code-review", True),
            ("architect", read_only, "qa", False),
            ("code-review", read_only, "qa", False),
            ("qa", read_only, "qa", False),
            ("qa", read_only, "developer", False),
            ("code-review", read_only, "architect", False),
            ("verification", read_only, "developer", False),
            ("developer", {"mode": "write"}, "developer", False),
        ):
            report = {
                "role": stage,
                "incomplete_items": [{**INCOMPLETE_ITEM, "target_role": target}],
            }
            with self.subTest(stage=stage, target=target):
                if allowed:
                    reports._validate_incomplete_items(report, role)
                    continue
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    reports._validate_incomplete_items(report, role)
                self.assertIn("incomplete_items", raised.exception.message)
                self.assertTrue(raised.exception.remedy.strip())

    def test_a_plain_accept_of_a_report_with_incomplete_items_is_refused(
        self,
    ) -> None:
        self._reported_architect_with_items()
        before = self._batch_record(self.batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as raised:
            self._decide(self.batch_id, "accept")

        self.assertIn("1 brief item(s) undone", raised.exception.message)
        self.assertIn("--carry-incomplete", raised.exception.remedy)
        self.assertIn("--narrowed", raised.exception.remedy)
        self.assertEqual(self._batch_record(self.batch_id), before)

    def test_carry_incomplete_needs_items_an_accept_and_a_later_target_role(
        self,
    ) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._reported_architect(batch_id)
        with self.assertRaises(coordinator.CoordinatorError) as clean:
            self._decide(batch_id, "accept", carry_incomplete=True)
        self._reset()
        self._reported_architect_with_items()
        with self.assertRaises(coordinator.CoordinatorError) as retried:
            self._decide(self.batch_id, "retry", carry_incomplete=True)
        self._reset()
        self._reported_architect_with_items(
            dict(INCOMPLETE_ITEM), {**INCOMPLETE_ITEM, "target_role": "architect"}
        )
        before = self._batch_record(self.batch_id)

        with self.assertRaises(coordinator.CoordinatorError) as own:
            self._decide(self.batch_id, "accept", carry_incomplete=True)

        for refused in (clean, retried):
            self.assertIn("--carry-incomplete", refused.exception.message)
        self.assertIn(
            "incomplete items [2] target the architect", own.exception.message
        )
        self.assertIn("--decision retry --narrowed", own.exception.remedy)
        self.assertEqual(self._batch_record(self.batch_id), before)

    def test_an_accept_with_carry_incomplete_hands_items_on_until_their_role_is_accepted(
        self,
    ) -> None:
        architect = self._reported_architect_with_items()

        decided = self._decide(self.batch_id, "accept", carry_incomplete=True)

        decision = decided["coordinator_decisions"][-1]
        routing = dict(decision["routing"])
        self.assertTrue(routing.pop("rationale").strip())
        self.assertEqual(
            routing,
            {
                "route": "carry-over",
                "previous_role": "architect",
                "reason_category": None,
                "next_role": "developer",
                "next_action": "developer",
                "candidate_commit": None,
                "carried_item_ids": ["incomplete-item-1"],
            },
        )
        self.assertNotIn("next_role", decision)
        self.assertEqual(decided["next_action"], "developer")
        self.assertNotIn("carried_items", decided, "nothing is stored on the batch")
        audit = self._decision_audits(self.batch_id)[-1]
        self.assertEqual((audit["decision"], audit["route"]), ("accept", "carry-over"))
        expected = self._incomplete(
            architect,
            {
                "item_id": "incomplete-item-1",
                "target_role": "developer",
                "route": "carry-over",
            },
        )

        developer = self._dispatch(self.batch_id, "developer")["brief"]

        self.assertEqual(developer["carried_items"], expected)
        self.assertEqual(
            developer["transition"]["carried_items_sha256"],
            operational_guards.carried_items_digest(expected),
        )
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(developer, candidate, changed),
        )
        self._decide(self.batch_id, "retry", reason_category="code")
        retry = self._dispatch(self.batch_id, "developer")["brief"]
        self.assertEqual(retry["carried_items"], expected, "a retry leaves it open")
        self._start(retry["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        fixed = git_utils._changed_files_between(
            self.repo, self._batch_record(self.batch_id)["base_commit"], fix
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

        done = self._decide(self.batch_id, "accept")

        self.assertEqual(
            carried_items.open_incomplete_items(self._root(), done, "developer"), []
        )

    def test_issue_443_an_architect_that_left_one_item_undone_reruns_on_that_item_only(
        self,
    ) -> None:
        """Regression for #443 (situation 6 of #479): the safety classifier interrupted the
        architect on one brief item, and the only way forward was to re-run the whole architect
        assignment. Now the report lists that item, a narrowed retry re-runs the architect on it
        alone as a tooling-retry, and no developer retry is spent."""
        interrupted = {
            **INCOMPLETE_ITEM,
            "target_role": "architect",
            "tooling_blocker": {
                "tool": "safety-classifier",
                "command": "rg -n rollback services/",
                "message": "The action was interrupted by the safety classifier",
            },
        }
        first = self._reported_architect_with_items(interrupted)

        retried = self._decide(self.batch_id, "retry", narrowed=True)

        routing = self._assert_route(
            retried,
            role="architect",
            action="architect",
            category="tooling",
            candidate=None,
            route="tooling-retry",
        )
        self.assertEqual(routing["carried_item_ids"], ["incomplete-item-1"])
        self.assertEqual(decisions._developer_retry_count(retried), 0)
        self.assertFalse(retried.get("needs_attention", False))
        narrowed = self._dispatch(self.batch_id, "architect")["brief"]
        self.assertEqual(
            narrowed["carried_items"],
            self._incomplete(
                first,
                {
                    "item_id": "incomplete-item-1",
                    "target_role": "architect",
                    "route": "tooling-retry",
                    "reason_category": "tooling",
                },
            ),
        )
        self.assertEqual(narrowed["definition_of_done"], first["definition_of_done"])
        self._start(narrowed["dispatch_id"])
        self._submit(narrowed["dispatch_id"], self._base_report(narrowed, "architect"))

        accepted = self._decide(self.batch_id, "accept")

        self.assertEqual(accepted["next_action"], "developer")
        self.assertEqual(
            [entry["role"] for entry in accepted["dispatches"]],
            ["architect", "architect"],
        )
        developer = self._dispatch(self.batch_id, "developer")["brief"]
        self.assertEqual(developer["carried_items"], {})

    def test_an_unknown_reason_stops_the_automatic_path_for_good(self) -> None:
        """no-automatic-route: nothing structured explains the blocked report."""
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "the work could not continue",
                },
                checks_run=self._checks(developer, "not_run"),
            ),
        )

        result = self._auto_decide()

        self._assert_stopped(result, "no-automatic-route", "unknown-reason")
        self.assertIsNone(result["decision"])
        stored = self._batch_record(self.batch_id)
        self.assertNotIn("decision", stored["dispatches"][-1])
        again = self._auto_decide()
        self.assertEqual(again["outcome"], "stopped")
        # A human resumes the report boundary before deciding; the stop stays historical.
        coordinator.resume_stopped_batch(
            self._args(
                batch=self.batch_id, note="inspect unknown blocker", **self._approval()
            )
        )
        decided = self._decide(self.batch_id, "block")
        self.assertEqual(decided["state"], "blocked")

    def test_a_plan_file_that_differs_from_the_reported_plan_stops_on_its_gate(
        self,
    ) -> None:
        self._auto_batch(definition_of_done=["one", "two"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            {
                **self._base_report(
                    architect,
                    "architect",
                    risks={"status": "present", "details": "an own plan"},
                ),
                "commit_plan": [self._plan_entry("first", [1, 2])],
            },
        )
        other = self._plan_file(
            [self._plan_entry("first", [1]), self._plan_entry("second", [2])]
        )

        result = self._auto_decide(commit_plan_file=other)

        self._assert_stopped(result, "integrity-failure", "deterministic-gate-failed")
        self.assertIn(
            "differs",
            self._batch_record(self.batch_id)["auto_stop"]["evidence"]["refused"],
        )

    def test_a_plan_file_outside_the_repository_names_the_staging_path(self) -> None:
        self._auto_batch()
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "an own plan"},
            ),
        )
        plan = {"commit_plan": [self._plan_entry("first", [1])]}
        with tempfile.TemporaryDirectory() as outside:
            path = Path(outside) / "plan.json"
            path.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                self._auto_decide(commit_plan_file=str(path))
        inbox = ".harness/.sandboxes/scratch/inbox"
        self.assertIn(inbox, refused.exception.message.replace("\\", "/"))
        self.assertIn(inbox, refused.exception.remedy.replace("\\", "/"))
        self.assertNotIn(
            "decision", self._batch_record(self.batch_id)["dispatches"][-1]
        )

        session = (
            self.repo / ".harness/.sandboxes/scratch/sessions/s-1/scratchpad/plan.json"
        )
        session.parent.mkdir(parents=True)
        session.write_text(json.dumps(plan), encoding="utf-8")
        self.assertEqual(
            self._auto_decide(commit_plan_file=str(session))["decision"], "accept"
        )

    def test_an_unreadable_commit_plan_file_is_refused_without_a_stop(self) -> None:
        """A missing or invalid plan file is a session input error, not a failed gate."""
        self._auto_batch(allowed_path=["services/**"])
        architect = self._auto_dispatch("architect")
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"],
            self._base_report(
                architect,
                "architect",
                risks={"status": "present", "details": "an own plan"},
            ),
        )
        broken = workspace._prepare_agent_inbox(self.repo) / "broken-plan.json"
        broken.write_text("{not json", encoding="utf-8")
        for plan_file in (str(broken.with_name("missing-plan.json")), str(broken)):
            with (
                self.subTest(plan_file=plan_file),
                self.assertRaises(coordinator.CoordinatorError),
            ):
                self._auto_decide(commit_plan_file=plan_file)
            stored = self._batch_record(self.batch_id)
            self.assertNotIn("auto_stop", stored)
            self.assertNotIn("decision", stored["dispatches"][-1])

        decided = self._auto_decide(
            commit_plan_file=self._plan_file([self._plan_entry("first", [1])])
        )

        self.assertEqual(decided["decision"], "accept")

    def test_a_model_mismatch_is_an_integrity_stop_before_the_dead_end(self) -> None:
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
        root = ledger_ops._state_root(self._args(), self.repo)
        batch = self._batch_record(self.batch_id)

        stops = auto_policy.fact_stops(
            self.repo, root, config._config(self.repo), batch, coordinator._now()
        )

        self.assertEqual(
            [(stop.category, stop.reason) for stop in stops],
            [
                ("integrity-failure", "model-mismatch"),
                ("no-automatic-route", "abandon-dead-end"),
            ],
        )

    def test_a_worktree_mismatch_is_an_integrity_stop(self) -> None:
        """integrity-failure: the worker attested another worktree than its brief."""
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
                    model="sonnet",
                    worktree=str(self.repo),
                )
            )

        coordinator.auto_decide(self._args(batch=self.batch_id))
        rendered = coordinator.auto_report(self._args(batch=self.batch_id))

        stop = self._batch_record(self.batch_id)["auto_stop"]
        self.assertEqual(
            (stop["category"], stop["reason"], rendered["report"]["stop"]),
            ("integrity-failure", "worktree-mismatch", stop),
        )

    def test_a_changed_harness_runtime_is_an_integrity_stop(self) -> None:
        """integrity-failure: the installed harness runtime no longer matches the batch pin."""
        self._auto_architect_report()

        with mock.patch.object(workspace, "_runtime_matches", return_value=False):
            result = self._auto_decide()

        self._assert_stopped(result, "integrity-failure", "harness-snapshot-changed")

    def test_a_ledger_that_fails_validation_is_a_stop_that_is_never_recorded(
        self,
    ) -> None:
        """integrity-failure: the stop is shown, and the failing ledger stays unwritten."""
        self._auto_architect_report()
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        with ledger_ops._ledger_lock(ledger):
            record = ledger_ops._load_batch(root, self.batch_id)
            record["auto_decisions"][0]["rationale"] = "rewritten"
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(record))

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._auto_decide()

        self.assertIn("ledger-validation-failed", refused.exception.message)
        rendered = coordinator.auto_report(self._args(batch=self.batch_id))
        self.assertEqual(
            (rendered["recorded"], rendered["stop"]["reason"]),
            (False, "ledger-validation-failed"),
        )
        stored = self._batch_record(self.batch_id)
        self.assertNotIn("auto_stop", stored)
        self.assertNotIn("decision", stored["dispatches"][-1])
