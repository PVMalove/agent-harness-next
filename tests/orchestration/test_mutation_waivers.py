"""Waiver lifecycle: a waiver binds to `symbol_body_sha256` and keeps the original survived (R6)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.orchestration.mutation import (
    ExecutionLimits,
    ExecutionResult,
    MutantCandidate,
    MutantResult,
    MutationError,
    MutationPolicy,
    adapter_for,
    run_mutation,
)
from harness.orchestration.mutation.engine import MutationRun
from harness.orchestration.mutation.python_ast import PythonAstAdapter
from harness.repo_map.change_impact import ChangedPath
from tests.orchestration.test_mutation_python_ast import CHANGED, CORE, write_fixture_project

POLICY = MutationPolicy(mode="advisory", categories=("comparison-boundary",))
WAIVERS = ".harness/mutation-waivers.json"


class SurvivingAdapter(PythonAstAdapter):
    """The real mutants and body hashes without a test run: every mutant survives.

    A waiver depends on the outcome, not on how the tests gave it, so no process starts here and
    the speed of the machine changes nothing.
    """

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        return ExecutionResult(
            tuple(MutantResult(item.fingerprint, "survived", ("t::a",)) for item in mutants), ()
        )


def _run(root: Path, changed: tuple[ChangedPath, ...] = CHANGED) -> MutationRun:
    return run_mutation(root, changed, POLICY, adapter=SurvivingAdapter())


def _write_waiver(root: Path, fingerprint: str, body_sha256: str) -> None:
    path = root / WAIVERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "mutation-waivers.v1",
                "waivers": [
                    {
                        "mutant_fingerprint": fingerprint,
                        "symbol_body_sha256": body_sha256,
                        "rationale": "the boundary is unreachable for valid limits",
                        "approved_by": "reviewer",
                        "approved_at": "2026-12-28",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def test_a_matching_waiver_marks_the_survivor_equivalent_until_the_body_changes(
    tmp_path: Path,
) -> None:
    write_fixture_project(tmp_path)
    survivor = _run(tmp_path).report.mutants[0]
    assert survivor.outcome == "survived"
    adapter = adapter_for("python-ast")
    body = adapter.symbol_body_sha256(tmp_path, "pkg/core.py", "within")
    assert body is not None
    _write_waiver(tmp_path, survivor.mutant_fingerprint, body)

    waived = _run(tmp_path).report

    assert waived.mutants[0].outcome == "equivalent"
    assert waived.mutants[0].original_outcome == "survived"
    assert waived.mutants[0].waiver is not None
    assert waived.mutants[0].waiver.approved_by == "reviewer"
    assert waived.waivers_applied == (survivor.mutant_fingerprint,)
    assert waived.result == "not_run"

    edited = CORE.replace("# A boundary the tests must pin down.", "# Edited body.")
    (tmp_path / "pkg" / "core.py").write_text(edited, encoding="utf-8")

    stale = _run(tmp_path).report

    assert stale.mutants[0].mutant_fingerprint == survivor.mutant_fingerprint
    assert stale.mutants[0].outcome == "survived"
    assert stale.mutants[0].original_outcome is None
    assert stale.waivers_stale == (survivor.mutant_fingerprint,)
    assert stale.waivers_applied == ()


PROPERTY = """\
class C:
    def __init__(self):
        self._x = 0

    @property
    def x(self):
        return self._x

    @x.setter
    def x(self, value):
        # Store only small values.
        if value <= 10:
            self._x = value
"""


def test_an_edit_of_either_same_named_definition_makes_the_waiver_stale(tmp_path: Path) -> None:
    write_fixture_project(tmp_path, core=PROPERTY)
    adapter = adapter_for("python-ast")
    survivor = _run(tmp_path).report.mutants[0]
    assert (survivor.symbol, survivor.outcome) == ("C.x", "survived")
    body = adapter.symbol_body_sha256(tmp_path, "pkg/core.py", "C.x")
    assert body is not None
    _write_waiver(tmp_path, survivor.mutant_fingerprint, body)
    assert _run(tmp_path).report.mutants[0].outcome == "equivalent"

    getter_edit = PROPERTY.replace("return self._x", "return (self._x)")
    (tmp_path / "pkg" / "core.py").write_text(getter_edit, encoding="utf-8")
    assert adapter.symbol_body_sha256(tmp_path, "pkg/core.py", "C.x") != body

    setter_edit = PROPERTY.replace("# Store only small values.", "# Edited setter.")
    (tmp_path / "pkg" / "core.py").write_text(setter_edit, encoding="utf-8")
    assert adapter.symbol_body_sha256(tmp_path, "pkg/core.py", "C.x") != body

    stale = _run(tmp_path).report

    assert stale.mutants[0].mutant_fingerprint == survivor.mutant_fingerprint
    assert stale.mutants[0].outcome == "survived"
    assert stale.waivers_stale == (survivor.mutant_fingerprint,)


def test_a_corrupt_waiver_file_fails_closed(tmp_path: Path) -> None:
    write_fixture_project(tmp_path)
    path = tmp_path / WAIVERS
    path.parent.mkdir(parents=True)
    path.write_text('{"schema": "mutation-waivers.v1", "waivers": [{"x": 1}]}', encoding="utf-8")

    with pytest.raises(MutationError):
        _run(tmp_path)
