"""Tests for auto_pilot breakers, fix-forward guards, failure classification, and recovery."""

from __future__ import annotations

import logging

import pytest

from harness.orchestration.workflow import (
    auto_policy,
    failure_classifier,
    fix_forward,
    qa_integration,
    recovery,
)


def test_profile_rules_enforce_dev_stage_prod_boundaries() -> None:
    dev = auto_policy.profile_rules("dev")
    assert "skip" in dev.allowed_failure_actions
    assert dev.blocked_risk_triggers == frozenset()

    stage = auto_policy.profile_rules("stage")
    assert "skip" not in stage.allowed_failure_actions
    assert "authorization-security" in stage.blocked_risk_triggers

    prod = auto_policy.profile_rules("prod")
    assert "skip" not in prod.allowed_failure_actions
    assert "authorization-security" in prod.blocked_risk_triggers
    assert "transactions" in prod.blocked_risk_triggers


def test_epic_reconcile_soft_defer_preserves_veto_breaker() -> None:
    res = auto_policy.reconcile_epic(
        [{"pr_number": 101, "status": "in_flight"}],
        veto_count=1,
        threshold=2,
    )
    assert res.outcome == "soft_defer"
    assert res.veto_count == 1
    assert res.in_flight_prs == (101,)
    assert res.breaker is None

    veto1 = auto_policy.reconcile_epic(
        [{"pr_number": 101, "status": "hard_veto", "reason": "policy"}],
        veto_count=0,
        threshold=2,
    )
    assert veto1.outcome == "hard_veto"
    assert veto1.veto_count == 1
    assert veto1.breaker is None

    veto2 = auto_policy.reconcile_epic(
        [{"pr_number": 102, "status": "hard_veto", "reason": "policy again"}],
        veto_count=veto1.veto_count,
        threshold=2,
    )
    assert veto2.outcome == "breaker_tripped"
    assert veto2.veto_count == 2
    assert veto2.breaker == "veto_breaker"


def test_platform_breaker_correlates_cross_batch_infra_and_ignores_code_defects() -> (
    None
):
    assert (
        qa_integration.qa_failure_observation(
            batch_id="b1",
            ticket_id="#1",
            output="AssertionError: expected 1 == 2",
            timestamp_secs=100,
        )
        is None
    )
    obs1 = qa_integration.qa_failure_observation(
        batch_id="b1",
        ticket_id="#1",
        output="503 Service Unavailable",
        timestamp_secs=100,
    )
    obs2 = qa_integration.qa_failure_observation(
        batch_id="b2",
        ticket_id="#2",
        output="connection refused",
        timestamp_secs=150,
    )
    assert obs1 is not None and obs2 is not None
    assert (
        failure_classifier.is_platform_infrastructure_failure("503 Service Unavailable")
        is True
    )
    assert (
        failure_classifier.is_platform_infrastructure_failure("test failed: assert x")
        is False
    )

    # Same batch twice does not reach threshold 2
    same_batch = auto_policy.evaluate_platform_breaker(
        [
            auto_policy.PlatformFailureObservation("b1", "#1", "503", True, 100),
            auto_policy.PlatformFailureObservation("b1", "#1", "503", True, 120),
        ],
        enabled=True,
        failure_threshold=2,
        window_seconds=300,
    )
    assert same_batch.tripped is False
    assert same_batch.count == 1

    # Two distinct batches inside window trip platform_breaker
    tripped = auto_policy.evaluate_platform_breaker(
        [
            auto_policy.PlatformFailureObservation(
                obs1["batch_id"],
                obs1["ticket_id"],
                obs1["reason"],
                True,
                obs1["timestamp_secs"],
            ),
            auto_policy.PlatformFailureObservation(
                obs2["batch_id"],
                obs2["ticket_id"],
                obs2["reason"],
                True,
                obs2["timestamp_secs"],
            ),
        ],
        enabled=True,
        failure_threshold=2,
        window_seconds=300,
    )
    assert tripped.tripped is True
    assert tripped.breaker == "platform_breaker"
    assert tripped.batches == ("b1", "b2")


def test_spoofed_fix_source_logged_at_warning_and_fix_chain_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=fix_forward.__name__):
        gate = auto_policy.evaluate_fix_forward_gate(
            author="mallory",
            author_association="NONE",
            trusted_actors=["trusted-bot"],
            steps_taken=1,
            max_fix_chain_steps=3,
        )
    assert gate["allowed"] is False
    assert gate["reason"] == "untrusted_fix_source"
    assert any(
        r.levelno == logging.WARNING and "mallory" in r.getMessage()
        for r in caplog.records
    ), "untrusted fix source must be logged strictly at WARNING level"

    ok = auto_policy.evaluate_fix_forward_gate(
        author="trusted-bot",
        author_association="COLLABORATOR",
        trusted_actors=["trusted-bot"],
        steps_taken=3,
        max_fix_chain_steps=3,
    )
    assert ok["allowed"] is True

    exceeded = auto_policy.evaluate_fix_forward_gate(
        author="trusted-bot",
        author_association="OWNER",
        trusted_actors=["trusted-bot"],
        steps_taken=4,
        max_fix_chain_steps=3,
    )
    assert exceeded["allowed"] is False
    assert "max_fix_chain_steps" in str(exceeded["reason"])


def test_recovery_preserves_autopilot_breaker_evidence() -> None:
    batch = {
        "approval_policy": "auto_pilot",
        "auto_stop": {
            "category": "budget-exhausted",
            "reason": "tooling-retry-repeated",
            "evidence": {"breaker": "veto_breaker", "saga_id": "saga:1"},
        },
    }
    evidence = recovery.autopilot_breaker_evidence(batch)
    assert evidence is not None
    assert evidence["breaker"] == "veto_breaker"
