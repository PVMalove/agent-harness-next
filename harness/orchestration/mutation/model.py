"""Closed vocabularies, the mutation policy and the value types of the mutation core (ADR 0054)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields

from ...errors import HarnessError

# Lexicographic order: the round-robin order and the report order (ADR 0054, stable key).
CATEGORIES = (
    "boolean-guard",
    "comparison-boundary",
    "error-handling",
    "return-value",
)
OUTCOMES = ("killed", "survived", "no_coverage", "timeout", "error", "equivalent")
# How a `mutation-finding` is closed: strengthen a covering test, or add the missing one (ADR 0054,
# section 6).
HARDENING_MODES = ("strengthen-existing", "add-missing")
MODES = ("off", "advisory", "blocking")
RESULTS = ("pass", "fail", "not_run")
COMPLETENESS = ("complete", "partial")
REASON_NO_MUTANTS = "no-mutants-in-scope"


class MutationError(HarnessError):
    """The mutation core cannot run or refuses its input."""


class MutationComparisonError(MutationError):
    """Two mutation reports are not comparable: their `comparison_fingerprint` values differ."""


class MutationBaselineError(MutationError):
    """The unmutated test run failed, so no mutant outcome would mean anything."""


class MutationToolError(MutationError):
    """The mutation tool itself cannot run: a missing module, a broken interpreter or a usage error
    of the test runner. It says nothing about the tests or the code."""


@dataclass(frozen=True)
class MutationPolicy:
    """The mutation policy; the defaults are those of ADR 0054, section 5."""

    mode: str = "off"
    categories: tuple[str, ...] = CATEGORIES
    sampling_strategy: str = "category-round-robin"
    exclude_paths: tuple[str, ...] = ()
    min_score: float = 0.70
    max_mutants: int = 60
    stage_timeout_seconds: int = 300
    per_mutant_timeout_min_seconds: int = 5
    per_mutant_timeout_multiplier: float = 3.0
    per_mutant_timeout_cap_seconds: int = 30
    baseline_runs: int = 1
    local_cache_enabled: bool = True
    waivers_path: str = ".harness/mutation-waivers.json"


def _refuse(problem: str) -> MutationError:
    return MutationError(
        f"mutation policy: {problem}",
        remedy="write the mutation policy with the keys and values of ADR 0054, section 5",
    )


def _strings(value: object, key: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(
        isinstance(item, str) and item for item in value
    ):
        raise _refuse(f"{key} must be a list of non-empty strings")
    return tuple(value)


def _number(value: object, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise _refuse(f"{key} must be a non-negative number")
    return float(value)


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _refuse(f"{key} must be a positive integer")
    return value


def policy_from_mapping(data: Mapping[str, object]) -> MutationPolicy:
    """Validate a policy mapping strictly: known keys only, closed vocabularies, sane limits."""
    known = {item.name for item in fields(MutationPolicy)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise _refuse("unknown keys: " + ", ".join(unknown))
    default = MutationPolicy()
    mode = data.get("mode", default.mode)
    if mode not in MODES:
        raise _refuse("mode must be one of: " + ", ".join(MODES))
    categories = _strings(data.get("categories", list(default.categories)), "categories")
    if not categories or not set(categories) <= set(CATEGORIES) or len(
        set(categories)
    ) != len(categories):
        raise _refuse("categories must be distinct members of: " + ", ".join(CATEGORIES))
    strategy = data.get("sampling_strategy", default.sampling_strategy)
    if strategy != default.sampling_strategy:
        raise _refuse(f"sampling_strategy must be {default.sampling_strategy}")
    min_score = _number(data.get("min_score", default.min_score), "min_score")
    if min_score > 1:
        raise _refuse("min_score must not exceed 1")
    cache = data.get("local_cache_enabled", default.local_cache_enabled)
    if not isinstance(cache, bool):
        raise _refuse("local_cache_enabled must be a boolean")
    waivers = data.get("waivers_path", default.waivers_path)
    if not isinstance(waivers, str) or not waivers:
        raise _refuse("waivers_path must be a non-empty string")
    return MutationPolicy(
        mode=str(mode),
        categories=tuple(item for item in CATEGORIES if item in categories),
        sampling_strategy=default.sampling_strategy,
        exclude_paths=_strings(data.get("exclude_paths", []), "exclude_paths"),
        min_score=min_score,
        max_mutants=_positive_int(data.get("max_mutants", default.max_mutants), "max_mutants"),
        stage_timeout_seconds=_positive_int(
            data.get("stage_timeout_seconds", default.stage_timeout_seconds),
            "stage_timeout_seconds",
        ),
        per_mutant_timeout_min_seconds=_positive_int(
            data.get(
                "per_mutant_timeout_min_seconds", default.per_mutant_timeout_min_seconds
            ),
            "per_mutant_timeout_min_seconds",
        ),
        per_mutant_timeout_multiplier=_number(
            data.get(
                "per_mutant_timeout_multiplier", default.per_mutant_timeout_multiplier
            ),
            "per_mutant_timeout_multiplier",
        ),
        per_mutant_timeout_cap_seconds=_positive_int(
            data.get(
                "per_mutant_timeout_cap_seconds", default.per_mutant_timeout_cap_seconds
            ),
            "per_mutant_timeout_cap_seconds",
        ),
        baseline_runs=_positive_int(
            data.get("baseline_runs", default.baseline_runs), "baseline_runs"
        ),
        local_cache_enabled=cache,
        waivers_path=waivers,
    )


@dataclass(frozen=True)
class MutantCandidate:
    """One mutant an adapter found: where it applies, its category and its replacement text.

    `line`/`end_line` are 1-based and `col`/`end_col` are UTF-8 byte offsets, as `ast` gives them.
    """

    path: str
    symbol: str
    line: int
    col: int
    end_line: int
    end_col: int
    category: str
    operator_id: str
    replacement: str
    normalized_diff: str

    @property
    def fingerprint(self) -> str:
        """`mutant_fingerprint` over the fields of ADR 0054, section 4, without the line number."""
        from .fingerprint import mutant_fingerprint

        return mutant_fingerprint(
            self.path, self.symbol, self.category, self.operator_id, self.normalized_diff
        )

    @property
    def stable_key(self) -> tuple[str, str, int, int, str]:
        """The deterministic order key `(category, file, line, col, operator_id)`."""
        return (self.category, self.path, self.line, self.col, self.operator_id)


@dataclass(frozen=True)
class MutantResult:
    """The outcome of one executed or skipped mutant and the tests that covered it."""

    fingerprint: str
    outcome: str
    candidate_tests: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdapterIdentity:
    """The tool and runtime that produced a report; part of the comparison fingerprint."""

    tool: str
    tool_version: str
    runtime_name: str
    runtime_version: str
