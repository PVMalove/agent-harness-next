"""Rules of the optional `quality_metrics.mutation` policy of `.harness/project.json` (ADR 0054,
section 5).

`project.schema.json` repeats the vocabularies, bounds and defaults. The checks here are explicit,
because an installed project has no schema file next to the package. The module imports nothing from
`harness.orchestration`: health ships without that capability, so the values shared with
`harness/orchestration/mutation/model.py` are repeated and compared by a test.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable, Mapping
from typing import TypeGuard

from harness.json_types import JsonObject

from .project_files import TEST_PATH_PATTERN

MODES = ("off", "advisory", "blocking")
TOOLS = {
    "python": ("python-ast", "cosmic-ray", "mutmut"),
    "csharp": ("stryker-net",),
}
CATEGORIES = (
    "boolean-guard",
    "comparison-boundary",
    "error-handling",
    "return-value",
)
SAMPLING_STRATEGIES = ("category-round-robin",)
SCOPES = ("changed-file",)
# A relative POSIX path of a file: no `.`/`..` segment, drive letter, backslash, empty segment,
# trailing slash or control character. `project.schema.json` repeats the pattern verbatim.
WAIVERS_PATH_PATTERN = (
    r"^(?!/)(?!.*[:\\])(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?!.*/$)"
    r"[^\x00-\x1f]+$(?![\s\S])"
)
MIN_TIMEOUT = "per_mutant_timeout_min_seconds"
CAP_TIMEOUT = "per_mutant_timeout_cap_seconds"
DEFAULTS: JsonObject = {
    "mode": "off",
    "tools": {"python": "python-ast", "csharp": "stryker-net"},
    "categories": list(CATEGORIES),
    "sampling_strategy": "category-round-robin",
    "scope": "changed-file",
    "exclude_paths": [],
    "min_score": 0.7,
    "max_mutants": 60,
    "stage_timeout_seconds": 300,
    MIN_TIMEOUT: 5,
    "per_mutant_timeout_multiplier": 3.0,
    CAP_TIMEOUT: 30,
    "baseline_runs": 1,
    "local_cache_enabled": True,
    "waivers_path": ".harness/mutation-waivers.json",
    "hardening": {
        "enabled": True,
        "require_mutant_red": True,
        "diff_guard": True,
        "allow_new_test_on_no_coverage": True,
    },
}

# A check of one field and the rule its message states; the message never shows the value.
Rule = tuple[Callable[[object], bool], str]


def _number(value: object) -> TypeGuard[int | float]:
    """A finite JSON number; `bool` is an `int` in Python, but not a number of the config."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _positive_integer(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, str) and item for item in value
    )


def _unique_strings(value: object, accepts: Callable[[str], bool]) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(item, str) and accepts(item) for item in value)
        and len(set(value)) == len(value)
    )


def _one_of(allowed: tuple[str, ...]) -> Rule:
    return (
        lambda value: isinstance(value, str) and value in allowed,
        f"must be one of: {', '.join(allowed)}",
    )


POSITIVE_INTEGER: Rule = (_positive_integer, "must be an integer >= 1")
BOOLEAN: Rule = (lambda value: isinstance(value, bool), "must be a boolean")
ARGUMENTS: Rule = (_strings, "must be a list of non-empty strings")
RULES: Mapping[str, Rule | Mapping[str, Rule]] = {
    "mode": _one_of(MODES),
    "tools": {language: _one_of(names) for language, names in TOOLS.items()},
    "tool_args": {language: ARGUMENTS for language in TOOLS},
    "categories": (
        lambda value: bool(value) and _unique_strings(value, CATEGORIES.__contains__),
        f"must be a non-empty list of unique values of: {', '.join(CATEGORIES)}",
    ),
    "sampling_strategy": _one_of(SAMPLING_STRATEGIES),
    "scope": _one_of(SCOPES),
    "exclude_paths": (
        lambda value: _unique_strings(
            value, lambda item: re.fullmatch(TEST_PATH_PATTERN, item) is not None
        ),
        "must be a list of unique relative globs without '..' segments",
    ),
    "min_score": (
        lambda value: _number(value) and 0 <= value <= 1,
        "must be a number between 0 and 1",
    ),
    "max_mutants": POSITIVE_INTEGER,
    "stage_timeout_seconds": POSITIVE_INTEGER,
    MIN_TIMEOUT: POSITIVE_INTEGER,
    "per_mutant_timeout_multiplier": (
        lambda value: _number(value) and value > 0,
        "must be a finite number > 0",
    ),
    CAP_TIMEOUT: POSITIVE_INTEGER,
    "baseline_runs": POSITIVE_INTEGER,
    "local_cache_enabled": BOOLEAN,
    "waivers_path": (
        lambda value: isinstance(value, str)
        and bool(value.strip())
        and re.fullmatch(WAIVERS_PATH_PATTERN, value) is not None,
        "must be a relative POSIX file path without '.' or '..' segments",
    ),
    "hardening": {name: BOOLEAN for name in DEFAULTS["hardening"]},
}


def _object_problems(
    value: object, rules: Mapping[str, Rule | Mapping[str, Rule]], prefix: str
) -> list[str]:
    if not isinstance(value, dict):
        return [f"{prefix} must be an object"]
    problems = []
    unknown = sorted(set(value) - set(rules))
    if unknown:
        problems.append(f"{prefix} has unknown field(s): {', '.join(unknown)}")
    for name, rule in rules.items():
        if name not in value:
            continue
        if isinstance(rule, Mapping):
            problems.extend(_object_problems(value[name], rule, f"{prefix}.{name}"))
            continue
        accepts, text = rule
        if not accepts(value[name]):
            problems.append(f"{prefix}.{name} {text}")
    return problems


def quality_metrics_problems(value: object) -> list[str]:
    """Problems of the `quality_metrics` value; an absent `mutation` means `mode: off`."""
    prefix = ".harness/project.json quality_metrics"
    if not isinstance(value, dict):
        return [f"{prefix} must be an object"]
    problems = []
    unknown = sorted(set(value) - {"mutation"})
    if unknown:
        problems.append(f"{prefix} has unknown field(s): {', '.join(unknown)}")
    if "mutation" not in value:
        return problems
    mutation = value["mutation"]
    prefix = f"{prefix}.mutation"
    problems.extend(_object_problems(mutation, RULES, prefix))
    if isinstance(mutation, dict):
        # A lone limit is compared with the default of the other one.
        low: object = mutation.get(MIN_TIMEOUT, DEFAULTS[MIN_TIMEOUT])
        high: object = mutation.get(CAP_TIMEOUT, DEFAULTS[CAP_TIMEOUT])
        if _positive_integer(low) and _positive_integer(high) and low > high:
            problems.append(
                f"{prefix}.{MIN_TIMEOUT} must not exceed {CAP_TIMEOUT} "
                f"(defaults: {DEFAULTS[MIN_TIMEOUT]} and {DEFAULTS[CAP_TIMEOUT]})"
            )
    return problems


def effective_policy(project: JsonObject) -> JsonObject | None:
    """The mutation policy of `project.json` with every default filled in, or `None` when it is
    off: the block is absent, or its `mode` is `off`.

    Raises:
        ValueError: The `quality_metrics` block breaks its rules; the message names each problem.
    """
    if "quality_metrics" not in project:
        return None
    problems = quality_metrics_problems(project["quality_metrics"])
    if problems:
        raise ValueError("; ".join(problems))
    policy: JsonObject = copy.deepcopy(DEFAULTS)
    for name, value in project["quality_metrics"].get("mutation", {}).items():
        default = policy.get(name)
        policy[name] = (
            {**default, **value} if isinstance(default, dict) else copy.deepcopy(value)
        )
    return None if policy["mode"] == "off" else policy
