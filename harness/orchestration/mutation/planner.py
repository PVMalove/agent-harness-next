"""Deterministic mutant sampling: deduplication and category round-robin (ADR 0054, section 3)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .model import CATEGORIES, MutantCandidate


@dataclass(frozen=True)
class CategoryCounter:
    """Mutants of one category: found after deduplication, sampled, and executed by the engine."""

    category: str
    available: int
    selected: int
    executed: int = 0


@dataclass(frozen=True)
class SamplingPlan:
    """The sampled mutants in sampling order and one counter per enabled category."""

    selected: tuple[MutantCandidate, ...]
    counters: tuple[CategoryCounter, ...]


def plan_mutants(
    candidates: Iterable[MutantCandidate],
    categories: Sequence[str],
    max_mutants: int,
) -> SamplingPlan:
    """Sample at most `max_mutants` mutants, one per enabled category in turn.

    Candidates outside `categories` are dropped; a repeated fingerprint keeps the candidate first
    by `(category, file, line, col, operator_id)`. Each category is taken in that order.
    """
    enabled = tuple(item for item in CATEGORIES if item in categories)
    unique: dict[str, MutantCandidate] = {}
    for candidate in sorted(
        (item for item in candidates if item.category in enabled),
        key=lambda item: item.stable_key,
    ):
        unique.setdefault(candidate.fingerprint, candidate)
    queues = {
        category: [item for item in unique.values() if item.category == category]
        for category in enabled
    }
    available = {category: len(queue) for category, queue in queues.items()}
    selected: list[MutantCandidate] = []
    depth = 0
    while len(selected) < max_mutants and any(len(q) > depth for q in queues.values()):
        for category in enabled:
            if len(selected) >= max_mutants:
                break
            if depth < len(queues[category]):
                selected.append(queues[category][depth])
        depth += 1
    taken = {category: 0 for category in enabled}
    for item in selected:
        taken[item.category] += 1
    return SamplingPlan(
        tuple(selected),
        tuple(
            CategoryCounter(category, available[category], taken[category])
            for category in enabled
        ),
    )
