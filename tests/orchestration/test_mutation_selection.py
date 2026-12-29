"""The adapter of a run follows the languages of the changed files (ADR 0054, section 2)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.orchestration.mutation import (
    AdapterIdentity,
    AdapterRuntime,
    ExecutionLimits,
    ExecutionResult,
    MutantCandidate,
    MutantResult,
    MutationError,
    MutationPolicy,
    adapter_for,
    parse,
    registry,
    run_mutation,
    select_adapter,
)
from harness.orchestration.mutation.python_ast import TOOL_VERSION
from harness.repo_map.change_impact import ChangedPath
from tests.orchestration.test_mutation_python_ast import write_fixture_project

DEFAULT_TOOLS = {"python": "python-ast", "csharp": "stryker-net"}
TOOLS = {"python": "python-ast", "csharp": "fake-csharp"}
CHANGED = (ChangedPath("modified", "pkg/core.py"), ChangedPath("modified", "src/Shop.cs"))


class FakeCsharp:
    """A second language: one mutant per file, killed after an optional pause."""

    name = "fake-csharp"
    suffixes: tuple[str, ...] = (".cs",)

    def __init__(self, runtime: AdapterRuntime | None = None, pause: float = 0) -> None:
        self.runtime, self.pause = runtime, pause
        self.budgets: list[int] = []

    def identity(self) -> AdapterIdentity:
        return AdapterIdentity(self.name, "7", "dotnet", "9.0.1")

    def operator_ids(self) -> tuple[str, ...]:
        return ("cs-equality",)

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        return [
            MutantCandidate(path, "Shop", 1, 0, 1, 1, "boolean-guard", "cs-equality", "y", "x\n=>\ny")
            for path in files
        ]

    def symbol_body_sha256(self, workspace: Path, path: str, symbol: str) -> str | None:
        return "c" * 64

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        self.budgets.append(limits.stage_timeout_seconds)
        time.sleep(self.pause)
        return ExecutionResult(tuple(MutantResult(item.fingerprint, "killed") for item in mutants), ())


@pytest.fixture
def csharp(monkeypatch: pytest.MonkeyPatch) -> list[FakeCsharp]:
    """The instances of the second language adapter, registered for one test."""
    made: list[FakeCsharp] = []

    def factory(runtime: AdapterRuntime | None) -> FakeCsharp:
        made.append(FakeCsharp(runtime))
        return made[-1]

    monkeypatch.setitem(registry._FACTORIES, "fake-csharp", factory)
    return made


def _project(root: Path) -> None:
    write_fixture_project(root)
    (root / "src").mkdir()
    (root / "src/Shop.cs").write_text("x", encoding="utf-8")


def test_each_file_goes_to_the_adapter_of_its_language(
    tmp_path: Path, csharp: list[FakeCsharp]
) -> None:
    _project(tmp_path)

    adapter = select_adapter(TOOLS, [item.path for item in CHANGED])
    report = parse(
        run_mutation(
            tmp_path, CHANGED, MutationPolicy(mode="advisory"), adapter=adapter
        ).report_text
    )

    assert (report.scope_files, report.scope_excluded) == (("pkg/core.py", "src/Shop.cs"), ())
    operators = {
        path: {item.operator_id for item in report.mutants if item.file == path}
        for path in report.scope_files
    }
    assert operators["src/Shop.cs"] == {"cs-equality"}
    assert "lte-to-lt" in operators["pkg/core.py"]
    assert (report.tool, report.tool_version) == (
        "python-ast+fake-csharp",
        f"{TOOL_VERSION}+7",
    )
    assert report.runtime_name == "python+dotnet"
    assert report.runtime_version.endswith("+9.0.1")
    assert adapter.symbol_body_sha256(tmp_path, "src/Shop.cs", "Shop") == "c" * 64
    assert adapter.symbol_body_sha256(tmp_path, "pkg/core.py", "within") != "c" * 64
    assert set(adapter.operator_ids()) == {"cs-equality", *adapter_for("python-ast").operator_ids()}


def test_a_csharp_file_without_a_registered_adapter_is_an_unsupported_language(
    tmp_path: Path,
) -> None:
    _project(tmp_path)

    adapter = select_adapter(DEFAULT_TOOLS, [item.path for item in CHANGED])
    report = run_mutation(
        tmp_path, CHANGED, MutationPolicy(mode="advisory"), adapter=adapter
    ).report

    assert report.tool == "python-ast"
    assert report.scope_files == ("pkg/core.py",)
    assert report.scope_excluded == (("src/Shop.cs", "unsupported-language"),)


def test_only_the_adapters_of_changed_languages_are_created(
    tmp_path: Path, csharp: list[FakeCsharp]
) -> None:
    runtime = AdapterRuntime(tmp_path / "python", tmp_path / "scratch")

    assert select_adapter(TOOLS, ["pkg/core.py"], runtime).name == "python-ast"
    assert select_adapter(TOOLS, [], runtime).name == "python-ast"
    assert select_adapter(TOOLS, ["README.md"], runtime).name == "python-ast"
    external = {**TOOLS, "python": "cosmic-ray"}
    assert select_adapter(external, ["README.md"], runtime).name == "python-ast"
    assert select_adapter(external, ["pkg/core.py"], runtime).name == "cosmic-ray"
    assert csharp == []
    assert select_adapter(TOOLS, ["src/Shop.cs"], runtime) is csharp[0]
    assert csharp[0].runtime is runtime


def test_an_unknown_tool_of_a_changed_language_is_refused() -> None:
    tools = {"python": "python-ast", "csharp": "absent"}

    with pytest.raises(MutationError, match="absent"):
        select_adapter(tools, ["src/Shop.cs"])
    with pytest.raises(MutationError, match="stryker-net"):
        select_adapter({"python": "stryker-net"}, ["pkg/core.py"])


@pytest.mark.parametrize(("pause", "budgets"), [(1.1, [2, 1]), (2.1, [2])])
def test_the_adapters_share_one_stage_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pause: float, budgets: list[int]
) -> None:
    given: list[FakeCsharp] = []

    class FakePython(FakeCsharp):
        name = "fake-python"
        suffixes = (".py",)

    def register(name: str, kind: type[FakeCsharp], pause: float) -> None:
        def factory(runtime: AdapterRuntime | None) -> FakeCsharp:
            given.append(kind(runtime, pause))
            return given[-1]

        monkeypatch.setitem(registry._FACTORIES, name, factory)

    register("fake-python", FakePython, pause)
    register("fake-csharp", FakeCsharp, 0)
    files = [item.path for item in CHANGED]
    adapter = select_adapter({"python": "fake-python", "csharp": "fake-csharp"}, files)
    python, sharp = adapter.discover(tmp_path, files)

    result = adapter.execute(tmp_path, [sharp, python], ExecutionLimits(2, 1, 1.0, 1), ())

    assert [budget for item in given for budget in item.budgets] == budgets
    executed = {item.fingerprint for item in result.results}
    if len(budgets) == 2:
        assert (executed, result.not_executed) == ({python.fingerprint, sharp.fingerprint}, ())
    else:
        assert (executed, result.not_executed) == ({python.fingerprint}, (sharp.fingerprint,))
