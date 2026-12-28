"""Mutation planner: deduplication and category round-robin sampling (ADR 0054, section 3)."""

from __future__ import annotations

import random

from harness.orchestration.mutation import (
    MutantCandidate,
    plan_mutants,
    render,
)
from harness.orchestration.mutation.model import CATEGORIES


def _candidate(
    category: str, path: str, line: int, operator_id: str, *, diff: str | None = None
) -> MutantCandidate:
    return MutantCandidate(
        path=path,
        symbol="f",
        line=line,
        col=4,
        end_line=line,
        end_col=10,
        category=category,
        operator_id=operator_id,
        replacement="x",
        normalized_diff=diff if diff is not None else f"{path}:{line}:{operator_id}",
    )


CANDIDATES = [
    _candidate("comparison-boundary", "pkg/a.py", 3, "lt-to-lte"),
    _candidate("comparison-boundary", "pkg/a.py", 9, "gt-to-gte"),
    _candidate("comparison-boundary", "pkg/b.py", 1, "lte-to-lt"),
    # The same mutation of the same symbol on another line: one fingerprint, one mutant.
    _candidate("comparison-boundary", "pkg/a.py", 12, "lt-to-lte", diff="pkg/a.py:3:lt-to-lte"),
    _candidate("boolean-guard", "pkg/a.py", 5, "negate-condition"),
    _candidate("boolean-guard", "pkg/b.py", 7, "and-to-or"),
    _candidate("return-value", "pkg/a.py", 4, "value-to-none"),
    _candidate("error-handling", "pkg/b.py", 2, "raise-to-pass"),
    _candidate("error-handling", "pkg/b.py", 8, "handler-to-reraise"),
]


def _keys(plan_selected: tuple[MutantCandidate, ...]) -> list[tuple[str, str, int]]:
    return [(item.category, item.path, item.line) for item in plan_selected]


def test_the_planner_deduplicates_and_samples_categories_round_robin() -> None:
    plan = plan_mutants(CANDIDATES, CATEGORIES, max_mutants=5)

    assert _keys(plan.selected) == [
        ("boolean-guard", "pkg/a.py", 5),
        ("comparison-boundary", "pkg/a.py", 3),
        ("error-handling", "pkg/b.py", 2),
        ("return-value", "pkg/a.py", 4),
        ("boolean-guard", "pkg/b.py", 7),
    ]
    assert [
        (item.category, item.available, item.selected, item.executed)
        for item in plan.counters
    ] == [
        ("boolean-guard", 2, 2, 0),
        ("comparison-boundary", 3, 1, 0),
        ("error-handling", 2, 1, 0),
        ("return-value", 1, 1, 0),
    ]


def test_the_planner_takes_every_candidate_in_round_robin_order_under_the_limit() -> None:
    plan = plan_mutants(CANDIDATES, CATEGORIES, max_mutants=60)

    assert len(plan.selected) == 8
    assert _keys(plan.selected)[:4] == [
        ("boolean-guard", "pkg/a.py", 5),
        ("comparison-boundary", "pkg/a.py", 3),
        ("error-handling", "pkg/b.py", 2),
        ("return-value", "pkg/a.py", 4),
    ]


def test_the_planner_drops_categories_the_policy_does_not_enable() -> None:
    plan = plan_mutants(CANDIDATES, ("comparison-boundary",), max_mutants=60)

    assert {item.category for item in plan.selected} == {"comparison-boundary"}
    assert [item.category for item in plan.counters] == ["comparison-boundary"]


def test_a_repeated_plan_gives_the_same_order_and_report_bytes() -> None:
    shuffled = list(CANDIDATES)
    random.Random(7).shuffle(shuffled)

    first = plan_mutants(CANDIDATES, CATEGORIES, max_mutants=5)
    second = plan_mutants(shuffled, CATEGORIES, max_mutants=5)

    assert first == second
    documents = [
        {"selected": [item.fingerprint for item in plan.selected]}
        for plan in (first, second)
    ]
    assert render(documents[0]) == render(documents[1])
    assert all(len(item.fingerprint) == 64 for item in first.selected)
