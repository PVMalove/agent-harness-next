"""FMEA report-*: a completion report breaks its contract; recovery after the corrected resubmission (ADR 0041)."""

from __future__ import annotations

import copy
from collections.abc import Callable

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.json_types import JsonObject
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.reports import _validate_report

ROLE: JsonObject = {"mode": "write", "name": "developer"}
DISPATCH: JsonObject = {
    "dispatch_id": "dispatch-123",
    "ticket": "#633",
    "role": "developer",
    "verification_commands": ["make lint"],
    "write_paths": ["services/**"],
}
REPORT: JsonObject = {
    "dispatch_id": "dispatch-123",
    "ticket": "#633",
    "role": "developer",
    "outcome": "completed",
    "output": "done",
    "commit_sha": "a" * 40,
    "changed_files": ["services/a.py"],
    "checks_run": [{"command": "make lint", "result": "pass", "evidence": "exit 0"}],
    "risks": {"status": "none", "details": ""},
    "blockers": {"status": "none", "details": ""},
    "next_coordinator_action": "accept",
    "report_language": "ru",
}


def _broken(change: Callable[[JsonObject], None]) -> JsonObject:
    report = copy.deepcopy(REPORT)
    change(report)
    return report


def _assert_fmea(error: CoordinatorError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


SCHEMA_BREAKS: dict[str, Callable[[JsonObject], None]] = {
    "extra_field": lambda r: r.update(uncommitted_files=[]),
    "missing_field": lambda r: r.pop("next_coordinator_action"),
    "language": lambda r: r.update(report_language="en"),
    "ticket": lambda r: r.update(ticket="#1"),
    "outcome": lambda r: r.update(outcome="done"),
    "empty_output": lambda r: r.update(output=" "),
    "empty_checks": lambda r: r.update(checks_run=[]),
    "malformed_check": lambda r: r.update(checks_run=[{"command": "make lint", "result": "pass"}]),
    "empty_evidence": lambda r: r.update(
        checks_run=[{"command": "make lint", "result": "pass", "evidence": " "}]
    ),
    "result_alias": lambda r: r.update(
        checks_run=[{"command": "make lint", "result": "passed", "evidence": "exit 0"}]
    ),
    "long_evidence": lambda r: r.update(
        checks_run=[{"command": "make lint", "result": "pass", "evidence": "x" * 100_000}]
    ),
    "no_commit": lambda r: r.update(commit_sha="not applicable"),
}


@pytest.mark.fmea
@pytest.mark.parametrize("change", SCHEMA_BREAKS.values(), ids=SCHEMA_BREAKS.keys())
def test_report_schema_invalid_recovers_after_the_report_is_corrected(
    change: Callable[[JsonObject], None],
) -> None:
    with pytest.raises(CoordinatorError) as caught:
        _validate_report(_broken(change), DISPATCH, ROLE)
    _assert_fmea(caught.value, FmeaId.REPORT_SCHEMA_INVALID)

    _validate_report(copy.deepcopy(REPORT), DISPATCH, ROLE)


@pytest.mark.fmea
def test_report_checks_not_approved_recovers_with_the_approved_commands() -> None:
    other = _broken(
        lambda r: r.update(
            checks_run=[{"command": "pytest -q", "result": "pass", "evidence": "1 passed"}]
        )
    )

    with pytest.raises(CoordinatorError) as caught:
        _validate_report(other, DISPATCH, ROLE)
    _assert_fmea(caught.value, FmeaId.REPORT_CHECKS_NOT_APPROVED)
    assert "make lint" in caught.value.message

    _validate_report(copy.deepcopy(REPORT), DISPATCH, ROLE)
