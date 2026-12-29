"""Coordinator ledger migration, lock release, and pinned runtime snapshot tests."""

from __future__ import annotations
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest import mock
from harness.fmea.ids import FmeaId
from harness.orchestration.core.constants import BatchState
from harness.orchestration import (
    contract,
    coordinator,
    coordinator_cli,
    hook_policy,
    operational_guards,
    qa_lane,
)
from harness.orchestration.core import config, constants, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    LifecycleLedger,
    ledger_admin,
    ledger_ops,
)
from harness.orchestration.workflow import (
    commit_plan,
    dispatch,
    qa_integration,
    reports,
)
from .legacy_state import seed_file_ledger

from tests.orchestration._coordinator_harness import (
    ORCHESTRATION_ROOT,
    CoordinatorLedgerMigrationBase,
    _git,
    _init_repo,
    _ns,
)


class CoordinatorLedgerMigrationTests(CoordinatorLedgerMigrationBase):
    def test_batch_create_writes_immutable_batch_and_plan_records(self) -> None:
        batch = self._create_batch(goal="Freeze project memory")
        records = self._records_root()

        batch_path = records / "batches" / f"{batch['batch_id']}.json"
        plan_path = records / "plans" / f"{batch['batch_id']}.json"
        self.assertTrue(batch_path.is_file())
        self.assertTrue(plan_path.is_file())
        on_disk = coordinator._read_object(batch_path, "batch")
        self.assertEqual(on_disk["state"], "planned")
        self.assertEqual(on_disk["dispatches"], [])
        self.assertEqual(on_disk["goal"], "Freeze project memory")
        plan = coordinator._read_object(plan_path, "plan")
        self.assertEqual(plan["goal"], "Freeze project memory")
        on_disk["goal"] = "Changed goal"
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "goal does not match"
        ):
            coordinator._validate_batch_integrity(self.state_dir, on_disk)

    def test_dispatch_command_resolves_its_batch_pinned_runtime(self) -> None:
        (self.repo / ".harness" / "orchestration" / "coordinator.py").write_text(
            "# pinned entry point\n", encoding="utf-8"
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch_id = self._create_architect_dispatch(batch["batch_id"])["dispatch_id"]
        args = _ns(
            repo=str(self.repo), state_dir=str(self.state_dir), dispatch=dispatch_id
        )
        self.assertIsNone(coordinator.pinned_runtime_command(args))

        (
            self.repo / ".harness" / "orchestration" / "roles" / "architect.md"
        ).write_text("reinstalled\n", encoding="utf-8")

        command = coordinator.pinned_runtime_command(args)
        assert command is not None
        self.assertEqual(
            Path(command[3])
            .relative_to(self.state_dir / workspace.RUNTIMES_DIR)
            .parts[1:],
            ("harness", "orchestration", "coordinator.py"),
        )

    def test_file_command_resolves_its_payload_dispatch_pinned_runtime(self) -> None:
        """report submit, dispatch checkpoint and dispatch telemetry name their dispatch only
        inside --file, so the batch is resolved from that payload (#377)."""
        (self.repo / ".harness" / "orchestration" / "coordinator.py").write_text(
            "# pinned entry point\n", encoding="utf-8"
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch_id = self._create_architect_dispatch(batch["batch_id"])["dispatch_id"]
        payload = workspace._prepare_agent_inbox(self.repo) / f"{dispatch_id}.json"
        payload.write_text(json.dumps({"dispatch_id": dispatch_id}), encoding="utf-8")
        args = _ns(
            repo=str(self.repo), state_dir=str(self.state_dir), file=str(payload)
        )
        (
            self.repo / ".harness" / "orchestration" / "roles" / "architect.md"
        ).write_text("reinstalled\n", encoding="utf-8")

        self.assertIsNotNone(coordinator.pinned_runtime_command(args))
        # A payload naming no readable dispatch is the command's own error to report.
        for unreadable in (
            "not json",
            "[]",
            "{}",
            '{"dispatch_id": "dispatch-missing"}',
        ):
            with self.subTest(payload=unreadable):
                payload.write_text(unreadable, encoding="utf-8")
                self.assertIsNone(coordinator.pinned_runtime_command(args))

    def test_compact_submit_drops_compact_for_a_pinned_runtime_that_refuses_it(
        self,
    ) -> None:
        """A batch pinned before the compact receipt runs a parser without --compact."""
        submit, forwarded = self._pinned_compact_submit("# pinned entry point\n")

        self.assertEqual(forwarded, [part for part in submit if part != "--compact"])

    def test_compact_submit_keeps_compact_for_a_pinned_runtime_that_accepts_it(
        self,
    ) -> None:
        submit, forwarded = self._pinned_compact_submit(
            "import sys\n"
            "if '--help' in sys.argv:\n"
            "    print('  --compact  return a worker receipt')\n"
            "    raise SystemExit(0)\n"
        )

        self.assertEqual(forwarded, submit)

    def test_schema_upgrade_waits_for_batches_pinned_to_another_runtime(self) -> None:
        batch = self._create_batch()
        args = _ns(repo=str(self.repo), state_dir=str(self.state_dir))
        architect = self.repo / ".harness" / "orchestration" / "roles" / "architect.md"
        original = architect.read_text(encoding="utf-8")
        architect.write_text("reinstalled\n", encoding="utf-8")

        with mock.patch("harness.orchestration.ledger.lifecycle.LEDGER_VERSION", 99):
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                coordinator.migrate_ledger(args)
            self.assertIn(batch["batch_id"], refused.exception.message)

            architect.write_text(original, encoding="utf-8")
            self.assertTrue(coordinator.migrate_ledger(args)["migrated"])

    def test_batch_approve_transitions_state_via_ledger_replace(self) -> None:
        batch = self._create_batch()

        approved = self._approve_batch(batch["batch_id"])

        self.assertEqual(approved["state"], "awaiting-approval")
        self.assertEqual(approved["coordinator_approval"]["approved_by"], "Malove")
        on_disk = coordinator._read_object(
            self._records_root() / "batches" / f"{batch['batch_id']}.json",
            "batch",
        )
        self.assertEqual(on_disk["state"], "awaiting-approval")

    def test_dispatch_create_writes_dispatch_and_dispatch_status_records(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]

        records = self._records_root()
        self.assertTrue((records / "dispatches" / f"{dispatch_id}.json").is_file())
        self.assertTrue((records / "dispatch-status" / f"{dispatch_id}.json").is_file())
        on_disk_dispatch = coordinator._read_object(
            records / "dispatches" / f"{dispatch_id}.json", "dispatch"
        )
        self.assertEqual(on_disk_dispatch["batch_id"], batch["batch_id"])
        on_disk_status = coordinator._read_object(
            records / "dispatch-status" / f"{dispatch_id}.json", "status"
        )
        self.assertEqual(on_disk_status["dispatch_id"], dispatch_id)
        self.assertEqual(on_disk_status["state"], "approved")
        self.assertEqual(
            on_disk_dispatch["liveness"],
            {
                "heartbeat_every_seconds": 300,
                "stale_after_seconds": 3600,
                "startup_timeout_seconds": 120,
            },
        )

    def test_clean_base_context_package_starts_with_expected_scope_file(self) -> None:
        task_file = self.repo / "services" / "x.py"
        task_file.parent.mkdir()
        task_file.write_text("def target() -> None:\n    pass\n", encoding="utf-8")
        _git(self.repo, "add", "services/x.py")
        _git(self.repo, "commit", "-m", "Add target file")
        _git(self.repo, "push", "origin", "master")
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])

        package_id = dispatch["brief"]["context_package_id"]
        package = coordinator._read_object(
            self._records_root() / "context-packages" / f"{package_id}.json",
            "context package",
        )
        paths = [item["path"] for item in package["starting_files"]]
        self.assertIn("services/x.py", paths)

    def test_dispatch_send_returns_the_frozen_heartbeat_cadence(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])

        sent = coordinator.send_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch["dispatch_id"],
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )

        self.assertEqual(
            sent["heartbeat"],
            {
                "every_seconds": 300,
                "stale_after_seconds": 3600,
                "instruction": (
                    "after self-report, send dispatch heartbeat now and at least once per "
                    "300 seconds while working"
                ),
            },
        )

    def test_dispatch_report_and_decision_round_trip(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]

        coordinator.send_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )
        coordinator.self_report_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                model="sonnet",
                worktree=str(self.tmp / "worktree"),
            )
        )

        report = {
            "dispatch_id": dispatch_id,
            "ticket": batch["ticket"],
            "role": "architect",
            "outcome": "completed",
            "output": "architecture decision recorded",
            "commit_sha": "not applicable — read-only role",
            "changed_files": [],
            # The architect owns no verification gate, so its brief approves no commands.
            "checks_run": [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "dispatch developer",
            "report_language": "ru",
        }
        # A report is staged inside the project, at the absolute path the brief names, so the
        # evidence a human later looks for is in the repository and not in a guessed folder.
        stray_file = self.tmp / "report.json"
        stray_file.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.submit_report(
                _ns(
                    repo=str(self.repo),
                    state_dir=str(self.state_dir),
                    file=str(stray_file),
                )
            )

        report_file = workspace._prepare_agent_inbox(self.repo) / f"{dispatch_id}.json"
        report_file.write_text(json.dumps(report), encoding="utf-8")

        submitted = coordinator.submit_report(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                file=str(report_file),
            )
        )
        self.assertEqual(submitted["state"], "reported")

        decision = coordinator.decide_batch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                batch=batch["batch_id"],
                decision="accept",
                approved_by="Malove",
                approved_at="2026-09-17T00:01:00+00:00",
                note=None,
            )
        )
        self.assertEqual(decision["next_action"], "developer")
        on_disk_status = coordinator._read_object(
            self._records_root() / "dispatch-status" / f"{dispatch_id}.json",
            "status",
        )
        self.assertEqual(on_disk_status["state"], "reported")

    def test_mark_batch_not_required_is_terminal_and_recommends_wontfix(self) -> None:
        batch = self._create_batch(ticket="#238")
        self._approve_batch(batch["batch_id"])

        resolved = coordinator.mark_batch_not_required(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                batch=batch["batch_id"],
                approved_by="Malove",
                approved_at="2026-09-17T00:01:00+00:00",
                reason="The pinned snapshot already satisfies every definition-of-done item.",
            )
        )

        self.assertEqual(resolved["state"], "completed")
        self.assertEqual(resolved["tracker_resolution"], "resolution::wontfix")
        listed = coordinator.list_batches(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                ticket="#238",
                state=None,
                open=True,
            )
        )
        self.assertEqual(listed["batches"], [])

    def test_ordinary_write_report_still_rejects_an_empty_diff(self) -> None:
        report = {
            "dispatch_id": "dispatch-123",
            "ticket": "#238",
            "role": "developer",
            "outcome": "completed",
            "output": "no change",
            "commit_sha": "not applicable",
            "changed_files": [],
            "checks_run": [{"command": "true", "result": "pass", "evidence": "passed"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
            "report_language": "ru",
        }
        dispatch = {
            "dispatch_id": "dispatch-123",
            "ticket": "#238",
            "role": "developer",
            "verification_commands": ["true"],
            "write_paths": ["**"],
        }

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator._validate_report(report, dispatch, {"mode": "write"})

        self.assertEqual(
            caught.exception.message,
            "write-role completion reports require commit_sha and changed_files",
        )

    def test_only_a_developer_report_may_change_files_outside_write_paths(
        self,
    ) -> None:
        report, dispatch = self._scoped_write_report(["services/b.py"])

        coordinator._validate_report(
            report, dispatch, {"mode": "write", "name": "developer"}
        )
        self.assertEqual(
            reports.report_scope_warnings(report, dispatch), ["services/b.py"]
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "must remain inside the approved scope"
        ):
            coordinator._validate_report(
                report, dispatch, {"mode": "write", "name": "conflict-resolver"}
            )

    def test_scope_matching_follows_the_glob_semantics_of_write_paths(self) -> None:
        report, dispatch = self._scoped_write_report(
            ["services/a.py", "docs/guide/intro.md"]
        )
        dispatch["write_paths"] = ["services/*.py", "docs/**"]

        self.assertEqual(reports.report_scope_warnings(report, dispatch), [])
        self.assertEqual(
            commit_plan.paths_outside_scope(
                [{"expected_paths": ["services/a.py", "tools/x.py", "tools/x.py"]}],
                ["services/*.py"],
            ),
            ["tools/x.py"],
        )
        self.assertEqual(
            commit_plan.paths_outside_scope([{"expected_paths": ["tools/x.py"]}], None),
            [],
        )

    def test_absolute_changed_files_are_refused_even_for_a_developer(self) -> None:
        report, dispatch = self._scoped_write_report(["/etc/passwd"])

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "must remain inside the repository"
        ):
            coordinator._validate_report(
                report, dispatch, {"mode": "write", "name": "developer"}
            )

    def test_checkpoint_changed_files_outside_write_paths_are_still_refused(
        self,
    ) -> None:
        _, dispatch = self._scoped_write_report([])
        checkpoint: JsonObject = {
            "dispatch_id": "dispatch-123",
            "commit_sha": "a" * 40,
            "changed_files": ["services/b.py"],
            "remaining_definition_of_done": "none",
            "passing_checks": "none",
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "context_package_id": "pkg",
        }

        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "checkpoint changed_files must remain inside the approved scope",
        ):
            reports._validate_checkpoint(
                checkpoint,
                dispatch,
                {"mode": "write", "name": "developer"},
                self.repo,
                None,
                self.state_dir,
                {},
            )

    def test_decision_packet_cli_accepts_a_commit_plan_file(self) -> None:
        parsed = coordinator.parser().parse_args(
            [
                "batch",
                "decision-packet",
                "--batch",
                "b1",
                "--commit-plan-file",
                "plan.json",
            ]
        )

        self.assertIs(parsed.handler, coordinator.decision_packet)
        self.assertEqual(parsed.commit_plan_file, "plan.json")

    def test_commit_plan_is_not_checked_against_git_without_a_repository(self) -> None:
        # Without a repository there is no history to map commits against: validation must not
        # reach the Git-backed commit_map check (it used to fail on an unbound commit).
        report = {
            "dispatch_id": "dispatch-123",
            "ticket": "#238",
            "role": "developer",
            "outcome": "completed",
            "output": "done",
            "commit_sha": "a" * 40,
            "changed_files": ["src/app.py"],
            "checks_run": [{"command": "true", "result": "pass", "evidence": "passed"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
            "report_language": "ru",
            "commit_map": [{"commit_sha": "a" * 40, "plan_entry_id": "step-1"}],
        }
        dispatch = {
            "dispatch_id": "dispatch-123",
            "ticket": "#238",
            "role": "developer",
            "verification_commands": ["true"],
            "write_paths": ["**"],
            "commit_plan": [{"id": "step-1"}],
        }

        coordinator._validate_report(
            report, dispatch, {"mode": "write", "name": "developer"}
        )

    def test_qa_lane_workflow_adapter_has_no_path_builders(self) -> None:
        """The batch adapter exposes workflow operations; queue and lease need none of them."""
        ops = qa_integration._ops()
        for name in (
            "_repo",
            "_candidate_commit",
            "_batch_for_ticket_branch",
            "_accepted_qa_for_candidate",
            "_load_batch",
            "_validate_batch_integrity",
            "_validate_dispatch",
            "_config",
            "_load_dispatch_status",
            "_validate_report",
            "_role",
            "_persist_report",
            "_load_dispatch",
            "_approval",
        ):
            self.assertTrue(
                hasattr(ops, name), f"{name} must be available for batch QA"
            )
        for name in (
            "CoordinatorError",
            "STATE_REL",
            "_read_object",
            "QA_QUEUE_FIELDS",
            "QA_LEASE_FIELDS",
            "_safe_id",
            "_non_empty",
            "_now",
            "_moment",
            "_replace",
            "_ledger_for_path",
            "_batch_path",
            "_dispatch_status_path",
        ):
            self.assertFalse(
                hasattr(ops, name), f"{name} belongs outside the QA adapter"
            )
        for operation in (
            qa_lane.acquire,
            qa_lane.release,
            qa_lane.withdraw,
            qa_lane.status,
        ):
            self.assertNotIn("ops", inspect.signature(operation).parameters)

    def test_adaptive_continuation_policy_resolves_context_warn_ratio(self) -> None:
        self.assertEqual(
            config._adaptive_continuation_policy({})["context_warn_ratio"], 0.8
        )
        self.assertEqual(
            config._adaptive_continuation_policy(
                {"adaptive_continuation_policy": {"context_warn_ratio": 0.5}}
            )["context_warn_ratio"],
            0.5,
        )
        self.assertEqual(
            config._adaptive_continuation_policy(
                {"adaptive_continuation_policy": {"context_warn_ratio": 1}}
            )["context_warn_ratio"],
            1,
        )
        for invalid in (0, 1.5, "0.5", True, -0.1):
            resolved = config._adaptive_continuation_policy(
                {"adaptive_continuation_policy": {"context_warn_ratio": invalid}}
            )
            self.assertEqual(
                resolved["context_warn_ratio"],
                0.8,
                f"{invalid!r} should fall back to default",
            )

    def test_record_telemetry_returns_context_advisory_levels(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]

        ok = self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=50_000,
                recorded_at="2026-09-18T00:00:00+00:00",
            )
        )
        self.assertEqual(
            ok["context_advisory"],
            {"level": "ok", "limit": 150_000, "warn_at": 120_000, "observed": 50_000},
        )

        warn = self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=130_000,
                recorded_at="2026-09-18T00:01:00+00:00",
            )
        )
        self.assertEqual(
            warn["context_advisory"],
            {
                "level": "warn",
                "limit": 150_000,
                "warn_at": 120_000,
                "observed": 130_000,
            },
        )

        over = self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=150_000,
                recorded_at="2026-09-18T00:02:00+00:00",
            )
        )
        self.assertEqual(over["context_advisory"]["level"], "over")

        null_observed = self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=None,
                recorded_at="2026-09-18T00:03:00+00:00",
            )
        )
        self.assertEqual(
            null_observed["context_advisory"],
            {"level": "ok", "limit": 150_000, "warn_at": 120_000, "observed": None},
        )

    def test_record_telemetry_context_advisory_is_not_persisted(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]

        self._record_telemetry(
            self._telemetry_payload(dispatch_id, max_context_tokens=130_000)
        )

        on_disk_batch = coordinator._read_object(
            self._records_root() / "batches" / f"{batch['batch_id']}.json",
            "batch",
        )
        telemetry_records = on_disk_batch.get("telemetry", [])
        self.assertEqual(len(telemetry_records), 1)
        self.assertNotIn("context_advisory", telemetry_records[0])
        self.assertEqual(
            set(telemetry_records[0]) - {"telemetry_id", "record_sha256"},
            constants.TELEMETRY_FIELDS,
        )

    def test_dispatch_status_reports_latest_telemetry_and_context_advisory(
        self,
    ) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]

        self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=50_000,
                recorded_at="2026-09-18T00:00:00+00:00",
            )
        )
        self._record_telemetry(
            self._telemetry_payload(
                dispatch_id,
                max_context_tokens=130_000,
                recorded_at="2026-09-18T00:05:00+00:00",
            )
        )

        status = coordinator.dispatch_status(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=None,
                batch=batch["batch_id"],
                stale_after=900,
            )
        )
        entry = status["dispatches"][0]
        self.assertEqual(entry["telemetry"]["max_context_tokens"], 130_000)
        self.assertEqual(
            entry["context_advisory"],
            {
                "level": "warn",
                "limit": 150_000,
                "warn_at": 120_000,
                "observed": 130_000,
            },
        )

    def test_dispatch_status_context_advisory_ok_when_no_telemetry(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        self._create_architect_dispatch(batch["batch_id"])

        status = coordinator.dispatch_status(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=None,
                batch=batch["batch_id"],
                stale_after=900,
            )
        )
        entry = status["dispatches"][0]
        self.assertIsNone(entry["telemetry"])
        self.assertEqual(
            entry["context_advisory"],
            {"level": "ok", "limit": 150_000, "warn_at": 120_000, "observed": None},
        )

    def test_heartbeat_dispatch_records_context_tokens_probe_in_extra(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]
        coordinator.send_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )

        result = coordinator.heartbeat_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                note=None,
                context_tokens=142_000,
                context_source="probe",
            )
        )
        self.assertEqual(result["context_tokens"], 142_000)
        self.assertEqual(result["context_source"], "probe")
        on_disk = coordinator._read_object(
            self._records_root() / "dispatch-status" / f"{dispatch_id}.json",
            "status",
        )
        self.assertEqual(on_disk["context_tokens"], 142_000)
        self.assertEqual(on_disk["context_source"], "probe")

    def test_heartbeat_dispatch_without_context_tokens_omits_extra_fields(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]
        coordinator.send_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )

        result = coordinator.heartbeat_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                note=None,
                context_tokens=None,
                context_source=None,
            )
        )
        self.assertNotIn("context_tokens", result)
        self.assertNotIn("context_source", result)
        on_disk = coordinator._read_object(
            self._records_root() / "dispatch-status" / f"{dispatch_id}.json",
            "status",
        )
        self.assertNotIn("context_tokens", on_disk)
        self.assertNotIn("context_source", on_disk)

    def test_heartbeat_dispatch_requires_context_tokens_and_source_together(
        self,
    ) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        dispatch_id = dispatch["dispatch_id"]
        coordinator.send_dispatch(
            _ns(
                repo=str(self.repo),
                state_dir=str(self.state_dir),
                dispatch=dispatch_id,
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )

        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.heartbeat_dispatch(
                _ns(
                    repo=str(self.repo),
                    state_dir=str(self.state_dir),
                    dispatch=dispatch_id,
                    note=None,
                    context_tokens=142_000,
                    context_source=None,
                )
            )
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.heartbeat_dispatch(
                _ns(
                    repo=str(self.repo),
                    state_dir=str(self.state_dir),
                    dispatch=dispatch_id,
                    note=None,
                    context_tokens=None,
                    context_source="probe",
                )
            )

    def test_dispatch_brief_records_default_tool_policy_and_context_budget(
        self,
    ) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])

        expected_tools = list(contract.DEFAULT_ALLOWED_TOOLS["read-only"])
        self.assertEqual(dispatch["brief"]["allowed_tools"], expected_tools)
        self.assertEqual(dispatch["brief"]["context_budget"], 150_000)
        on_disk = coordinator._read_object(
            self._records_root() / "dispatches" / f"{dispatch['dispatch_id']}.json",
            "dispatch",
        )
        self.assertEqual(on_disk["allowed_tools"], expected_tools)
        self.assertEqual(on_disk["context_budget"], 150_000)

    def test_dispatch_brief_pins_the_hook_policy_and_binds_it_with_the_tools(
        self,
    ) -> None:
        self._set_project_hook_policy({"profile": "strict"})
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        brief = self._create_architect_dispatch(batch["batch_id"])["brief"]

        expected = hook_policy.hook_policy_sha256(
            hook_policy.normalize_policy({"profile": "strict"})
        )
        self.assertEqual(brief["hook_policy_sha256"], expected)
        self.assertEqual(brief["transition"]["hook_policy_sha256"], expected)
        self.assertEqual(
            brief["transition"]["allowed_tools_sha256"],
            operational_guards.allowed_tools_digest(brief["allowed_tools"]),
        )
        operational_guards.validate_binding(brief, batch["batch_id"])

    def test_a_project_without_hook_policy_pins_the_standard_profile(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        brief = self._create_architect_dispatch(batch["batch_id"])["brief"]

        self.assertEqual(
            brief["hook_policy_sha256"],
            hook_policy.hook_policy_sha256(hook_policy.normalize_policy(None)),
        )

    def test_a_hook_policy_edit_after_approval_leaves_the_approved_brief_valid(
        self,
    ) -> None:
        self._set_project_hook_policy({"profile": "strict"})
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        brief = self._create_architect_dispatch(batch["batch_id"])["brief"]

        self._set_project_hook_policy({"profile": "minimal"})

        operational_guards.validate_binding(brief, batch["batch_id"])
        tampered = {**brief, "hook_policy_sha256": "0" * 64}
        with self.assertRaises(operational_guards.GuardError):
            operational_guards.validate_binding(tampered, batch["batch_id"])
        widened = {**brief, "allowed_tools": [*brief["allowed_tools"], "Write"]}
        with self.assertRaises(operational_guards.GuardError):
            operational_guards.validate_binding(widened, batch["batch_id"])

    def test_an_invalid_hook_policy_refuses_a_new_dispatch(self) -> None:
        self._set_project_hook_policy(
            {"profile": "strict", "escalations": [{"profile": "minimal"}]}
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        with self.assertRaisesRegex(coordinator.CoordinatorError, "hook_policy"):
            self._create_architect_dispatch(batch["batch_id"])

    def test_dispatch_brief_takes_tool_policy_and_context_budget_from_project_config(
        self,
    ) -> None:
        self._configure_project(
            adaptive_continuation_policy={"context_limit": 90_000},
            tool_policy={"roles": {"architect": ["Read", "Grep"]}},
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])

        self.assertEqual(dispatch["brief"]["allowed_tools"], ["Read", "Grep"])
        self.assertEqual(dispatch["brief"]["context_budget"], 90_000)

    def test_dispatch_admission_rejects_a_context_package_poorer_than_the_configured_role_minimum(
        self,
    ) -> None:
        """With a repo-wide `min_tier: full`, the real (offline, minimal-tier) Repo Map Context
        Package used by these tests is rejected at admission -- both at `propose` (a dry run, no
        brief written) and at `create` -- with a reason naming the role and both tiers."""
        self._configure_project(repo_map_policy={"min_tier": "full"})
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        fields = self._architect_dispatch_fields(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.create_dispatch(_ns(propose=True, **fields))

        self.assertEqual(
            caught.exception.message,
            "Repo Map tier 'minimal' for role 'architect' is below the configured minimum 'full'",
        )
        self.assertIn("repo_map_policy", caught.exception.remedy)

        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.create_dispatch(
                _ns(
                    transition_digest="irrelevant-because-the-gate-runs-first",
                    approved_by="Malove",
                    approved_at="2026-09-17T00:00:00+00:00",
                    **fields,
                )
            )

    def test_dispatch_admission_rejects_a_context_package_above_the_role_context_budget(
        self,
    ) -> None:
        """When the built Context Package exceeds the effective role budget, admission rejects
        both `propose` and `create` with both ceilings and FMEA `context-package-exceeds-role-budget`
        (#1486), without blaming `expected_files` when `max_tokens > context_limit`."""
        self._configure_project(adaptive_continuation_policy={"context_limit": 1})
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        fields = self._architect_dispatch_fields(batch["batch_id"])

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.create_dispatch(_ns(propose=True, **fields))

        self.assertRegex(
            caught.exception.message,
            r"^Context Package estimate \d+ tokens exceeds the architect context budget of 1 tokens",
        )
        self.assertIn("context_limit=1", caught.exception.message)
        self.assertIn("max_tokens=200000", caught.exception.message)
        self.assertNotIn("expected_files", caught.exception.message)
        self.assertIs(caught.exception.fmea, FmeaId.CONTEXT_PACKAGE_EXCEEDS_ROLE_BUDGET)
        self.assertIn("context_package_policy.max_tokens", caught.exception.remedy)
        self.assertIn("context_limit", caught.exception.remedy)

        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.create_dispatch(
                _ns(
                    transition_digest="irrelevant-because-the-gate-runs-first",
                    approved_by="Malove",
                    approved_at="2026-09-17T00:00:00+00:00",
                    **fields,
                )
            )

    def test_dispatch_effective_context_limit_follows_explicit_max_tokens_and_warns(
        self,
    ) -> None:
        """Raising `context_package_policy.max_tokens` above `adaptive_continuation_policy.context_limit`
        (within window headroom) raises the effective role budget across dispatch admission, the brief,
        frozen context pressure thresholds, and context advisory, while warning on config load (#1486)."""
        self._configure_project(
            context_package_policy={
                "max_tokens": 260_000,
                "context_window_tokens": 300_000,
                "reserved_prompt_tokens": 20_000,
            },
            adaptive_continuation_policy={
                "context_limit": 240_000,
                "context_warn_ratio": 0.8,
            },
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        with self.assertLogs(
            "harness.orchestration.core.config", level="WARNING"
        ) as logs:
            dispatch = self._create_architect_dispatch(batch["batch_id"])

        warning_output = "\n".join(logs.output)
        self.assertIn("WARN:", warning_output)
        self.assertIn("240000", warning_output)
        self.assertIn("260000", warning_output)
        self.assertEqual(dispatch["brief"]["context_budget"], 260_000)
        pressure_policy = dispatch["brief"]["orchestration_policy"]["context_pressure"]
        self.assertEqual(
            pressure_policy,
            {"context_limit": 260_000, "warning_ratio": 0.8},
        )
        from harness.orchestration.core import config as core_config

        loaded = core_config._config(self.repo)
        self.assertEqual(
            core_config._context_advisory(loaded, 200_000),
            {"level": "ok", "limit": 260_000, "warn_at": 208_000, "observed": 200_000},
        )
        self.assertEqual(
            core_config._context_advisory(loaded, 210_000),
            {
                "level": "warn",
                "limit": 260_000,
                "warn_at": 208_000,
                "observed": 210_000,
            },
        )

    def test_dispatch_admission_without_a_repo_map_policy_never_blocks_on_degradation(
        self,
    ) -> None:
        """AC1: with no `repo_map_policy` configured at all -- the zero-config default for these
        tests -- dispatch admission is never blocked by Repo Map degradation, even though the
        real Context Package built here is `minimal`. Only the existing non-blocking
        `context_package_quality_warning` (proven in a companion test class) may appear."""
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])

        self.assertEqual(dispatch["state"], "approved")

    def test_dispatch_admission_unlisted_role_keeps_portable_default_behaviour(
        self,
    ) -> None:
        """AC3: `min_tier_by_role` names only `developer`; `architect` is not listed and there is
        no repo-wide `min_tier`, so it keeps the default unblocked behaviour even though the real
        Context Package built here is `minimal`."""
        self._configure_project(
            repo_map_policy={"min_tier_by_role": {"developer": "full"}}
        )
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])

        dispatch = self._create_architect_dispatch(batch["batch_id"])

        self.assertEqual(dispatch["state"], "approved")

    def test_only_write_mode_default_tools_include_edit_tools(self) -> None:
        for name in ("Edit", "Write"):
            self.assertNotIn(name, contract.DEFAULT_ALLOWED_TOOLS["read-only"])
            self.assertIn(name, contract.DEFAULT_ALLOWED_TOOLS["write"])

    def test_resolve_allowed_tools_prefers_role_then_mode_then_default(self) -> None:
        policy = {
            "tool_policy": {
                "modes": {"write": ["Read", "Edit"]},
                "roles": {"qa": ["Read", "Bash"]},
            }
        }

        self.assertEqual(
            contract.resolve_allowed_tools(policy, "qa", "read-only"), ["Read", "Bash"]
        )
        self.assertEqual(
            contract.resolve_allowed_tools(policy, "developer", "write"),
            ["Read", "Edit"],
        )
        self.assertEqual(
            contract.resolve_allowed_tools(policy, "architect", "read-only"),
            list(contract.DEFAULT_ALLOWED_TOOLS["read-only"]),
        )
        self.assertEqual(
            contract.resolve_allowed_tools({}, "developer", "write"),
            list(contract.DEFAULT_ALLOWED_TOOLS["write"]),
        )

    def test_brief_created_before_tool_policy_fields_stays_valid(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])

        self._rewritten_brief_validation(
            batch["batch_id"],
            dispatch["dispatch_id"],
            {"allowed_tools", "context_budget"},
        )
        self._rewritten_brief_validation(
            batch["batch_id"],
            dispatch["dispatch_id"],
            {"allowed_tools", "context_budget", "report_staging_path"},
        )

    def test_brief_with_only_one_tool_policy_field_is_rejected(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])

        for dropped in ("allowed_tools", "context_budget"):
            with self.assertRaisesRegex(
                coordinator.CoordinatorError, "schema mismatch"
            ):
                self._rewritten_brief_validation(
                    batch["batch_id"], dispatch["dispatch_id"], {dropped}
                )

    def test_brief_with_malformed_tool_policy_fields_is_rejected(self) -> None:
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])

        for tools in ([], ["Read", "Read"], ["Read", ""], "Read"):
            with (
                self.subTest(allowed_tools=tools),
                self.assertRaisesRegex(coordinator.CoordinatorError, "allowed_tools"),
            ):
                self._rewritten_brief_validation(
                    batch["batch_id"],
                    dispatch["dispatch_id"],
                    set(),
                    allowed_tools=tools,
                )
        for budget in (0, -1, True, "big"):
            with (
                self.subTest(context_budget=budget),
                self.assertRaisesRegex(coordinator.CoordinatorError, "context_budget"),
            ):
                self._rewritten_brief_validation(
                    batch["batch_id"],
                    dispatch["dispatch_id"],
                    set(),
                    context_budget=budget,
                )

    def test_brief_stays_valid_when_the_project_edits_tool_policy_or_context_limit_in_flight(
        self,
    ) -> None:
        self._configure_project()
        batch = self._create_batch()
        self._approve_batch(batch["batch_id"])
        dispatch = self._create_architect_dispatch(batch["batch_id"])
        config_path = self.repo / ".harness" / "orchestration.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["adaptive_continuation_policy"] = {"context_limit": 500}
        config["tool_policy"] = {"roles": {"architect": ["Read"]}}
        config_path.write_text(json.dumps(config), encoding="utf-8")

        self._rewritten_brief_validation(
            batch["batch_id"], dispatch["dispatch_id"], set()
        )

    def test_health_accepts_a_valid_tool_policy(self) -> None:
        self.assertEqual(
            self._tool_policy_health(
                {"modes": {"read-only": ["Read"]}, "roles": {"qa": ["Read", "Bash"]}}
            ),
            [],
        )

    def test_health_rejects_an_invalid_tool_policy(self) -> None:
        invalid_policies: tuple[object, ...] = (
            ["Read"],
            {"other": {}},
            {"modes": ["Read"]},
            {"modes": {"admin": ["Read"]}},
            {"roles": {"no-such-role": ["Read"]}},
            {"roles": {"qa": []}},
            {"roles": {"qa": ["Read", ""]}},
            {"roles": {"qa": ["Read", "Read"]}},
            {"roles": {"qa": "Read"}},
        )
        for invalid in invalid_policies:
            with self.subTest(tool_policy=invalid):
                problems = self._tool_policy_health(invalid)
                self.assertTrue(
                    any(
                        problem.startswith("orchestration tool_policy")
                        for problem in problems
                    ),
                    problems,
                )

    def test_health_accepts_the_operational_policy_sections(self) -> None:
        self.assertEqual(
            self._operational_health(
                attention_policy={
                    "retry_queue_seconds": 60,
                    "max_infrastructure_retries": 0,
                    "stale_dispatch_seconds": 30,
                },
                approval_ttl_seconds=600,
                extensions={
                    "human_notifier": "my_pkg.notify:build",
                    "transport_health": "none",
                },
            ),
            [],
        )

    def test_health_rejects_invalid_operational_policy_sections(self) -> None:
        invalid: dict[str, JsonObject] = {
            "attention_policy_type": {"attention_policy": ["x"]},
            "attention_policy_field": {"attention_policy": {"retry_queue_seconds": 0}},
            "attention_policy_unknown": {"attention_policy": {"speed": 1}},
            "attention_policy_negative": {
                "attention_policy": {"max_infrastructure_retries": -1}
            },
            "heartbeat_interval_zero": {
                "attention_policy": {"heartbeat_interval_seconds": 0}
            },
            "preflight_estimate_zero": {
                "preflight_policy": {"estimated_tokens_per_file": 0}
            },
            "execution_timeout_zero": {
                "execution_policy": {"dispatch_wait_timeout_seconds": 0}
            },
            "starting_files_inverted": {
                "context_package_policy": {
                    "min_starting_files": 11,
                    "max_starting_files": 10,
                }
            },
            "ttl_zero": {"approval_ttl_seconds": 0},
            "ttl_bool": {"approval_ttl_seconds": True},
            "extensions_list": {"extensions": ["none"]},
            "extensions_kind": {"extensions": {"prompt_rewriter": "none"}},
            "extensions_name": {"extensions": {"human_notifier": "not a name"}},
            "extensions_type": {"extensions": {"human_notifier": 3}},
        }
        for label, sections in invalid.items():
            with self.subTest(label):
                self.assertTrue(self._operational_health(**sections), label)

    def test_the_seeded_project_template_is_healthy_and_selects_only_inert_extensions(
        self,
    ) -> None:
        example = ORCHESTRATION_ROOT.parent / "orchestration.example.json"
        # The whole example `harness init` seeds .harness/orchestration.json from is valid
        # against the shipped schema and role manifests, assignment plans included.
        self.assertEqual(
            contract.health_problems(example, ORCHESTRATION_ROOT / "roles"), []
        )
        template = json.loads(example.read_text(encoding="utf-8"))
        template.pop("$schema", None)
        self.assertEqual(
            self._operational_health(
                **{
                    k: v
                    for k, v in template.items()
                    if k
                    not in {
                        "provider_profiles",
                        "assignment_plans",
                        "backend_zones",
                        # names backend_zones, which this operational subset leaves out
                        "low_risk_zones",
                        "concurrency_budget",
                        "verification_commands",
                    }
                }
            ),
            [],
        )
        self.assertEqual(set(template["extensions"].values()), {"none"})
        self.assertEqual(
            config._attention_policy(template), template["attention_policy"]
        )
        self.assertEqual(
            config._execution_policy(template), template["execution_policy"]
        )

    def test_cli_uses_config_for_unspecified_execution_limits(self) -> None:
        parser = coordinator_cli.build_parser(coordinator, constants)
        waiting = parser.parse_args(["dispatch", "wait", "--dispatch", "dispatch-1"])
        qa = parser.parse_args(["qa", "run", "--dispatch", "dispatch-1"])
        self.assertIsNone(waiting.timeout)
        self.assertIsNone(waiting.poll_interval)
        self.assertIsNone(waiting.stale_after)
        self.assertIsNone(qa.lease_seconds)
        configured = config._execution_policy(
            {"execution_policy": {"dispatch_wait_timeout_seconds": 42}}
        )
        self.assertEqual(configured["dispatch_wait_timeout_seconds"], 42)
        self.assertEqual(configured["qa_lease_seconds"], 1800)

    def test_persist_report_takes_an_explicit_ledger_instead_of_sniffing_the_path(
        self,
    ) -> None:
        """``_persist_report`` (the one write path with no Value Object -- no ``ReportRecord``
        exists) still uses the bare ``Path``+``dict`` primitives, but takes its ``LifecycleLedger``
        explicitly rather than rediscovering it by walking the filesystem for a ``ledger.json``
        marker (the now-deleted ``_ledger_for_path``)."""
        parameters = inspect.signature(coordinator._persist_report).parameters
        self.assertEqual(
            list(parameters),
            [
                "ledger",
                "root",
                "batch",
                "dispatch",
                "report",
                "auto_accept_policy",
                "report_relay",
            ],
        )
        self.assertIs(
            parameters["auto_accept_policy"].kind, inspect.Parameter.KEYWORD_ONLY
        )

    def test_write_record_maps_a_ledger_refusal_to_a_coordinator_error(self) -> None:
        batch = self._create_batch()
        ledger = self._ledger()
        record = BatchRecord.from_dict(batch)

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            ledger_ops._write_record(ledger, record)

        self.assertEqual(
            caught.exception.message,
            f"refusing to overwrite immutable record: {batch['batch_id']}.json",
        )
        self.assertIn("use a different record id", caught.exception.remedy)

    def test_replace_record_maps_a_ledger_refusal_to_a_coordinator_error(self) -> None:
        self._create_batch()
        ledger = self._ledger()
        missing = BatchRecord(
            batch_id="batch-0000",
            state=BatchState.PLANNED,
            dispatches=[],
            coordinator_approval=None,
        )

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            ledger_ops._replace_record(ledger, missing)

        self.assertEqual(
            caught.exception.message,
            "ledger transition targets a missing record: batches/batch-0000.json",
        )
        self.assertIn("write the record at", caught.exception.remedy)

    def test_preflight_uses_configured_context_estimate_weights(self) -> None:
        args = self._create_batch_args(expected_changed_lines=10)
        with mock.patch.object(
            config,
            "_config",
            return_value={
                **config._config(self.repo),
                "preflight_policy": {
                    "estimated_tokens_per_changed_line": 7,
                    "estimated_tokens_per_file": 300,
                },
            },
        ):
            result = coordinator.preflight_batch(args)
        self.assertEqual(result["expected_context_tokens"], 370)

    def test_create_batch_rejects_a_missing_branch_or_worktree(self) -> None:
        with self.assertRaises(coordinator.CoordinatorError) as no_branch:
            coordinator.create_batch(self._create_batch_args(branch=None))
        self.assertEqual(
            no_branch.exception.message, "branch must be a non-empty string"
        )
        self.assertEqual(no_branch.exception.remedy, "pass a non-empty branch name")

        with self.assertRaises(coordinator.CoordinatorError) as no_worktree:
            coordinator.create_batch(self._create_batch_args(worktree=None))
        self.assertEqual(
            no_worktree.exception.message, "worktree must be a non-empty string"
        )
        self.assertEqual(no_worktree.exception.remedy, "pass a non-empty worktree path")

    def test_create_batch_rejects_a_missing_ticket(self) -> None:
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            coordinator.create_batch(self._create_batch_args(ticket=None))
        self.assertEqual(caught.exception.message, "ticket must be a non-empty string")
        self.assertEqual(caught.exception.remedy, "pass a non-empty --ticket")

    def test_create_batch_requires_an_explicit_write_scope(self) -> None:
        scopes: list[list[str] | None] = [None, []]
        for allowed in scopes:
            with self.subTest(allowed=allowed):
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    coordinator.create_batch(
                        self._create_batch_args(allowed_path=allowed)
                    )
                self.assertEqual(
                    caught.exception.message,
                    "a batch must pin the explicit write scope of its writer",
                )
                self.assertIn("--allowed-path", caught.exception.remedy)

    def test_create_batch_rejects_a_scope_that_escapes_the_repository(self) -> None:
        for bad in ("/etc/**", "../other/**", "./src/**", "src//x/**"):
            with self.subTest(bad=bad):
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    coordinator.create_batch(
                        self._create_batch_args(allowed_path=[bad])
                    )
                self.assertIn("relative paths or globs", caught.exception.message)

    def test_prior_review_entry_returns_a_retried_code_review_entry(self) -> None:
        entry = {
            "dispatch_id": "dispatch-1",
            "role": "code-review",
            "state": "reported",
            "decision": {"decision": "retry"},
        }
        batch = {
            "dispatches": [{"dispatch_id": "dispatch-0", "role": "developer"}, entry]
        }

        self.assertIs(dispatch._prior_review_entry(batch, "dispatch-1"), entry)

    def test_prior_review_entry_rejects_a_missing_or_non_review_dispatch(self) -> None:
        batch = {"dispatches": [{"dispatch_id": "dispatch-0", "role": "developer"}]}
        for dispatch_id in ("dispatch-9", "dispatch-0"):
            with self.subTest(dispatch_id=dispatch_id):
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    dispatch._prior_review_entry(batch, dispatch_id)
                self.assertEqual(
                    caught.exception.message,
                    "delta-review-of must reference a code-review dispatch in this batch",
                )
                self.assertEqual(
                    caught.exception.remedy,
                    "pass --delta-review-of naming a code-review dispatch that belongs to this batch",
                )

    def test_prior_review_entry_rejects_a_review_that_was_not_retried(self) -> None:
        entry = {
            "dispatch_id": "dispatch-1",
            "role": "code-review",
            "state": "reported",
            "decision": {"decision": "accept"},
        }

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            dispatch._prior_review_entry({"dispatches": [entry]}, "dispatch-1")

        self.assertEqual(
            caught.exception.message,
            "delta-review-of must reference a retried code-review dispatch",
        )
        self.assertEqual(
            caught.exception.remedy,
            "pass --delta-review-of naming a code-review dispatch that was actually retried",
        )

    def test_self_report_dispatch_blocks_a_model_mismatch(self) -> None:
        dispatch = self._approved_architect_dispatch()

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._self_report(dispatch["dispatch_id"], model="not-the-approved-model")

        self.assertEqual(
            caught.exception.message,
            f"dispatch running 'not-the-approved-model' but approved brief resolved {dispatch['resolved_model']!r}; "
            "the dispatch is blocked and needs a new coordinator decision",
        )
        self.assertEqual(
            caught.exception.remedy,
            "resolve the listed mismatch(es) and get a fresh coordinator decision before continuing this dispatch",
        )

    def test_self_report_dispatch_blocks_when_a_required_worktree_attestation_is_missing(
        self,
    ) -> None:
        dispatch = self._approved_architect_dispatch()
        path = self._records_root() / "dispatches" / f"{dispatch['dispatch_id']}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["worker_attestation_required"] = True
        path.write_text(json.dumps(record), encoding="utf-8")

        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._self_report(
                dispatch["dispatch_id"], model=dispatch["resolved_model"], worktree=None
            )

        self.assertEqual(
            caught.exception.message,
            "dispatch runtime worktree attestation is required; the dispatch is blocked and needs a new coordinator decision",
        )


class LedgerLockReleaseTests(unittest.TestCase):
    """``ledger release-lock`` against the real ledger lock (#498): the lock records its owner,
    and a stuck lock is released only after that owner has been checked."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name)
        self.state_dir = self.tmp / "state"
        self.lock_dir = self.state_dir / ".coordinator.lock"
        self.ledger = LifecycleLedger(self.state_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _release(self) -> JsonObject:
        return coordinator.release_ledger_lock(
            _ns(repo=str(self.tmp), state_dir=str(self.state_dir))
        )

    def _lock_files(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.lock_dir.iterdir()}

    def _age(self, path: Path, seconds: float) -> None:
        """Set ``path``'s mtime ``seconds`` in the past."""
        then = datetime.now(UTC).timestamp() - seconds
        os.utime(path, (then, then))

    def _assert_remedy_names_remaining_time(
        self, refused: coordinator.CoordinatorError
    ) -> None:
        held = re.search(r"for (\d+) seconds", refused.message)
        remaining = re.search(r" in (\d+) seconds", refused.remedy)
        assert held is not None and remaining is not None
        self.assertEqual(
            int(remaining[1]), constants.LEDGER_LOCK_STALE_SECONDS - int(held[1])
        )

    def test_a_lock_whose_owner_is_alive_is_never_released(self) -> None:
        with self.ledger.lock():
            before = self._lock_files()

            with self.assertRaises(coordinator.CoordinatorError) as refused:
                self._release()

            self.assertIn("owner-alive", refused.exception.message)
            self.assertIn(str(os.getpid()), refused.exception.message)
            self.assertIn("never released", refused.exception.remedy)
            self.assertEqual(self._lock_files(), before)

    def test_a_lock_left_by_a_dead_owner_is_released(self) -> None:
        holder = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, sys\n"
                "from pathlib import Path\n"
                "from harness.orchestration.ledger.lifecycle import LifecycleLedger\n"
                "held = LifecycleLedger(Path(sys.argv[1])).lock()\n"
                "held.__enter__()\n"
                "print(os.getpid(), flush=True)\n"
                "os._exit(0)\n",
                str(self.state_dir),
            ],
            cwd=ORCHESTRATION_ROOT.parents[1],
            capture_output=True,
            text=True,
            check=True,
        )
        with self.assertRaises(ledger_ops.LedgerBusyError):
            with ledger_ops._ledger_lock(self.ledger):
                pass

        released = self._release()

        self.assertTrue(released["released"])
        self.assertEqual(released["reason"], "owner-dead")
        lock = cast(JsonObject, released["lock"])
        self.assertEqual(lock["owner"]["pid"], int(holder.stdout))
        self.assertFalse(self.lock_dir.exists())
        with self.ledger.lock():
            pass

    def test_a_lock_without_an_owner_record_is_released_only_once_stale(
        self,
    ) -> None:
        self.state_dir.mkdir()
        self.lock_dir.mkdir()  # the shape an older runtime's lock has: no owner record

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._release()

        self.assertIn("owner-unknown-recent", refused.exception.message)
        self._assert_remedy_names_remaining_time(refused.exception)
        self.assertTrue(self.lock_dir.is_dir())
        self._age(self.lock_dir, constants.LEDGER_LOCK_STALE_SECONDS + 60)

        released = self._release()

        self.assertEqual(released["reason"], "owner-unknown-stale")
        lock = cast(JsonObject, released["lock"])
        self.assertIsNone(lock["owner"])
        self.assertEqual(lock["owner_record"], "absent")
        self.assertFalse(self.lock_dir.exists())
        with self.ledger.lock():
            pass

    def test_two_releases_never_overlap(self) -> None:
        """A second release-lock that starts while one is releasing is refused before it reads the
        lock (#498), so it can never remove a lock that was taken again in the meantime."""
        self.state_dir.mkdir()
        self.lock_dir.mkdir()
        self._age(self.lock_dir, constants.LEDGER_LOCK_STALE_SECONDS + 60)

        with self.ledger._release_guard():
            with self.assertRaises(coordinator.CoordinatorError) as refused:
                self._release()

            self.assertIn("another ledger release-lock", refused.exception.message)
            self.assertIn("ledger release-lock", refused.exception.remedy)
            self.assertNotIn("remove", refused.exception.remedy.lower())
            self.assertTrue(self.lock_dir.is_dir())

        self.assertEqual(self._release()["reason"], "owner-unknown-stale")
        self.assertFalse(self.lock_dir.exists())

    def test_a_lock_whose_owner_record_cannot_be_read_is_released_only_once_stale(
        self,
    ) -> None:
        """An owner that died between creating its record and writing it (#525) leaves an empty
        or unreadable record; its age is the record's own mtime, not the lock directory's."""
        for content in (b"", b'{"pid": 4'):
            with self.subTest(content=content):
                self.lock_dir.mkdir(parents=True)
                owner = self.lock_dir / "owner.json"
                owner.write_bytes(content)
                self._age(self.lock_dir, constants.LEDGER_LOCK_STALE_SECONDS + 60)
                self._age(owner, constants.LEDGER_LOCK_STALE_SECONDS - 60)
                before = self._lock_files()

                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    self._release()

                self.assertIn("owner-unknown-recent", refused.exception.message)
                self._assert_remedy_names_remaining_time(refused.exception)
                self.assertNotIn("remove", refused.exception.remedy.lower())
                self.assertEqual(self._lock_files(), before)
                self._age(owner, constants.LEDGER_LOCK_STALE_SECONDS + 60)

                released = self._release()

                self.assertEqual(released["reason"], "owner-unknown-stale")
                lock = cast(JsonObject, released["lock"])
                self.assertIsNone(lock["owner"])
                self.assertEqual(lock["owner_record"], "unreadable")
                self.assertFalse(self.lock_dir.exists())
                with self.ledger.lock():
                    pass

    def test_no_lock_means_nothing_to_release(self) -> None:
        self.assertEqual(self._release(), {"released": False, "lock": None})

    def test_the_verdict_never_releases_a_live_or_foreign_owner(self) -> None:
        owner = {
            "pid": 4242,
            "host": "here",
            "acquired_at": "2026-01-01T00:00:00+00:00",
        }
        ancient = 10 * constants.LEDGER_LOCK_STALE_SECONDS
        cases = (
            ({"owner": owner, "held_seconds": ancient}, True, (False, "owner-alive")),
            ({"owner": owner, "held_seconds": 0}, False, (True, "owner-dead")),
            (
                {"owner": {**owner, "host": "elsewhere"}, "held_seconds": ancient},
                False,
                (False, "owner-on-another-host"),
            ),
            (
                {"owner": None, "held_seconds": 5},
                False,
                (False, "owner-unknown-recent"),
            ),
            (
                {"owner": {"pid": "x"}, "held_seconds": ancient},
                True,
                (True, "owner-unknown-stale"),
            ),
        )
        for state, alive, expected in cases:

            def probe(pid: int, alive: bool = alive) -> bool:
                return alive

            with self.subTest(state=state, alive=alive):
                self.assertEqual(
                    ledger_admin._release_verdict(
                        state,
                        host="here",
                        pid_active=probe,
                        stale_after=constants.LEDGER_LOCK_STALE_SECONDS,
                    ),
                    expected,
                )

    def test_a_busy_ledger_names_release_lock_instead_of_manual_removal(self) -> None:
        with self.ledger.lock():
            with self.assertRaises(ledger_ops.LedgerBusyError) as busy:
                coordinator.ledger_status(
                    _ns(repo=str(self.tmp), state_dir=str(self.state_dir))
                )

        self.assertIsInstance(busy.exception, coordinator.CoordinatorError)
        self.assertEqual(
            busy.exception.message, "ledger is locked by another operation"
        )
        self.assertIn("ledger release-lock", busy.exception.remedy)
        self.assertNotIn("remove", busy.exception.remedy.lower())
        self.assertNotIn(".coordinator.lock", busy.exception.remedy)

    def test_the_cli_wires_release_lock(self) -> None:
        args = coordinator.parser().parse_args(["ledger", "release-lock"])

        self.assertIs(args.handler, coordinator.release_ledger_lock)


class PinnedRuntimeSnapshotTests(unittest.TestCase):
    """A batch finishes on the runtime it was planned under after the checkout's runtime is
    reinstalled for another task (#369), driven through the installed coordinator CLI."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name)
        self.repo = _init_repo(self.tmp)
        (self.repo / ".git" / "info" / "exclude").write_text(
            ".harness/\n", encoding="utf-8"
        )
        installed = self.repo / ".harness"
        ignore = shutil.ignore_patterns("state", "__pycache__", "*.pyc")
        for item in ORCHESTRATION_ROOT.parent.iterdir():
            # An installed runtime has no top-level __init__.py (#626).
            if item.is_file() and item.suffix == ".py" and item.name != "__init__.py":
                shutil.copy2(item, installed / item.name)
            elif item.is_dir() and (
                item.name == "adapters" or (item / "__init__.py").is_file()
            ):
                shutil.copytree(
                    item, installed / item.name, ignore=ignore, dirs_exist_ok=True
                )
        # A short state root keeps ledger temp files under Windows MAX_PATH in deep test roots.
        # The installed coordinator copy runs on a ledger of installation 1.x (ADR 0036): the
        # pinned runtime snapshot is the subject, and the store serves only an in-repo state.
        self.state_dir = self.tmp / "s"
        seed_file_ledger(self.state_dir)
        self.runtimes = self.state_dir / workspace.RUNTIMES_DIR

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _coordinator(
        self, *arguments: str, cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(self.repo / ".harness" / "orchestration" / "coordinator.py"),
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state_dir),
                *arguments,
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def _ok(self, *arguments: str) -> JsonObject:
        result = self._coordinator(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return cast(JsonObject, json.loads(result.stdout))

    def _create_batch(self, slug: str) -> str:
        branch = f"feature/issue-369-{slug}"
        worktree = self.tmp / slug
        # One unfinished batch per ticket: every batch of a test plans its own ticket.
        self._planned = getattr(self, "_planned", 0) + 1
        _git(self.repo, "worktree", "add", "-b", branch, str(worktree), "master")
        batch = self._ok(
            "batch",
            "create",
            "--ticket",
            f"#369{self._planned}",
            "--branch",
            branch,
            "--worktree",
            str(worktree),
            "--allowed-path",
            "**",
            "--integration-ref",
            "master",
            "--definition-of-done",
            "do the thing",
            "--prohibited-change",
            "secrets",
            "--expected-file",
            "services/x.py",
            "--expected-service",
            "core",
            "--expected-changed-lines",
            "10",
        )
        return cast(str, batch["batch_id"])

    def _approve(
        self, batch_id: str, cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        return self._coordinator(
            "batch",
            "approve",
            "--batch",
            batch_id,
            "--approved-by",
            "Malove",
            "--approved-at",
            datetime.now(UTC).isoformat(),
            cwd=cwd,
        )

    def _reinstall_runtime(self) -> None:
        """Stand in for 'harness update' from another branch: the installed approve differs."""
        installed = self.repo / ".harness" / "orchestration" / "workflow" / "batch.py"
        with installed.open("a", encoding="utf-8") as handle:
            handle.write(
                "\n\ndef approve_batch(args: argparse.Namespace) -> JsonObject:\n"
                "    return {'executed_by': 'reinstalled runtime'}\n"
            )

    def test_batch_finishes_on_its_pinned_runtime_after_a_reinstall(self) -> None:
        planned_before = self._create_batch("before")
        self._reinstall_runtime()

        approved = self._approve(planned_before)
        self.assertEqual(approved.returncode, 0, approved.stderr or approved.stdout)
        self.assertEqual(json.loads(approved.stdout)["batch_id"], planned_before)

        planned_after = self._create_batch("after")
        self.assertEqual(
            json.loads(self._approve(planned_after).stdout),
            {"executed_by": "reinstalled runtime"},
        )
        self.assertEqual(len(list(self.runtimes.iterdir())), 2)

    def test_pinned_snapshot_ignores_a_harness_package_in_the_working_directory(
        self,
    ) -> None:
        """A snapshot without a top-level __init__.py runs through `python -c`, which puts the
        working directory on sys.path; a `harness` package there must not shadow it (#626)."""
        planned = self._create_batch("decoy")
        (snapshot,) = self.runtimes.iterdir()
        self.assertFalse((snapshot / "harness" / "__init__.py").exists())
        self._reinstall_runtime()
        decoy = self.tmp / "decoy"
        (decoy / "harness").mkdir(parents=True)
        (decoy / "harness" / "__init__.py").write_text(
            "raise RuntimeError('cwd decoy imported')\n", encoding="utf-8"
        )

        approved = self._approve(planned, cwd=decoy)

        self.assertEqual(approved.returncode, 0, approved.stderr or approved.stdout)
        self.assertEqual(json.loads(approved.stdout)["batch_id"], planned)

    def _architect_dispatch(self, batch_id: str) -> JsonObject:
        shape = (
            "--batch",
            batch_id,
            "--role",
            "architect",
            "--runtime",
            "claude",
            "--model",
            "sonnet",
            "--effort",
            "high",
        )
        proposal = self._ok("dispatch", "propose", *shape)
        return self._ok(
            "dispatch",
            "create",
            *shape,
            "--transition-digest",
            cast(str, proposal["transition_digest"]),
            "--approved-by",
            "Malove",
            "--approved-at",
            datetime.now(UTC).isoformat(),
        )

    def test_runtime_hash_check_passes_inside_the_pinned_snapshot(self) -> None:
        batch_id = self._create_batch("dispatch")
        self.assertEqual(self._approve(batch_id).returncode, 0)
        dispatch = self._architect_dispatch(batch_id)
        self._reinstall_runtime()

        sent = self._coordinator(
            "dispatch", "send", "--dispatch", cast(str, dispatch["dispatch_id"])
        )

        self.assertEqual(sent.returncode, 0, sent.stderr or sent.stdout)

    def test_report_submitted_by_file_runs_on_the_pinned_snapshot(self) -> None:
        """report submit names its dispatch only inside --file (#377)."""
        batch_id = self._create_batch("report")
        self.assertEqual(self._approve(batch_id).returncode, 0)
        brief = cast(JsonObject, self._architect_dispatch(batch_id)["brief"])
        dispatch_id = cast(str, brief["dispatch_id"])
        self._reinstall_runtime()
        self._ok("dispatch", "send", "--dispatch", dispatch_id)
        self._ok(
            "dispatch",
            "self-report",
            "--dispatch",
            dispatch_id,
            "--model",
            "sonnet",
            "--worktree",
            cast(str, brief["worktree"]),
        )
        report = workspace._prepare_agent_inbox(self.repo) / f"{dispatch_id}.json"
        report.write_text(
            json.dumps(
                {
                    "dispatch_id": dispatch_id,
                    "ticket": brief["ticket"],
                    "role": "architect",
                    "outcome": "completed",
                    "output": "architecture decision recorded",
                    "commit_sha": "not applicable — read-only role",
                    "changed_files": [],
                    "checks_run": [],
                    "risks": {"status": "none", "details": ""},
                    "blockers": {"status": "none", "details": ""},
                    "next_coordinator_action": "dispatch developer",
                    "report_language": "ru",
                }
            ),
            encoding="utf-8",
        )

        submitted = self._ok("report", "submit", "--file", str(report))

        self.assertEqual(submitted["state"], "reported")

    def test_a_tampered_snapshot_is_refused(self) -> None:
        batch_id = self._create_batch("tampered")
        self._reinstall_runtime()
        (snapshot,) = self.runtimes.iterdir()
        (snapshot / "harness" / "orchestration" / "playbook.md").write_text(
            "tampered\n", encoding="utf-8"
        )

        refused = self._approve(batch_id)

        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("no longer matches", refused.stdout + refused.stderr)

    def test_restore_runtime_recovers_a_batch_planned_without_a_snapshot(self) -> None:
        batch_id = self._create_batch("legacy")
        pinned = self.tmp / "pinned-harness"
        shutil.copytree(
            self.repo / ".harness",
            pinned,
            ignore=shutil.ignore_patterns("state", "__pycache__", "*.pyc"),
        )
        shutil.rmtree(self.runtimes)
        self._reinstall_runtime()

        mismatch = self._coordinator(
            "batch",
            "restore-runtime",
            "--batch",
            batch_id,
            "--from",
            str(self.repo / ".harness"),
        )
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn(
            "does not match the pinned hash", mismatch.stdout + mismatch.stderr
        )

        self._ok("batch", "restore-runtime", "--batch", batch_id, "--from", str(pinned))
        approved = self._approve(batch_id)
        self.assertEqual(approved.returncode, 0, approved.stderr or approved.stdout)
        self.assertEqual(json.loads(approved.stdout)["batch_id"], batch_id)
