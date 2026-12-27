"""Coordinator core unit tests and compatibility re-exports of the shared test harness.

The integration test suites live in ``tests/orchestration/test_coordinator_*.py`` and share
their fixture base classes in ``tests/orchestration/_coordinator_harness.py``.
"""

from __future__ import annotations
import argparse
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from typing import cast
from unittest import mock
from harness.fmea.ids import FmeaId
from harness.orchestration import (
    coordinator,
    coordinator_cli,
)
from harness.orchestration.core import config, constants, git_utils, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.workflow import (
    reports,
)
from .legacy_state import seed_file_ledger

from tests.orchestration._coordinator_harness import (
    DEVELOPER_SKILL_SOURCE as DEVELOPER_SKILL_SOURCE,
    INCOMPLETE_ITEM as INCOMPLETE_ITEM,
    ORCHESTRATION_ROOT as ORCHESTRATION_ROOT,
    TOOLING_BLOCKER as TOOLING_BLOCKER,
    CoordinatorLedgerMigrationBase,
    CoordinatorRetryRoutingBase,
    _git as _git,
    _init_repo as _init_repo,
    _install_developer_skill as _install_developer_skill,
    _ns as _ns,
    with_spec_criteria as with_spec_criteria,
)

# Compatibility aliases for external test suites that instantiate the fixture bases directly.
# Neither base defines any ``test_*`` methods, so pytest never double-runs integration tests here.
CoordinatorLedgerMigrationTests = CoordinatorLedgerMigrationBase
CoordinatorRetryRoutingTests = CoordinatorRetryRoutingBase


class ImmutableReportPersistenceTests(unittest.TestCase):
    def test_markdown_failure_discards_the_incomplete_json_report(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            root = Path(temporary) / "state"
            # The report files of the file ledger are the subject: a ledger of 1.x (ADR 0036).
            ledger = seed_file_ledger(root)
            dispatch: JsonObject = {
                "dispatch_id": "dispatch-0123456789abcdef",
                "batch_id": "batch-0123456789abcdef",
            }
            batch: JsonObject = {
                "batch_id": "batch-0123456789abcdef",
                "dispatches": [
                    {"dispatch_id": "dispatch-0123456789abcdef", "state": "dispatched"}
                ],
            }
            report: JsonObject = {
                "dispatch_id": "dispatch-0123456789abcdef",
                "ticket": "291",
                "role": "qa",
                "outcome": "completed",
                "output": "green",
                "commit_sha": "not applicable",
                "changed_files": [],
                "checks_run": [],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
                "next_coordinator_action": "accept",
            }
            failure = coordinator.CoordinatorError("disk full", remedy="free space")
            with (
                mock.patch.object(
                    reports,
                    "_write_text_exclusive",
                    side_effect=failure,
                ),
                self.assertRaises(coordinator.CoordinatorError),
            ):
                reports._persist_report(ledger, root, batch, dispatch, report)

            report_path = (
                ledger.records_root() / "reports" / "dispatch-0123456789abcdef.json"
            )
            self.assertFalse(report_path.exists())


class GitUtilsValidationTests(unittest.TestCase):
    def test_fetch_ref_tip_rejects_invalid_refs(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            repo = Path(temporary)
            for invalid in ("-v", "--help", "", 123):
                with self.subTest(invalid=invalid):
                    with self.assertRaises(coordinator.CoordinatorError) as raised:
                        git_utils._fetch_ref_tip(repo, cast(str, invalid))
                    self.assertIn(
                        "ref must be a non-empty string not starting with '-'",
                        raised.exception.message,
                    )


class CoordinatorGuardHelperTests(unittest.TestCase):
    """Direct-call pins for the config/brief guards whose parameters accept arbitrary JSON."""

    def test_reject_sensitive_accepts_plain_nested_json(self) -> None:
        config._reject_sensitive({"a": [{"b": 1}, "text", None]}, "config")

    def test_reject_sensitive_rejects_a_non_string_key(self) -> None:
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            config._reject_sensitive({1: "x"}, "config")

        self.assertEqual(caught.exception.message, "config contains a non-string key")
        self.assertEqual(caught.exception.remedy, "use only string keys in config")

    def test_reject_sensitive_rejects_a_secret_shaped_key(self) -> None:
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            config._reject_sensitive({"api_key": "x"}, "config")

        self.assertEqual(
            caught.exception.message, "config contains secret-shaped field 'api_key'"
        )
        self.assertIn(
            "remove the secret-shaped field 'api_key' from config",
            caught.exception.remedy,
        )

    def test_reject_sensitive_descends_into_lists_with_an_indexed_location(
        self,
    ) -> None:
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            config._reject_sensitive(
                {"items": [{"ok": 1}, {"password": "x"}]}, "config"
            )

        self.assertEqual(
            caught.exception.message,
            "config.items[1] contains secret-shaped field 'password'",
        )

    def test_reject_non_english_accepts_english_scalars_and_sequences(self) -> None:
        workspace._reject_non_english("plain text", "field")
        workspace._reject_non_english(["plain", "text"], "field")
        workspace._reject_non_english(("plain",), "field")
        workspace._reject_non_english(7, "field")

    def test_reject_non_english_rejects_cyrillic_in_a_string_or_a_sequence(
        self,
    ) -> None:
        for value in ("привет", ["ok", "привет"], ("привет",)):
            with self.subTest(value=value):
                with self.assertRaises(coordinator.CoordinatorError) as caught:
                    workspace._reject_non_english(value, "purpose")

                self.assertIn(
                    "purpose is handed to a role as agent-to-agent protocol text",
                    caught.exception.message,
                )
                self.assertIs(caught.exception.fmea, FmeaId.BRIEF_TEXT_NOT_ENGLISH)
                self.assertIn("translate the field named", caught.exception.remedy)


class CoordinatorCliParserTests(unittest.TestCase):
    """coordinator_cli.py has no test coverage of its own (issue #219): a working ArgumentParser
    that resolves real subcommands to the right handler, seeded here before narrowing
    build_parser's ``handlers``/``defaults`` parameters off ``Any``.  ``handlers`` is the
    coordinator facade; ``defaults`` is ``core.constants``, the fixed vocabulary the CLI offers
    as choices."""

    def test_build_parser_resolves_dispatch_status_to_its_handler(self) -> None:
        parser = coordinator_cli.build_parser(coordinator, constants)
        self.assertIsInstance(parser, argparse.ArgumentParser)

        args = parser.parse_args(["dispatch", "status"])

        self.assertIs(args.handler, coordinator.dispatch_status)

    def test_batch_decide_accepts_a_commit_plan_file(self) -> None:
        decide = [
            "batch",
            "decide",
            "--batch",
            "batch-1",
            "--decision",
            "accept",
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:00:00+00:00",
        ]
        parse = coordinator.parser().parse_args

        pinned = parse([*decide, "--commit-plan-file", "plan.json"])

        self.assertIs(pinned.handler, coordinator.decide_batch)
        self.assertEqual(pinned.commit_plan_file, "plan.json")
        self.assertIsNone(parse(decide).commit_plan_file)

    def test_batch_create_accepts_supersedes_with_its_approval(self) -> None:
        create = [
            "batch",
            "create",
            "--ticket",
            "#506",
            "--branch",
            "feature/issue-506-x",
            "--worktree",
            "wt",
            "--definition-of-done",
            "resume",
            "--prohibited-change",
            "secrets",
        ]
        parse = coordinator.parser().parse_args

        superseding = parse(
            [
                *create,
                "--supersedes",
                "batch-1",
                "--approved-by",
                "Malove",
                "--approved-at",
                "2026-09-17T00:00:00+00:00",
            ]
        )
        ordinary = parse(create)

        self.assertIs(superseding.handler, coordinator.create_batch)
        self.assertEqual(
            (
                superseding.supersedes,
                superseding.approved_by,
                superseding.approved_at,
            ),
            ("batch-1", "Malove", "2026-09-17T00:00:00+00:00"),
        )
        self.assertEqual(
            (ordinary.supersedes, ordinary.approved_by, ordinary.approved_at),
            (None, None, None),
        )

    def test_batch_decide_accepts_a_findings_file(self) -> None:
        decide = [
            "batch",
            "decide",
            "--batch",
            "batch-1",
            "--decision",
            "accept",
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:00:00+00:00",
        ]
        parse = coordinator.parser().parse_args

        carried = parse([*decide, "--findings-file", "findings.json"])

        self.assertIs(carried.handler, coordinator.decide_batch)
        self.assertEqual(carried.findings_file, "findings.json")
        self.assertIsNone(parse(decide).findings_file)

    def test_batch_decide_accepts_carry_incomplete(self) -> None:
        decide = [
            "batch",
            "decide",
            "--batch",
            "batch-1",
            "--decision",
            "accept",
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:00:00+00:00",
        ]
        parse = coordinator.parser().parse_args

        carried = parse([*decide, "--carry-incomplete"])

        self.assertIs(carried.handler, coordinator.decide_batch)
        self.assertTrue(carried.carry_incomplete)
        self.assertFalse(parse(decide).carry_incomplete)

    def test_batch_decide_and_decision_packet_accept_narrowed(self) -> None:
        decide = [
            "batch",
            "decide",
            "--batch",
            "batch-1",
            "--decision",
            "retry",
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:00:00+00:00",
        ]
        packet = ["batch", "decision-packet", "--batch", "batch-1"]
        parse = coordinator.parser().parse_args

        narrowed = parse([*decide, "--narrowed"])
        previewed = parse([*packet, "--narrowed"])

        self.assertIs(narrowed.handler, coordinator.decide_batch)
        self.assertIs(previewed.handler, coordinator.decision_packet)
        self.assertTrue(narrowed.narrowed and previewed.narrowed)
        self.assertFalse(parse(decide).narrowed or parse(packet).narrowed)

    def test_batch_decision_packet_previews_a_findings_file(self) -> None:
        parse = coordinator.parser().parse_args
        common = ["batch", "decision-packet", "--batch", "batch-1"]

        previewed = parse([*common, "--findings-file", "findings.json"])

        self.assertIs(previewed.handler, coordinator.decision_packet)
        self.assertEqual(previewed.findings_file, "findings.json")
        self.assertIsNone(parse(common).findings_file)

    def test_batch_carry_over_requires_a_batch_and_a_findings_file(self) -> None:
        parse = coordinator.parser().parse_args

        carried = parse(
            ["batch", "carry-over", "--batch", "batch-1", "--findings-file", "f.json"]
        )

        self.assertIs(carried.handler, coordinator.carry_over_findings)
        self.assertEqual((carried.batch, carried.findings_file), ("batch-1", "f.json"))
        for missing in (
            ["batch", "carry-over", "--batch", "batch-1"],
            ["batch", "carry-over", "--findings-file", "f.json"],
        ):
            with self.subTest(missing=missing):
                with (
                    self.assertRaises(SystemExit),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    parse(missing)

    def test_coordinator_parser_wires_the_same_handler(self) -> None:
        args = coordinator.parser().parse_args(["dispatch", "status"])

        self.assertIs(args.handler, coordinator.dispatch_status)

    def test_no_memory_is_available_for_propose_create_and_register(self) -> None:
        parse = coordinator.parser().parse_args
        for command in ("propose", "create"):
            args = parse(
                [
                    "dispatch",
                    command,
                    "--batch",
                    "batch-1",
                    "--role",
                    "architect",
                    "--no-memory",
                ]
            )
            self.assertTrue(args.no_memory)
        args = parse(
            [
                "context-package",
                "register",
                "--batch",
                "batch-1",
                "--candidate-commit",
                "a" * 40,
                "--no-memory",
            ]
        )
        self.assertTrue(args.no_memory)

    def test_dispatch_preflight_exposes_purpose_like_other_dispatch_commands(
        self,
    ) -> None:
        parse = coordinator.parser().parse_args
        default = parse(
            ["dispatch", "preflight", "--batch", "batch-1", "--role", "architect"]
        )
        self.assertIs(default.handler, coordinator.preflight_dispatch)
        self.assertEqual(default.purpose, "work")
        publish = parse(
            [
                "dispatch",
                "preflight",
                "--batch",
                "batch-1",
                "--role",
                "developer",
                "--purpose",
                "publish",
            ]
        )
        self.assertEqual(publish.purpose, "publish")

    def test_operational_guard_commands_resolve_to_their_handlers(self) -> None:
        parse = coordinator.parser().parse_args
        approval = [
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:01:00+00:00",
        ]

        propose = parse(
            [
                "dispatch",
                "propose",
                "--batch",
                "batch-1",
                "--role",
                "code-review",
                "--candidate-commit",
                "abc1234",
            ]
        )
        create = parse(
            [
                "dispatch",
                "create",
                "--batch",
                "batch-1",
                "--transition-digest",
                "f" * 64,
                *approval,
            ]
        )
        pressure = parse(
            [
                "dispatch",
                "context-pressure",
                "--dispatch",
                "dispatch-1",
                "--observed-tokens",
                "5",
                "--source",
                "provider-usage",
            ]
        )

        self.assertIs(propose.handler, coordinator.create_dispatch)
        self.assertTrue(propose.propose)
        self.assertFalse(create.propose)
        self.assertEqual(create.transition_digest, "f" * 64)
        self.assertIs(pressure.handler, coordinator.record_context_pressure)
        self.assertIs(
            parse(["batch", "attention", "check", "--batch", "batch-1"]).handler,
            coordinator.attention_check,
        )
        self.assertIs(
            parse(
                [
                    "batch",
                    "attention",
                    "resolve",
                    "--batch",
                    "batch-1",
                    "--note",
                    "reviewed",
                    *approval,
                ]
            ).handler,
            coordinator.attention_resolve,
        )
        with self.assertRaises(
            SystemExit
        ):  # a role's own claim is never a telemetry source
            parse(
                [
                    "dispatch",
                    "context-pressure",
                    "--dispatch",
                    "dispatch-1",
                    "--observed-tokens",
                    "5",
                    "--source",
                    "self-report",
                ]
            )
        self.assertIn(
            "context-pressure",
            parse(
                [
                    "batch",
                    "decide",
                    "--batch",
                    "b",
                    "--decision",
                    "retry",
                    "--reason-category",
                    "context-pressure",
                    *approval,
                ]
            ).reason_category,
        )

    def test_batch_not_required_resolves_to_its_handler(self) -> None:
        args = coordinator.parser().parse_args(
            [
                "batch",
                "not-required",
                "--batch",
                "batch-123",
                "--approved-by",
                "Malove",
                "--approved-at",
                "2026-09-17T00:01:00+00:00",
                "--reason",
                "already satisfied",
            ]
        )

        self.assertIs(args.handler, coordinator.mark_batch_not_required)

    def test_batch_decide_accepts_abandon_with_a_reason_and_a_reason_category(
        self,
    ) -> None:
        common = [
            "batch",
            "decide",
            "--batch",
            "batch-123",
            "--approved-by",
            "Malove",
            "--approved-at",
            "2026-09-17T00:01:00+00:00",
        ]

        abandon = coordinator.parser().parse_args(
            [*common, "--decision", "abandon", "--reason", "superseded"]
        )
        retry = coordinator.parser().parse_args(
            [*common, "--decision", "retry", "--reason-category", "transport"]
        )
        default = coordinator.parser().parse_args([*common, "--decision", "retry"])

        self.assertEqual((abandon.decision, abandon.reason), ("abandon", "superseded"))
        self.assertEqual(retry.reason_category, "transport")
        self.assertIsNone(default.reason_category)
        self.assertIsNone(default.retry_role)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            coordinator.parser().parse_args(
                [*common, "--decision", "retry", "--reason-category", "flaky-network"]
            )

    def test_batch_decision_packet_takes_the_retry_flags_of_batch_decide(
        self,
    ) -> None:
        common = ["batch", "decision-packet", "--batch", "batch-123"]

        flagged = coordinator.parser().parse_args(
            [*common, "--reason-category", "transport", "--retry-role", "developer"]
        )
        default = coordinator.parser().parse_args(common)

        self.assertEqual(
            (flagged.reason_category, flagged.retry_role), ("transport", "developer")
        )
        self.assertEqual((default.reason_category, default.retry_role), (None, None))
        self.assertIs(default.handler, coordinator.decision_packet)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            coordinator.parser().parse_args([*common, "--retry-role", "qa"])
