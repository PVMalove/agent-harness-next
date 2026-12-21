"""``dispatch wait`` on a supervised dispatch whose worker exited without a report (#1529).

The coordinator CLI runs as its own process against the real ``harness-runtime`` binary and the
fake foreground adapter of ``runtime_store_support``: the runtime observes the exit, and the wait
must answer at once instead of polling until its ``--timeout``."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.orchestration.fake_clock import FakeClock
from tests.orchestration.runtime_store_support import Supervised

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the runtime supervises processes on Linux",
)

# Far longer than the observed exit needs: an answer of ``timeout`` means the wait ignored it.
WAIT_TIMEOUT = "5"


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Supervised]:
    supervised = Supervised(tmp_path, clock=FakeClock(tmp_path))
    try:
        yield supervised
    finally:
        supervised.close()


def _send(repo: Supervised) -> str:
    sent = repo.send()
    assert sent.returncode == 0, sent.stderr
    assert len(repo.wait_launches(1)) == 1
    return str(json.loads(sent.stdout)["worker_worktree"])


def _wait(repo: Supervised) -> dict[str, object]:
    waited = repo.run(
        "dispatch",
        "wait",
        "--dispatch",
        repo.dispatch,
        "--timeout",
        WAIT_TIMEOUT,
        "--poll-interval",
        "1",
    )
    assert waited.returncode == 0, waited.stderr
    event: dict[str, object] = json.loads(waited.stdout)
    return event


def test_wait_dispatch_returns_startup_failed_when_supervised_worker_exits_before_self_report(
    repo: Supervised,
) -> None:
    _send(repo)
    repo.release(1)
    repo.wait_execution("exited")

    event = _wait(repo)

    assert event["event"] == "startup_failed", event
    startup = event["startup"]
    assert isinstance(startup, dict)
    assert startup["classification"] == "runtime-crash"
    assert startup["worker_state"] == "stopped"


@pytest.mark.fmea
def test_wait_dispatch_returns_immediately_when_supervised_worker_exits_without_report(
    repo: Supervised,
) -> None:
    worktree = _send(repo)
    reported = repo.run(
        "dispatch",
        "self-report",
        "--dispatch",
        repo.dispatch,
        "--model",
        "sonnet",
        "--worktree",
        worktree,
    )
    assert reported.returncode == 0, reported.stderr
    repo.release(1)
    repo.wait_execution("exited")

    event = _wait(repo)

    assert event["event"] == "worker_exited_without_report", event
    startup = event["startup"]
    assert isinstance(startup, dict)
    assert startup["classification"] == "worker-exited-without-report"
    assert startup["worker_state"] == "stopped"
