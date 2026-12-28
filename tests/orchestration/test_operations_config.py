"""Секция operations.mutation_qa в .harness/orchestration.json (ADR 0054, раздел 5): валидатор
`configuration_problems` и JSON-схема принимают и отклоняют одни и те же значения."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from harness.configuration_schema import schema_problems
from harness.json_types import JsonObject
from harness.orchestration import contract

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "harness/orchestration.example.json"
SCHEMA = ROOT / "harness/orchestration/orchestration.schema.json"
ROLES = ROOT / "harness/orchestration/roles"

CACHE: JsonObject = {"path": "~/.nuget/packages", "access": "read"}
FULL: JsonObject = {
    "worker_image": "harness-mutation:local",
    "resources": {"cpus": 1.5, "memory_mb": 4096},
    "offline": True,
    "caches": [{**CACHE, "variable": "NUGET_PACKAGES"}, {"path": "/c", "access": "write"}],
    "lease_seconds": 600,
    "max_infrastructure_retries": 0,
}
VALID: dict[str, object] = {
    "no operation": {},
    "empty": {"mutation_qa": {}},
    "full": {"mutation_qa": FULL},
    "integer cpus": {"mutation_qa": {"resources": {"cpus": 2}}},
}
# The field the validator must name and the invalid mutation_qa object.
INVALID: list[tuple[str, object]] = [
    ("mutation_qa", []),
    ("extra", {"extra": 1}),
    ("network", {"network": {"hosts": ["pypi.org"]}}),
    ("worker_image", {"worker_image": ""}),
    ("worker_image", {"worker_image": "-v"}),
    ("worker_image", {"worker_image": "image name"}),
    ("worker_image", {"worker_image": 1}),
    ("resources", {"resources": 2}),
    ("resources", {"resources": {"gpus": 1}}),
    ("resources.cpus", {"resources": {"cpus": 0}}),
    ("resources.cpus", {"resources": {"cpus": True}}),
    ("resources.cpus", {"resources": {"cpus": "2"}}),
    ("resources.memory_mb", {"resources": {"memory_mb": 0}}),
    ("resources.memory_mb", {"resources": {"memory_mb": 512.5}}),
    ("offline", {"offline": False}),
    ("offline", {"offline": 1}),
    ("caches", {"caches": CACHE}),
    ("caches", {"caches": ["~/.nuget"]}),
    ("caches", {"caches": [{"path": "/c"}]}),
    ("caches", {"caches": [{"access": "read"}]}),
    ("caches", {"caches": [{**CACHE, "path": " "}]}),
    ("caches", {"caches": [{**CACHE, "access": "Read"}]}),
    ("caches", {"caches": [{**CACHE, "resource": "checkout"}]}),
    ("caches", {"caches": [{**CACHE, "variable": "A=b"}]}),
    ("lease_seconds", {"lease_seconds": 0}),
    ("lease_seconds", {"lease_seconds": True}),
    ("max_infrastructure_retries", {"max_infrastructure_retries": -1}),
    ("max_infrastructure_retries", {"max_infrastructure_retries": 1.5}),
]


def _config(operations: object) -> JsonObject:
    example = cast(JsonObject, json.loads(EXAMPLE.read_text(encoding="utf-8")))
    return {**example, "operations": operations}


def _validator(operations: object) -> list[str]:
    return contract.configuration_problems(_config(operations), ROLES)


def _schema(repo: Path, operations: object) -> list[str]:
    return schema_problems(repo, "orchestration.json", _config(operations))


@pytest.mark.parametrize("case", sorted(VALID))
def test_a_valid_section_has_no_problems(tmp_path: Path, case: str) -> None:
    assert _validator(VALID[case]) == []
    assert _schema(tmp_path, VALID[case]) == []


def test_the_section_is_optional_and_absent_from_the_example() -> None:
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    assert "operations" not in example
    assert contract.configuration_problems(example, ROLES) == []


@pytest.mark.parametrize(("field", "value"), INVALID)
def test_an_invalid_section_is_refused(
    tmp_path: Path, field: str, value: object
) -> None:
    problems = _validator({"mutation_qa": value})

    assert problems
    assert all("orchestration operations.mutation_qa" in item for item in problems)
    assert any(field in item for item in problems)
    assert _schema(tmp_path, {"mutation_qa": value}) != []


@pytest.mark.parametrize("operations", [[], "mutation_qa", {"qa": {}}])
def test_only_the_mutation_qa_operation_is_known(
    tmp_path: Path, operations: object
) -> None:
    assert any("orchestration operations" in item for item in _validator(operations))
    assert _schema(tmp_path, operations) != []


@pytest.mark.parametrize(
    "caches",
    [
        [{**CACHE, "variable": "HOME"}],
        [{**CACHE, "variable": "A"}, {"path": "/c", "access": "read", "variable": "A"}],
    ],
)
def test_a_cache_variable_is_unique_and_not_set_by_the_runtime(
    caches: list[JsonObject],
) -> None:
    problems = _validator({"mutation_qa": {"caches": caches}})

    assert len(problems) == 1
    assert "orchestration operations.mutation_qa.caches" in problems[0]
    assert "access_policy" not in problems[0]


def test_the_schema_declares_the_documented_defaults() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    fields = schema["properties"]["operations"]["properties"]["mutation_qa"]["properties"]

    assert {name: node["default"] for name, node in fields.items() if "default" in node} == {
        "offline": True,
        "caches": [],
        "lease_seconds": 1800,
        "max_infrastructure_retries": 2,
    }
