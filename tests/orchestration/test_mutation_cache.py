"""The local mutation cache serves only advisory and diagnostic runs, never `blocking` (R4)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.orchestration.mutation import (
    AdapterIdentity,
    ExecutionLimits,
    ExecutionResult,
    MutantCandidate,
    MutantResult,
    MutationPolicy,
    run_mutation,
)
from harness.orchestration.mutation.cache import cache_allowed
from harness.repo_map.change_impact import ChangedPath

CHANGED = (
    ChangedPath("modified", "pkg/core.py"),
    ChangedPath("modified", "tests/test_core.py"),
)


class CountingAdapter:
    """A fake adapter: two mutants per file, every executed mutant is killed."""

    name: str = "fake"
    suffixes: tuple[str, ...] = (".py",)

    def __init__(self) -> None:
        self.executions = 0

    def identity(self) -> AdapterIdentity:
        return AdapterIdentity("fake", "1", "python", "3")

    def operator_ids(self) -> tuple[str, ...]:
        return ("lte-to-lt", "negate-condition")

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        return [
            MutantCandidate(path, "f", 1, 0, 1, 1, category, operator, "x", f"{path}{operator}")
            for path in files
            for category, operator in (
                ("comparison-boundary", "lte-to-lt"),
                ("boolean-guard", "negate-condition"),
            )
        ]

    def symbol_body_sha256(self, workspace: Path, path: str, symbol: str) -> str | None:
        return None

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        self.executions += 1
        return ExecutionResult(
            tuple(MutantResult(item.fingerprint, "killed", ("t::a",)) for item in mutants), ()
        )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "core.py").write_text("def f(x):\n    return x <= 1\n", encoding="utf-8")
    (root / "tests" / "test_core.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    return root


def test_an_advisory_run_reuses_the_cached_report_byte_for_byte(
    workspace: Path, tmp_path: Path
) -> None:
    adapter = CountingAdapter()
    cache = tmp_path / "cache"
    policy = MutationPolicy(mode="advisory")

    first = run_mutation(workspace, CHANGED, policy, adapter=adapter, cache_dir=cache)
    second = run_mutation(workspace, CHANGED, policy, adapter=adapter, cache_dir=cache)

    assert (first.cache_hit, second.cache_hit) == (False, True)
    assert adapter.executions == 1
    assert second.report_text == first.report_text


def test_a_changed_test_file_misses_the_cache(workspace: Path, tmp_path: Path) -> None:
    adapter = CountingAdapter()
    cache = tmp_path / "cache"
    policy = MutationPolicy(mode="advisory")
    run_mutation(workspace, CHANGED, policy, adapter=adapter, cache_dir=cache)
    (workspace / "tests" / "test_core.py").write_text("def test_g():\n    pass\n", encoding="utf-8")

    rerun = run_mutation(workspace, CHANGED, policy, adapter=adapter, cache_dir=cache)

    assert rerun.cache_hit is False
    assert adapter.executions == 2


def test_a_blocking_run_never_reads_or_writes_the_cache(
    workspace: Path, tmp_path: Path
) -> None:
    adapter = CountingAdapter()
    cache = tmp_path / "cache"
    run_mutation(
        workspace, CHANGED, MutationPolicy(mode="advisory"), adapter=adapter, cache_dir=cache
    )
    filled = sorted(cache.iterdir())
    blocking = MutationPolicy(mode="blocking")

    first = run_mutation(workspace, CHANGED, blocking, adapter=adapter, cache_dir=cache)
    second = run_mutation(workspace, CHANGED, blocking, adapter=adapter, cache_dir=cache)

    assert (first.cache_hit, second.cache_hit) == (False, False)
    assert adapter.executions == 3
    assert sorted(cache.iterdir()) == filled
    assert first.report_text == second.report_text


@pytest.mark.parametrize(
    ("mode", "diagnostic", "enabled", "allowed"),
    [
        ("advisory", False, True, True),
        ("advisory", False, False, False),
        ("blocking", False, True, False),
        ("blocking", True, True, True),
        ("off", True, True, True),
        ("off", False, True, False),
    ],
)
def test_the_cache_is_allowed_only_for_advisory_and_diagnostic_runs(
    mode: str, diagnostic: bool, enabled: bool, allowed: bool
) -> None:
    assert cache_allowed(mode, diagnostic=diagnostic, enabled=enabled) is allowed
