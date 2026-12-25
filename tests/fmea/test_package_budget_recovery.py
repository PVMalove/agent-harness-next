"""FMEA context-package-* and repo-map-budget-exceeded: a limit is too small; recovery with a fitting limit (ADR 0041)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from harness.context_builder.context_builder import (
    ContextPackageError,
    build_context_package,
)
from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.context_package import _persist_context_package
from harness.repo_map.policy import RepoMapPolicy
from harness.repo_map.repo_map import build_map
from tests._support.git import commit_files as _commit_files
from tests.core.test_context_builder import _two_commit_repo
from tests.fmea._helpers import assert_fmea as _assert_fmea
from tests.memory.test_build import configure
from tests.orchestration.legacy_state import seed_file_ledger

BASE = {"pkg/base.py": "value = 1\n", "pkg/other.py": "other = 1\n"}
CANDIDATE = {"pkg/base.py": "value = 2\n", "pkg/other.py": "other = 1\n"}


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

    package = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        **fitting,  # type: ignore[arg-type]
    )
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
def test_context_package_precedent_cards_unbounded_recovers_with_bounded_cards(
    tmp_path: Path,
) -> None:
    summary = "Решение по base: " + ("подробное описание контракта модуля " * 10)
    base_files = dict(BASE)
    for idx in range(1, 7):
        base_files[f"docs/adr/000{idx}-base-{idx}.md"] = (
            f"# Решение {idx}\n\n{summary}\n"
        )
    repo, base, candidate = _two_commit_repo(tmp_path, base_files, CANDIDATE)

    without_cards = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        include_precedent_cards=False,
        max_package_tokens=None,
    )
    budget = without_cards.estimated_tokens + 50

    with pytest.raises(ContextPackageError) as caught:
        build_context_package(
            repo,
            base,
            candidate,
            min_starting_files=1,
            max_precedent_cards=None,
            precedent_cards_max_tokens=None,
            trim_precedent_cards=False,
            max_package_tokens=budget,
        )
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_PRECEDENT_CARDS_UNBOUNDED)
    for marker in (
        "diff=",
        "starting_files=",
        "precedent_cards=",
        "6 cards",
        "memory=",
    ):
        assert marker in caught.value.message

    recovered_via_memory = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        include_precedent_cards=False,
        max_package_tokens=budget,
    )
    assert recovered_via_memory.precedent_cards == []

    recovered_via_cap = build_context_package(
        repo,
        base,
        candidate,
        min_starting_files=1,
        max_precedent_cards=0,
        max_package_tokens=budget,
    )
    assert recovered_via_cap.precedent_cards == []


def test_context_package_budget_exceeded_keeps_fmea_and_breakdown_when_code_dominates(
    tmp_path: Path,
) -> None:
    repo, base, candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)

    with pytest.raises(ContextPackageError) as caught:
        build_context_package(
            repo, base, candidate, min_starting_files=1, max_package_tokens=1
        )
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED)
    for marker in (
        "diff=",
        "starting_files=",
        "precedent_cards=0 (0 cards)",
        "memory=",
    ):
        assert marker in caught.value.message


@pytest.mark.parametrize(
    "fmea",
    [
        FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED,
        FmeaId.CONTEXT_PACKAGE_PRECEDENT_CARDS_UNBOUNDED,
    ],
)
def test_persist_context_package_preserves_builder_fmea_in_coordinator_error(
    tmp_path: Path, fmea: FmeaId
) -> None:
    from unittest.mock import patch

    from harness.orchestration.core.utils import CoordinatorError
    from harness.orchestration.ledger.lifecycle import LifecycleLedger
    from harness.orchestration.workflow.context_package import _persist_context_package

    repo, base, candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)
    root = repo / ".harness/orchestration/state"
    ledger = LifecycleLedger(root)
    batch = {
        "batch_id": "batch-fmea-test",
        "base_commit": base,
        "goal": "test fmea propagation",
        "definition_of_done": ["done"],
        "context_packages": [],
    }
    with patch(
        "harness.orchestration.workflow.context_package.build_context_package",
        side_effect=ContextPackageError("simulated overflow", fmea=fmea),
    ):
        with pytest.raises(CoordinatorError) as caught:
            _persist_context_package(
                repo,
                root,
                ledger,
                batch,
                role="shared",
                snapshot=candidate,
                inclusion_reason="test",
                min_starting_files=1,
            )
    _assert_fmea(caught.value, fmea)


@pytest.mark.fmea
def test_context_package_starting_files_short_recovers_with_a_lower_minimum(
    tmp_path: Path,
) -> None:
    repo, base, candidate = _two_commit_repo(tmp_path, BASE, CANDIDATE)

    with pytest.raises(ContextPackageError) as caught:
        build_context_package(
            repo, base, candidate, min_starting_files=20, max_starting_files=30
        )
    _assert_fmea(caught.value, FmeaId.CONTEXT_PACKAGE_STARTING_FILES_SHORT)
    assert "min_starting_files=20" in caught.value.message

    package = build_context_package(repo, base, candidate, min_starting_files=1)
    assert package.starting_files


REPO_MAP_LIMITS: dict[
    str, tuple[tuple[int, RepoMapPolicy], tuple[int, RepoMapPolicy]]
] = {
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
@pytest.mark.parametrize(
    ("small", "fitting"), REPO_MAP_LIMITS.values(), ids=REPO_MAP_LIMITS.keys()
)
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


@pytest.mark.fmea
def test_context_package_exceeds_role_budget_recovers_with_fitting_policy(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    import json
    import sys

    from harness.orchestration import coordinator
    from tests.orchestration import test_coordinator as coordinator_tests

    fixture = coordinator_tests.CoordinatorLedgerMigrationTests()
    fixture.setUp()
    try:
        fixture._configure_project(adaptive_continuation_policy={"context_limit": 1})
        batch = fixture._create_batch()
        batch_id = batch["batch_id"]
        fixture._approve_batch(batch_id)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "coordinator.py",
                "--repo",
                str(fixture.repo),
                "--state-dir",
                str(fixture.state_dir),
                "dispatch",
                "propose",
                "--batch",
                batch_id,
                "--role",
                "architect",
                "--runtime",
                "claude",
                "--model",
                "sonnet",
                "--effort",
                "high",
            ],
        )
        assert coordinator.main() == 2
        captured = capsys.readouterr()
        entry = find_entry(FmeaId.CONTEXT_PACKAGE_EXCEEDS_ROLE_BUDGET)
        assert entry is not None
        assert (
            f"FMEA: {FmeaId.CONTEXT_PACKAGE_EXCEEDS_ROLE_BUDGET.value} ({entry.title})"
            in captured.err
        )
        assert "context_limit=1" in captured.err
        assert "max_tokens=200000" in captured.err
        assert entry.recovery in captured.err

        # Owner raises context_package_policy.max_tokens (within window headroom);
        # retrying `dispatch propose` on the same batch succeeds with the effective role budget.
        fixture._configure_project(
            context_package_policy={
                "max_tokens": 200_000,
                "context_window_tokens": 250_000,
                "reserved_prompt_tokens": 20_000,
            },
            adaptive_continuation_policy={"context_limit": 1},
        )
        caplog.clear()
        with caplog.at_level(
            logging.WARNING, logger="harness.orchestration.core.config"
        ):
            assert coordinator.main() == 0
        recovered = capsys.readouterr()
        assert any("WARN:" in record.getMessage() for record in caplog.records)
        payload = json.loads(recovered.out)
        assert payload["transition_digest"]
        created = fixture._create_architect_dispatch(batch_id)
        assert created["brief"]["context_budget"] == 200_000
    finally:
        fixture.tearDown()
