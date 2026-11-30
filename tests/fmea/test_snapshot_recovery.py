"""FMEA dispatch-snapshot-stale: the worker checkout HEAD moved past the dispatch snapshot (ADR 0041)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.runtime_attestation import AttestationError, attest


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.mark.fmea
def test_dispatch_snapshot_stale_recovers_in_a_checkout_at_the_snapshot(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "snapshot")
    snapshot = _git(repo, "rev-parse", "HEAD")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "moved on")
    worker = tmp_path / "worker"
    _git(repo, "worktree", "add", "-q", "--detach", str(worker), "HEAD")
    dispatch = {"role": "code-review", "snapshot_commit": snapshot, "candidate_commit": snapshot}

    with pytest.raises(AttestationError) as caught:
        attest(repo, dispatch, str(worker))
    entry = find_entry(FmeaId.DISPATCH_SNAPSHOT_STALE)
    assert entry is not None
    assert caught.value.fmea is FmeaId.DISPATCH_SNAPSHOT_STALE
    assert caught.value.remedy == entry.recovery
    assert snapshot in caught.value.message

    _git(worker, "checkout", "-q", "--detach", snapshot)
    assert attest(repo, dispatch, str(worker))["head_commit"] == snapshot
