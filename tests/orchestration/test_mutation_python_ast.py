"""The built-in `python-ast` mutation adapter through the registry and `run_mutation` (ADR 0054)."""

from __future__ import annotations

import ast
import platform
import re
from pathlib import Path

import pytest

import harness.orchestration.mutation as mutation_package
from harness.orchestration.mutation import (
    MutationError,
    MutationPolicy,
    adapter_for,
    parse,
    register_adapter,
    run_mutation,
)
from harness.orchestration.mutation.python_ast import TOOL_VERSION
from harness.repo_map.change_impact import ChangedPath

CORE = """\
def within(x, limit):
    # A boundary the tests must pin down.
    if x <= limit:
        return True
    return False
"""
TESTS = """\
from pkg.core import within


def test_edge():
    assert within(3, 3) is True


def test_inside():
    assert within(1, 3) is True
"""


def write_fixture_project(root: Path, core: str = CORE, tests: str = TESTS) -> None:
    """A minimal project: one module with a `<=` branch and two tests."""
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "core.py").write_text(core, encoding="utf-8")
    (root / "tests" / "test_core.py").write_text(tests, encoding="utf-8")


CHANGED = (
    ChangedPath("modified", "pkg/core.py"),
    ChangedPath("modified", "tests/test_core.py"),
)


def test_the_python_ast_adapter_reports_a_killed_boundary_mutant(tmp_path: Path) -> None:
    write_fixture_project(tmp_path)
    before = (tmp_path / "pkg" / "core.py").read_bytes()

    run = run_mutation(
        tmp_path,
        CHANGED,
        MutationPolicy(mode="advisory"),
        adapter=adapter_for("python-ast"),
    )

    report = parse(run.report_text)
    assert report.tool == "python-ast"
    assert report.tool_version == TOOL_VERSION
    assert report.runtime_name == "python"
    assert report.runtime_version == platform.python_version()
    assert report.image_digest is None
    assert report.scope_files == ("pkg/core.py",)
    assert report.scope_excluded == (("tests/test_core.py", "test"),)
    by_operator = {item.operator_id: item for item in report.mutants}
    boundary = by_operator["lte-to-lt"]
    assert boundary.outcome == "killed"
    assert "tests/test_core.py::test_edge" in boundary.candidate_tests
    assert boundary.symbol == "within"
    assert (boundary.file, boundary.line) == ("pkg/core.py", 3)
    assert by_operator["false-to-true"].outcome == "no_coverage"
    assert all(re.fullmatch(r"[0-9a-f]{64}", item.mutant_fingerprint) for item in report.mutants)
    assert (tmp_path / "pkg" / "core.py").read_bytes() == before


PIPE_PARAM_TESTS = """\
import pytest

from pkg.core import within


@pytest.mark.parametrize("label", ["a|b"])
def test_edge(label):
    assert within(3, 3) is True
"""


def test_a_parametrized_test_id_with_a_pipe_stays_a_whole_candidate_test(tmp_path: Path) -> None:
    write_fixture_project(tmp_path, tests=PIPE_PARAM_TESTS)

    run = run_mutation(
        tmp_path,
        CHANGED,
        MutationPolicy(mode="advisory", categories=("comparison-boundary",)),
        adapter=adapter_for("python-ast"),
    )

    (boundary,) = parse(run.report_text).mutants
    assert boundary.candidate_tests == ("tests/test_core.py::test_edge[a|b]",)
    assert boundary.outcome == "killed"


HANDLERS = """\
def parse_int(text):
    try:
        return int(text)
    except ValueError:
        raise


def parse_or_none(text):
    try:
        return int(text)
    except ValueError:
        return None
"""


def test_a_handler_that_only_reraises_yields_no_reraise_mutant(tmp_path: Path) -> None:
    write_fixture_project(tmp_path, core=HANDLERS)

    candidates = adapter_for("python-ast").discover(tmp_path, ["pkg/core.py"])

    reraise = [item.symbol for item in candidates if item.operator_id == "handler-to-reraise"]
    assert reraise == ["parse_or_none"]


def test_the_registry_gives_new_instances_and_refuses_unknown_and_repeated_names() -> None:
    assert adapter_for("python-ast") is not adapter_for("python-ast")
    with pytest.raises(MutationError) as unknown:
        adapter_for("mutmut")
    assert "python-ast" in unknown.value.remedy
    with pytest.raises(MutationError):
        register_adapter("python-ast", lambda: adapter_for("python-ast"))


def test_mode_off_without_a_diagnostic_run_refuses_to_mutate(tmp_path: Path) -> None:
    write_fixture_project(tmp_path)

    with pytest.raises(MutationError):
        run_mutation(tmp_path, CHANGED, MutationPolicy(), adapter=adapter_for("python-ast"))


def test_the_package_never_imports_coverage_or_pytest() -> None:
    forbidden = {"coverage", "pytest", "pytest_cov"}
    package = Path(mutation_package.__file__).parent
    imported: set[str] = set()
    for module in sorted(package.glob("*.py")):
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imported.add(node.module.split(".")[0])

    assert not imported & forbidden
