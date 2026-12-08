"""FMEA runtime-*: the 2.0 cutover of `harness update` cannot start; recovery after the fix (ADR 0041)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pytest

from harness import runtime_cutover
from harness.errors import HarnessError
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId

APPROVAL = {"approved_by": "operator", "approved_at": "2026-11-30T00:00:00Z", "reason": "cutover"}


def _assert_fmea(error: HarnessError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


def _version_3_repo(root: Path) -> Path:
    repo = root / "repo"
    state = repo / runtime_cutover.STATE_REL
    state.mkdir(parents=True)
    (state / "ledger.json").write_text(json.dumps({"version": 3}), encoding="utf-8")
    return repo


@pytest.mark.fmea
@pytest.mark.skipif(os.name == "nt", reason="the stub runtime is a POSIX shell script")
def test_runtime_binary_missing_recovers_with_the_runtime_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _version_3_repo(tmp_path)
    monkeypatch.setattr(runtime_cutover, "CHECKOUT_BINARY", Path("absent/harness-runtime"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    args = argparse.Namespace(**APPROVAL)

    with pytest.raises(HarnessError) as caught:
        runtime_cutover.prepare(repo, args)
    _assert_fmea(caught.value, FmeaId.RUNTIME_BINARY_MISSING)

    runtime = bin_dir / "harness-runtime"
    runtime.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    runtime.chmod(0o755)
    cutover = runtime_cutover.prepare(repo, args)
    assert cutover is not None
    assert cutover.binary == runtime


@pytest.mark.fmea
@pytest.mark.parametrize("missing", list(APPROVAL))
def test_runtime_cutover_approval_partial_recovers_with_all_or_no_flags(
    tmp_path: Path, missing: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    partial = argparse.Namespace(**{**APPROVAL, missing: None})

    with pytest.raises(HarnessError) as caught:
        runtime_cutover.prepare(repo, partial)
    _assert_fmea(caught.value, FmeaId.RUNTIME_CUTOVER_APPROVAL_PARTIAL)

    none = argparse.Namespace(**dict.fromkeys(APPROVAL))
    assert runtime_cutover.prepare(repo, none) is None
