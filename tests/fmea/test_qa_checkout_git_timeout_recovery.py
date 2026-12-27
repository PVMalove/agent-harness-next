"""FMEA qa-checkout-git-timeout: detection in the QA runner's _run_git and recovery after the Git lock is released (ADR 0041)."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import GateRunnerError, _run_git

RUN = "harness.gate_runner.gate_runner.subprocess.run"
COMMAND = ["git", "rev-parse", "HEAD"]


@pytest.mark.fmea
def test_qa_checkout_git_timeout_recovers_after_the_lock_is_released() -> None:
    with (
        patch(RUN, side_effect=subprocess.TimeoutExpired(COMMAND, 60)),
        pytest.raises(GateRunnerError) as caught,
    ):
        _run_git(COMMAND)

    entry = find_entry(FmeaId.QA_CHECKOUT_GIT_TIMEOUT)
    assert entry is not None
    assert caught.value.fmea is FmeaId.QA_CHECKOUT_GIT_TIMEOUT
    assert caught.value.remedy == entry.recovery

    released = subprocess.CompletedProcess(
        args=COMMAND, returncode=0, stdout="ok\n", stderr=""
    )
    with patch(RUN, return_value=released):
        assert _run_git(COMMAND).stdout == "ok\n"
