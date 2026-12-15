"""Тесты необязательного поля ci_required_checks в .harness/project.json (issue #535)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.health import project_files
from tests.health._helpers import (
    PROJECT_SCHEMA_PATH as _SCHEMA,
    validate_project_with as _problems,
)


@pytest.mark.parametrize("value", [[], ["lint"], ["lint", "tests (3.12)"]])
def test_valid_ci_required_checks(tmp_path: Path, value: list[str]) -> None:
    assert _problems(tmp_path, {"ci_required_checks": value}) == []


def test_field_is_optional(tmp_path: Path) -> None:
    assert _problems(tmp_path, {}) == []


@pytest.mark.parametrize(
    "value",
    ["lint", None, {"a": 1}, [""], ["  "], [1], ["lint", "lint"], [["lint"]]],
)
def test_invalid_ci_required_checks(tmp_path: Path, value: object) -> None:
    problems = _problems(tmp_path, {"ci_required_checks": value})
    assert any("ci_required_checks" in item for item in problems)


def test_schema_matches_validator() -> None:
    schema = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    field = schema["properties"]["ci_required_checks"]
    assert field["type"] == "array"
    assert field["uniqueItems"] is True
    assert field["items"] == {"type": "string", "minLength": 1}
    assert "ci_required_checks" in project_files.PROJECT_JSON_ALLOWED_FIELDS
