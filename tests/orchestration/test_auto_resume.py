"""ADR 0047: a human recovery hands a stopped batch back to approval_policy auto on request."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.workflow import approval, decisions, dispatch
from harness.orchestration.workflow.recovery_events import validate_events

MOMENT = "2026-11-30T12:00:00+00:00"
CONFIG: JsonObject = {"approval_policy": "auto"}
NO_APPROVAL = argparse.Namespace(approved_by=None, approved_at=None)


def _stop() -> JsonObject:
    return approval.sealed(
        {
            "category": "no-automatic-route",
            "reason": "carried-items-not-closed",
            "detected_at": MOMENT,
            "detected_by": "batch auto-decide",
            "evidence": {"dispatch_id": "dispatch-1"},
        }
    )


def _event(kind: str, sequence: int, evidence: JsonObject) -> JsonObject:
    human = kind != "pause"
    return approval.sealed(
        {
            "sequence": sequence,
            "kind": kind,
            "before_state": "paused" if human else "active",
            "state": "awaiting-approval" if human else "paused",
            "next_action": "developer-retry",
            "dispatch_id": None,
            "snapshot_commit": None,
            "transition_digest": None,
            "approved_by": "Operator" if human else approval.AUTO_APPROVER,
            "approved_at": MOMENT,
            "note": "recovered"
            if human
            else "no-automatic-route: carried-items-not-closed",
            "evidence": evidence,
        }
    )


def _stopped() -> JsonObject:
    stop = _stop()
    return {
        "batch_id": "batch-1",
        "approval_policy": "auto",
        "state": "paused",
        "auto_stop": stop,
        "recovery_events": [_event("pause", 1, {"stop": stop})],
    }


def _recovered(resume_auto: bool) -> JsonObject:
    batch = _stopped()
    evidence: JsonObject = {"stop": batch["auto_stop"], "dispatch_count": 1}
    if resume_auto:
        evidence[approval.RESUME_POLICY] = approval.AUTO_POLICY
    batch["recovery_events"].append(_event("resume-stop", 2, evidence))
    batch["manual_recovery"] = True
    batch["state"] = "awaiting-approval"
    return batch


ARCHITECT: JsonObject = {"role": "architect", "purpose": "work"}


def _report() -> JsonObject:
    return {
        "role": "architect",
        "outcome": "completed",
        "blockers": {"status": "none", "details": ""},
        "risks": {"status": "none", "details": ""},
        "checks_run": [],
    }


def _mode(batch: JsonObject) -> str:
    return dispatch._dispatch_approval_mode(
        NO_APPROVAL, batch, CONFIG, "code-review", "work", None, None
    )


def test_a_stop_holds_the_automatic_path() -> None:
    batch = _stopped()
    assert not approval.auto_active(CONFIG, batch)
    assert approval.current_stop(batch) == batch["auto_stop"]
    with pytest.raises(CoordinatorError, match="stopped"):
        _mode(batch)


def test_a_recovery_without_resume_auto_stays_manual() -> None:
    batch = _recovered(resume_auto=False)
    assert not approval.auto_active(CONFIG, batch)
    assert decisions._auto_accept_policy(CONFIG, batch, ARCHITECT, _report()) is None
    with pytest.raises(CoordinatorError) as refused:
        _mode(batch)
    assert "--approved-by" in refused.value.remedy


def test_a_recovery_with_resume_auto_hands_the_batch_back_to_the_policy() -> None:
    batch = _recovered(resume_auto=True)
    assert approval.auto_active(CONFIG, batch)
    assert approval.current_stop(batch) is None
    assert _mode(batch) == approval.AUTO_APPROVER
    assert decisions._auto_accept_policy(CONFIG, batch, ARCHITECT, _report()) == "auto"


def test_the_next_pause_stops_the_resumed_batch_again() -> None:
    batch = _recovered(resume_auto=True)
    second = _stop()
    batch["recovery_events"].append(_event("pause", 3, {"stop": second}))
    batch["state"] = "paused"
    assert not approval.auto_active(CONFIG, batch)
    assert approval.current_stop(batch) == second
    # The first recorded stop stays as it was.
    assert batch["auto_stop"] == _stopped()["auto_stop"]


def test_resume_auto_needs_a_batch_planned_under_auto() -> None:
    args = argparse.Namespace(resume_auto=True)
    assert approval.resume_evidence(args, CONFIG, _stopped()) == {
        approval.RESUME_POLICY: approval.AUTO_POLICY
    }
    assert approval.resume_evidence(argparse.Namespace(), CONFIG, _stopped()) == {}
    with pytest.raises(CoordinatorError, match="--resume-auto"):
        approval.resume_evidence(args, {"approval_policy": "milestone"}, _stopped())


@pytest.mark.parametrize(
    ("kind", "value"),
    [("pause", approval.AUTO_POLICY), ("resume-stop", "milestone")],
)
def test_only_a_human_recovery_may_carry_resume_auto(
    tmp_path: Path, kind: str, value: str
) -> None:
    batch = _stopped()
    if kind == "pause":
        batch["recovery_events"][0] = _event(
            "pause", 1, {"stop": batch["auto_stop"], approval.RESUME_POLICY: value}
        )
    else:
        # The only event, so the resume policy is checked before any audit lookup.
        batch["recovery_events"] = [
            _event(
                "resume-stop",
                1,
                {"stop": batch["auto_stop"], approval.RESUME_POLICY: value},
            )
        ]
        batch["manual_recovery"] = True
    with pytest.raises(CoordinatorError, match="resume policy"):
        validate_events(tmp_path, batch)
