"""The external Python mutation tools through the registry and `run_mutation` (ADR 0054, section 2).

The real tools of the `dev` group generate the mutants; only the broken installations are stand-ins,
placed before the real packages by `PYTHONPATH`.
"""

from __future__ import annotations

import platform
import sys
import venv
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.orchestration.mutation import (
    AdapterRuntime,
    MutantCandidate,
    MutationPolicy,
    MutationToolError,
    adapter_for,
    parse,
    run_mutation,
)
from harness.orchestration.mutation import registry
from harness.orchestration.mutation.python_ast import apply_mutant
from tests.orchestration.test_mutation_python_ast import CHANGED, write_fixture_project

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="mutmut is refused on Windows")
TOOLS = ["cosmic-ray", pytest.param("mutmut", marks=POSIX_ONLY)]
IMAGE_DIGEST = "a" * 64
LT_TO_LTE = {
    "cosmic-ray": "core/ReplaceComparisonOperator_Lt_LtE",
    "mutmut": "LessThan-to-LessThanEqual",
}
TRUE_TO_FALSE = {"cosmic-ray": "core/ReplaceTrueWithFalse", "mutmut": "True-to-False"}
FALSE_TO_TRUE = {"cosmic-ray": "core/ReplaceFalseWithTrue", "mutmut": "False-to-True"}
AND_TO_OR = {"cosmic-ray": "core/ReplaceAndWithOr", "mutmut": "And-to-Or"}


def _runtime(tmp_path: Path, python: Path = Path(sys.executable)) -> AdapterRuntime:
    return AdapterRuntime(python, tmp_path / "scratch")


def _discover(tool: str, tmp_path: Path, source: bytes) -> list[MutantCandidate]:
    workspace = tmp_path / "checkout"
    workspace.mkdir()
    (workspace / "core.py").write_bytes(source)
    return adapter_for(tool, _runtime(tmp_path)).discover(workspace, ["core.py"])


@pytest.mark.parametrize("tool", TOOLS)
def test_an_external_tool_gives_the_report_of_the_common_contract(
    tmp_path: Path, tool: str
) -> None:
    checkout = tmp_path / "checkout"
    write_fixture_project(checkout)
    core = checkout / "pkg/core.py"
    core.write_text(core.read_text(encoding="utf-8").replace("x <= limit", "not limit < x"))
    before = {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()}

    run = run_mutation(
        checkout,
        CHANGED,
        MutationPolicy(mode="advisory"),
        adapter=adapter_for(tool, _runtime(tmp_path)),
        image_digest=IMAGE_DIGEST,
    )

    report = parse(run.report_text)
    assert (report.tool, report.tool_version) == (tool, version(tool))
    assert (report.runtime_name, report.runtime_version) == ("python", platform.python_version())
    assert report.image_digest == IMAGE_DIGEST
    assert (report.scope_files, report.completeness) == (("pkg/core.py",), "complete")
    by_operator = {item.operator_id: item for item in report.mutants}
    boundary = by_operator[LT_TO_LTE[tool]]
    assert (boundary.outcome, boundary.symbol, boundary.line) == ("killed", "within", 3)
    assert boundary.diff == "not limit < x\n=>\nnot limit <= x"
    assert "tests/test_core.py::test_edge" in boundary.candidate_tests
    assert by_operator[FALSE_TO_TRUE[tool]].outcome == "no_coverage"
    assert {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("tool", TOOLS)
def test_an_external_tool_works_without_a_runtime(tmp_path: Path, tool: str) -> None:
    write_fixture_project(tmp_path)

    report = run_mutation(
        tmp_path,
        CHANGED,
        MutationPolicy(mode="advisory", categories=("return-value",)),
        adapter=adapter_for(tool),
    ).report

    outcomes = {item.operator_id: item.outcome for item in report.mutants}
    assert outcomes == {TRUE_TO_FALSE[tool]: "killed", FALSE_TO_TRUE[tool]: "no_coverage"}


NORMALIZED = '''\
"""Модуль с не-ASCII текстом."""
FLAG = True


class Shop:
    size = 1 if FLAG else 2

    @decorate(True)
    def decorated(self): pass

    def ready(self, stock, price):
        label = "цена"; return price < 5 and label

    def open(self, stock):
        if (
            stock.ready  # комментарий (со скобкой
            and stock.count < 3
        ):
            return dict(found=True)
        return False


def nested():
    def inner(a, b): return a < b
    return inner
'''


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("bom", ["", "﻿"])
@pytest.mark.parametrize("tool", TOOLS)
def test_a_mutant_covers_the_whole_expression_of_its_statement(
    tmp_path: Path, tool: str, newline: str, bom: str
) -> None:
    source = (bom + NORMALIZED.replace("\n", newline)).encode("utf-8")

    found = _discover(tool, tmp_path, source)

    def of(operator: str, symbol: str) -> MutantCandidate:
        (match,) = [item for item in found if (item.operator_id, item.symbol) == (operator, symbol)]
        return match

    condition = of(AND_TO_OR[tool], "Shop.open")
    assert (condition.line, condition.end_line, condition.category) == (15, 18, "boolean-guard")
    assert condition.replacement.startswith("(") and condition.replacement.endswith(")")
    assert of(AND_TO_OR[tool], "Shop.ready").replacement == "price < 5 or label"
    assert of(TRUE_TO_FALSE[tool], "Shop.open").normalized_diff == (
        "dict(found=True)\n=>\ndict(found=False)"
    )
    assert of(LT_TO_LTE[tool], "nested.inner").replacement == "a <= b"
    # Neither the module constant nor the decorator argument is a returned value.
    assert [item.symbol for item in found if item.operator_id == TRUE_TO_FALSE[tool]] == [
        "Shop.open"
    ]
    for item in found:
        original, _, mutated = item.normalized_diff.partition("\n=>\n")
        assert mutated == item.replacement
        assert apply_mutant(source, replace(item, replacement=original)) == source
        assert apply_mutant(source, item) != source
        compile(apply_mutant(source, item), "core.py", "exec")


def test_cosmic_ray_replaces_the_exception_of_a_handler(tmp_path: Path) -> None:
    source = b"try:\n    run()\nexcept (OSError, ValueError) as error:\n    pass\n"

    found = _discover("cosmic-ray", tmp_path, source)

    assert [(item.category, item.line, item.replacement) for item in found] == [
        ("error-handling", 3, "(CosmicRayTestingException, ValueError)"),
        ("error-handling", 3, "(OSError, CosmicRayTestingException)"),
    ]


def test_cosmic_ray_replaces_a_dotted_exception_in_a_tuple(tmp_path: Path) -> None:
    """Versions before 8.8 fail on this handler, so they are outside the supported range."""
    source = b"try:\n    run()\nexcept (OSError, a.TimeoutExpired):\n    pass\n"

    found = _discover("cosmic-ray", tmp_path, source)

    assert [item.replacement for item in found] == [
        "(CosmicRayTestingException, a.TimeoutExpired)",
        "(OSError, CosmicRayTestingException)",
    ]


@POSIX_ONLY
def test_mutmut_mutates_functions_only_and_names_its_operators(tmp_path: Path) -> None:
    source = b"""\
LIMIT = 1 if ready else 2


class Shop:
    open = 1 if ready else 2

    def price(self, x):
        y = copy.deepcopy(x) + 1
        if not x:
            return 1.5
        return (1 if y in x else -2)
"""

    found = _discover("mutmut", tmp_path, source)

    assert [(item.operator_id, item.category, item.replacement) for item in found] == [
        ("Not-removed", "boolean-guard", "x"),
        ("Float", "return-value", "2.5"),
        ("IfExp", "boolean-guard", "(1 if (y in x) and False else -2)"),
        ("IfExp", "boolean-guard", "(1 if (y in x) or True else -2)"),
        ("Integer", "return-value", "(2 if y in x else -2)"),
        ("Integer", "return-value", "(1 if y in x else -3)"),
    ]
    assert {item.symbol for item in found} == {"Shop.price"}


def test_mutmut_is_refused_on_windows_when_it_is_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "sys", SimpleNamespace(platform="win32"))

    with pytest.raises(MutationToolError, match="os.fork") as caught:
        adapter_for("mutmut")
    assert "Windows" in caught.value.message and "3.9.0" in caught.value.message
    assert all(name in caught.value.remedy for name in ("python-ast", "cosmic-ray", "WSL"))


@pytest.mark.parametrize("tool", TOOLS)
def test_a_file_that_does_not_parse_yields_no_mutant(tmp_path: Path, tool: str) -> None:
    assert _discover(tool, tmp_path, b"def broken(:\n") == []


@pytest.mark.parametrize("tool", TOOLS)
def test_a_file_outside_utf_8_is_refused_instead_of_dropped(tmp_path: Path, tool: str) -> None:
    source = "# coding: latin-1\ndef f(x):\n    return x < 1  # \xe9\n".encode("latin-1")

    with pytest.raises(MutationToolError, match="core.py") as caught:
        _discover(tool, tmp_path, source)
    assert "exclude_paths" in caught.value.remedy


def _shadow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tool: str, found: str, code: str | None = None
) -> None:
    """Put a stand-in distribution of the tool, and its package when `code` is given, first on the
    import path of the project interpreter."""
    package = tool.replace("-", "_")
    site = tmp_path / "site"
    metadata = site / f"{package}-{found}.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {tool}\nVersion: {found}\n", encoding="utf-8"
    )
    if code is not None:
        (site / package).mkdir()
        (site / package / "__init__.py").write_text(code, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))


@pytest.mark.parametrize(
    ("tool", "found", "supported"),
    [
        ("cosmic-ray", "8.8", True),
        ("cosmic-ray", "8.10.0", True),
        ("cosmic-ray", "8.7.0", False),
        ("cosmic-ray", "9.0.0", False),
        pytest.param("mutmut", "3.8.0", True, marks=POSIX_ONLY),
        pytest.param("mutmut", "3.10.0", True, marks=POSIX_ONLY),
        pytest.param("mutmut", "3.7.0", False, marks=POSIX_ONLY),
        pytest.param("mutmut", "2.5.1", False, marks=POSIX_ONLY),
        pytest.param("mutmut", "4.0.0", False, marks=POSIX_ONLY),
    ],
)
def test_only_a_version_inside_the_supported_range_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, found: str, supported: bool
) -> None:
    _shadow(monkeypatch, tmp_path, tool, found)
    adapter = adapter_for(tool, _runtime(tmp_path))

    if supported:
        assert adapter.identity().tool_version == found
        return
    with pytest.raises(MutationToolError, match=found) as caught:
        adapter.identity()
    assert ">=" in caught.value.message and "<" in caught.value.message
    assert tool in caught.value.remedy


@pytest.mark.parametrize("tool", TOOLS)
def test_output_of_the_project_start_up_code_does_not_hide_the_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text("print('hello')\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))

    assert adapter_for(tool, _runtime(tmp_path)).identity().tool_version == version(tool)


@pytest.mark.parametrize("tool", TOOLS)
def test_an_unreadable_version_answer_is_a_tool_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        "import atexit\natexit.register(print, 'bye')\n", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(site))

    with pytest.raises(MutationToolError, match="unreadable version answer"):
        adapter_for(tool, _runtime(tmp_path)).identity()


@pytest.mark.parametrize("tool", TOOLS)
def test_a_missing_tool_names_the_remedy(tmp_path: Path, tool: str) -> None:
    venv.create(tmp_path / "venv", with_pip=False, symlinks=sys.platform != "win32")
    scripts = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    adapter = adapter_for(tool, _runtime(tmp_path, tmp_path / "venv" / scripts))

    with pytest.raises(MutationToolError, match="not installed") as caught:
        adapter.identity()
    assert tool in caught.value.message
    assert "project" in caught.value.remedy


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    ("code", "message"),
    [("raise RuntimeError('driver boom')\n", "driver boom"), ("import os\nos._exit(0)\n", "answer")],
)
def test_a_broken_tool_stops_the_run_instead_of_losing_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, code: str, message: str
) -> None:
    _shadow(monkeypatch, tmp_path, tool, version(tool), code)

    with pytest.raises(MutationToolError, match=message):
        _discover(tool, tmp_path, b"def f(x):\n    return x < 1\n")
