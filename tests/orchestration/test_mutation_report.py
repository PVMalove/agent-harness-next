"""Mutation score denominator, `mutation-report.v1` parsing and comparability (ADR 0054)."""

from __future__ import annotations

import copy

import pytest

from harness.orchestration.mutation import (
    MutationComparisonError,
    MutationReportError,
    parse,
    render,
    score_delta,
    score_outcomes,
)

_HEX = "a" * 64


def _document(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "schema": "mutation-report.v1",
        "tool": "python-ast",
        "tool_version": "1.0.0",
        "runtime": {"name": "python", "version": "3.12.1"},
        "image_digest": None,
        "environment_fingerprint": _HEX,
        "mode": "advisory",
        "diagnostic": False,
        "scope": {
            "files": ["pkg/core.py"],
            "excluded": [{"path": "tests/test_core.py", "reason": "test"}],
        },
        "categories": [
            {
                "category": "comparison-boundary",
                "available": 1,
                "selected": 1,
                "executed": 1,
            }
        ],
        "mutants": [
            {
                "mutant_fingerprint": "b" * 64,
                "file": "pkg/core.py",
                "line": 2,
                "col": 7,
                "symbol": "within",
                "category": "comparison-boundary",
                "operator_id": "lte-to-lt",
                "diff": "x <= limit\n=>\nx < limit",
                "outcome": "killed",
                "original_outcome": None,
                "candidate_tests": ["tests/test_core.py::test_edge"],
                "waiver": None,
            }
        ],
        "not_executed": [],
        "counts": {
            "killed": 1,
            "survived": 0,
            "no_coverage": 0,
            "timeout": 0,
            "error": 0,
            "equivalent": 0,
        },
        "denominator": 1,
        "score": 1.0,
        "min_score": 0.7,
        "result": "pass",
        "reason": None,
        "completeness": "complete",
        "comparison_fingerprint": "c" * 64,
        "waivers": {"applied": [], "stale": []},
    }
    document.update(overrides)
    return document


@pytest.mark.parametrize(
    ("outcome", "denominator", "score", "result"),
    [
        ("killed", 1, 1.0, "pass"),
        ("survived", 1, 0.0, "fail"),
        ("no_coverage", 1, 0.0, "fail"),
        ("timeout", 0, None, "not_run"),
        ("error", 0, None, "not_run"),
        ("equivalent", 0, None, "not_run"),
    ],
)
def test_each_outcome_enters_the_denominator_only_when_it_is_decided(
    outcome: str, denominator: int, score: float | None, result: str
) -> None:
    scored = score_outcomes([outcome], min_score=0.7)

    assert scored.counts[outcome] == 1
    assert scored.denominator == denominator
    assert scored.score == score
    assert scored.result == result


def test_a_mixed_run_scores_killed_over_killed_survived_and_no_coverage() -> None:
    outcomes = [
        "killed",
        "killed",
        "survived",
        "no_coverage",
        "timeout",
        "error",
        "equivalent",
    ]

    assert score_outcomes(outcomes, min_score=0.5).score == 0.5
    assert score_outcomes(outcomes, min_score=0.5).result == "pass"
    assert score_outcomes(outcomes, min_score=0.7).result == "fail"
    assert score_outcomes(outcomes, min_score=0.7).denominator == 4


def test_a_zero_denominator_is_not_run_without_a_score() -> None:
    scored = score_outcomes([], min_score=0.7)

    assert scored.denominator == 0
    assert scored.score is None
    assert scored.result == "not_run"
    assert scored.reason == "no-mutants-in-scope"


def test_a_valid_report_parses_and_renders_back_byte_for_byte() -> None:
    text = render(_document())

    report = parse(text)

    assert report.tool == "python-ast"
    assert report.mutants[0].outcome == "killed"
    assert render(report.to_json()) == text


def test_the_parser_rejects_an_unknown_key_and_an_unknown_outcome() -> None:
    with pytest.raises(MutationReportError):
        parse(render(_document(extra=1)))
    broken = copy.deepcopy(_document())
    mutants = broken["mutants"]
    assert isinstance(mutants, list)
    mutants[0]["outcome"] = "passed"
    with pytest.raises(MutationReportError):
        parse(render(broken))


def test_comparison_is_blocked_when_the_comparison_fingerprints_differ() -> None:
    before = parse(render(_document(score=0.5)))
    same = parse(render(_document()))
    other = parse(render(_document(comparison_fingerprint="d" * 64)))

    assert score_delta(before, same) == 0.5
    with pytest.raises(MutationComparisonError):
        score_delta(before, other)
