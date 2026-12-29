"""FMEA qa-candidate-commit-missing: detection in CleanRoomPolicy and recovery after a fetch (ADR 0041)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import CleanRoomPolicy, GateRunnerError
from tests.fmea._helpers import commit_file as _commit, run_git as _git


@pytest.mark.fmea
def test_qa_candidate_commit_recovers_after_a_fetch(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q")
    for key, value in (
        ("user.email", "test@example.invalid"),
        ("user.name", "FMEA Test"),
    ):
        _git(origin, "config", key, value)
    _commit(origin, "base.txt")
    branch = _git(origin, "branch", "--show-current")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    for key, value in (
        ("user.email", "test@example.invalid"),
        ("user.name", "FMEA Test"),
    ):
        _git(clone, "config", key, value)
    candidate = _commit(clone, "candidate.txt")
    policy = CleanRoomPolicy(origin, candidate)

    with pytest.raises(GateRunnerError) as caught, policy.checkout():
        pass

    entry = find_entry(FmeaId.QA_CANDIDATE_COMMIT_MISSING)
    assert entry is not None
    assert caught.value.fmea is FmeaId.QA_CANDIDATE_COMMIT_MISSING
    assert caught.value.remedy == entry.recovery
    assert candidate in caught.value.message

    _git(origin, "fetch", "-q", str(clone), branch)

    with policy.checkout() as checkout:
        assert _git(checkout, "rev-parse", "HEAD") == candidate
