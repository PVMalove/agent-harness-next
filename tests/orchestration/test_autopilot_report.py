"""Tests for auto_pilot observability fields in auto_report.py."""

from __future__ import annotations

from harness.orchestration.core.constants import AUTO_REPORT_FIELDS
from harness.orchestration.workflow import auto_report


def test_build_stage_strip_reports_unknown_when_absent() -> None:
    strip = auto_report.build_stage_strip([])
    assert strip == {"known": False, "stages": [], "reason": "no_stage_events"}

    strip_non_stage = auto_report.build_stage_strip([{"message": "heartbeat"}])
    assert strip_non_stage["known"] is False
    assert strip_non_stage["reason"] == "no_stage_events"


def test_build_stage_strip_aggregates_stage_events() -> None:
    strip = auto_report.build_stage_strip(
        [
            {
                "step_name": "intake",
                "state": "completed",
                "updated_at": "2026-12-01T00:00:01Z",
            },
            {
                "step_name": "run_ticket",
                "state": "running",
                "updated_at": "2026-12-01T00:00:02Z",
            },
            {
                "step_name": "run_ticket",
                "state": "failed",
                "updated_at": "2026-12-01T00:00:03Z",
            },
        ]
    )
    assert strip["known"] is True
    by_stage = {item["stage"]: item for item in strip["stages"]}
    assert by_stage["intake"]["status"] == "completed"
    assert by_stage["run_ticket"]["status"] == "failed"
    assert by_stage["run_ticket"]["count"] == 2


def test_build_stage_strip_advances_running_to_completed_and_preserves_higher_severity() -> (
    None
):
    strip = auto_report.build_stage_strip(
        [
            {
                "step_name": "run_ticket",
                "state": "pending",
                "updated_at": "2026-12-01T00:00:01Z",
            },
            {
                "step_name": "run_ticket",
                "state": "running",
                "updated_at": "2026-12-01T00:00:02Z",
            },
            {
                "step_name": "run_ticket",
                "state": "completed",
                "updated_at": "2026-12-01T00:00:03Z",
            },
            {
                "step_name": "merge_ticket_pr",
                "state": "completed",
                "updated_at": "2026-12-01T00:00:04Z",
            },
            {
                "step_name": "merge_ticket_pr",
                "state": "compensating",
                "updated_at": "2026-12-01T00:00:05Z",
            },
        ]
    )
    assert strip["known"] is True
    by_stage = {item["stage"]: item for item in strip["stages"]}
    assert by_stage["run_ticket"]["status"] == "completed"
    assert by_stage["run_ticket"]["count"] == 3
    assert by_stage["merge_ticket_pr"]["status"] == "compensating"
    assert by_stage["merge_ticket_pr"]["count"] == 2


def test_build_autopilot_report_includes_correlation_and_audit_without_breaking_auto_report_fields() -> (
    None
):
    batch = {
        "batch_id": "batch-1596",
        "ticket": "#1596",
        "branch": "feature/issue-1596-autopilot-orchestration",
        "state": "paused",
        "approval_policy": "auto_pilot",
        "definition_of_done": ["R1"],
        "allowed_paths": ["harness/orchestration/workflow/auto_report.py"],
        "saga_id": "saga:epic-1596",
        "correlation_id": "corr:epic-1596",
    }
    sealed = auto_report.build(
        batch,
        [],
        {
            "approval_policy": "auto_pilot",
            "retry_policy": {"max_developer_retries": 3},
            "continuation_policy": {
                "max_continuations": 6,
                "max_rate_limit_resumes": 3,
            },
            "attention_policy": {"max_infrastructure_retries": 3},
        },
        stop=None,
        candidate=None,
        settled=set(),
        coverage={},
        recorded_at=None,
    )
    assert set(sealed) | {"record_sha256"} == AUTO_REPORT_FIELDS

    envelope = auto_report.build_autopilot_report(
        batch,
        stage_events=[],
        audit_events=[
            {"action": "autopilot-breaker", "breaker": "veto_breaker"},
            {"action": "autopilot-stop", "reason": "threshold reached"},
            {"action": "other-noise"},
        ],
    )
    assert envelope["saga_id"] == "saga:epic-1596"
    assert envelope["correlation_id"] == "corr:epic-1596"
    assert envelope["stage_strip"]["known"] is False
    assert envelope["stage_strip"]["reason"] == "no_stage_events"
    assert [item["action"] for item in envelope["autopilot_audit"]] == [
        "autopilot-breaker",
        "autopilot-stop",
    ]
