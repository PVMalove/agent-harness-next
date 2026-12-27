"""Draft-07 ``items`` forms in the console schema checker (issue #767)."""

from __future__ import annotations

import json

import pytest

from harness.configuration_schema import PACKAGE, value_problems

TUPLE = {
    "type": "array",
    "items": [{"type": "string"}],
    "additionalItems": {"type": "integer"},
}


@pytest.mark.parametrize(
    "value,expected",
    [
        ([], []),
        (["a", 1, 2], []),
        ([1], ["значение[0]: неверный тип поля"]),
        (["a", "b"], ["значение[1]: неверный тип поля"]),
    ],
)
def test_tuple_items_check_each_position_and_the_rest_by_additional_items(
    value: list[object], expected: list[str]
) -> None:
    problems = value_problems(value, TUPLE, TUPLE)

    assert problems == expected


def test_tuple_items_allow_any_extra_element_without_additional_items() -> None:
    node = {"items": [{"type": "string"}]}

    problems = value_problems(["a", {"x": 1}, None], node, node)

    assert problems == []


@pytest.mark.parametrize(
    "value,expected",
    [
        (["a"], []),
        (["a", "b"], ["значение[1]: поле запрещено схемой"]),
    ],
)
def test_tuple_items_with_false_additional_items_reject_an_extra_element(
    value: list[object], expected: list[str]
) -> None:
    node = {"items": [{"type": "string"}], "additionalItems": False}

    problems = value_problems(value, node, node)

    assert problems == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (["a", "b"], []),
        (["a", 1], ["значение[1]: неверный тип поля"]),
    ],
)
def test_object_items_check_every_element_and_ignore_additional_items(
    value: list[object], expected: list[str]
) -> None:
    node = {"items": {"type": "string"}, "additionalItems": False}

    problems = value_problems(value, node, node)

    assert problems == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        (["python3", "-m", "pytest", "{test_id}"], []),
        (["{test_id}", "pytest"], ["значение.command[0]: сочетание полей запрещено"]),
    ],
)
def test_project_test_runner_command_rejects_test_id_as_the_first_argument(
    command: list[str], expected: list[str]
) -> None:
    schema = json.loads((PACKAGE / "project" / "project.schema.json").read_text())
    node = schema["properties"]["test_runner"]

    problems = value_problems({"command": command}, node, schema)

    assert problems == expected


def test_max_items_rejects_lists_over_limit() -> None:
    node = {"type": "array", "maxItems": 2, "items": {"type": "string"}}

    assert value_problems(["a", "b"], node, node) == []
    assert value_problems(["a", "b", "c"], node, node) == [
        "значение: слишком много элементов списка"
    ]


def test_contains_requires_at_least_one_matching_element() -> None:
    node = {
        "type": "array",
        "items": {"type": "string"},
        "contains": {"const": "{test_id}"},
    }

    assert value_problems(["pytest", "{test_id}"], node, node) == []
    assert value_problems(["pytest", "-q"], node, node) == [
        "значение: список не содержит обязательного элемента"
    ]


def test_project_schema_enforces_pr_checklist_max_items_and_test_id_contains() -> None:
    schema = json.loads((PACKAGE / "project" / "project.schema.json").read_text())

    checklist_problems = value_problems(
        [f"item-{i}" for i in range(33)],
        schema["properties"]["pr_checklist"],
        schema,
    )
    assert checklist_problems == ["значение: слишком много элементов списка"]

    runner_problems = value_problems(
        {"command": ["python3", "-m", "pytest", "-q"]},
        schema["properties"]["test_runner"],
        schema,
    )
    assert any(
        "список не содержит обязательного элемента" in p for p in runner_problems
    )


def test_shipped_schemas_only_use_supported_validation_keywords() -> None:
    from harness.configuration_schema import SUPPORTED_SCHEMA_KEYWORDS

    metadata_keywords = {
        "$schema",
        "title",
        "description",
        "default",
        "definitions",
        "$defs",
    }
    allowed = SUPPORTED_SCHEMA_KEYWORDS | metadata_keywords

    def collect_keywords(node: object, *, in_map: bool = False) -> set[str]:
        found: set[str] = set()
        if isinstance(node, dict):
            if in_map:
                for val in node.values():
                    found.update(collect_keywords(val, in_map=False))
                return found
            for key, val in node.items():
                found.add(key)
                if key in {"default", "const", "enum"}:
                    continue
                found.update(
                    collect_keywords(
                        val,
                        in_map=key in {"properties", "$defs", "definitions"},
                    )
                )
        elif isinstance(node, list):
            for item in node:
                found.update(collect_keywords(item, in_map=False))
        return found

    for schema_path in (
        PACKAGE / "project" / "project.schema.json",
        PACKAGE / "orchestration" / "orchestration.schema.json",
    ):
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        used = collect_keywords(schema)
        # orchestration.schema.json has a non-schema default/example object inside properties;
        # walking `properties` values above skips property names already.
        unsupported = used - allowed
        assert (
            not unsupported
        ), f"{schema_path.name} uses unsupported keywords: {sorted(unsupported)}"
