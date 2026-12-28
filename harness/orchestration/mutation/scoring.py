"""The mutation score with an honest denominator (ADR 0054, section 3)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .model import OUTCOMES, REASON_NO_MUTANTS, MutationError

# Outcomes that decide whether the tests notice a mutant; the rest are only counted.
DECIDED = ("killed", "survived", "no_coverage")


@dataclass(frozen=True)
class Score:
    """Outcome counts in `OUTCOMES` order, the denominator, the score and the result."""

    counts: dict[str, int]
    denominator: int
    score: float | None
    result: str
    reason: str | None


def score_outcomes(outcomes: Iterable[str], min_score: float) -> Score:
    """`killed / (killed + survived + no_coverage)`; a zero denominator is `not_run`, never 100%."""
    counts = {outcome: 0 for outcome in OUTCOMES}
    for outcome in outcomes:
        if outcome not in counts:
            raise MutationError(
                f"unknown mutant outcome: {outcome}",
                remedy="use one of: " + ", ".join(OUTCOMES),
            )
        counts[outcome] += 1
    denominator = sum(counts[outcome] for outcome in DECIDED)
    if denominator == 0:
        return Score(counts, 0, None, "not_run", REASON_NO_MUTANTS)
    score = counts["killed"] / denominator
    return Score(counts, denominator, score, "pass" if score >= min_score else "fail", None)
