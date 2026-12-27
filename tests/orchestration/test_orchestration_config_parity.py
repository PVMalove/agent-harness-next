"""Shared Python/Rust golden parity vectors for ``autopilot_policy`` and ``logging``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from harness.json_types import JsonObject
from harness.orchestration.contract import configuration_problems
from harness.orchestration.core.config import (
    _approval_policy,
    _autopilot_policy,
    _logging_config,
    resolve_log_level,
)
from harness.orchestration.core.utils import CoordinatorError

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = (
    ROOT
    / "native/harness-runtime/crates/state/tests/fixtures/orchestration_config_parity.json"
)
ROLES = ROOT / "harness/orchestration/roles"


def _vectors() -> list[JsonObject]:
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return cast(list[JsonObject], document["vectors"])


@pytest.mark.parametrize("vector", _vectors(), ids=lambda item: str(item["name"]))
def test_python_matches_shared_orchestration_config_parity_vectors(
    vector: JsonObject,
) -> None:
    config = cast(JsonObject, vector["config"])
    expect_valid = bool(vector["expect_valid"])
    problems = configuration_problems(config, ROLES)

    if expect_valid:
        assert not problems, (vector["name"], problems)
        _approval_policy(config)
        autopilot = _autopilot_policy(config)
        logging_cfg = _logging_config(config)
        if "expected_autopilot_policy" in vector:
            assert autopilot == vector["expected_autopilot_policy"]
        if "expected_logging" in vector:
            assert logging_cfg == vector["expected_logging"]
        for check in cast(list[JsonObject], vector.get("resolve_levels", [])):
            ctx = str(check["source_context"])
            assert resolve_log_level(config, ctx) == check["expected"], ctx
    else:
        assert problems, (vector["name"], "expected contract error")
        needle = str(vector.get("error_contains", ""))
        if needle:
            assert any(needle in problem for problem in problems), (
                vector["name"],
                needle,
                problems,
            )
        if "autopilot_policy" in config:
            with pytest.raises(CoordinatorError) as exc_info:
                _autopilot_policy(config)
            if needle:
                assert needle in exc_info.value.message
        elif "logging" in config:
            with pytest.raises(CoordinatorError) as exc_info:
                _logging_config(config)
            if needle:
                assert needle in exc_info.value.message
