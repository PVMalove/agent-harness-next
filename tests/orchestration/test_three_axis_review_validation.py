"""Валидация одноосевых отчётов review_axis, применимости Unslop и визуальных свидетельств (#1173)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from harness.orchestration.core.report_evidence import validate_evidence
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import reports, three_axis_review

COMMIT = "a" * 40
OTHER_COMMIT = "b" * 40
NONE = {"status": "none", "details": ""}
PRESENT = {"status": "present", "details": "Browser unavailable"}


def _dispatch(
    role: str,
    scope: list[str] | None = None,
    *,
    dod: list[str] | None = None,
    worktree: Path | None = None,
) -> dict[str, object]:
    return {
        "role": role,
        "candidate_commit": COMMIT,
        "review_scope": scope if scope is not None else ["src/components/Button.tsx"],
        "definition_of_done": dod if dod is not None else ["Render accessible button"],
        **({"worktree": str(worktree)} if worktree is not None else {}),
    }


def _axis_payload(axis: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "axis": axis,
        "candidate_commit": COMMIT,
        "scope": ["src/components/Button.tsx"],
        "severity": "clean",
        "findings": [],
        "risks": NONE,
        "blockers": NONE,
    }
    if axis == "spec":
        payload["criteria"] = [
            {
                "criterion": "Render accessible button",
                "status": "met",
                "evidence": "Verified in Button.tsx and unit test",
            }
        ]
    elif axis == "unslop":
        payload["applicability"] = {
            "suggested": True,
            "confirmed": True,
            "skip_justification": None,
        }
        payload["visual_evidence"] = [
            {
                "source": "playwright",
                "inspected_screens": ["/buttons desktop 1280x720"],
                "revision": COMMIT,
                "command": "npx playwright test tests/button.spec.ts",
            }
        ]
    payload.update(overrides)
    return payload


def _validate(
    axis_role: str,
    payload: dict[str, object],
    *,
    scope: list[str] | None = None,
    completed: bool = True,
    worktree: Path | None = None,
    dod: list[str] | None = None,
) -> None:
    dispatch = _dispatch(axis_role, scope=scope, dod=dod, worktree=worktree)
    three_axis_review.validate_single_axis_report(
        payload,
        dispatch,
        completed=completed,
        worktree=worktree,
        findings_validator=reports._validate_axis_findings,
        spec_criteria_validator=reports._validate_spec_criteria,
        evidence_validator=validate_evidence,
    )


def test_suggest_unslop_applicability_filters_ui_and_test_paths() -> None:
    assert three_axis_review.suggest_unslop_applicability(["src/app/page.tsx"]) is True
    assert three_axis_review.suggest_unslop_applicability(["styles/main.css"]) is True
    assert three_axis_review.suggest_unslop_applicability(["web/Card.vue"]) is True
    assert three_axis_review.suggest_unslop_applicability(["src/icon.svg"]) is True
    assert three_axis_review.suggest_unslop_applicability(["harness/flows.py"]) is False
    assert three_axis_review.suggest_unslop_applicability(["tests/web/button.spec.tsx"]) is False
    assert three_axis_review.suggest_unslop_applicability(["src/__tests__/Card.test.jsx"]) is False
    assert three_axis_review.suggest_unslop_applicability([]) is False


def test_valid_single_axis_reports_pass_for_all_three_axes() -> None:
    _validate("review-standards", _axis_payload("standards", recommendation="accept"))
    _validate("review-spec", _axis_payload("spec", recommendation="accept"))
    _validate("review-unslop", _axis_payload("unslop", recommendation="accept"))


@pytest.mark.parametrize(
    "forbidden_key",
    ["score", "aggregate_score", "overall_score", "total_score", "combined_severity"],
)
def test_aggregate_score_keys_are_rejected_on_single_and_composite_review(
    forbidden_key: str,
) -> None:
    with pytest.raises(CoordinatorError, match="aggregate score"):
        _validate("review-standards", _axis_payload("standards", **{forbidden_key: 95}))

    bad_composite = {
        "candidate_commit": COMMIT,
        "scope": ["src/components/Button.tsx"],
        "standards": {"severity": "clean", "findings": [], "risks": NONE, "blockers": NONE},
        "spec": {
            "severity": "clean",
            "findings": [],
            "risks": NONE,
            "blockers": NONE,
            "criteria": [
                {
                    "criterion": "Render accessible button",
                    "status": "met",
                    "evidence": "ok",
                }
            ],
        },
        forbidden_key: 100,
    }
    with pytest.raises(CoordinatorError, match="aggregate score"):
        reports._validate_review(bad_composite, _dispatch("code-review"))


def test_unslop_skip_requires_non_empty_justification_and_clean_findings() -> None:
    scope = ["harness/flows.py"]
    _validate(
        "review-unslop",
        _axis_payload(
            "unslop",
            scope=scope,
            applicability={
                "suggested": False,
                "confirmed": False,
                "skip_justification": "Backend-only change with no rendered UI surface",
            },
            visual_evidence=[],
        ),
        scope=scope,
    )

    for bad_reason in ("", "   ", "none", "нет"):
        with pytest.raises(CoordinatorError, match="skip_justification"):
            _validate(
                "review-unslop",
                _axis_payload(
                    "unslop",
                    scope=scope,
                    applicability={
                        "suggested": False,
                        "confirmed": False,
                        "skip_justification": bad_reason,
                    },
                    visual_evidence=[],
                ),
                scope=scope,
            )

    with pytest.raises(CoordinatorError, match="severity none or clean"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                scope=scope,
                severity="warning",
                findings=[{"severity": "warning", "summary": "bad", "evidence": "ev"}],
                applicability={
                    "suggested": False,
                    "confirmed": False,
                    "skip_justification": "No UI changes",
                },
                visual_evidence=[],
            ),
            scope=scope,
        )

    with pytest.raises(CoordinatorError, match="findings"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                scope=scope,
                severity="clean",
                findings=[{"severity": "info", "summary": "note", "evidence": "ev"}],
                applicability={
                    "suggested": False,
                    "confirmed": False,
                    "skip_justification": "No UI changes",
                },
                visual_evidence=[],
            ),
            scope=scope,
        )


def test_unslop_visual_evidence_checks_presence_source_screens_revision_and_sha256(
    tmp_path: Path,
) -> None:
    # Missing visual_evidence blocks completed report.
    with pytest.raises(CoordinatorError, match="visual_evidence"):
        _validate("review-unslop", _axis_payload("unslop", visual_evidence=[]))

    # Blocked report is allowed to have empty visual_evidence.
    _validate(
        "review-unslop",
        _axis_payload(
            "unslop",
            severity="none",
            blockers=PRESENT,
            visual_evidence=[],
        ),
        completed=False,
    )

    # Unknown source rejected.
    with pytest.raises(CoordinatorError, match="source"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                visual_evidence=[
                    {
                        "source": "eyeballed",
                        "inspected_screens": ["/home"],
                        "revision": COMMIT,
                        "evidence": "looked fine",
                    }
                ],
            ),
        )

    # Empty inspected_screens rejected.
    with pytest.raises(CoordinatorError, match="inspected_screens"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                visual_evidence=[
                    {
                        "source": "playwright",
                        "inspected_screens": [],
                        "revision": COMMIT,
                        "evidence": "ran playwright",
                    }
                ],
            ),
        )

    # Mismatched revision rejected.
    with pytest.raises(CoordinatorError, match="revision"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                visual_evidence=[
                    {
                        "source": "playwright",
                        "inspected_screens": ["/home"],
                        "revision": OTHER_COMMIT,
                        "evidence": "stale run",
                    }
                ],
            ),
        )

    # Verified screenshot artifact passes; tampered sha256 or traversal fails.
    shot = tmp_path / "artifacts" / "button.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
    digest = hashlib.sha256(shot.read_bytes()).hexdigest()

    _validate(
        "review-unslop",
        _axis_payload(
            "unslop",
            visual_evidence=[
                {
                    "source": "screenshot-artifact",
                    "inspected_screens": ["/buttons 1280x720"],
                    "revision": COMMIT,
                    "artifact_path": "artifacts/button.png",
                    "artifact_sha256": digest,
                }
            ],
        ),
        worktree=tmp_path,
    )

    with pytest.raises(CoordinatorError, match="artifact_sha256"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                visual_evidence=[
                    {
                        "source": "screenshot-artifact",
                        "inspected_screens": ["/buttons 1280x720"],
                        "revision": COMMIT,
                        "artifact_path": "artifacts/button.png",
                        "artifact_sha256": "0" * 64,
                    }
                ],
            ),
            worktree=tmp_path,
        )

    with pytest.raises(CoordinatorError, match="artifact_path"):
        _validate(
            "review-unslop",
            _axis_payload(
                "unslop",
                visual_evidence=[
                    {
                        "source": "screenshot-artifact",
                        "inspected_screens": ["/buttons 1280x720"],
                        "revision": COMMIT,
                        "artifact_path": "../outside.png",
                        "artifact_sha256": digest,
                    }
                ],
            ),
            worktree=tmp_path,
        )


def test_role_report_rejects_mismatched_review_axis_and_review_fields() -> None:
    report = {
        "dispatch_id": "dispatch-1",
        "ticket": "#1173",
        "role": "developer",
        "outcome": "completed",
        "output": "done",
        "commit_sha": COMMIT,
        "changed_files": ["src/a.py"],
        "checks_run": [{"command": "echo ok", "result": "pass", "evidence": "ok"}],
        "risks": NONE,
        "blockers": NONE,
        "next_coordinator_action": "review",
        "review_axis": _axis_payload("standards"),
    }
    dispatch = _dispatch("developer")
    dispatch["dispatch_id"] = "dispatch-1"
    dispatch["ticket"] = "#1173"
    dispatch["verification_commands"] = ["echo ok"]
    dispatch["write_paths"] = ["**"]
    with pytest.raises(CoordinatorError, match="review_axis"):
        reports._validate_report(
            report,
            dispatch,
            {"name": "developer", "mode": "write"},
            None,
        )


def test_axis_findings_hiding_severity_is_rejected() -> None:
    with pytest.raises(CoordinatorError, match="hides a warning"):
        _validate(
            "review-standards",
            _axis_payload(
                "standards",
                severity="clean",
                findings=[{"severity": "warning", "summary": "drift", "evidence": "line 10"}],
            ),
        )
    with pytest.raises(CoordinatorError, match="hides a blocker"):
        _validate(
            "review-standards",
            _axis_payload(
                "standards",
                severity="warning",
                findings=[{"severity": "blocker", "summary": "bug", "evidence": "line 20"}],
            ),
        )
