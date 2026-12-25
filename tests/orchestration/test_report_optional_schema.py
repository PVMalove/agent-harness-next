"""Optional report and worker step schema extensions remain backward compatible."""

from __future__ import annotations

import pytest

from harness.orchestration import worker_observation
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import reports


def _dispatch(
    role: str = "code-review", *, commands: list[str] | None = None
) -> dict[str, object]:
    return {
        "dispatch_id": "d-1",
        "ticket": "#1617",
        "role": role,
        "purpose": "work",
        "verification_commands": commands if commands is not None else ["make lint"],
        "write_paths": ["harness/**"],
        "candidate_commit": "a" * 40,
        "review_scope": "base..head",
        "definition_of_done": ["Criterion 1"],
    }


def _role(name: str = "code-review", mode: str = "read-only") -> dict[str, object]:
    return {"name": name, "mode": mode}


def _review_report(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "dispatch_id": "d-1",
        "ticket": "#1617",
        "role": "code-review",
        "outcome": "completed",
        "output": "Review complete.",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": [{"command": "make lint", "result": "pass", "evidence": "ok"}],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "next_coordinator_action": "Run QA.",
        "review": {
            "candidate_commit": "a" * 40,
            "scope": "base..head",
            "recommendation": "accept",
            "standards": {
                "severity": "none",
                "findings": [{"severity": "info", "summary": "Note", "evidence": "ok"}],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
            "spec": {
                "severity": "none",
                "findings": [],
                "criteria": [
                    {
                        "criterion": "Criterion 1",
                        "status": "met",
                        "evidence": "verified",
                    }
                ],
                "risks": {"status": "none", "details": ""},
                "blockers": {"status": "none", "details": ""},
            },
        },
    }
    base.update(overrides)
    return base


def test_legacy_report_without_optional_fields_remains_valid() -> None:
    reports._validate_report(_review_report(), _dispatch(), _role())


def test_optional_report_fields_accept_valid_structured_values() -> None:
    sha = "b" * 64
    report = _review_report(
        prohibited_changes={"status": "none", "details": ""},
        checked_items=[
            {"title": "Schema check", "status": "pass", "details": "all green"}
        ],
        qa_artifact={"path": f"qa-artifacts/{sha}.log", "sha256": sha},
        checks_run=[
            {
                "command": "make lint",
                "result": "pass",
                "evidence": "ok",
                "duration_seconds": 2.5,
            },
            {
                "command": "make web-e2e",
                "result": "not_run",
                "evidence": "skipped",
                "not_run_reason": "offline sandbox",
                "duration_seconds": 0,
            },
        ],
    )
    review = report["review"]
    assert isinstance(review, dict)
    standards = review["standards"]
    assert isinstance(standards, dict)
    standards["findings"] = [
        {
            "severity": "info",
            "summary": "Note",
            "evidence": "seen in review",
            "file": "harness/console/frontend/src/steps/ReportBlocks.tsx",
            "line": 42,
        }
    ]
    reports._validate_report(
        report,
        _dispatch(commands=["make lint", "make web-e2e"]),
        _role(),
    )


def test_invalid_not_run_reason_on_passing_check_is_rejected() -> None:
    report = _review_report(
        checks_run=[
            {
                "command": "make lint",
                "result": "pass",
                "evidence": "ok",
                "not_run_reason": "should fail",
            }
        ]
    )
    with pytest.raises(CoordinatorError, match="not_run_reason is allowed only"):
        reports._validate_report(report, _dispatch(), _role())


def test_invalid_duration_seconds_is_rejected() -> None:
    report = _review_report(
        checks_run=[
            {
                "command": "make lint",
                "result": "pass",
                "evidence": "ok",
                "duration_seconds": -1.0,
            }
        ]
    )
    with pytest.raises(CoordinatorError, match="duration_seconds"):
        reports._validate_report(report, _dispatch(), _role())


def test_invalid_finding_line_and_qa_artifact_are_rejected() -> None:
    report = _review_report()
    review = report["review"]
    assert isinstance(review, dict)
    standards = review["standards"]
    assert isinstance(standards, dict)
    standards["findings"] = [
        {"severity": "info", "summary": "Note", "evidence": "ok", "line": 0}
    ]
    with pytest.raises(CoordinatorError, match="finding line"):
        reports._validate_report(report, _dispatch(), _role())

    bad_artifact = _review_report(qa_artifact={"path": "qa.log", "sha256": "NOT-HEX"})
    with pytest.raises(CoordinatorError, match="qa_artifact"):
        reports._validate_report(bad_artifact, _dispatch(), _role())


def test_invalid_prohibited_changes_and_checked_items_are_rejected() -> None:
    with pytest.raises(CoordinatorError, match="prohibited_changes"):
        reports._validate_report(
            _review_report(prohibited_changes={"status": "maybe", "details": ""}),
            _dispatch(),
            _role(),
        )
    with pytest.raises(CoordinatorError, match="checked_items"):
        reports._validate_report(
            _review_report(checked_items=[{"status": "pass"}]),
            _dispatch(),
            _role(),
        )


def test_visible_events_allow_structured_key_event_kinds() -> None:
    assert worker_observation.visible_events(
        {"type": "harness-event", "kind": "check-result", "text": "933 passed · 34 s"}
    ) == [{"kind": "check-result", "text": "933 passed · 34 s"}]
    assert worker_observation.visible_events(
        {"type": "harness-event", "kind": "report-submit", "text": "report submitted"}
    ) == [{"kind": "report-submit", "text": "report submitted"}]
