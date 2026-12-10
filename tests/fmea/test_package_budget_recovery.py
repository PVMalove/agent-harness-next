"""FMEA context-package-* and repo-map-budget-exceeded: a limit is too small; recovery with a fitting limit (ADR 0041)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.context_builder.context_builder import ContextPackageError, build_context_package
from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.context_package import _persist_context_package
from harness.repo_map.policy import RepoMapPolicy
from harness.repo_map.repo_map import build_map
from tests.core.test_context_builder import _two_commit_repo
from tests.memory.test_build import configure
from tests.orchestration.legacy_state import seed_file_ledger
from tests.repo_map.test_repo_map import _commit_files

BASE = {"pkg/base.py": "value = 1\n", "pkg/other.py": "other = 1\n"}
CANDIDATE = {"pkg/base.py": "value = 2\n", "pkg/other.py": "other = 1\n"}


def _assert_fmea(error: HarnessError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


TOO_SMALL: dict[str, tuple[dict[str, object], dict[str, object]]] = {
    "package_tokens": ({"max_package_tokens": 1}, {"max_package_tokens": None}),
    "package_bytes": ({"max_package_size_bytes": 1}, {"max_package_size_bytes": None}),
    "explicit_starting_files": (
        {"required_paths": ["pkg/base.py", "pkg/other.py"], "max_starting_files": 1},
        {"required_paths": ["pkg/base.py", "pkg/other.py"], "max_starting_files": 2},
    ),
}


@pytest.mark.fmea
@pytest.mark.parametrize(("small", "fitting"), TOO_SMALL.values(), ids=TOO_SMALL.keys())
def test_context_package_budget_exceeded_recovers_with_a_fitting_limit(
    tmp_path: Path, small: dict[str, object], fitting: dict[str, object]
) -> None:
    repo, base, candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)

    with pytest.raises(ContextPackageError) as caught:
        build_context_package(repo, base, candidate, min_starting_files=1, **small)  # type: ignore[arg-type]
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED)

    package = build_context_package(repo, base, candidate, min_starting_files=1, **fitting)  # type: ignore[arg-type]
    assert package.starting_files


def test_a_coordinator_package_refusal_keeps_the_fmea_entry(tmp_path: Path) -> None:
    """The coordinator re-raises an oversized package with its FMEA id, so the CLI prints it."""
    repo, base, _candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)
    configure(repo)
    root = tmp_path / "state"
    ledger = seed_file_ledger(root)
    batch = {
        "batch_id": "batch-fmea",
        "base_commit": base,
        "goal": "",
        "definition_of_done": [],
        "context_packages": [],
    }

    with pytest.raises(CoordinatorError) as caught:
        _persist_context_package(
            repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=base,
            inclusion_reason="test",
            no_memory=True,
            max_package_tokens=1,
        )
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED)


@pytest.mark.fmea
def test_context_package_starting_files_short_recovers_with_a_lower_minimum(
    tmp_path: Path,
) -> None:
    repo, base, candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)

    with pytest.raises(ContextPackageError) as caught:
        build_context_package(repo, base, candidate, min_starting_files=20, max_starting_files=30)
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_STARTING_FILES_SHORT)
    assert "min_starting_files=20" in caught.value.message

    package = build_context_package(repo, base, candidate, min_starting_files=1)
    assert package.starting_files


REPO_MAP_LIMITS: dict[str, tuple[tuple[int, RepoMapPolicy], tuple[int, RepoMapPolicy]]] = {
    "max_files": (
        (20_000, RepoMapPolicy(tier="minimal", max_files=1)),
        (20_000, RepoMapPolicy(tier="minimal", max_files=10)),
    ),
    "metadata_tokens": (
        (1, RepoMapPolicy(tier="minimal")),
        (20_000, RepoMapPolicy(tier="minimal")),
    ),
    "policy_max_tokens": (
        (30_000, RepoMapPolicy(tier="minimal", max_tokens=20_000)),
        (20_000, RepoMapPolicy(tier="minimal", max_tokens=20_000)),
    ),
}


@pytest.mark.fmea
@pytest.mark.parametrize(("small", "fitting"), REPO_MAP_LIMITS.values(), ids=REPO_MAP_LIMITS.keys())
def test_repo_map_budget_exceeded_recovers_with_a_fitting_limit(
    tmp_path: Path,
    small: tuple[int, RepoMapPolicy],
    fitting: tuple[int, RepoMapPolicy],
) -> None:
    repo = tmp_path / "project"
    commit = _commit_files(repo, {"a.py": "A = 1\n", "b.py": "B = 1\n"})

    with pytest.raises(HarnessError) as caught:
        build_map(repo, commit, small[0], [], small[1])
    _assert_fmea(caught.value, FmeaId.REPO_MAP_BUDGET_EXCEEDED)

    assert build_map(repo, commit, fitting[0], [], fitting[1])
