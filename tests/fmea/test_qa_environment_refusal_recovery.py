"""FMEA qa-environment-refusal: the QA runner cannot write its storage; recovery after write access returns (ADR 0041)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import CleanRoomPolicy, GateRunnerError, run_gate
from tests.core.test_gate_runner import _committed_repo


@pytest.mark.fmea
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="a privileged process is not denied by file permissions",
)
@pytest.mark.skipif(
    os.name == "nt", reason="Windows does not deny writes by POSIX mode bits"
)
def test_qa_environment_refusal_recovers_after_write_access_returns(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    storage = repo / ".harness"
    storage.mkdir()
    storage.chmod(0o555)
    try:
        with pytest.raises(GateRunnerError) as caught:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    finally:
        storage.chmod(0o755)

    entry = find_entry(FmeaId.QA_ENVIRONMENT_REFUSAL)
    assert entry is not None
    assert caught.value.fmea is FmeaId.QA_ENVIRONMENT_REFUSAL
    assert caught.value.remedy == entry.recovery
    assert str(storage) in caught.value.message

    result = run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert result.checks
