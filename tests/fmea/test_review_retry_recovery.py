"""FMEA review-retry-no-convergence: code-review fix-forwards under auto that do not converge."""

from __future__ import annotations

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.workflow.approval import AUTO_APPROVER
from harness.orchestration.workflow.auto_policy import (
    EarlierReport,
    late_review_stop,
    review_repeat_stop,
)

FIX_FORWARD = {"route": "fix-forward", "next_action": "developer-retry"}


def _review(evidence: str) -> JsonObject:
    axis = {
        "severity": "warning",
        "findings": [
            {"severity": "warning", "summary": "a defect", "evidence": evidence}
        ],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
    }
    return {
        "role": "code-review",
        "outcome": "completed",
        "blockers": {"status": "none", "details": ""},
        "risks": {"status": "none", "details": ""},
        "checks_run": [{"command": "make lint", "result": "pass", "evidence": "ok"}],
        "review": {
            "recommendation": "retry",
            "standards": axis,
            "spec": {**axis, "findings": []},
        },
    }


def _decided(dispatch_id: str, approved_by: str) -> EarlierReport:
    return EarlierReport(
        {"dispatch_id": dispatch_id, "role": "code-review"},
        _review("seed.rs:1"),
        {"decision": "retry", "approved_by": approved_by, "routing": dict(FIX_FORWARD)},
    )


@pytest.mark.fmea
def test_review_retry_no_convergence_recovers_after_a_human_decision() -> None:
    assert find_entry(FmeaId.REVIEW_RETRY_NO_CONVERGENCE) is not None
    pending = {
        "dispatch_id": "r-3",
        "role": "code-review",
        "candidate_commit": "c" * 40,
    }

    # Detection: a third review in a row with new findings stops instead of a fix-forward.
    stopped = review_repeat_stop(
        "code-review",
        FIX_FORWARD,
        _review("seed.rs:44"),
        pending,
        [_decided("r-2", AUTO_APPROVER), _decided("r-1", AUTO_APPROVER)],
    )
    assert stopped is not None
    assert stopped.evidence["fmea"] == FmeaId.REVIEW_RETRY_NO_CONVERGENCE.value

    # Detection: a delta-review whose only finding is outside the fix stops as well.
    delta = {
        **pending,
        "delta_review_scope": {
            "mode": "delta",
            "delta_base": "b" * 40,
            "delta_commits": ["c" * 40],
        },
    }
    late = late_review_stop(
        "code-review",
        _review("seed.rs:468-477"),
        delta,
        {"crates/ipc/src/seed.rs": [(40, 45)]},
        scope_warnings=[],
        block_bypass=False,
        auto_retry_min_severity="warning",
    )
    assert late is not None
    assert late.evidence["fmea"] == FmeaId.REVIEW_RETRY_NO_CONVERGENCE.value

    # Recovery: the human decides the stopped review; the next review counts from there.
    assert (
        review_repeat_stop(
            "code-review",
            FIX_FORWARD,
            _review("seed.rs:50"),
            {**pending, "dispatch_id": "r-4"},
            [
                _decided("r-3", "alice"),
                _decided("r-2", AUTO_APPROVER),
                _decided("r-1", AUTO_APPROVER),
            ],
        )
        is None
    )
