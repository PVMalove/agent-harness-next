"""FMEA runtime-*: the 2.0 cutover of `harness update` cannot start; recovery after the fix (ADR 0041)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from harness import runtime_cutover
from harness.errors import HarnessError
from harness.fmea.ids import FmeaId
from harness.runtime_cutover import Cutover, CutoverApproval
from tests.fmea._helpers import assert_fmea as _assert_fmea

APPROVAL = CutoverApproval(
    approved_by="operator",
    approved_at="2026-11-30T00:00:00Z",
    reason="cutover",
)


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
    monkeypatch.setattr(
        runtime_cutover, "CHECKOUT_BINARY", Path("absent/harness-runtime")
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))

    with pytest.raises(HarnessError) as caught:
        runtime_cutover.prepare(repo, APPROVAL)
    _assert_fmea(caught.value, FmeaId.RUNTIME_BINARY_MISSING)

    runtime = bin_dir / "harness-runtime"
    runtime.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    runtime.chmod(0o755)
    cutover = runtime_cutover.prepare(repo, APPROVAL)
    assert cutover is not None
    assert cutover.binary == runtime


@pytest.mark.fmea
@pytest.mark.parametrize("missing", ["approved_by", "approved_at", "reason"])
def test_runtime_cutover_approval_partial_recovers_with_all_or_no_flags(
    tmp_path: Path, missing: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    fields = {
        "approved_by": APPROVAL.approved_by,
        "approved_at": APPROVAL.approved_at,
        "reason": APPROVAL.reason,
        missing: None,
    }
    partial = CutoverApproval(**fields)

    with pytest.raises(HarnessError) as caught:
        runtime_cutover.prepare(repo, partial)
    _assert_fmea(caught.value, FmeaId.RUNTIME_CUTOVER_APPROVAL_PARTIAL)

    assert runtime_cutover.prepare(repo, CutoverApproval()) is None
    assert runtime_cutover.prepare(repo) is None


def test_runtime_binary_prefers_exe_suffix_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _version_3_repo(tmp_path)
    exe = repo / runtime_cutover.CHECKOUT_BINARY.with_suffix(".exe")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"")

    found = runtime_cutover._binary(repo, is_windows=True)
    assert found == exe


def test_runtime_cutover_times_out_cleanly_and_run_returns_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _version_3_repo(tmp_path)
    cutover = Cutover(
        binary=tmp_path / "harness-runtime",
        approval=("op", "2026-11-30T00:00:00Z", "go"),
    )

    def _timeout(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=["harness-runtime"], timeout=1.0)

    monkeypatch.setattr(subprocess, "run", _timeout)
    with pytest.raises(HarnessError, match="timed out"):
        runtime_cutover.run(repo, cutover, timeout_seconds=1.0)

    def _ok(*_args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs.get("timeout") == 5.0
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout="  migrated ok\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", _ok)
    output = runtime_cutover.run(repo, cutover, timeout_seconds=5.0)
    assert output == "migrated ok"
    assert capsys.readouterr().out == ""
