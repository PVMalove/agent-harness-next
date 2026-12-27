#!/usr/bin/env python3
"""``approval_policy: auto``: the automatic path from batch approve to accepted publish (issue #643).

The end-to-end run on real Git and a real ledger lives in ``test_coordinator.py``; these tests pin
the parts on data: the configuration gate, the hashed ledger records and their validation, the
decision table, the closed stop list and the final report.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import unittest
from collections.abc import Callable
from unittest import mock
from pathlib import Path

import pytest

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.orchestration.core import config
from harness.orchestration.core.constants import (
    AUTO_REPORT_FIELDS,
    AUTO_RETRY_SEVERITIES,
    AUTO_STOP_REASONS,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.operational_guards import ATTENTION_REASONS
from harness.orchestration.workflow import (
    approval,
    auto_policy,
    auto_report,
    decisions,
    dispatch,
    history,
)

MOMENT = "2026-10-08T00:00:00+00:00"


def _approved_batch() -> JsonObject:
    """A batch whose plan, one dispatch and one decision were all approved by ``policy:auto``."""
    batch: JsonObject = {
        "batch_id": "batch-1",
        "approval_policy": "auto",
        "coordinator_approval": {"approved_by": "policy:auto", "approved_at": MOMENT},
        "dispatches": [
            {
                "dispatch_id": "dispatch-1",
                "role": "architect",
                "state": "reported",
                "brief_sha256": "b" * 64,
                "report": "reports/dispatch-1.json",
                "report_sha256": "r" * 64,
                "decision": {"decision": "accept", "approved_by": "policy:auto"},
            }
        ],
        "coordinator_decisions": [
            {
                "dispatch_id": "dispatch-1",
                "decision": "carry-over",
                "approved_by": "policy:auto",
            }
        ],
    }
    for kind, dispatch_id, evidence in (
        (
            "batch-approve",
            None,
            {
                "plan_sha256": "p" * 64,
                "scope_preflight_status": "ok",
                "definition_of_done_items": 1,
            },
        ),
        (
            "dispatch",
            "dispatch-1",
            {
                "transition_digest": "t" * 64,
                "brief_sha256": "b" * 64,
                "lifted_milestones": [],
                "route_preview": None,
                "reason_category": None,
                "report_sha256": None,
            },
        ),
        (
            "decision",
            "dispatch-1",
            {
                "decision": "accept",
                "report_sha256": "r" * 64,
                "route_preview": None,
                "reason_category": None,
                "basis": "clean report",
                "accepted_risks": [],
                "commit_plan_sha256": None,
                "bug_ticket": None,
                "carried_item_ids": [],
            },
        ),
        (
            "carry-over",
            "dispatch-1",
            {"report_sha256": "r" * 64, "carried_item_ids": ["coordinator-finding-1"]},
        ),
    ):
        approval.record_auto(
            batch,
            kind=kind,
            dispatch_id=dispatch_id,
            rationale=f"{kind} by policy",
            evidence=evidence,
            moment=MOMENT,
        )
    return batch


def _stop(**overrides: object) -> JsonObject:
    return approval.sealed(
        {
            "category": "no-automatic-route",
            "reason": "unknown-reason",
            "detected_at": MOMENT,
            "detected_by": "batch auto-decide",
            "evidence": {"dispatch_id": "dispatch-1"},
            **overrides,
        }
    )


def _report(stop: JsonObject | None) -> JsonObject:
    body: JsonObject = {
        field: None for field in AUTO_REPORT_FIELDS if field != "record_sha256"
    }
    body.update({"batch_id": "batch-1", "stop": stop, "outcome": "stopped"})
    return approval.sealed(body)


class AutoConfigGateTests(unittest.TestCase):
    def _repo(self, policy: dict[str, object]) -> Path:
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(repo, ignore_errors=True))
        (repo / ".harness").mkdir()
        (repo / ".harness/project.json").write_text("{}", encoding="utf-8")
        (repo / ".harness/orchestration.json").write_text(
            json.dumps({"access_policy": {"defaults": {"mode": "inherit"}}, **policy}),
            encoding="utf-8",
        )
        return repo

    def test_auto_retry_min_severity_defaults_to_info_and_batch_can_override(
        self,
    ) -> None:
        self.assertEqual(config._auto_retry_min_severity({}), "info")
        self.assertEqual(
            config._auto_retry_min_severity(
                {"auto_retry_min_severity": "info"},
                {"auto_retry_min_severity": "warning"},
            ),
            "warning",
        )

    def test_approval_policy_refuses_auto_under_a_tty_gate(self) -> None:
        with self.assertRaises(CoordinatorError) as refused:
            config._approval_policy(
                {"approval_policy": "auto", "human_approval_gate": "tty"}
            )
        self.assertIn("human_approval_gate", refused.exception.message)
        self.assertIn("trusted", refused.exception.remedy)
        for policy in ("manual_all", "milestone", "low_risk"):
            with self.subTest(policy=policy):
                self.assertEqual(
                    config._approval_policy(
                        {"approval_policy": policy, "human_approval_gate": "tty"}
                    ),
                    policy,
                )

    def test_config_validation_refuses_an_incompatible_auto_config(self) -> None:
        cases: tuple[tuple[dict[str, object], str], ...] = (
            ({"approval_policy": "auto"}, "worker_attestation_required"),
            (
                {"approval_policy": "auto", "worker_attestation_required": False},
                "worker_attestation_required",
            ),
            (
                {
                    "approval_policy": "auto",
                    "worker_attestation_required": True,
                    "human_approval_gate": "tty",
                },
                "human_approval_gate",
            ),
        )
        for policy, problem in cases:
            with (
                self.subTest(policy=policy),
                self.assertRaises(CoordinatorError) as refused,
            ):
                config._config(self._repo(policy))
            self.assertIn(problem, refused.exception.message)

    def test_config_validation_accepts_a_compatible_auto_config(self) -> None:
        loaded = config._config(
            self._repo(
                {
                    "approval_policy": "auto",
                    "worker_attestation_required": True,
                    "human_approval_gate": "trusted",
                }
            )
        )
        self.assertEqual(config._approval_policy(loaded), "auto")


class AutoLedgerRecordTests(unittest.TestCase):
    def test_record_auto_appends_a_sequenced_hashed_record(self) -> None:
        batch = _approved_batch()
        records = batch["auto_decisions"]
        self.assertEqual([item["sequence"] for item in records], [1, 2, 3, 4])
        self.assertEqual(
            {item["approved_by"] for item in records}, {approval.AUTO_APPROVER}
        )
        history._validate_operational_batch_fields(batch)

    def test_a_batch_without_auto_records_stays_valid(self) -> None:
        history._validate_operational_batch_fields(
            {"batch_id": "batch-1", "dispatches": []}
        )

    def test_record_auto_refuses_an_unknown_kind_or_evidence_shape(self) -> None:
        for kind, evidence in (
            ("merge", {}),
            ("carry-over", {"report_sha256": "r" * 64}),
        ):
            with (
                self.subTest(kind=kind),
                self.assertRaises(CoordinatorError),
            ):
                approval.record_auto(
                    {},
                    kind=kind,
                    dispatch_id=None,
                    rationale="x",
                    evidence=evidence,
                    moment=MOMENT,
                )

    def test_validation_refuses_a_modified_or_misplaced_record(self) -> None:
        cases: dict[str, Callable[[JsonObject], object]] = {
            "rationale": lambda batch: batch["auto_decisions"][0].update(
                rationale="edited"
            ),
            "sequence": lambda batch: batch["auto_decisions"].pop(0),
            "brief": lambda batch: batch["dispatches"][0].update(brief_sha256="c" * 64),
            "decision approver": lambda batch: batch["dispatches"][0][
                "decision"
            ].update(approved_by="Malove"),
            "batch approver": lambda batch: batch["coordinator_approval"].update(
                approved_by="Malove"
            ),
            "carry-over": lambda batch: batch["coordinator_decisions"].clear(),
        }
        for name, change in cases.items():
            with self.subTest(change=name):
                batch = _approved_batch()
                change(batch)
                with self.assertRaises(CoordinatorError) as refused:
                    history._validate_operational_batch_fields(batch)
                self.assertIn("auto_decisions", refused.exception.message)

    def test_validation_accepts_only_a_listed_sealed_stop(self) -> None:
        batch = {"batch_id": "batch-1", "auto_stop": _stop()}
        history._validate_operational_batch_fields(batch)
        for stop in (
            _stop(reason="human-preference"),
            _stop(category="tired"),
            {**_stop(), "reason": "abandon-dead-end"},
        ):
            with (
                self.subTest(stop=stop),
                self.assertRaises(CoordinatorError) as refused,
            ):
                history._validate_operational_batch_fields(
                    {"batch_id": "batch-1", "auto_stop": stop}
                )
            self.assertIn("auto_stop", refused.exception.message)

    def test_the_recorded_report_must_carry_the_recorded_stop(self) -> None:
        stop = _stop()
        history._validate_operational_batch_fields(
            {"batch_id": "batch-1", "auto_stop": stop, "auto_report": _report(stop)}
        )
        history._validate_operational_batch_fields(
            {"batch_id": "batch-1", "auto_report": _report(None)}
        )
        for batch in (
            {"batch_id": "batch-1", "auto_stop": stop, "auto_report": _report(None)},
            {"batch_id": "batch-1", "auto_report": _report(stop)},
            {"batch_id": "batch-2", "auto_report": _report(None)},
            {
                "batch_id": "batch-1",
                "auto_report": {**_report(None), "outcome": "completed"},
            },
        ):
            with (
                self.subTest(batch=batch),
                self.assertRaises(CoordinatorError) as refused,
            ):
                history._validate_operational_batch_fields(batch)
            self.assertIn("auto_report", refused.exception.message)


class AutoDispatchApprovalTests(unittest.TestCase):
    """``_dispatch_approval_mode`` under ``auto``: every milestone is lifted while both the
    project config and the batch choose ``auto`` and no stop is recorded."""

    NO_APPROVAL = argparse.Namespace(approved_by=None, approved_at=None)

    def _batch(self, policy: str, route: str | None = None) -> JsonObject:
        entries: list[JsonObject] = []
        if route is not None:
            entries.append(
                {
                    "dispatch_id": "dispatch-1",
                    "role": "code-review",
                    "decision": {"decision": "retry", "routing": {"route": route}},
                }
            )
        return {
            "approval_policy": policy,
            "allowed_paths": ["**"],
            "dispatches": entries,
        }

    def _cases(
        self,
    ) -> list[tuple[str, JsonObject, str, str, JsonObject | None, str | None]]:
        """(milestone, batch fields, role, purpose, risk, rebase target) per milestone."""
        return [
            ("publish", {}, "developer", "publish", None, None),
            ("risk-trigger", {}, "qa", "work", {"matched_triggers": ["auth"]}, None),
            (
                "risk-reassessment-required",
                {"risk_reassessment_required": True},
                "code-review",
                "work",
                None,
                None,
            ),
            (
                "bypass-rerun",
                {"route": "bypass-rerun"},
                "code-review",
                "work",
                None,
                None,
            ),
            (
                "rebase-fix-forward",
                {"route": "rebase-fix-forward"},
                "developer",
                "work",
                None,
                None,
            ),
            ("rebase-target", {}, "developer", "work", None, "a" * 40),
            ("rebase", {"route": "rebase"}, "rebaser", "work", None, None),
        ]

    def _mode(
        self,
        config_policy: str | None,
        fields: JsonObject,
        role: str,
        purpose: str,
        risk: JsonObject | None,
        target: str | None,
        **batch_fields: object,
    ) -> str:
        batch = {
            **self._batch("auto", fields.get("route")),
            **{key: value for key, value in fields.items() if key != "route"},
            **batch_fields,
        }
        config_ = {"approval_policy": config_policy} if config_policy else {}
        return dispatch._dispatch_approval_mode(
            self.NO_APPROVAL, batch, config_, role, purpose, risk, target
        )

    def test_milestones_are_listed_in_a_fixed_order(self) -> None:
        for name, fields, role, purpose, risk, target in self._cases():
            with self.subTest(milestone=name):
                batch = {
                    **self._batch("manual_all", fields.get("route")),
                    **{key: value for key, value in fields.items() if key != "route"},
                }
                self.assertEqual(
                    dispatch._milestones(batch, "auto", role, purpose, risk, target),
                    [name],
                )
        self.assertEqual(
            dispatch._milestones(
                self._batch("milestone"), "milestone", "qa", "work", None, None
            ),
            ["qa"],
        )

    def test_auto_lifts_every_milestone(self) -> None:
        for name, fields, role, purpose, risk, target in self._cases():
            with self.subTest(milestone=name):
                self.assertEqual(
                    self._mode("auto", fields, role, purpose, risk, target),
                    approval.AUTO_APPROVER,
                )

    def test_a_batch_auto_policy_alone_keeps_the_milestones(self) -> None:
        for config_policy in (None, "milestone"):
            for name, fields, role, purpose, risk, target in self._cases():
                with (
                    self.subTest(config=config_policy, milestone=name),
                    self.assertRaises(CoordinatorError) as refused,
                ):
                    self._mode(config_policy, fields, role, purpose, risk, target)
                self.assertIn("--approved-by", refused.exception.remedy)

    def test_a_recorded_stop_ends_every_policy_approval(self) -> None:
        with self.assertRaises(CoordinatorError) as refused:
            self._mode(
                "auto",
                {},
                "architect",
                "work",
                None,
                None,
                auto_stop={"category": "budget-exhausted", "reason": "stale"},
            )
        self.assertIn("stopped", refused.exception.message)
        self.assertIn("batch auto-report", refused.exception.remedy)

    def test_a_batch_auto_policy_alone_approves_no_transition(self) -> None:
        # A non-milestone transition: only the config decides whether the policy approves it.
        for config_policy in (None, "milestone", "low_risk", "manual_all"):
            with (
                self.subTest(config=config_policy),
                self.assertRaises(CoordinatorError) as refused,
            ):
                self._mode(config_policy, {}, "code-review", "work", None, None)
            self.assertIn("both choose it", refused.exception.message)
            self.assertIn("--approved-by", refused.exception.remedy)

    def test_a_recorded_stop_ends_policy_approval_whatever_the_config(self) -> None:
        for config_policy in (None, "auto", "milestone"):
            with (
                self.subTest(config=config_policy),
                self.assertRaises(CoordinatorError) as refused,
            ):
                self._mode(
                    config_policy,
                    {},
                    "code-review",
                    "work",
                    None,
                    None,
                    auto_stop={"category": "budget-exhausted", "reason": "stale"},
                )
            self.assertIn("stopped", refused.exception.message)

    def test_a_batch_without_a_policy_is_not_approved_by_a_config_auto(self) -> None:
        with self.assertRaises(CoordinatorError) as refused:
            dispatch._dispatch_approval_mode(
                self.NO_APPROVAL,
                {"allowed_paths": ["**"], "dispatches": []},
                {"approval_policy": "auto"},
                "code-review",
                "work",
                None,
            )
        self.assertIn("both choose it", refused.exception.message)

    def test_an_explicit_approval_stays_explicit(self) -> None:
        self.assertEqual(
            dispatch._dispatch_approval_mode(
                argparse.Namespace(approved_by="Malove", approved_at=MOMENT),
                self._batch("auto"),
                {"approval_policy": "auto"},
                "architect",
                "work",
                None,
            ),
            "explicit",
        )


def _clean(role: str, **overrides: object) -> JsonObject:
    report: JsonObject = {
        "role": role,
        "outcome": "completed",
        "blockers": {"status": "none", "details": ""},
        "risks": {"status": "none", "details": ""},
        "checks_run": [{"command": "pytest", "result": "pass", "evidence": "ok"}],
    }
    report.update(overrides)
    return report


def _axes(severity: str, findings: list[JsonObject]) -> JsonObject:
    return {
        axis: {
            "severity": severity,
            "findings": findings,
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
        }
        for axis in ("standards", "spec")
    }


class AutoDecisionTableTests(unittest.TestCase):
    """``category`` and ``finish`` on data: the auto decision table without I/O."""

    WORK: JsonObject = {"role": "developer", "purpose": "work"}

    def _category(
        self,
        stage: str,
        report: JsonObject,
        *,
        scope: list[str] | None = None,
        bypass: bool = False,
        pressure: bool = False,
        auto_retry_min_severity: str = "info",
    ) -> auto_policy.Choice:
        return auto_policy.category(
            stage,
            report,
            {"role": stage, "purpose": "work"},
            scope_warnings=scope or [],
            block_bypass=bypass,
            candidate_moved=False,
            pressure_recorded=pressure,
            auto_retry_min_severity=auto_retry_min_severity,
        )

    def test_a_clean_report_with_risks_is_accepted_and_its_risks_recorded(self) -> None:
        report = _clean(
            "architect",
            risks={"status": "present", "details": "the ledger schema grows"},
            checks_run=[],
        )
        choice = self._category("architect", report)
        self.assertEqual((choice.decision, choice.carry_incomplete), ("accept", False))
        self.assertEqual(
            auto_policy.accepted_risks({}, {}, report),
            [
                {
                    "source": "report",
                    "risks": {
                        "status": "present",
                        "details": "the ledger schema grows",
                    },
                }
            ],
        )

    def test_incomplete_items_of_later_roles_are_carried_with_the_accept(self) -> None:
        item = {"brief_item": "x", "reason": "y", "target_role": "developer"}
        choice = self._category(
            "architect", _clean("architect", incomplete_items=[item])
        )
        self.assertEqual((choice.decision, choice.carry_incomplete), ("accept", True))

    def test_incomplete_items_of_the_role_itself_narrow_the_retry(self) -> None:
        item = {"brief_item": "x", "reason": "y", "target_role": "architect"}
        choice = self._category(
            "architect", _clean("architect", incomplete_items=[item])
        )
        self.assertEqual((choice.decision, choice.narrowed), ("retry", True))

    def test_a_review_with_findings_retries_by_its_structured_evidence(self) -> None:
        finding = {"summary": "x", "file": "a.py", "line": 1}
        choice = self._category(
            "code-review", _clean("code-review", review=_axes("warning", [finding]))
        )
        self.assertEqual((choice.decision, choice.reason_category), ("retry", None))

    def test_info_review_findings_are_accepted_when_threshold_is_warning(self) -> None:
        findings = [
            {"severity": "info", "summary": f"context {n}", "evidence": "reviewed"}
            for n in range(4)
        ]
        review = {
            "recommendation": "accept",
            "standards": {
                "severity": "clean",
                "findings": findings[:2],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
            "spec": {
                "severity": "clean",
                "findings": findings[2:],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
        }
        choice = self._category(
            "code-review",
            _clean("code-review", review=review),
            auto_retry_min_severity="warning",
        )
        self.assertEqual(choice.decision, "accept")

    def test_warning_review_finding_retries_at_warning_threshold(self) -> None:
        finding = {"severity": "warning", "summary": "risk", "evidence": "reviewed"}
        review = {
            "recommendation": "accept",
            "standards": {
                "severity": "warning",
                "findings": [finding],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
            "spec": {
                "severity": "clean",
                "findings": [],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
        }
        choice = self._category(
            "code-review",
            _clean("code-review", review=review),
            auto_retry_min_severity="warning",
        )
        self.assertEqual(choice.decision, "retry")

    def test_default_info_threshold_keeps_retrying_info_findings(self) -> None:
        finding = {"severity": "info", "summary": "context", "evidence": "reviewed"}
        review = {
            "standards": {
                "severity": "clean",
                "findings": [finding],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
            "spec": {
                "severity": "clean",
                "findings": [],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
        }
        choice = self._category("code-review", _clean("code-review", review=review))
        self.assertEqual(choice.decision, "retry")

    def test_clean_review_with_accept_and_info_only_findings_does_not_retry(
        self,
    ) -> None:
        finding = {"severity": "info", "summary": "context", "evidence": "reviewed"}
        review = {
            "recommendation": "accept",
            "standards": {
                "severity": "clean",
                "findings": [finding],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
            "spec": {
                "severity": "clean",
                "findings": [finding],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
        }
        choice = self._category(
            "code-review",
            _clean("code-review", review=review),
            auto_retry_min_severity="info",
        )
        self.assertEqual(choice.decision, "accept")

    def test_explicit_reviewer_retry_is_actionable_at_every_threshold(self) -> None:
        review = {"recommendation": "retry", **_axes("clean", [])}
        report = _clean("code-review", review=review)
        for threshold in AUTO_RETRY_SEVERITIES:
            with self.subTest(threshold=threshold):
                choice = self._category(
                    "code-review", report, auto_retry_min_severity=threshold
                )
                self.assertEqual(choice.decision, "retry")
                evidence = decisions._retry_evidence(report, False)
                assert evidence is not None
                self.assertEqual(evidence[0], "code")

    def test_warning_axis_prevents_plain_accept_even_above_warning_threshold(
        self,
    ) -> None:
        review = {"recommendation": "accept", **_axes("warning", [])}
        for threshold in ("error", "blocker"):
            with self.subTest(threshold=threshold):
                choice = self._category(
                    "code-review",
                    _clean("code-review", review=review),
                    auto_retry_min_severity=threshold,
                )
                self.assertEqual(choice.decision, "retry")

    def test_a_block_bypass_reruns_a_read_only_stage_and_retries_a_writer(self) -> None:
        for stage, expected in (
            ("code-review", "block-bypass"),
            ("qa", "block-bypass"),
            ("developer", "code"),
            ("architect", "code"),
        ):
            with self.subTest(stage=stage):
                choice = self._category(stage, _clean(stage), bypass=True)
                self.assertEqual(
                    (choice.decision, choice.reason_category), ("retry", expected)
                )

    def test_unfinished_developer_requirements_retry_as_requirements(self) -> None:
        for name, report, scope in (
            (
                "not covered",
                _clean(
                    "developer",
                    dod_coverage=[{"dod_item": 1, "not_covered": "out of time"}],
                ),
                [],
            ),
            ("out of scope", _clean("developer"), ["services/b.py"]),
        ):
            with self.subTest(case=name):
                choice = self._category("developer", report, scope=scope)
                self.assertEqual(
                    (choice.decision, choice.reason_category), ("retry", "requirements")
                )

    def test_carried_items_left_not_closed_stop_instead_of_a_retry(self) -> None:
        """Issue #1265: a retry cannot close what the developer reasoned code does not close."""
        retry: JsonObject = {
            "role": "developer",
            "purpose": "work",
            "carried_items": {
                "review": [
                    {"item_id": item_id, "source": {}, "summary": item_id}
                    for item_id in ("review-finding-1", "review-finding-2")
                ]
            },
        }
        closure = [
            {"item_id": "review-finding-1", "commits": ["a" * 40]},
            {"item_id": "review-finding-2", "not_closed": "history below the snapshot"},
        ]
        report = _clean("developer", carried_item_closure=closure)

        stop = auto_policy.not_closed_stop(
            "developer", report, retry, scope_warnings=[], block_bypass=False
        )

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "carried-items-not-closed"),
        )
        self.assertEqual(
            stop.evidence["not_closed"],
            {"review-finding-2": "history below the snapshot"},
        )
        for name, other, scope in (
            ("failed check", {"checks_run": [{"result": "fail"}]}, []),
            ("out of scope", {}, ["services/b.py"]),
            (
                "not covered",
                {"dod_coverage": [{"dod_item": 1, "not_covered": "out of time"}]},
                [],
            ),
        ):
            with self.subTest(case=name):
                self.assertIsNone(
                    auto_policy.not_closed_stop(
                        "developer",
                        {**report, **other},
                        retry,
                        scope_warnings=scope,
                        block_bypass=False,
                    )
                )

    def test_recorded_context_pressure_names_its_category(self) -> None:
        blocked = _clean(
            "developer",
            outcome="blocked",
            blockers={"status": "present", "details": "context is full"},
        )
        self.assertEqual(
            self._category("developer", blocked, pressure=True).reason_category,
            "context-pressure",
        )
        self.assertIsNone(self._category("developer", blocked).reason_category)

    def test_finish_stops_on_a_dead_end_an_unknown_reason_or_an_exhausted_budget(
        self,
    ) -> None:
        retry = {"route": "developer-retry", "next_action": "developer-retry"}
        cases = (
            (None, CoordinatorError("refused", remedy="x"), False, "abandon-dead-end"),
            ({**retry, "reason_category": "unknown"}, None, False, "unknown-reason"),
            (
                {**retry, "reason_category": "code"},
                None,
                True,
                "retry_policy.max_developer_retries",
            ),
        )
        for routing, refusal, exhausted, reason in cases:
            with self.subTest(reason=reason):
                stop = auto_policy.finish(
                    routing, refusal, budget_exhausted=exhausted, bug_ticket=None
                )
                assert stop is not None
                self.assertEqual(stop.reason, reason)

    def test_finish_retries_inside_the_budget(self) -> None:
        """A tooling-retry spends no developer retry, so an exhausted budget does not stop it."""
        for routing, ticket, exhausted in (
            (
                {
                    "route": "fix-forward",
                    "next_action": "developer-retry",
                    "reason_category": "code",
                },
                None,
                False,
            ),
            (
                {
                    "route": "tooling-retry",
                    "next_action": "developer-retry",
                    "reason_category": "tooling",
                },
                "#700",
                True,
            ),
        ):
            with self.subTest(route=routing["route"]):
                self.assertIsNone(
                    auto_policy.finish(
                        routing, None, budget_exhausted=exhausted, bug_ticket=ticket
                    )
                )

    def test_finish_spends_the_budget_only_on_a_proven_code_defect(self) -> None:
        proven = {
            "domain": "code_test",
            "method": "structured",
            "matched": "m",
            "source": "s",
        }
        for domain, method in (
            ("infrastructure", "structured"),
            ("environment_preparation", "structured"),
            ("policy", "approver"),
        ):
            routing = {
                "route": "developer-retry",
                "next_action": "developer-retry",
                "reason_category": "code",
                "failure": {**proven, "domain": domain, "method": method},
            }
            with self.subTest(domain=domain):
                self.assertIsNone(
                    auto_policy.finish(
                        routing, None, budget_exhausted=True, bug_ticket=None
                    )
                )
        # An unknown domain spends no budget, so nothing else would bound the automatic retry:
        # it is the unknown-reason stop, with or without an exhausted budget.
        unproven = {
            "route": "developer-retry",
            "next_action": "developer-retry",
            "reason_category": "code",
            "failure": {**proven, "domain": "unknown", "method": "fallback"},
        }
        for exhausted in (True, False):
            with self.subTest(unknown_exhausted=exhausted):
                stop = auto_policy.finish(
                    unproven, None, budget_exhausted=exhausted, bug_ticket=None
                )
                self.assertIsNotNone(stop)
                assert stop is not None
                self.assertEqual(
                    (stop.category, stop.reason),
                    ("no-automatic-route", "unknown-reason"),
                )
        stop = auto_policy.finish(
            {
                "route": "developer-retry",
                "next_action": "developer-retry",
                "reason_category": "code",
                "failure": proven,
            },
            None,
            budget_exhausted=True,
            bug_ticket=None,
        )
        assert stop is not None
        self.assertEqual(stop.category, "budget-exhausted")

    def test_the_unknown_reason_stop_carries_the_failure_that_showed_it(self) -> None:
        failure = {
            "domain": "unknown",
            "method": "fallback",
            "matched": "no structured evidence classifies the cause",
            "source": "report",
        }
        stop = auto_policy.finish(
            {
                "route": "developer-retry",
                "next_action": "developer-retry",
                "reason_category": "unknown",
                "failure": failure,
            },
            None,
            budget_exhausted=False,
            bug_ticket=None,
        )

        assert stop is not None
        self.assertEqual(stop.reason, "unknown-reason")
        self.assertEqual(stop.evidence["failure"], failure)

    def test_a_tooling_retry_without_a_bug_ticket_is_refused(self) -> None:
        with self.assertRaises(CoordinatorError) as refused:
            auto_policy.finish(
                {
                    "route": "tooling-retry",
                    "next_action": "code-review",
                    "reason_category": "tooling",
                },
                None,
                budget_exhausted=False,
                bug_ticket=None,
            )
        self.assertIn("--bug-ticket", refused.exception.remedy)

    def test_a_block_bypass_needs_a_note(self) -> None:
        with self.assertRaises(CoordinatorError):
            auto_policy.inputs_from(argparse.Namespace(block_bypass=True, note="none"))
        inputs = auto_policy.inputs_from(
            argparse.Namespace(block_bypass=True, note="ran pytest through a wrapper")
        )
        self.assertTrue(inputs.block_bypass)

    def _failed_gate(self, diagnostics: str) -> JsonObject:
        return _clean(
            "qa",
            outcome="failed",
            checks_run=[
                {"command": "make verify", "result": "fail", "evidence": "exit 2"}
            ],
            qa_stages={
                "stages": [
                    {
                        "stage": "gate",
                        "command": "make verify",
                        "result": "fail",
                        "exit_code": 2,
                        "diagnostics": diagnostics,
                    }
                ],
                "failed_stage": "gate",
                "code_checks_started": "started",
            },
        )

    def test_a_qa_gate_failed_on_its_environment_stops_without_a_retry(self) -> None:
        report = self._failed_gate(
            "FAILED tests/a.py::t - OSError: [Errno 30] Read-only file system: "
            "'/tmp/harness-db-1'\n1 failed, 9 passed in 1.00s"
        )
        stop = auto_policy.environment_stop("qa", report, Path("/work/repo"))
        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "qa-environment-failure"),
        )
        self.assertEqual(stop.evidence["command"], "make verify")
        self.assertEqual(
            stop.evidence["classification"]["category"], "read-only-filesystem"
        )
        self.assertIn("batch rewind --to qa", stop.evidence["remedy"])
        # The same evidence from any other stage is no QA environment failure.
        self.assertIsNone(
            auto_policy.environment_stop("developer", report, Path("/work/repo"))
        )

    def test_a_qa_gate_without_a_linker_stops_with_the_toolchain_remedy(self) -> None:
        report = self._failed_gate(
            "error: linker `cc` not found\n"
            'error: could not compile `harness-runtime` (bin "harness-runtime") due to 1 previous error'
        )
        stop = auto_policy.environment_stop("qa", report, Path("/work/repo"))
        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "qa-environment-failure"),
        )
        self.assertEqual(stop.evidence["classification"]["category"], "missing-linker")
        self.assertIn("C toolchain", stop.evidence["remedy"])
        self.assertIn("batch rewind --to qa", stop.evidence["remedy"])

    def test_a_qa_gate_with_a_long_socket_path_stops_with_the_short_directory_remedy(
        self,
    ) -> None:
        report = self._failed_gate(
            "runtime_unavailable: the socket path /tmp/x.sock is longer than 100 bytes"
        )
        stop = auto_policy.environment_stop("qa", report, Path("/work/repo"))
        assert stop is not None
        self.assertEqual(
            stop.evidence["classification"]["category"], "socket-path-too-long"
        )
        self.assertIn("XDG_RUNTIME_DIR", stop.evidence["remedy"])
        self.assertIn("batch rewind --to qa", stop.evidence["remedy"])

    def test_a_qa_gate_command_missing_from_the_image_stops_with_the_image_remedy(
        self,
    ) -> None:
        report = self._failed_gate("sh: cargo: not found")
        stages = report["qa_stages"]
        stages["stages"][0].update(exit_code=127, domain="tooling")
        report["outcome"] = "blocked"
        stop = auto_policy.environment_stop("qa", report, Path("/work/repo"))
        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "qa-environment-failure"),
        )
        self.assertEqual(stop.evidence["command"], "make verify")
        self.assertEqual(stop.evidence["failure"]["domain"], "tooling")
        self.assertEqual(stop.evidence["failure"]["method"], "structured")
        self.assertIn("QA image", stop.evidence["remedy"])
        self.assertIn("batch rewind --to qa", stop.evidence["remedy"])

    def test_a_qa_gate_failed_on_the_code_keeps_the_developer_retry(self) -> None:
        report = self._failed_gate(
            "FAILED tests/a.py::t - AssertionError: assert 1 == 2\n1 failed in 1.00s"
        )
        self.assertIsNone(
            auto_policy.environment_stop("qa", report, Path("/work/repo"))
        )
        self.assertEqual(self._category("qa", report).decision, "retry")

    def test_qa_preparation_environment_stop_requires_confirmation(self) -> None:
        confirmed: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "stages": [
                    {
                        "stage": "preparation",
                        "command": "make bootstrap",
                        "result": "fail",
                        "exit_code": 2,
                        "diagnostics": "dns error: failed to lookup address information",
                    },
                    {
                        "stage": "environment-probe",
                        "command": "probe egress",
                        "result": "fail",
                        "exit_code": 6,
                        "diagnostics": "dns error",
                    },
                    {
                        "stage": "project-file-check",
                        "command": "uv lock --offline --check",
                        "result": "pass",
                        "exit_code": 0,
                    },
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "infrastructure", "signals": ["log:network"]},
            },
        }
        stop = auto_policy.environment_stop("qa", confirmed, Path("/work/repo"))
        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason), ("no-automatic-route", "qa-environment-failure")
        )
        self.assertEqual(stop.evidence["command"], "make bootstrap")
        self.assertEqual(
            stop.evidence["classification"],
            {"method": "structured", "category": "environment_preparation"},
        )
        self.assertEqual(
            stop.evidence["failure"]["domain"], "environment_preparation"
        )
        self.assertIn("batch rewind --to qa", stop.evidence["remedy"])

        # Runtime domain recorded on failed preparation stage is structured confirmation.
        runtime_confirmed: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "stages": [
                    {
                        "stage": "preparation",
                        "command": "make bootstrap",
                        "result": "fail",
                        "exit_code": 127,
                        "domain": "tooling",
                    }
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "unknown", "signals": []},
            },
        }
        runtime_stop = auto_policy.environment_stop(
            "qa", runtime_confirmed, Path("/work/repo")
        )
        assert runtime_stop is not None
        self.assertEqual(runtime_stop.evidence["classification"]["category"], "tooling")
        self.assertIn("batch rewind --to qa", runtime_stop.evidence["remedy"])

        # Unconfirmed preparation failure (even with log:network) returns None.
        unconfirmed: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "stages": [
                    {
                        "stage": "preparation",
                        "command": "make bootstrap",
                        "result": "fail",
                        "exit_code": 2,
                        "diagnostics": "dns error: failed to lookup address information",
                    }
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "unknown", "signals": ["log:network"]},
            },
        }
        self.assertIsNone(
            auto_policy.environment_stop("qa", unconfirmed, Path("/work/repo"))
        )

        # Confirmed project-defect preparation failure returns None (developer retry path).
        defect: JsonObject = {
            "outcome": "failed",
            "qa_stages": {
                "stages": [
                    {
                        "stage": "preparation",
                        "command": "make bootstrap",
                        "result": "fail",
                        "exit_code": 1,
                    },
                    {
                        "stage": "project-file-check",
                        "command": "uv lock --offline --check",
                        "result": "fail",
                        "exit_code": 1,
                    },
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "project-defect", "signals": []},
            },
        }
        self.assertIsNone(auto_policy.environment_stop("qa", defect, Path("/work/repo")))

    def test_finish_records_fmea_id_on_unproven_failure_error(self) -> None:
        unconfirmed_report: JsonObject = {
            "outcome": "blocked",
            "qa_stages": {
                "stages": [
                    {
                        "stage": "preparation",
                        "command": "make bootstrap",
                        "result": "fail",
                        "exit_code": 2,
                        "diagnostics": "tunnel error: failed to create underlying connection",
                    }
                ],
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "unknown", "signals": ["log:network"]},
            },
        }
        with self.assertRaises(decisions.UnprovenFailureError) as raised:
            decisions._retry_routing(
                "qa",
                unconfirmed_report,
                dispatch_candidate="a",
                current_candidate="a",
                explicit_category=None,
            )
        self.assertIs(raised.exception.fmea, FmeaId.QA_PREPARATION_UNCONFIRMED)
        stop = auto_policy.finish(
            None, raised.exception, budget_exhausted=False, bug_ticket=None
        )
        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason), ("no-automatic-route", "unknown-reason")
        )
        self.assertEqual(
            stop.evidence["fmea"], FmeaId.QA_PREPARATION_UNCONFIRMED.value
        )

    def test_a_stop_outside_the_closed_list_cannot_exist(self) -> None:
        with self.assertRaises(CoordinatorError):
            auto_policy.Stop("no-automatic-route", "operator-preference", {})


TICKET_DIFF_TESTS = ["scripts/ticket-diff.sh", "tools/tests/test_ci_triggers.py"]
OUTSIDE_ROOTS = "ticket-diff: путь теста вне сервисов и libs: tools/tests/test_ci_triggers.py\nexit 4"
ASSERTION_FAILED = (
    "FAILED tools/tests/test_ci_triggers.py::test_x - assert 1 == 2\nexit 1"
)


def _plan_dispatch(role: str, dispatch_id: str, **extra: object) -> JsonObject:
    """A brief whose verification plan runs a lint stage and a ticket-diff pytest stage."""
    return {
        "dispatch_id": dispatch_id,
        "role": role,
        "purpose": "work",
        "verification_plan": {
            "stages": [
                {"stage_id": "lint", "kind": "custom", "argv": ["make", "lint"]},
                {"stage_id": "tests", "kind": "pytest", "argv": TICKET_DIFF_TESTS},
            ]
        },
        **extra,
    }


def _plan_report(role: str, evidence: str, **overrides: object) -> JsonObject:
    """A report whose lint stage passed and whose pytest stage failed with ``evidence``."""
    return _clean(
        role,
        checks_run=[
            {"command": "make lint", "result": "pass", "evidence": "ok"},
            {
                "command": " ".join(TICKET_DIFF_TESTS),
                "result": "fail",
                "evidence": evidence,
            },
        ],
        **overrides,
    )


class AutoVerificationPlanStopTests(unittest.TestCase):
    """Issue #1272: a failed verification plan stage a developer retry cannot fix stops the path."""

    REVIEW = _plan_dispatch("code-review", "dispatch-review")
    RETRY = _plan_dispatch(
        "developer",
        "dispatch-retry",
        carried_items={
            "review": [
                {"item_id": item_id, "source": {}, "summary": item_id}
                for item_id in ("review-finding-1", "review-finding-2")
            ]
        },
    )
    CLOSURE = [
        {"item_id": "review-finding-1", "commits": ["a" * 40]},
        {"item_id": "review-finding-2", "not_closed": "history below the snapshot"},
    ]

    def _stop(
        self,
        stage: str,
        report: JsonObject,
        dispatch: JsonObject,
        earlier: list[auto_policy.EarlierReport] | None = None,
    ) -> auto_policy.Stop | None:
        return auto_policy.report_stop(
            stage,
            report,
            dispatch,
            earlier or [],
            scope_warnings=[],
            block_bypass=False,
        )

    def _choice(
        self, stage: str, report: JsonObject, dispatch: JsonObject
    ) -> auto_policy.Choice:
        return auto_policy.category(
            stage,
            report,
            dispatch,
            scope_warnings=[],
            block_bypass=False,
            candidate_moved=False,
            pressure_recorded=False,
        )

    def _reviewed(self, evidence: str) -> list[auto_policy.EarlierReport]:
        return [
            auto_policy.EarlierReport(
                self.REVIEW, _plan_report("code-review", evidence, review={})
            )
        ]

    def test_a_stage_that_fails_before_its_tests_stops_with_a_remedy(self) -> None:
        report = _plan_report(
            "code-review", OUTSIDE_ROOTS, review={"recommendation": "accept"}
        )
        self.assertEqual(
            self._choice("code-review", report, self.REVIEW).decision, "retry"
        )

        stop = self._stop("code-review", report, self.REVIEW)

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "verification-plan-failure"),
        )
        self.assertEqual(stop.evidence["sign"], "configuration")
        self.assertEqual(
            [(item["stage_id"], item["evidence"]) for item in stop.evidence["stages"]],
            [("tests", OUTSIDE_ROOTS)],
        )
        self.assertIn("verification_plan_policy", stop.evidence["remedy"])
        self.assertIn("--supersedes", stop.evidence["remedy"])

    def test_only_a_pytest_plan_stage_ending_with_exit_4_is_a_configuration_failure(
        self,
    ) -> None:
        for name, report, brief in (
            ("failed test", _plan_report("code-review", ASSERTION_FAILED), self.REVIEW),
            ("exit 40", _plan_report("code-review", "exit 40"), self.REVIEW),
            (
                "custom stage",
                _clean(
                    "code-review",
                    checks_run=[
                        {"command": "make lint", "result": "fail", "evidence": "exit 4"}
                    ],
                ),
                self.REVIEW,
            ),
            (
                "no plan",
                _plan_report("code-review", OUTSIDE_ROOTS),
                {"role": "code-review", "purpose": "work"},
            ),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop("code-review", report, brief))
        for evidence in ("exit code: 4", "Exited with code 4", "exit_code=4"):
            with self.subTest(evidence=evidence):
                stop = self._stop(
                    "code-review", _plan_report("code-review", evidence), self.REVIEW
                )
                self.assertIsNotNone(stop)

    def test_the_same_stage_failing_alike_on_two_candidates_stops(self) -> None:
        report = _plan_report("developer", ASSERTION_FAILED)
        retry = _plan_dispatch("developer", "dispatch-retry")

        stop = self._stop(
            "developer", report, retry, self._reviewed(f"  {ASSERTION_FAILED}\n")
        )

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "verification-plan-failure"),
        )
        self.assertEqual(stop.evidence["sign"], "repeated")
        self.assertEqual(stop.evidence["previous_dispatch_id"], "dispatch-review")
        self.assertEqual(
            [item["stage_id"] for item in stop.evidence["stages"]], ["tests"]
        )
        for name, earlier in (
            ("first failure", []),
            ("other output", self._reviewed("FAILED other - assert 2 == 3")),
            (
                "the stage passed in between",
                [
                    auto_policy.EarlierReport(
                        _plan_dispatch("developer", "dispatch-2"),
                        _clean(
                            "developer",
                            checks_run=[
                                {
                                    "command": " ".join(TICKET_DIFF_TESTS),
                                    "result": "pass",
                                    "evidence": "1 passed",
                                }
                            ],
                        ),
                    ),
                    *self._reviewed(ASSERTION_FAILED),
                ],
            ),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop("developer", report, retry, earlier))

    def test_carried_items_not_closed_stop_despite_a_repeated_stage_failure(
        self,
    ) -> None:
        report = _plan_report(
            "developer", ASSERTION_FAILED, carried_item_closure=self.CLOSURE
        )
        self.assertEqual(
            self._choice("developer", report, self.RETRY).reason_category,
            "requirements",
        )

        stop = self._stop(
            "developer",
            report,
            self.RETRY,
            self._reviewed("FAILED tools/tests/test_ci_triggers.py::test_x"),
        )

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("no-automatic-route", "carried-items-not-closed"),
        )
        self.assertEqual(
            stop.evidence["not_closed"],
            {"review-finding-2": "history below the snapshot"},
        )
        self.assertEqual(stop.evidence["repeated_stage_failures"], ["tests"])
        self.assertIsNone(self._stop("developer", report, self.RETRY))

    def test_a_review_without_findings_whose_only_obstacle_is_a_check_stops(
        self,
    ) -> None:
        """Issue #1437: a developer retry cannot fix a check the review found no defect for."""
        for result, recommendation in (
            ("fail", "accept"),
            ("not_run", "accept"),
            ("fail", "retry"),
        ):
            with self.subTest(result=result, recommendation=recommendation):
                report = _clean(
                    "code-review",
                    checks_run=[
                        {
                            "command": "cargo test -p ipc --lib",
                            "result": result,
                            "evidence": "state@0.1.0 requires rustc 1.100.1",
                        }
                    ],
                    review={**_axes("none", []), "recommendation": recommendation},
                )

                stop = self._stop("code-review", report, self.REVIEW)

                assert stop is not None
                self.assertEqual(
                    (stop.category, stop.reason),
                    ("no-automatic-route", "unknown-reason"),
                )
                self.assertEqual(stop.evidence["sign"], "read-only-check")
                self.assertEqual(
                    [check["command"] for check in stop.evidence["checks"]],
                    ["cargo test -p ipc --lib"],
                )
                self.assertIn("--reason-category", stop.evidence["remedy"])

    def test_a_review_with_findings_or_another_obstacle_keeps_the_retry_route(
        self,
    ) -> None:
        failed = [{"command": "cargo test", "result": "fail", "evidence": "x"}]
        finding = {"severity": "warning", "summary": "bug"}
        for name, stage, report in (
            (
                "finding",
                "code-review",
                _clean(
                    "code-review",
                    checks_run=failed,
                    review={**_axes("warning", [finding]), "recommendation": "retry"},
                ),
            ),
            (
                "blocked",
                "code-review",
                _clean(
                    "code-review",
                    outcome="blocked",
                    checks_run=failed,
                    review={**_axes("none", []), "recommendation": "accept"},
                ),
            ),
            (
                "no review section",
                "code-review",
                _clean("code-review", checks_run=failed),
            ),
            ("developer", "developer", _clean("developer", checks_run=failed)),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop(stage, report, self.REVIEW))

    def test_earlier_reports_are_the_decided_ones_before_the_dispatch_newest_first(
        self,
    ) -> None:
        decided = {"decision": "retry"}
        batch: JsonObject = {
            "dispatches": [
                {"dispatch_id": "d-1", "state": "reported", "decision": decided},
                {"dispatch_id": "d-2", "state": "abandoned"},
                {"dispatch_id": "d-3", "state": "reported", "decision": decided},
                {"dispatch_id": "d-4", "state": "reported"},
                {"dispatch_id": "d-5", "state": "reported", "decision": decided},
            ]
        }
        with (
            mock.patch.object(
                auto_policy, "_load_dispatch", lambda _root, item: {"dispatch_id": item}
            ),
            mock.patch.object(
                auto_policy,
                "_pending_report",
                lambda _root, _batch, entry: {"of": entry["dispatch_id"]},
            ),
        ):
            earlier = auto_policy.earlier_reports(
                Path("/state"), batch, {"dispatch_id": "d-4"}
            )

        self.assertEqual(
            [(item.dispatch["dispatch_id"], item.report["of"]) for item in earlier],
            [("d-3", "d-3"), ("d-1", "d-1")],
        )


NOT_RUN = "the run exceeded the 600 second foreground command limit (exit 143)"


def _narrowed_brief(dispatch_id: str, source: str | None, candidate: str) -> JsonObject:
    """A verification brief on ``candidate``; with ``source``, a narrowed retry of its report."""
    brief: JsonObject = {
        "dispatch_id": dispatch_id,
        "role": "verification",
        "purpose": "work",
        "candidate_commit": candidate,
    }
    if source is not None:
        brief["carried_items"] = {
            "incomplete-item": [
                {
                    "item_id": f"incomplete-item-{source}",
                    "source": {"dispatch_id": source, "route": "narrowed-retry"},
                    "summary": "Run make verify",
                }
            ]
        }
    return brief


def _incomplete_report(evidence: str = NOT_RUN) -> JsonObject:
    return _clean(
        "verification",
        checks_run=[
            {"command": "make verify", "result": "not_run", "evidence": evidence}
        ],
        incomplete_items=[
            {
                "brief_item": "Run make verify",
                "reason": "make verify did not finish",
                "target_role": "verification",
            }
        ],
    )


class AutoNarrowedRetryRepeatTests(unittest.TestCase):
    """Issue #1434: a narrowed retry whose report repeats the previous one stops the path."""

    CANDIDATE = "c" * 40
    NARROWED = {"route": "narrowed-retry", "next_action": "verification"}

    def _stop(
        self,
        report: JsonObject,
        *,
        routing: JsonObject | None = None,
        previous: JsonObject | None = None,
        candidate: str = CANDIDATE,
    ) -> auto_policy.Stop | None:
        """The stop for the report of ``d-3``, a narrowed retry of ``d-2``'s report, which was
        itself a narrowed retry of ``d-1``'s report."""
        earlier = [
            auto_policy.EarlierReport(
                _narrowed_brief("d-2", "d-1", self.CANDIDATE),
                previous if previous is not None else _incomplete_report(),
            ),
            auto_policy.EarlierReport(
                _narrowed_brief("d-1", None, self.CANDIDATE), _incomplete_report()
            ),
        ]
        return auto_policy.narrowed_repeat_stop(
            "verification",
            routing if routing is not None else self.NARROWED,
            report,
            _narrowed_brief("d-3", "d-2", candidate),
            earlier,
        )

    def test_a_second_narrowed_report_alike_stops_instead_of_a_third(self) -> None:
        stop = self._stop(_incomplete_report(f"  {NOT_RUN}\n"))

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason),
            ("budget-exhausted", "narrowed-retry-repeated"),
        )
        self.assertEqual(stop.evidence["previous_dispatch_id"], "d-2")
        self.assertEqual(stop.evidence["candidate_commit"], self.CANDIDATE)
        self.assertEqual(
            stop.evidence["incomplete_items"],
            _incomplete_report()["incomplete_items"],
        )
        self.assertEqual(
            [check["evidence"] for check in stop.evidence["checks"]], [f"  {NOT_RUN}\n"]
        )
        self.assertIn("batch decide", stop.evidence["remedy"])

    def test_other_evidence_another_candidate_or_route_is_no_stop(self) -> None:
        other_item = _incomplete_report()
        other_item["incomplete_items"][0]["reason"] = "the worker ran out of context"
        for name, kwargs in (
            ("other check evidence", {"report": _incomplete_report("exit 2")}),
            ("other item reason", {"report": other_item}),
            (
                "another candidate",
                {"report": _incomplete_report(), "candidate": "d" * 40},
            ),
            (
                "a tooling retry",
                {
                    "report": _incomplete_report(),
                    "routing": {"route": "tooling-retry"},
                },
            ),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop(**kwargs))

    def test_the_first_narrowed_retry_is_never_stopped(self) -> None:
        """The first narrowed run covers fewer items than the full run, so it may finish them."""
        stop = auto_policy.narrowed_repeat_stop(
            "verification",
            self.NARROWED,
            _incomplete_report(),
            _narrowed_brief("d-2", "d-1", self.CANDIDATE),
            [
                auto_policy.EarlierReport(
                    _narrowed_brief("d-1", None, self.CANDIDATE), _incomplete_report()
                )
            ],
        )
        self.assertIsNone(stop)


WARNING = {
    "severity": "warning",
    "summary": "the seed races a swapped component",
    "evidence": "x",
}
FIX_FORWARD = {"route": "fix-forward", "next_action": "developer-retry"}


def _reviewed(
    dispatch_id: str,
    *,
    decision: str = "retry",
    approved_by: str = approval.AUTO_APPROVER,
    route: str = "fix-forward",
) -> auto_policy.EarlierReport:
    """A decided code-review report with one warning finding on each axis."""
    return auto_policy.EarlierReport(
        {
            "dispatch_id": dispatch_id,
            "role": "code-review",
            "candidate_commit": "c" * 40,
        },
        _clean(
            "code-review",
            review={"recommendation": "retry", **_axes("warning", [WARNING])},
        ),
        {"decision": decision, "approved_by": approved_by, "routing": {"route": route}},
    )


def _developed(dispatch_id: str, role: str = "developer") -> auto_policy.EarlierReport:
    return auto_policy.EarlierReport(
        {"dispatch_id": dispatch_id, "role": role, "purpose": "work"},
        _clean(role),
        {"decision": "accept", "approved_by": approval.AUTO_APPROVER},
    )


class AutoReviewRetryRepeatTests(unittest.TestCase):
    """Issue #1438: code-review retries in a row with findings stop for a human."""

    PENDING = {
        "dispatch_id": "r-3",
        "role": "code-review",
        "candidate_commit": "e" * 40,
    }

    def _stop(
        self,
        earlier: list[auto_policy.EarlierReport],
        routing: JsonObject = FIX_FORWARD,
    ) -> auto_policy.Stop | None:
        report = _clean(
            "code-review",
            review={"recommendation": "retry", **_axes("warning", [WARNING])},
        )
        return auto_policy.review_repeat_stop(
            "code-review", routing, report, self.PENDING, earlier
        )

    def test_a_third_review_with_findings_stops_instead_of_a_fix_forward(self) -> None:
        stop = self._stop(
            [_developed("d-2"), _reviewed("r-2"), _developed("d-1"), _reviewed("r-1")]
        )

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason), ("budget-exhausted", "review-retry-repeated")
        )
        self.assertEqual(
            [review["dispatch_id"] for review in stop.evidence["reviews"]],
            ["r-1", "r-2", "r-3"],
        )
        self.assertEqual(stop.evidence["reviews"][-1]["findings"], [WARNING, WARNING])
        self.assertIn("--to architect", stop.evidence["remedy"])
        self.assertIn("override-warning", stop.evidence["remedy"])

    def test_the_chain_breaks_at_a_settled_review_a_human_or_an_architect(self) -> None:
        for name, breaker in (
            ("an accepted review", _reviewed("r-1", decision="accept")),
            ("a human retry", _reviewed("r-1", approved_by="alice")),
            ("another route", _reviewed("r-1", route="architect-retry")),
            ("an architect report", _developed("a-1", role="architect")),
        ):
            with self.subTest(case=name):
                self.assertIsNone(
                    self._stop([_developed("d-2"), _reviewed("r-2"), breaker])
                )

    def test_a_second_review_retry_or_another_route_is_no_stop(self) -> None:
        self.assertIsNone(self._stop([_developed("d-1"), _reviewed("r-1")]))
        self.assertIsNone(
            self._stop(
                [_reviewed("r-2"), _reviewed("r-1")],
                routing={"route": "tooling-retry"},
            )
        )


def _located(evidence: str, severity: str = "warning") -> JsonObject:
    return {"severity": severity, "summary": "a defect", "evidence": evidence}


class AutoLateReviewFindingTests(unittest.TestCase):
    """Issue #1438: a delta-review whose findings point only outside the fix is no fix-forward."""

    DELTA: JsonObject = {
        "dispatch_id": "r-2",
        "role": "code-review",
        "candidate_commit": "e" * 40,
        "delta_review_scope": {
            "mode": "delta",
            "delta_base": "d" * 40,
            "delta_commits": ["e" * 40],
        },
    }
    # The fix changed lines 40-45 of src/seed.rs and nothing else.
    CHANGED = {"crates/ipc/src/seed.rs": [(40, 45)]}

    def _stop(
        self,
        findings: list[JsonObject],
        *,
        dispatch: JsonObject | None = None,
        changed: dict[str, list[tuple[int, int]]] | None = CHANGED,
        **report: object,
    ) -> auto_policy.Stop | None:
        review = {"recommendation": "retry", **_axes("warning", [])}
        review["standards"]["findings"] = findings
        return auto_policy.late_review_stop(
            "code-review",
            _clean("code-review", review=review, **report),
            dispatch if dispatch is not None else self.DELTA,
            changed,
            scope_warnings=[],
            block_bypass=False,
            auto_retry_min_severity="warning",
        )

    def test_findings_only_outside_the_fix_stop_for_a_human(self) -> None:
        late = _located(
            "seed.rs:468-477: the created directory is not removed; seed.rs:710"
        )
        stop = self._stop([late, _located("seed.rs:41", severity="info")])

        assert stop is not None
        self.assertEqual(
            (stop.category, stop.reason), ("no-automatic-route", "review-late-findings")
        )
        self.assertEqual(stop.evidence["findings"], [late])
        self.assertEqual(stop.evidence["delta_base"], "d" * 40)
        self.assertEqual(stop.evidence["candidate_commit"], "e" * 40)
        self.assertEqual(
            stop.evidence["changed_lines"], {"crates/ipc/src/seed.rs": [[40, 45]]}
        )
        self.assertIn("batch decide --decision retry", stop.evidence["remedy"])

    def test_a_finding_in_the_fix_or_without_a_location_keeps_the_fix_forward(
        self,
    ) -> None:
        late = _located("crates/ipc/src/seed.rs:100")
        for name, findings in (
            ("a regression of the fix", [late, _located("seed.rs:44: a new race")]),
            ("a range overlapping the fix", [_located("src/seed.rs:30-40")]),
            ("no location", [late, _located("the seeding races a swapped component")]),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop(findings))

    def test_a_full_review_another_obstacle_or_no_diff_is_no_stop(self) -> None:
        late = [_located("seed.rs:100")]
        scope = {**self.DELTA["delta_review_scope"], "mode": "full"}
        full = {**self.DELTA, "delta_review_scope": scope}
        for name, kwargs in (
            ("a full review", {"dispatch": full}),
            (
                "no delta review",
                {"dispatch": {"dispatch_id": "r-2", "role": "code-review"}},
            ),
            ("an unknown diff", {"changed": None}),
            ("a blocker", {"blockers": {"status": "present", "details": "x"}}),
        ):
            with self.subTest(case=name):
                self.assertIsNone(self._stop(late, **kwargs))


class AutoStopListTests(unittest.TestCase):
    """The closed stop list on ledger facts that need no I/O."""

    def _finding(self, reason: str) -> dict[str, str]:
        return {"key": f"{reason}:dispatch-1", "reason": reason}

    def test_each_attention_reason_maps_to_one_listed_stop(self) -> None:
        for reason, expected in (
            ("stale-dispatch", ("integrity-failure", "stale")),
            ("stale-evidence", ("integrity-failure", "stale")),
            ("retry-queued-too-long", ("integrity-failure", "stale")),
            (
                "infrastructure-retry-repeated",
                ("budget-exhausted", "attention_policy.max_infrastructure_retries"),
            ),
            (
                "tooling-retry-repeated",
                ("budget-exhausted", "tooling-retry-repeated"),
            ),
            ("unknown-reason", ("no-automatic-route", "unknown-reason")),
        ):
            with self.subTest(reason=reason):
                [stop] = auto_policy.attention_stops({}, [self._finding(reason)])
                self.assertEqual((stop.category, stop.reason), expected)

    def test_an_acknowledged_finding_is_no_stop_but_the_flag_is(self) -> None:
        finding = self._finding("stale-dispatch")
        self.assertEqual(
            auto_policy.attention_stops(
                {"attention_acknowledged": [finding["key"]]}, [finding]
            ),
            [],
        )
        [stop] = auto_policy.attention_stops(
            {
                "needs_attention": True,
                "attention_reason": "infrastructure-retry-repeated",
            },
            [],
        )
        self.assertEqual(stop.category, "budget-exhausted")

    def test_a_spent_continuation_budget_is_a_budget_stop(self) -> None:
        batch: JsonObject = {
            "dispatches": [
                {"dispatch_id": "dispatch-1", "state": "checkpointed"},
                {"dispatch_id": "dispatch-2", "state": "rate_limited"},
            ],
            "coordinator_decisions": [
                {"dispatch_id": "dispatch-1", "decision": "continue"},
                {"dispatch_id": "dispatch-1", "decision": "continue"},
                {"dispatch_id": "dispatch-2", "decision": "continue-automatic"},
            ],
        }
        stops = auto_policy._continuation_stops({}, batch)
        self.assertEqual(
            [(stop.reason, stop.evidence["dispatch_id"]) for stop in stops],
            [
                ("continuation_policy.max_continuations", "dispatch-1"),
                ("continuation_policy.max_rate_limit_resumes", "dispatch-2"),
            ],
        )

    def test_a_recorded_stop_ends_the_policy_auto_accept(self) -> None:
        config_ = {"approval_policy": "auto"}
        batch: JsonObject = {"approval_policy": "auto"}
        architect = {"role": "architect", "purpose": "work"}
        report = _clean("architect", checks_run=[])
        self.assertEqual(
            decisions._auto_accept_policy(config_, batch, architect, report), "auto"
        )
        stopped = {**batch, "auto_stop": _stop()}
        self.assertIsNone(
            decisions._auto_accept_policy(config_, stopped, architect, report)
        )
        self.assertFalse(approval.auto_active(config_, stopped))
        self.assertTrue(approval.auto_configured(config_, stopped))


class AutoReportBuildTests(unittest.TestCase):
    """``auto_report.build`` on data: the machine-readable final report."""

    def _rows(self) -> list[tuple[JsonObject, JsonObject, JsonObject | None]]:
        review_entry = {
            "dispatch_id": "dispatch-2",
            "role": "code-review",
            "decision": {"decision": "retry"},
        }
        review_brief = {
            "candidate_commit": "c" * 40,
            "carried_items": {
                "coordinator-finding": [
                    {"item_id": "coordinator-finding-1", "summary": "reset the counter"}
                ]
            },
        }
        review = _clean(
            "code-review",
            review=_axes("warning", [{"summary": "x"}]),
        )
        qa_entry = {
            "dispatch_id": "dispatch-3",
            "role": "qa",
            "decision": {"decision": "accept"},
        }
        qa = _clean("qa", qa_stages={"failed_stage": None})
        return [
            (review_entry, review_brief, review),
            (qa_entry, {"candidate_commit": "c" * 40}, qa),
        ]

    def _batch(self, **fields: object) -> JsonObject:
        batch = _approved_batch()
        batch.update(
            {
                "ticket": "#643",
                "branch": "feature/issue-643",
                "state": "completed",
                "definition_of_done": ["first", "second"],
                "allowed_paths": ["**"],
                "commit_plan": [
                    {
                        "id": "one",
                        "summary": "a",
                        "expected_paths": ["**"],
                        "covers": [1],
                    },
                    {
                        "id": "two",
                        "summary": "b",
                        "expected_paths": ["**"],
                        "covers": [1, 2],
                    },
                ],
                "coordinator_decisions": [
                    {
                        "dispatch_id": "dispatch-2",
                        "decision": "retry",
                        "approved_by": "policy:auto",
                        "next_role": "developer",
                        "routing": {
                            "route": "fix-forward",
                            "reason_category": "code",
                            "previous_role": "code-review",
                            "next_role": "developer",
                            "next_action": "developer-retry",
                        },
                    }
                ],
            }
        )
        batch["auto_decisions"][2]["evidence"]["accepted_risks"] = [
            {
                "source": "report",
                "risks": {"status": "present", "details": "the schema grows"},
            }
        ]
        batch.update(fields)
        return batch

    def _build(self, batch: JsonObject, stop: JsonObject | None = None) -> JsonObject:
        return auto_report.build(
            batch,
            self._rows(),
            {},
            stop=stop,
            candidate="c" * 40,
            settled={"coordinator-finding-1"},
            coverage={1: ["a" * 40]},
            recorded_at=MOMENT,
        )

    def test_a_completed_batch_reports_every_decision_risk_retry_and_result(
        self,
    ) -> None:
        report = self._build(self._batch())

        self.assertEqual(set(report) | {"record_sha256"}, AUTO_REPORT_FIELDS)
        self.assertEqual(report["outcome"], "completed")
        self.assertEqual(len(report["decisions"]), 4)
        self.assertEqual(
            report["accepted_risks"],
            [
                {
                    "dispatch_id": "dispatch-1",
                    "source": "report",
                    "risks": {"status": "present", "details": "the schema grows"},
                }
            ],
        )
        self.assertEqual(
            report["findings"],
            [
                {
                    "item_id": "coordinator-finding-1",
                    "source": "coordinator-finding",
                    "summary": "reset the counter",
                    "state": "settled",
                }
            ],
        )
        self.assertEqual(
            [(item["route"], item["reason_category"]) for item in report["retries"]],
            [("fix-forward", "code")],
        )
        self.assertEqual(report["budget"]["developer_retries"], {"spent": 1, "max": 1})
        self.assertEqual(report["commit_plan"]["entries"], ["one", "two"])
        self.assertEqual(
            [
                (item["dod_item"], item["plan_entries"], item["covered"])
                for item in report["dod_coverage"]
            ],
            [(1, ["one", "two"], True), (2, ["two"], False)],
        )
        self.assertEqual(
            report["review"],
            [
                {
                    "dispatch_id": "dispatch-2",
                    "candidate_commit": "c" * 40,
                    "decision": "retry",
                    "severity": {"standards": "warning", "spec": "warning"},
                    "findings": 2,
                }
            ],
        )
        self.assertEqual(
            report["qa"][0]["checks"], [{"command": "pytest", "result": "pass"}]
        )
        self.assertIn("explicit human confirmation", report["next_human_action"])
        self.assertIn("auto-merge is forbidden", report["next_human_action"])

    def test_a_stopped_batch_reports_its_stop_and_the_default_plan(self) -> None:
        stop = _stop()
        report = self._build(
            self._batch(state="awaiting-approval", commit_plan=None), stop
        )

        self.assertEqual((report["outcome"], report["stop"]), ("stopped", stop))
        self.assertEqual(report["commit_plan"]["source"], "default")
        self.assertIn("unknown-reason", report["next_human_action"])
        sealed = approval.sealed(report)
        history._validate_operational_batch_fields(
            {"batch_id": "batch-1", "auto_stop": stop, "auto_report": sealed}
        )


# -- hardening (refactor pass 2026-10-08) -----------------------------------------------------------


def test_the_stop_order_is_integrity_then_budget_then_route() -> None:
    """The playbook detects stops in this order; the order covers the whole closed list."""
    assert auto_policy.STOP_ORDER == (
        "integrity-failure",
        "budget-exhausted",
        "no-automatic-route",
    )
    assert set(auto_policy.STOP_ORDER) == set(AUTO_STOP_REASONS)


def test_an_integrity_stop_comes_before_a_spent_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def changed(repo: Path, batch: JsonObject) -> None:
        raise CoordinatorError("the installed runtime changed", remedy="restore it")

    def no_status(root: Path, dispatch_id: str) -> JsonObject:
        raise CoordinatorError("no status", remedy="none")

    monkeypatch.setattr(auto_policy, "_validate_harness_runtime_snapshot", changed)
    monkeypatch.setattr(auto_policy, "_load_dispatch_status", no_status)
    monkeypatch.setattr(auto_policy, "_attention_findings", lambda *_: [])
    batch: JsonObject = {
        "state": "awaiting-approval",
        "dispatches": [{"dispatch_id": "dispatch-1", "state": "checkpointed"}],
        "coordinator_decisions": [
            {"dispatch_id": "dispatch-1", "decision": "continue"},
            {"dispatch_id": "dispatch-1", "decision": "continue"},
        ],
    }

    stops = auto_policy.fact_stops(tmp_path, tmp_path, {}, batch, MOMENT)

    assert [(stop.category, stop.reason) for stop in stops] == [
        ("integrity-failure", "harness-snapshot-changed"),
        ("budget-exhausted", "continuation_policy.max_continuations"),
    ]


def test_every_attention_reason_has_a_listed_stop() -> None:
    """An attention reason without a stop would be silently ignored by the automatic path."""
    assert set(auto_policy.ATTENTION_STOPS) == set(ATTENTION_REASONS)


@pytest.mark.parametrize("axis", ["standards", "spec"])
def test_a_review_axis_that_names_blockers_is_not_accepted(axis: str) -> None:
    review = _axes("clean", [])
    review[axis]["blockers"] = {
        "status": "present",
        "details": "the migration cannot be rolled back",
    }
    report = _clean("code-review", review=review)

    obstacles = auto_policy.accept_obstacles(
        "code-review",
        report,
        {"role": "code-review", "purpose": "work"},
        scope_warnings=[],
        block_bypass=False,
    )

    assert obstacles == ["a review axis names blockers"]


@pytest.mark.parametrize(
    ("role", "result", "accepted"),
    [
        ("developer", "pass", True),
        ("developer", "fail", False),
        ("developer", "not_run", False),
        ("developer", "not-run", False),
        ("developer", "passed", False),
        ("developer", "not_run_architect_read_only", False),
        ("architect", "not_run_architect_read_only", False),
        ("code-review", "not_run_architect_read_only", False),
    ],
)
def test_auto_accept_paths_agree_on_check_success(
    role: str, result: str, accepted: bool
) -> None:
    report = _clean(
        role,
        changed_files=[],
        checks_run=[{"command": "pytest", "result": result, "evidence": "ok"}],
    )
    brief = {"role": role, "purpose": "work", "write_paths": ["**"]}
    policy = decisions._auto_accept_policy(
        {"approval_policy": "auto"}, {"approval_policy": "auto"}, brief, report
    )
    obstacles = auto_policy.accept_obstacles(
        role, report, brief, scope_warnings=[], block_bypass=False
    )

    assert policy == ("auto" if accepted else None)
    assert obstacles == ([] if accepted else [f"a check did not pass ({result})"])


def test_a_clean_review_without_blockers_is_still_accepted() -> None:
    report = _clean("code-review", review=_axes("clean", []))
    assert (
        auto_policy.accept_obstacles(
            "code-review",
            report,
            {"role": "code-review", "purpose": "work"},
            scope_warnings=[],
            block_bypass=False,
        )
        == []
    )


def _live_build(
    batch: JsonObject, config_: JsonObject, rows: list[auto_report.Row] | None = None
) -> JsonObject:
    return auto_report.build(
        batch,
        rows or [],
        config_,
        stop=None,
        candidate=None,
        settled=set(),
        coverage={},
        recorded_at=None,
    )


def _progress_batch(**fields: object) -> JsonObject:
    batch: JsonObject = {
        "batch_id": "batch-1",
        "approval_policy": "auto",
        "state": "awaiting-approval",
        "definition_of_done": ["first"],
        "allowed_paths": ["**"],
    }
    batch.update(fields)
    return batch


def test_the_report_lists_a_coordinator_finding_no_brief_carried_yet() -> None:
    """A stop between a developer accept with findings and the review brief keeps them visible."""
    batch = _progress_batch(
        carried_items=[
            {
                "item_id": "coordinator-finding-1",
                "source": {"kind": "coordinator-finding", "dispatch_id": "dispatch-1"},
                "summary": "close the file handle",
                "files": ["a.py"],
                "expected_evidence": "a test closes it",
                "attached_at": MOMENT,
                "attached_by": "policy:auto",
                "record_sha256": "f" * 64,
            }
        ]
    )

    report = _live_build(batch, {"approval_policy": "auto"})

    assert report["findings"] == [
        {
            "item_id": "coordinator-finding-1",
            "source": "coordinator-finding",
            "summary": "close the file handle",
            "state": "open",
        }
    ]


def test_spent_budget_is_counted_per_dispatch_and_per_candidate() -> None:
    """``spent`` is comparable to its per-dispatch or per-candidate ``max``, never a batch sum."""
    transport = {"route": "same-candidate-rerun", "reason_category": "transport"}
    batch = _progress_batch(
        coordinator_decisions=[
            {"dispatch_id": "dispatch-1", "decision": "continue"},
            {"dispatch_id": "dispatch-1", "decision": "continue-automatic"},
            {"dispatch_id": "dispatch-2", "decision": "continue"},
            {"dispatch_id": "dispatch-3", "decision": "continue-automatic"},
            {
                "dispatch_id": "dispatch-4",
                "decision": "retry",
                "routing": {**transport, "candidate_commit": "a" * 40},
            },
            {
                "dispatch_id": "dispatch-5",
                "decision": "retry",
                "routing": {**transport, "candidate_commit": "a" * 40},
            },
            {
                "dispatch_id": "dispatch-6",
                "decision": "retry",
                "routing": {**transport, "candidate_commit": "b" * 40},
            },
        ]
    )

    budget = _live_build(batch, {"approval_policy": "auto"})["budget"]

    assert budget["continuations"]["spent"] == 2
    assert budget["rate_limit_resumes"]["spent"] == 1
    assert budget["infrastructure_retries"]["spent"] == 2


def test_a_live_report_names_the_auto_decide_step_only_while_auto_is_active() -> None:
    batch = _progress_batch()

    active = _live_build(batch, {"approval_policy": "auto"})["next_human_action"]
    inactive = _live_build(batch, {"approval_policy": "manual"})["next_human_action"]

    assert "batch auto-decide" in active
    assert "batch auto-decide" not in inactive
    assert "--approved-by" in inactive
    assert "auto-merge is forbidden" in inactive


def test_a_report_with_a_field_outside_the_contract_is_an_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The field check survives ``python -O``: it is an explicit raise, not an ``assert``."""
    monkeypatch.setattr(
        auto_report, "AUTO_REPORT_FIELDS", AUTO_REPORT_FIELDS | {"extra"}
    )
    with pytest.raises(CoordinatorError) as refused:
        _live_build(_progress_batch(), {"approval_policy": "auto"})
    assert refused.value.remedy == INTERNAL_INVARIANT_REMEDY


if __name__ == "__main__":
    unittest.main()
