"""Tests for auto_pilot approval, decisions, dispatch, qa_integration, and integration guards."""

from __future__ import annotations

import argparse
import logging

import pytest

from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import approval, decisions, dispatch, integration


def _clean_report(
    role: str = "qa", *, risk_triggers: list[str] | None = None
) -> dict[str, object]:
    return {
        "role": role,
        "outcome": "completed",
        "blockers": {"status": "none", "details": ""},
        "risks": {"status": "none", "details": ""},
        "risk_triggers": list(risk_triggers or []),
        "checks_run": [{"command": "pytest", "result": "pass", "evidence": "ok"}],
    }


def _batch(policy: str) -> dict[str, object]:
    return {
        "batch_id": "batch-1",
        "approval_policy": policy,
        "allowed_paths": ["app.py"],
        "risk_assessments": [],
        "dispatches": [],
    }


def _config(
    policy: str,
    *,
    profile: str = "prod",
    auto_accept_risk_triggers: list[str] | None = None,
) -> dict[str, object]:
    return {
        "approval_policy": policy,
        "human_approval_gate": "trusted",
        "worker_attestation_required": True,
        "low_risk_paths": [],
        "autopilot_policy": {
            "profile": profile,
            "on_ticket_failure": "stop",
            "auto_accept_risk_triggers": list(auto_accept_risk_triggers or []),
            "max_fix_chain_steps": 3,
            "veto_breaker_threshold": 3,
            "platform_breaker": {
                "enabled": True,
                "failure_threshold": 3,
                "window_seconds": 600,
            },
            "final_pr_mode": "draft",
            "budget_ceiling": {
                "max_tickets": 20,
                "max_total_dispatches": 200,
                "max_wall_seconds": 28800,
            },
        },
    }


def test_approval_auto_pilot_reuses_policy_auto_and_resume_policy() -> None:
    cfg = _config("auto_pilot")
    batch = _batch("auto_pilot")
    assert approval.auto_configured(cfg, batch) is True
    assert approval.is_auto_pilot(cfg, batch) is True
    assert approval.AUTO_APPROVER == "policy:auto"
    assert approval.resume_evidence(
        argparse.Namespace(resume_auto=True), cfg, batch
    ) == {approval.RESUME_POLICY: approval.AUTO_POLICY}
    assert approval.auto_configured(_config("auto"), batch) is False
    assert approval.is_auto_pilot(_config("auto"), batch) is False


def test_decisions_auto_pilot_profiles_preserve_manual_gates() -> None:
    dispatch_entry = {"role": "qa", "purpose": "work", "candidate_commit": "a" * 40}

    # dev allows configured risk trigger
    assert (
        decisions._auto_accept_policy(
            _config(
                "auto_pilot",
                profile="dev",
                auto_accept_risk_triggers=["authorization-security"],
            ),
            _batch("auto_pilot"),
            dispatch_entry,
            _clean_report(risk_triggers=["authorization-security"]),
        )
        == "auto_pilot"
    )
    # stage rejects authorization-security even if listed
    assert (
        decisions._auto_accept_policy(
            _config(
                "auto_pilot",
                profile="stage",
                auto_accept_risk_triggers=["authorization-security"],
            ),
            _batch("auto_pilot"),
            dispatch_entry,
            _clean_report(risk_triggers=["authorization-security"]),
        )
        is None
    )
    # stage allows non-security configured trigger
    assert (
        decisions._auto_accept_policy(
            _config(
                "auto_pilot",
                profile="stage",
                auto_accept_risk_triggers=["concurrency-retry"],
            ),
            _batch("auto_pilot"),
            dispatch_entry,
            _clean_report(risk_triggers=["concurrency-retry"]),
        )
        == "auto_pilot"
    )
    # prod rejects transactions even if listed
    assert (
        decisions._auto_accept_policy(
            _config(
                "auto_pilot", profile="prod", auto_accept_risk_triggers=["transactions"]
            ),
            _batch("auto_pilot"),
            dispatch_entry,
            _clean_report(risk_triggers=["transactions"]),
        )
        is None
    )

    # manual_all, milestone, and low_risk gates remain unchanged
    assert (
        decisions._auto_accept_policy(
            _config("manual_all"), _batch("manual_all"), dispatch_entry, _clean_report()
        )
        is None
    )
    assert (
        decisions._auto_accept_policy(
            _config("milestone"), _batch("milestone"), dispatch_entry, _clean_report()
        )
        is None
    )
    assert (
        decisions._auto_accept_policy(
            _config("low_risk"),
            _batch("low_risk"),
            dispatch_entry,
            _clean_report(risk_triggers=["concurrency-retry"]),
        )
        is None
    )


def test_dispatch_approval_mode_supports_auto_pilot_without_altering_manual() -> None:
    ns = argparse.Namespace(approved_by=None, approved_at=None)
    assert (
        dispatch._dispatch_approval_mode(
            ns, _batch("auto_pilot"), _config("auto_pilot"), "qa", "work", None
        )
        == approval.AUTO_APPROVER
    )
    assert "qa" not in dispatch._milestones(
        _batch("auto_pilot"), "auto_pilot", "qa", "work", None, None
    )
    with pytest.raises(CoordinatorError):
        dispatch._dispatch_approval_mode(
            ns, _batch("manual_all"), _config("manual_all"), "qa", "work", None
        )
    with pytest.raises(CoordinatorError):
        dispatch._dispatch_approval_mode(
            ns, _batch("milestone"), _config("milestone"), "qa", "work", None
        )


def test_head_pinned_merge_and_final_pr_hard_auto_merge_ban(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def _merge_ok(
        *, pr_number: int, expected_head_sha: str, target_branch: str
    ) -> dict[str, object]:
        return {"sha": expected_head_sha}

    def _open_pr_echo(
        *, head: str, base: str, draft: bool, auto_merge: bool
    ) -> dict[str, object]:
        return {"pr_number": 900, "auto_merge": auto_merge}

    def _open_pr_bad(
        *, head: str, base: str, draft: bool, auto_merge: bool
    ) -> dict[str, object]:
        return {"pr_number": 901, "auto_merge": True}

    # Direct auto-merge into base_branch is forbidden
    with caplog.at_level(logging.WARNING, logger=integration.__name__):
        with pytest.raises(CoordinatorError):
            integration.head_pinned_merge(
                pr_number=1,
                expected_head_sha="a" * 40,
                observed_head_sha="a" * 40,
                target_branch="master",
                base_branch="master",
                merge_fn=_merge_ok,
            )
    assert any(r.levelno == logging.WARNING for r in caplog.records)

    # SHA drift skips merge with 409 without invoking merge_fn
    called = False

    def _fail_if_called(
        *, pr_number: int, expected_head_sha: str, target_branch: str
    ) -> dict[str, object]:
        nonlocal called
        called = True
        return {"merged": True}

    skipped = integration.head_pinned_merge(
        pr_number=2,
        expected_head_sha="a" * 40,
        observed_head_sha="b" * 40,
        target_branch="integration/epic-1596",
        base_branch="master",
        merge_fn=_fail_if_called,
    )
    assert called is False
    assert skipped["status"] == "skipped"
    assert skipped["http_status"] == 409
    assert skipped["merged"] is False

    # Tracker-side 409 error also skips gracefully
    def _raise_409(
        *, pr_number: int, expected_head_sha: str, target_branch: str
    ) -> dict[str, object]:
        raise integration.HeadShaDriftError("head moved")

    skipped_err = integration.head_pinned_merge(
        pr_number=3,
        expected_head_sha="a" * 40,
        observed_head_sha="a" * 40,
        target_branch="integration/epic-1596",
        base_branch="master",
        merge_fn=_raise_409,
    )
    assert skipped_err["status"] == "skipped"
    assert skipped_err["http_status"] == 409

    # Valid head-pinned merge into integration/* succeeds
    merged = integration.head_pinned_merge(
        pr_number=4,
        expected_head_sha="c" * 40,
        observed_head_sha="c" * 40,
        target_branch="integration/epic-1596",
        base_branch="master",
        merge_fn=_merge_ok,
    )
    assert merged["status"] == "merged"
    assert merged["merged"] is True

    # Final integration PR forces auto_merge=False and awaits human merge
    final_pr = integration.open_final_integration_pr(
        epic_id="epic-1596",
        integration_branch="integration/epic-1596",
        base_branch="master",
        draft=True,
        open_pr_fn=_open_pr_echo,
    )
    assert final_pr["status"] == "awaiting_human_merge"
    assert final_pr["auto_merge"] is False
    assert final_pr["draft"] is True

    # Reject tracker that tries to turn auto_merge=True on final PR
    with pytest.raises(CoordinatorError):
        integration.open_final_integration_pr(
            epic_id="epic-1596",
            integration_branch="integration/epic-1596",
            base_branch="master",
            draft=False,
            open_pr_fn=_open_pr_bad,
        )
