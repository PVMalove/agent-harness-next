"""The built-in `python-ast` mutation adapter through the registry and `run_mutation` (ADR 0054)."""

from __future__ import annotations

import ast
import platform
import re
import shlex
import stat
import sys
from pathlib import Path

import pytest

import harness.orchestration.mutation as mutation_package
from harness.orchestration.mutation import (
    AdapterRuntime,
    MutationBaselineError,
    MutationError,
    MutationPolicy,
    MutationToolError,
    adapter_for,
    parse,
    register_adapter,
    run_mutation,
)
from harness.orchestration.mutation.python_ast import TOOL_VERSION
from harness.repo_map.change_impact import ChangedPath

# Every mutant starts its own pytest. The default limit of 5 seconds is too short for a busy CI
# runner: the mutant gets `timeout` instead of its real outcome.
UNHURRIED = {"per_mutant_timeout_min_seconds": 120, "per_mutant_timeout_cap_seconds": 120}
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
        _advisory(),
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
        _advisory(categories=("comparison-boundary",)),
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
        adapter_for("absent")
    assert "python-ast" in unknown.value.remedy
    with pytest.raises(MutationError):
        register_adapter("python-ast", lambda _: adapter_for("python-ast"))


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


def _advisory(**overrides: object) -> MutationPolicy:
    return MutationPolicy(mode="advisory", **{**UNHURRIED, **overrides})  # type: ignore[arg-type]


def _runtime(tmp_path: Path, python: Path = Path(sys.executable)) -> AdapterRuntime:
    return AdapterRuntime(python, tmp_path / "scratch")


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stand-in is a shell script")
def test_a_disposable_checkout_an_interpreter_imports_by_path_is_mutated_in_place(
    tmp_path: Path,
) -> None:
    """An editable install imports `src/` of the checkout, so a mutated copy would stay unseen."""
    checkout = tmp_path / "checkout"
    write_fixture_project(checkout)
    (checkout / "src").mkdir()
    (checkout / "pkg").rename(checkout / "src/pkg")
    python = tmp_path / "python"
    python.write_text(
        f"#!/bin/sh\nPYTHONPATH={shlex.quote(str(checkout / 'src'))} "
        f'exec {shlex.quote(sys.executable)} "$@"\n',
        encoding="utf-8",
    )
    python.chmod(python.stat().st_mode | stat.S_IXUSR)
    before = {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()}

    run = run_mutation(
        checkout,
        (ChangedPath("modified", "src/pkg/core.py"),),
        _advisory(categories=("comparison-boundary",)),
        adapter=adapter_for("python-ast", _runtime(tmp_path, python)),
        tests=("tests/test_core.py",),
    )

    assert [item.outcome for item in run.report.mutants] == ["killed"]
    assert run.report.runtime_version == platform.python_version()
    after = {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()}
    assert after == before


def test_every_baseline_run_must_pass_before_the_first_mutant(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    marker = tmp_path / "runs"
    write_fixture_project(
        checkout,
        tests=TESTS
        + f"""

def test_passes_only_once():
    with open({str(marker)!r}, "a+") as handle:
        handle.write("x")
        handle.seek(0)
        assert handle.read() == "x"
""",
    )

    with pytest.raises(MutationBaselineError, match="exit code 1"):
        run_mutation(
            checkout,
            CHANGED,
            _advisory(baseline_runs=2),
            adapter=adapter_for("python-ast", _runtime(tmp_path)),
        )
    assert marker.read_text(encoding="utf-8") == "xx"


def test_a_baseline_beyond_the_stage_timeout_leaves_every_mutant_unexecuted(
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "checkout"
    write_fixture_project(checkout, tests=TESTS + "\nimport time\ntime.sleep(60)\n")
    cache = tmp_path / "cache"

    report = run_mutation(
        checkout,
        CHANGED,
        _advisory(stage_timeout_seconds=3),
        adapter=adapter_for("python-ast", _runtime(tmp_path)),
        cache_dir=cache,
    ).report

    assert report.completeness == "partial"
    assert report.mutants == ()
    assert len(report.not_executed) == sum(item.selected for item in report.categories) > 0
    assert not cache.exists()


@pytest.mark.parametrize(
    ("setup_cfg", "tests"),
    [("", ("tests/absent.py",)), ("[tool:pytest]\naddopts = --no-such-option\n", ())],
)
def test_a_usage_error_of_pytest_is_a_tool_failure(
    tmp_path: Path, setup_cfg: str, tests: tuple[str, ...]
) -> None:
    write_fixture_project(tmp_path / "checkout")
    (tmp_path / "checkout/setup.cfg").write_text(setup_cfg, encoding="utf-8")

    with pytest.raises(MutationToolError, match="exit code 4"):
        run_mutation(
            tmp_path / "checkout",
            CHANGED,
            _advisory(),
            adapter=adapter_for("python-ast", _runtime(tmp_path)),
            tests=tests,
        )


def test_a_missing_test_module_of_the_interpreter_is_a_tool_failure(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    write_fixture_project(checkout)
    # The workspace is the first import path of `python -c`, so this shadows the real module.
    (checkout / "pytest_cov.py").write_text("raise ImportError('absent')\n", encoding="utf-8")

    with pytest.raises(MutationToolError, match="absent"):
        run_mutation(
            checkout,
            CHANGED,
            _advisory(),
            adapter=adapter_for("python-ast", _runtime(tmp_path)),
        )


def test_an_unusable_interpreter_is_a_tool_failure(tmp_path: Path) -> None:
    write_fixture_project(tmp_path / "checkout")

    with pytest.raises(MutationToolError):
        run_mutation(
            tmp_path / "checkout",
            CHANGED,
            _advisory(),
            adapter=adapter_for("python-ast", _runtime(tmp_path, tmp_path / "absent")),
        )


def test_no_collected_test_means_no_coverage(tmp_path: Path) -> None:
    write_fixture_project(tmp_path / "checkout", tests="")

    report = run_mutation(
        tmp_path / "checkout",
        CHANGED,
        _advisory(),
        adapter=adapter_for("python-ast", _runtime(tmp_path)),
    ).report

    assert {item.outcome for item in report.mutants} == {"no_coverage"}
    assert report.result == "fail"


def test_a_coverage_threshold_of_the_project_never_fails_the_baseline(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    write_fixture_project(checkout)
    (checkout / "pkg/unused.py").write_text("VALUE = 1\n" * 50, encoding="utf-8")
    (checkout / ".coveragerc").write_text("[report]\nfail_under = 99\n", encoding="utf-8")

    report = run_mutation(
        checkout,
        CHANGED,
        _advisory(categories=("comparison-boundary",)),
        adapter=adapter_for("python-ast", _runtime(tmp_path)),
    ).report

    assert [item.outcome for item in report.mutants] == ["killed"]
