"""Unit and real .NET SDK tests for C# `--mutant-ref` support (issue #1690)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from harness.health import isolated_runner as runner
from harness.health import isolated_runner_csharp as cs
from harness.health import isolated_runner_mutant as mutants
from harness.orchestration.mutation import fingerprint as fp_mod
from harness.orchestration.mutation import registry as mut_registry
from harness.orchestration.mutation.model import MutantCandidate
from harness.storage import storage_path
from tests.health.test_isolated_runner import _sandbox_detail

ROOT = Path(__file__).resolve().parents[2]
FINGERPRINT = "0" * 64
STARTED = runner.Launch(started=True, exit_code=0)

CALC_CS = """\
namespace Demo;

public static class Calc
{
    public static bool IsAdult(int age)
    {
        if (age >= 18)
        {
            return true;
        }
        return false;
    }

    public static bool InRange(int value, int max)
    {
        var items = new System.Collections.Generic.List<int>();
        if (value > 0 && value < max)
        {
            return true;
        }
        return false;
    }

    public static void Guard(string? text)
    {
        var nonNull = text ?? throw new System.ArgumentNullException(nameof(text));
        if (nonNull.Length <= 0)
        {
            throw new System.InvalidOperationException("empty");
        }
    }

    public static bool Quick(int x) => x >= 10;
}
"""


def _git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *arguments],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def _detect_dotnet() -> tuple[str, str] | None:
    """Return ``(dotnet_path, sdk_version)`` if a real .NET SDK is available, else ``None``."""
    binary = shutil.which("dotnet")
    if not binary:
        return None
    try:
        done = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = done.stdout.strip()
    if done.returncode != 0 or not re.match(r"^\d+\.\d+", version):
        return None
    return binary, version


def _dotnet_tfm(version: str) -> str:
    major = version.split(".", 1)[0]
    return f"net{major}.0"


def _require_dotnet_sandbox(project: Path) -> tuple[str, str]:
    detected = _detect_dotnet()
    if detected is None:
        pytest.skip("dotnet-sdk-missing")
    detail = _sandbox_detail()
    if detail is not None:
        pytest.skip(f"isolation unavailable on this host: {detail}")
    return detected


def _write_offline_csharp_project(
    repo: Path, tfm: str, *, calc_cs: str | None = None
) -> None:
    """Create a NuGet-free offline C# test project runnable inside read-only bwrap."""
    default_calc = """\
namespace Demo;

public static class Calc
{
    public static bool IsAdult(int age)
    {
        return age >= 18;
    }
}
"""
    program_cs = """\
using System;
using Demo;

internal static class Program
{
    private static int Main(string[] args)
    {
        var testId = args.Length > 0 ? args[0] : "";
        return testId switch
        {
            "CalcTests.Boundary" => Calc.IsAdult(18) ? 0 : 1,
            "CalcTests.Weak" => Calc.IsAdult(30) ? 0 : 1,
            "CalcTests.Broken" => Calc.IsAdult(3) ? 0 : 1,
            _ => 2,
        };
    }
}
"""
    # Directory.Build.targets intercepts `dotnet test --filter <test_id>` without VSTest/NuGet.
    targets = """\
<Project>
  <Target Name="_VSTestConsole" DependsOnTargets="Build">
    <PropertyGroup>
      <_TestFilter>$([System.Text.RegularExpressions.Regex]::Match('$(VSTestTestCaseFilter)', '.+').Value)</_TestFilter>
    </PropertyGroup>
    <Exec Command="dotnet &quot;$(TargetPath)&quot; &quot;$(_TestFilter)&quot;" />
  </Target>
</Project>
"""
    nuget_config = """\
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <packageSources>
    <clear />
  </packageSources>
</configuration>
"""
    src_csproj = f"""\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>{tfm}</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="Calc.cs" />
  </ItemGroup>
</Project>
"""
    test_csproj = f"""\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{tfm}</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <IsTestProject>true</IsTestProject>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="Program.cs" />
    <ProjectReference Include="../src/Calc.csproj" />
  </ItemGroup>
</Project>
"""
    files = {
        "nuget.config": nuget_config,
        "Directory.Build.targets": targets,
        "src/Calc.csproj": src_csproj,
        "src/Calc.cs": default_calc if calc_cs is None else calc_cs,
        "tests/Calc.Tests.csproj": test_csproj,
        "tests/Program.cs": program_cs,
        ".gitignore": ".harness/.sandboxes/\n",
        ".harness/project.json": json.dumps(
            {
                "test_paths": ["tests/**"],
                "test_runner": {
                    "command": [
                        "dotnet",
                        "test",
                        "tests/Calc.Tests.csproj",
                        "--verbosity",
                        "minimal",
                        "--filter",
                        "{test_id}",
                    ]
                },
            }
        ),
    }
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


@pytest.fixture
def temp_repo() -> Iterator[Path]:
    base = storage_path(ROOT, "runs", "tests")
    base.mkdir(parents=True, exist_ok=True)
    repo = Path(tempfile.mkdtemp(prefix="ics-", dir=base)).resolve()
    yield repo
    shutil.rmtree(repo, ignore_errors=True)


@dataclass
class RecordingLauncher:
    outcomes: list[runner.Launch]
    log_text: str = ""
    envs: list[Mapping[str, str]] = field(default_factory=list)
    argvs: list[list[str]] = field(default_factory=list)

    def __call__(
        self,
        build: Callable[[int], list[str]],
        *,
        env: Mapping[str, str],
        log: Path,
        timeout: float,
        session: bool = False,
    ) -> runner.Launch:
        argv = build(7)
        if runner.PROBE_SCRIPT in argv:
            Path(argv[-1]).write_text("ok", encoding="utf-8")
            return STARTED
        self.argvs.append(argv)
        self.envs.append(env)
        if self.log_text:
            log.write_text(self.log_text, encoding="utf-8")
        return self.outcomes[len(self.argvs) - 1]


# --- Unit tests (no .NET SDK required) -----------------------------------------------------


def test_discover_csharp_mutants_categories_generics_bom_and_fingerprint(
    temp_repo: Path,
) -> None:
    target = temp_repo / "src" / "Calc.cs"
    target.parent.mkdir(parents=True)
    raw = b"\xef\xbb\xbf" + CALC_CS.encode("utf-8")
    target.write_bytes(raw)

    found = cs.discover_csharp_mutants(temp_repo, "src/Calc.cs")
    categories = {item.category for item in found}
    assert categories == {
        "comparison-boundary",
        "boolean-guard",
        "return-value",
        "error-handling",
    }
    # Generic List<int> angle brackets must never produce comparison mutants.
    assert not any(
        item.line == CALC_CS.splitlines().index(next(ln for ln in CALC_CS.splitlines() if "List<int>" in ln)) + 1
        and item.category == "comparison-boundary"
        for item in found
    )
    # Expression `?? throw` must not be mutated into invalid syntax.
    assert not any(
        item.category == "error-handling" and "ArgumentNullException" in item.normalized_diff
        for item in found
    )
    # Fingerprint matches ADR 0054 formula verbatim.
    for item in found:
        assert item.fingerprint == fp_mod.mutant_fingerprint(
            item.path, item.symbol, item.category, item.operator_id, item.normalized_diff
        )
        mutated = cs.apply_csharp_mutant(raw, item)
        assert mutated != raw
        cs.parse_csharp(mutated[3:].decode("utf-8"))


def test_load_mutant_csharp_fallback_and_mutation_core_requirement(
    temp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_offline_csharp_project(temp_repo, "net10.0")
    found = cs.discover_csharp_mutants(temp_repo, "src/Calc.cs")
    gte = next(item for item in found if item.operator_id == "gte-to-gt")
    reference = mutants.finding_ref("src/Calc.cs", gte.fingerprint)
    assert reference is not None

    loaded = mutants.load_mutant(temp_repo, reference)
    assert loaded.path == "src/Calc.cs"
    assert b"return age > 18;" in loaded.source

    # Missing mutation core still refuses with mutation_unavailable.
    monkeypatch.setitem(sys.modules, "harness.orchestration.mutation.registry", None)
    with pytest.raises(runner.Refused) as caught:
        mutants.load_mutant(temp_repo, reference)
    assert caught.value.reason == "mutation_unavailable"


def test_load_mutant_csharp_prefers_registered_stryker_net(
    temp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_offline_csharp_project(temp_repo, "net10.0")
    src = (temp_repo / "src/Calc.cs").read_text(encoding="utf-8")
    lines = src.splitlines()
    line_idx = next(i for i, line in enumerate(lines) if ">=" in line)
    col = lines[line_idx].index(">=")
    fake_candidate = MutantCandidate(
        path="src/Calc.cs",
        symbol="Demo.Calc.IsAdult",
        line=line_idx + 1,
        col=col,
        end_line=line_idx + 1,
        end_col=col + 2,
        category="comparison-boundary",
        operator_id="gte-to-gt",
        replacement=">",
        normalized_diff=">=\n=>\n>",
    )

    class FakeStryker:
        def discover(self, repo: Path, files: list[str]) -> list[MutantCandidate]:
            return [fake_candidate]

    real_adapter_for = mut_registry.adapter_for

    def fake_adapter_for(name: str, runtime: object = None) -> object:
        if name == "stryker-net":
            return FakeStryker()
        return real_adapter_for(name, runtime)  # type: ignore[arg-type]

    monkeypatch.setattr(mut_registry, "adapter_for", fake_adapter_for)
    monkeypatch.setitem(mut_registry._FACTORIES, "stryker-net", lambda _r: FakeStryker())  # type: ignore[attr-defined]
    reference = mutants.finding_ref("src/Calc.cs", fake_candidate.fingerprint)
    assert reference is not None
    loaded = mutants.load_mutant(temp_repo, reference)
    assert b"return age > 18;" in loaded.source


def test_dotnet_environment_is_scoped_and_preserves_python_allowlist() -> None:
    base = runner.sandbox_environment(
        Path("/run/cache"), Path("/run/reports"), {"PATH": "/bin", "DOTNET_ROOT": "/opt/dotnet"}
    )
    assert "DOTNET_CLI_HOME" not in base
    assert "DOTNET_ROOT" not in base

    env_no_build = runner._dotnet_environment(
        base,
        {"DOTNET_ROOT": "/opt/dotnet", "NUGET_PACKAGES": "/cache/nuget", "SECRET": "x"},
        has_build=False,
    )
    assert env_no_build["DOTNET_CLI_HOME"] == "/tmp"
    assert env_no_build["NUGET_SCRATCH"] == "/tmp/nuget-scratch"
    assert env_no_build["DOTNET_CLI_TELEMETRY_OPTOUT"] == "1"
    assert env_no_build["DOTNET_NOLOGO"] == "1"
    assert env_no_build["DOTNET_EnableDiagnostics"] == "0"
    assert env_no_build["UseSharedCompilation"] == "false"
    assert env_no_build["MSBUILDDISABLENODEREUSE"] == "1"
    assert env_no_build["DOTNET_ROOT"] == "/opt/dotnet"
    assert env_no_build["NUGET_PACKAGES"] == "/cache/nuget"
    assert env_no_build["UseArtifactsOutput"] == "true"
    assert env_no_build["ArtifactsPath"] == "/tmp/dotnet-artifacts"
    assert "SECRET" not in env_no_build

    env_with_build = runner._dotnet_environment(base, {}, has_build=True)
    assert "UseArtifactsOutput" not in env_with_build
    assert "ArtifactsPath" not in env_with_build
    assert "DOTNET_ROOT" not in env_with_build
    assert "NUGET_PACKAGES" not in env_with_build


@pytest.mark.parametrize(
    ("log_text", "expected_result", "expected_reason", "expected_status"),
    [
        (
            "src/Calc.cs(5,20): error CS1002: ; expected\n",
            "refused",
            "build_failed",
            runner.EXIT_REFUSED,
        ),
        (
            "error NU1101: Unable to find package Foo\n",
            "refused",
            "build_failed",
            runner.EXIT_REFUSED,
        ),
        (
            "error NETSDK1004: Assets file not found\n",
            "refused",
            "build_failed",
            runner.EXIT_REFUSED,
        ),
        (
            "error MSB3073: The command exited with code 1\n",
            "failed",
            "test_failed",
            runner.EXIT_FAILED,
        ),
        (
            "Failed!  - Failed:     1, Passed:     0\n",
            "failed",
            "test_failed",
            runner.EXIT_FAILED,
        ),
    ],
)
def test_dotnet_build_error_classification(
    temp_repo: Path,
    log_text: str,
    expected_result: str,
    expected_reason: str,
    expected_status: int,
) -> None:
    _write_offline_csharp_project(temp_repo, "net10.0")
    launcher = RecordingLauncher([runner.Launch(True, 1)], log_text=log_text)
    outcome = runner.run_test(
        temp_repo,
        "CalcTests.Boundary",
        launcher=launcher,
        platform="linux",
        which=lambda _n: "/usr/bin/bwrap",
        environ={"PATH": "/usr/bin"},
    )
    assert (outcome.result, outcome.reason, outcome.status) == (
        expected_result,
        expected_reason,
        expected_status,
    )


def test_skip_reason_when_dotnet_sdk_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    assert _detect_dotnet() is None
    with pytest.raises(pytest.skip.Exception, match="dotnet-sdk-missing"):
        _require_dotnet_sandbox(Path("."))


# --- Real .NET SDK + real bubblewrap integration tests -------------------------------------


def _install_runner(repo: Path) -> None:
    installed = repo / ".harness"
    ignore = shutil.ignore_patterns("__pycache__", ".claude", "frontend")
    for name in ("health", "repo_map", "fmea", "orchestration/mutation"):
        shutil.copytree(ROOT / "harness" / name, installed / name, ignore=ignore)
    for name in (
        "orchestration/__init__.py",
        "errors.py",
        "storage.py",
        "json_types.py",
        "configuration.py",
    ):
        shutil.copyfile(ROOT / "harness" / name, installed / name)
    hook = repo / ".claude" / "hooks" / "run-test.sh"
    hook.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "harness/project/hooks/run-test.sh", hook)


@pytest.mark.parametrize(
    ("test_id", "expected_result", "expected_reason", "expected_status"),
    [
        ("CalcTests.Boundary", "killed_mutant", "red_on_mutant", 0),
        ("CalcTests.Weak", "mutant_survived", "green_on_mutant", 1),
        ("CalcTests.Broken", "candidate_failed", "test_failed", 1),
    ],
)
def test_real_dotnet_mutant_outcomes_in_sandbox(
    temp_repo: Path,
    test_id: str,
    expected_result: str,
    expected_reason: str,
    expected_status: int,
) -> None:
    _, version = _require_dotnet_sandbox(temp_repo)
    _write_offline_csharp_project(temp_repo, _dotnet_tfm(version))
    _git(temp_repo, "init", "-q", "--template=")
    _git(temp_repo, "add", ".")
    _git(temp_repo, "commit", "-q", "-m", "init")
    head = _git(temp_repo, "rev-parse", "HEAD")

    found = cs.discover_csharp_mutants(temp_repo, "src/Calc.cs")
    gte = next(item for item in found if item.operator_id == "gte-to-gt")
    reference = mutants.finding_ref("src/Calc.cs", gte.fingerprint)
    assert reference is not None

    outcome = runner.run_test(temp_repo, test_id, mutant_ref=reference)
    assert (outcome.result, outcome.reason, outcome.status) == (
        expected_result,
        expected_reason,
        expected_status,
    )
    assert _git(temp_repo, "status", "--porcelain") == ""
    assert _git(temp_repo, "rev-parse", "HEAD") == head


def test_real_dotnet_unbuildable_project_returns_build_failed(temp_repo: Path) -> None:
    _, version = _require_dotnet_sandbox(temp_repo)
    broken_cs = "namespace Demo;\npublic static class Calc { public static bool IsAdult(int age) { return age >= 18 } }\n"
    _write_offline_csharp_project(temp_repo, _dotnet_tfm(version), calc_cs=broken_cs)
    _git(temp_repo, "init", "-q", "--template=")
    _git(temp_repo, "add", ".")
    _git(temp_repo, "commit", "-q", "-m", "init")

    outcome = runner.run_test(temp_repo, "CalcTests.Boundary")
    assert (outcome.result, outcome.reason, outcome.status) == (
        "refused",
        "build_failed",
        runner.EXIT_REFUSED,
    )
    assert _git(temp_repo, "status", "--porcelain") == ""


def test_real_dotnet_shim_kills_mutant(temp_repo: Path) -> None:
    dotnet_bin, version = _require_dotnet_sandbox(temp_repo)
    _write_offline_csharp_project(temp_repo, _dotnet_tfm(version))
    _install_runner(temp_repo)
    _git(temp_repo, "init", "-q", "--template=")
    _git(temp_repo, "add", ".")
    _git(temp_repo, "commit", "-q", "-m", "init")
    head = _git(temp_repo, "rev-parse", "HEAD")

    found = cs.discover_csharp_mutants(temp_repo, "src/Calc.cs")
    gte = next(item for item in found if item.operator_id == "gte-to-gt")
    reference = mutants.finding_ref("src/Calc.cs", gte.fingerprint)
    assert reference is not None

    env = {"PATH": f"{Path(dotnet_bin).parent}:{os.environ['PATH']}"}
    done = subprocess.run(
        [
            "bash",
            str(temp_repo / ".claude/hooks/run-test.sh"),
            "CalcTests.Boundary",
            "--mutant-ref",
            reference,
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )
    assert done.stderr == "" and len(done.stdout.splitlines()) == 1
    answer = json.loads(done.stdout)
    assert (done.returncode, answer["result"], answer["reason"]) == (
        0,
        "killed_mutant",
        "red_on_mutant",
    )
    assert _git(temp_repo, "status", "--porcelain") == ""
    assert _git(temp_repo, "rev-parse", "HEAD") == head
