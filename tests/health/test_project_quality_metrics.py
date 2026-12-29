"""Тесты необязательного поля quality_metrics.mutation в .harness/project.json (ADR 0054, раздел 5)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from harness.configuration_schema import value_problems
from harness.health import mutation_policy, project_files
from harness.json_types import JsonObject
from harness.orchestration.mutation import model
from tests.health._helpers import (
    PROJECT_SCHEMA_PATH as _SCHEMA,
    validate_project_with as _problems,
)

TEMPLATE = Path(__file__).resolve().parents[2] / "harness/project/project.json.tmpl"

FULL: JsonObject = {
    "mode": "advisory",
    "tools": {"python": "cosmic-ray", "csharp": "stryker-net"},
    "tool_args": {"python": ["--workers", "2"], "csharp": []},
    "categories": ["return-value", "boolean-guard"],
    "sampling_strategy": "category-round-robin",
    "scope": "changed-file",
    "exclude_paths": ["src/generated/**", "**/migrations/*.py"],
    "min_score": 0.85,
    "max_mutants": 10,
    "stage_timeout_seconds": 600,
    "per_mutant_timeout_min_seconds": 2,
    "per_mutant_timeout_multiplier": 1.5,
    "per_mutant_timeout_cap_seconds": 60,
    "baseline_runs": 3,
    "local_cache_enabled": False,
    "waivers_path": "config/mutation-waivers.json",
    "hardening": {
        "enabled": True,
        "require_mutant_red": False,
        "diff_guard": True,
        "allow_new_test_on_no_coverage": False,
    },
}
VALID: dict[str, JsonObject] = {
    "empty": {},
    "full": FULL,
    "blocking": {"mode": "blocking"},
    "min equals cap": {
        "per_mutant_timeout_min_seconds": 40,
        "per_mutant_timeout_cap_seconds": 40,
    },
    "score zero": {"min_score": 0},
    "score one": {"min_score": 1},
    "integer multiplier": {"per_mutant_timeout_multiplier": 2},
    "waivers in the root": {"waivers_path": "waivers.json"},
}
# The field the message must name and the invalid mutation object.
INVALID: list[tuple[str, object]] = [
    ("mutation", None),
    ("mutation", []),
    ("extra", {"extra": 1}),
    ("mode", {"mode": "on"}),
    ("mode", {"mode": "Advisory"}),
    ("mode", {"mode": None}),
    ("mode", {"mode": ["off"]}),
    ("tools", {"tools": "python-ast"}),
    ("tools", {"tools": {"java": "pitest"}}),
    ("tools.python", {"tools": {"python": "stryker-net"}}),
    ("tools.csharp", {"tools": {"csharp": "mutmut"}}),
    ("tool_args", {"tool_args": ["-x"]}),
    ("tool_args", {"tool_args": {"java": []}}),
    ("tool_args.python", {"tool_args": {"python": "-x"}}),
    ("tool_args.python", {"tool_args": {"python": [""]}}),
    ("tool_args.csharp", {"tool_args": {"csharp": [1]}}),
    ("categories", {"categories": []}),
    ("categories", {"categories": ["arithmetic"]}),
    ("categories", {"categories": ["return-value", "return-value"]}),
    ("categories", {"categories": [["return-value"]]}),
    ("sampling_strategy", {"sampling_strategy": "proportional"}),
    ("scope", {"scope": "diff-hunk"}),
    ("exclude_paths", {"exclude_paths": "src/**"}),
    ("exclude_paths", {"exclude_paths": ["../src/**"]}),
    ("exclude_paths", {"exclude_paths": ["/src/**"]}),
    ("exclude_paths", {"exclude_paths": ["src/**", "src/**"]}),
    ("exclude_paths", {"exclude_paths": [{}]}),
    ("min_score", {"min_score": 1.01}),
    ("min_score", {"min_score": -0.1}),
    ("min_score", {"min_score": True}),
    ("min_score", {"min_score": "0.7"}),
    ("min_score", {"min_score": float("nan")}),
    ("max_mutants", {"max_mutants": 0}),
    ("max_mutants", {"max_mutants": 1.5}),
    ("max_mutants", {"max_mutants": True}),
    ("stage_timeout_seconds", {"stage_timeout_seconds": 0}),
    ("per_mutant_timeout_min_seconds", {"per_mutant_timeout_min_seconds": 0}),
    ("per_mutant_timeout_cap_seconds", {"per_mutant_timeout_cap_seconds": "30"}),
    ("per_mutant_timeout_multiplier", {"per_mutant_timeout_multiplier": 0}),
    ("per_mutant_timeout_multiplier", {"per_mutant_timeout_multiplier": float("inf")}),
    ("baseline_runs", {"baseline_runs": 0}),
    ("local_cache_enabled", {"local_cache_enabled": 1}),
    ("waivers_path", {"waivers_path": 1}),
    ("waivers_path", {"waivers_path": ""}),
    ("waivers_path", {"waivers_path": "../waivers.json"}),
    ("waivers_path", {"waivers_path": "config/../waivers.json"}),
    ("waivers_path", {"waivers_path": "./waivers.json"}),
    ("waivers_path", {"waivers_path": "/etc/waivers.json"}),
    ("waivers_path", {"waivers_path": "C:/waivers.json"}),
    ("waivers_path", {"waivers_path": "config\\waivers.json"}),
    ("waivers_path", {"waivers_path": "config//waivers.json"}),
    ("waivers_path", {"waivers_path": "config/"}),
    ("waivers_path", {"waivers_path": "waivers.json\n"}),
    ("hardening", {"hardening": True}),
    ("hardening", {"hardening": {"strict": True}}),
    ("hardening.enabled", {"hardening": {"enabled": "yes"}}),
    ("hardening.diff_guard", {"hardening": {"diff_guard": None}}),
]
# Only the validator refuses these: draft-07 cannot compare two fields, and the shared path
# pattern of the schema lets a blank name through.
VALIDATOR_ONLY: list[tuple[str, JsonObject]] = [
    (
        "per_mutant_timeout_min_seconds",
        {"per_mutant_timeout_min_seconds": 31, "per_mutant_timeout_cap_seconds": 30},
    ),
    ("per_mutant_timeout_min_seconds", {"per_mutant_timeout_min_seconds": 40}),
    ("per_mutant_timeout_min_seconds", {"per_mutant_timeout_cap_seconds": 4}),
    ("waivers_path", {"waivers_path": "   "}),
]


def _schema() -> JsonObject:
    return cast(JsonObject, json.loads(_SCHEMA.read_text(encoding="utf-8")))


def _mutation_node() -> JsonObject:
    node = _schema()["properties"]["quality_metrics"]["properties"]["mutation"]
    return cast(JsonObject, node)


def _explicit(value: object) -> list[str]:
    """The explicit checks alone: an installed project has no schema file next to the package."""
    return mutation_policy.quality_metrics_problems({"mutation": value})


def _leaves(node: JsonObject, path: str = "") -> Iterator[tuple[str, JsonObject]]:
    for name, child in node["properties"].items():
        where = f"{path}.{name}" if path else name
        if "properties" in child:
            yield from _leaves(child, where)
        else:
            yield where, child


@pytest.mark.parametrize("case", sorted(VALID))
def test_a_valid_policy_has_no_problems(tmp_path: Path, case: str) -> None:
    assert _problems(tmp_path, {"quality_metrics": {"mutation": VALID[case]}}) == []


@pytest.mark.parametrize("fields", [{}, {"quality_metrics": {}}])
def test_the_policy_is_optional(tmp_path: Path, fields: JsonObject) -> None:
    assert _problems(tmp_path, fields) == []


def test_the_seeded_config_names_no_policy() -> None:
    assert "quality_metrics" not in TEMPLATE.read_text(encoding="utf-8")


@pytest.mark.parametrize(("field", "value"), INVALID)
def test_an_invalid_policy_is_refused(
    tmp_path: Path, field: str, value: object
) -> None:
    problems = _problems(tmp_path, {"quality_metrics": {"mutation": value}})

    assert any("quality_metrics.mutation" in item and field in item for item in problems)
    assert any(field in item for item in _explicit(value))
    schema = _schema()
    assert value_problems(value, _mutation_node(), schema) != []


@pytest.mark.parametrize(("field", "value"), VALIDATOR_ONLY)
def test_the_validator_refuses_what_the_schema_cannot_express(
    tmp_path: Path, field: str, value: JsonObject
) -> None:
    problems = _problems(tmp_path, {"quality_metrics": {"mutation": value}})

    assert any(field in item for item in problems)
    assert value_problems(value, _mutation_node(), _schema()) == []


@pytest.mark.parametrize("value", [None, [], {"coverage": {}}])
def test_an_invalid_quality_metrics_object_is_refused(
    tmp_path: Path, value: object
) -> None:
    problems = _problems(tmp_path, {"quality_metrics": value})

    assert any("quality_metrics" in item for item in problems)
    assert mutation_policy.quality_metrics_problems(value) != []


def test_a_message_never_shows_the_value() -> None:
    secret = "do-not-print-me"

    problems = _explicit(
        {"mode": secret, "waivers_path": f"../{secret}", "tool_args": {"python": secret}}
    )

    assert len(problems) == 3
    assert all(secret not in item for item in problems)


def test_the_schema_repeats_the_defaults_and_patterns_of_the_validator() -> None:
    node = _mutation_node()
    leaves = dict(_leaves(node))
    defaults = {
        f"{name}.{key}": value
        for name, nested in mutation_policy.DEFAULTS.items()
        if isinstance(nested, dict)
        for key, value in nested.items()
    } | {
        name: value
        for name, value in mutation_policy.DEFAULTS.items()
        if not isinstance(value, dict)
    }

    assert {
        name: leaf["default"] for name, leaf in leaves.items() if "default" in leaf
    } == defaults
    assert set(leaves) - set(defaults) == {"tool_args.python", "tool_args.csharp"}
    assert leaves["mode"]["enum"] == list(mutation_policy.MODES)
    assert leaves["tools.python"]["enum"] == list(mutation_policy.TOOLS["python"])
    assert leaves["tools.csharp"]["enum"] == list(mutation_policy.TOOLS["csharp"])
    assert leaves["categories"]["items"]["enum"] == list(mutation_policy.CATEGORIES)
    assert leaves["waivers_path"]["pattern"] == mutation_policy.WAIVERS_PATH_PATTERN
    assert (
        leaves["exclude_paths"]["items"]["pattern"] == project_files.TEST_PATH_PATTERN
    )
    assert re.search(mutation_policy.WAIVERS_PATH_PATTERN, model.MutationPolicy().waivers_path)


def test_the_policy_equals_the_mutation_core() -> None:
    core = model.MutationPolicy()

    assert mutation_policy.MODES == model.MODES
    assert mutation_policy.CATEGORIES == model.CATEGORIES
    shared = set(mutation_policy.DEFAULTS) & set(vars(core))
    assert shared == set(vars(core))
    for name in shared:
        expected = getattr(core, name)
        if isinstance(expected, tuple):
            expected = list(expected)
        assert mutation_policy.DEFAULTS[name] == expected, name


@pytest.mark.parametrize(
    "project",
    [
        {},
        {"quality_metrics": {}},
        {"quality_metrics": {"mutation": {}}},
        {"quality_metrics": {"mutation": {"mode": "off", "min_score": 0.2}}},
    ],
)
def test_no_effective_policy_exists_while_the_phase_is_off(project: JsonObject) -> None:
    assert mutation_policy.effective_policy(project) is None


def test_the_effective_policy_fills_every_default_and_shares_nothing_with_it() -> None:
    policy = mutation_policy.effective_policy(
        {
            "quality_metrics": {
                "mutation": {
                    "mode": "advisory",
                    "min_score": 0.5,
                    "hardening": {"diff_guard": False},
                }
            }
        }
    )

    assert policy is not None
    assert policy == {
        **mutation_policy.DEFAULTS,
        "mode": "advisory",
        "min_score": 0.5,
        "hardening": {**mutation_policy.DEFAULTS["hardening"], "diff_guard": False},
    }
    policy["categories"].clear()
    assert mutation_policy.DEFAULTS["categories"] == list(mutation_policy.CATEGORIES)


def test_an_invalid_policy_is_refused_with_its_problems() -> None:
    with pytest.raises(ValueError, match="min_score must be a number between 0 and 1"):
        mutation_policy.effective_policy(
            {"quality_metrics": {"mutation": {"mode": "blocking", "min_score": 7}}}
        )
