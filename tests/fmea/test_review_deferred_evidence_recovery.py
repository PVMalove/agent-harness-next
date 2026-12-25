"""FMEA review-unverifiable-criterion-developer-retry (#1479): deferred environment criteria,
early pause before developer-retry, override-warning recovery, and carried_items severity filtering."""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from tests.orchestration import test_coordinator as coordinator_tests

DOD_ITEM = "[R12] runtime-ipc-windows CI job passes on Windows"


def _review_report(
    fixture: coordinator_tests.CoordinatorRetryRoutingTests,
    brief: JsonObject,
    candidate: str,
    *,
    standards_severity: str = "clean",
    standards_findings: list[JsonObject] | None = None,
    spec_severity: str = "clean",
    spec_findings: list[JsonObject] | None = None,
    criteria: list[JsonObject],
    recommendation: str = "accept",
) -> JsonObject:
    review: JsonObject = {
        "candidate_commit": candidate,
        "scope": brief["review_scope"],
        "recommendation": recommendation,
        "standards": {
            "severity": standards_severity,
            "findings": standards_findings or [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
        },
        "spec": {
            "severity": spec_severity,
            "findings": spec_findings or [],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "criteria": criteria,
        },
    }
    return fixture._base_report(
        brief,
        "code-review",
        outcome="completed",
        blockers={"status": "none", "details": ""},
        checks_run=fixture._checks(brief, "pass"),
        review=review,
    )


@pytest.fixture
def auto_review_ready() -> (
    Iterator[tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, str]]
):
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = True
    fixture.setUp()
    try:
        developer = fixture._auto_developer_brief(
            definition_of_done=[DOD_ITEM],
            auto_retry_min_severity="warning",
        )
        batch_id = fixture.batch_id
        candidate, changed = fixture._developer_commit("x")
        fixture._submit(
            developer["dispatch_id"],
            fixture._developer_report(
                developer, candidate, changed, risk_triggers=["transactions"]
            ),
        )
        assert fixture._auto_decide()["next_action"] == "risk-assessment"
        fixture._assess(batch_id, candidate, changed)
        fixture._auto_dispatch("code-review", candidate=candidate)
        yield fixture, batch_id, candidate
    finally:
        try:
            fixture.tearDown()
        finally:
            fixture.doCleanups()


def _pending_review_brief(
    fixture: coordinator_tests.CoordinatorRetryRoutingTests, batch_id: str
) -> JsonObject:
    entry = [
        item
        for item in fixture._batch_record(batch_id)["dispatches"]
        if item["role"] == "code-review"
    ][-1]
    fixture._start(entry["dispatch_id"], checkout=fixture.worktree)
    return coordinator._read_object(
        fixture._records() / "dispatches" / f"{entry['dispatch_id']}.json", "dispatch"
    )


@pytest.mark.fmea
def test_review_unverifiable_criterion_pauses_before_developer_retry_and_recovers_with_override(
    auto_review_ready: tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, str],
) -> None:
    fixture, batch_id, candidate = auto_review_ready
    brief = _pending_review_brief(fixture, batch_id)

    # (a) Spec criterion with unverified_reason="environment" and info finding passes report submit.
    report = _review_report(
        fixture,
        brief,
        candidate,
        spec_severity="clean",
        spec_findings=[
            {
                "severity": "info",
                "summary": f"Deferred to CI: {DOD_ITEM}",
                "evidence": "Linux tests pass locally; Windows job runtime-ipc-windows runs on integration-to-master PR",
            }
        ],
        criteria=[
            {
                "criterion": DOD_ITEM,
                "status": "unverified",
                "unverified_reason": "environment",
                "evidence": "Windows target unavailable locally; verified by runtime-ipc-windows CI job on PR to master",
            }
        ],
        recommendation="accept",
    )
    fixture._submit(brief["dispatch_id"], report)

    # (b) auto-decide pauses on review-deferred-evidence BEFORE any developer-retry.
    result = fixture._auto_decide()
    stop = cast(JsonObject, result["stop"])
    assert stop["category"] == "no-automatic-route"
    assert stop["reason"] == "review-deferred-evidence"
    entry = find_entry(FmeaId.REVIEW_UNVERIFIABLE_CRITERION_DEVELOPER_RETRY)
    assert entry is not None
    evidence = cast(JsonObject, stop["evidence"])
    assert (
        evidence["fmea"] == FmeaId.REVIEW_UNVERIFIABLE_CRITERION_DEVELOPER_RETRY.value
    )
    assert evidence["remedy"] == entry.recovery
    batch_after_stop = fixture._batch_record(batch_id)
    assert batch_after_stop["next_action"] != "developer-retry"
    assert (
        sum(1 for d in batch_after_stop["dispatches"] if d["role"] == "developer") == 1
    )

    # Human resumes the paused batch, plain accept is refused, and override-warning advances to QA.
    coordinator.resume_stopped_batch(
        fixture._args(
            batch=batch_id,
            note="reviewed deferred Windows CI criterion",
            resume_auto=True,
            **fixture._approval(),
        )
    )
    with pytest.raises(
        CoordinatorError, match="deferred to an unavailable environment"
    ):
        fixture._decide(batch_id, "accept")

    decided = fixture._decide(
        batch_id,
        "override-warning",
        note="Windows CI runtime-ipc-windows runs on the integration-to-master PR",
    )
    assert decided["next_action"] == "qa"


def test_warning_deferred_evidence_with_info_standards_pauses_before_retry(
    auto_review_ready: tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, str],
) -> None:
    fixture, batch_id, candidate = auto_review_ready
    brief = _pending_review_brief(fixture, batch_id)

    report = _review_report(
        fixture,
        brief,
        candidate,
        standards_severity="clean",
        standards_findings=[
            {
                "severity": "info",
                "summary": f"style note {i}",
                "evidence": "services/x.py:1",
            }
            for i in range(3)
        ],
        spec_severity="warning",
        spec_findings=[
            {
                "severity": "warning",
                "summary": f"Unverifiable in batch environment: {DOD_ITEM}",
                "evidence": "Linux part verified; Windows CI job runs on PR to master",
            }
        ],
        criteria=[
            {
                "criterion": DOD_ITEM,
                "status": "unverified",
                "unverified_reason": "environment",
                "evidence": "Windows target unavailable in Linux batch checkout",
            }
        ],
        recommendation="accept",
    )
    fixture._submit(brief["dispatch_id"], report)

    result = fixture._auto_decide()
    stop = cast(JsonObject, result["stop"])
    assert (stop["category"], stop["reason"]) == (
        "no-automatic-route",
        "review-deferred-evidence",
    )
    assert (
        sum(
            1
            for d in fixture._batch_record(batch_id)["dispatches"]
            if d["role"] == "developer"
        )
        == 1
    )


def test_carried_items_filter_review_findings_by_auto_retry_min_severity(
    auto_review_ready: tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, str],
) -> None:
    fixture, batch_id, candidate = auto_review_ready
    brief = _pending_review_brief(fixture, batch_id)

    # (c) Under auto_retry_min_severity="warning", info findings do not enter carried_items.
    report = _review_report(
        fixture,
        brief,
        candidate,
        standards_severity="warning",
        standards_findings=[
            {
                "severity": "info",
                "summary": "minor naming note",
                "evidence": "services/x.py:1",
            },
            {
                "severity": "warning",
                "summary": "missing bounds check",
                "evidence": "services/x.py:1",
            },
        ],
        spec_severity="clean",
        spec_findings=[
            {
                "severity": "info",
                "summary": "extra context note",
                "evidence": "services/x.py:1",
            },
        ],
        criteria=[
            {"criterion": DOD_ITEM, "status": "met", "evidence": "all checks passed"},
        ],
        recommendation="retry",
    )
    fixture._submit(brief["dispatch_id"], report)

    fixture._auto_decide()
    batch = fixture._batch_record(batch_id)
    assert batch["next_action"] == "developer-retry"
    review_entry = [d for d in batch["dispatches"] if d["role"] == "code-review"][-1]
    assert review_entry["decision"]["routing"]["retry_item_ids"] == ["review-finding-1"]

    dev_retry = fixture._auto_dispatch("developer")
    carried = cast(dict[str, list[JsonObject]], dev_retry["carried_items"])
    carried_review = carried["review-finding"]
    assert len(carried_review) == 1
    assert carried_review[0]["summary"] == "missing bounds check"
    assert cast(JsonObject, carried_review[0]["source"])["severity"] == "warning"


def test_missing_or_non_environment_unverified_still_requires_warning_and_retries(
    auto_review_ready: tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, str],
) -> None:
    fixture, batch_id, candidate = auto_review_ready
    brief = _pending_review_brief(fixture, batch_id)

    # (d) missing with only info finding is rejected.
    with pytest.raises(
        CoordinatorError, match="unresolved criteria without actionable findings"
    ):
        fixture._submit(
            brief["dispatch_id"],
            _review_report(
                fixture,
                brief,
                candidate,
                spec_severity="clean",
                spec_findings=[
                    {
                        "severity": "info",
                        "summary": f"note: {DOD_ITEM}",
                        "evidence": "missing",
                    }
                ],
                criteria=[
                    {
                        "criterion": DOD_ITEM,
                        "status": "missing",
                        "evidence": "not implemented",
                    }
                ],
                recommendation="retry",
            ),
        )

    # unverified with unverified_reason="evidence-missing" and only info finding is rejected.
    with pytest.raises(
        CoordinatorError, match="unresolved criteria without actionable findings"
    ):
        fixture._submit(
            brief["dispatch_id"],
            _review_report(
                fixture,
                brief,
                candidate,
                spec_severity="clean",
                spec_findings=[
                    {
                        "severity": "info",
                        "summary": f"note: {DOD_ITEM}",
                        "evidence": "no test",
                    }
                ],
                criteria=[
                    {
                        "criterion": DOD_ITEM,
                        "status": "unverified",
                        "unverified_reason": "evidence-missing",
                        "evidence": "no unit test added",
                    }
                ],
                recommendation="retry",
            ),
        )

    # unverified_reason on status="met" is rejected.
    with pytest.raises(CoordinatorError, match="must account for every criterion"):
        fixture._submit(
            brief["dispatch_id"],
            _review_report(
                fixture,
                brief,
                candidate,
                spec_severity="clean",
                criteria=[
                    {
                        "criterion": DOD_ITEM,
                        "status": "met",
                        "unverified_reason": "environment",
                        "evidence": "passed",
                    }
                ],
                recommendation="accept",
            ),
        )

    # missing with a warning finding is accepted by submit and routes to developer-retry.
    fixture._submit(
        brief["dispatch_id"],
        _review_report(
            fixture,
            brief,
            candidate,
            spec_severity="warning",
            spec_findings=[
                {
                    "severity": "warning",
                    "summary": f"Missing: {DOD_ITEM}",
                    "evidence": "not built",
                }
            ],
            criteria=[
                {
                    "criterion": DOD_ITEM,
                    "status": "missing",
                    "evidence": "not implemented",
                }
            ],
            recommendation="accept",
        ),
    )
    fixture._auto_decide()
    assert fixture._batch_record(batch_id)["next_action"] == "developer-retry"
