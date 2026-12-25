"""The PR stage of «Ход работы»: the orchestration snapshot carries the tracker's PR timings."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.console.backend.application.ports import PrTimingsReader
from harness.console.backend.application.screens import ScreenService
from harness.console.kernel import pr_timings
from harness.console.kernel.batch_history import History
from harness.console.kernel.container_route import Authored
from harness.console.kernel.coordinator_api import ApiResult
from harness.console.kernel.reports import LedgerView
from harness.console.kernel.reports_models import BatchSummary

PR_URL = "https://github.example.test/group/project/pull/7"


class _Git:
    def tip(self, branch: str) -> str | None:
        return None

    def is_ancestor(self, older: str, newer: str) -> bool | None:
        return None


class _Facts:
    """The recovery and route readers; the orchestration snapshot reads only the history."""

    def history(self, repo: Path) -> History:
        return History()

    def status(self, repo: Path, batch: str, skip: Sequence[str]) -> ApiResult:
        raise AssertionError("the orchestration snapshot reads no recovery status")

    def authored(self, repo: Path) -> Authored:
        raise AssertionError("the orchestration snapshot reads no route")

    def preflight(self, repo: Path, batch: str, role: str, runtime: str) -> ApiResult:
        raise AssertionError("the orchestration snapshot reads no route")


def _unlocked(repo: Path, /) -> dict[str, object]:
    return {"held": False}


def _view() -> LedgerView:
    return LedgerView(
        batches=[
            BatchSummary(
                batch_id="b-1",
                ticket="#1",
                state="completed",
                created_at="2026-12-21T10:00:00+00:00",
                branch="feature/issue-1-x",
            )
        ]
    )


def _found(_repo: Path, view: LedgerView) -> LedgerView:
    return replace(
        view,
        batches=[
            replace(
                batch,
                pr_state="found",
                pr_url=PR_URL,
                pr_created_at="2026-12-21T11:00:00+00:00",
            )
            for batch in view.batches
        ],
    )


def _screens(
    tmp_path: Path, pr_timings: PrTimingsReader | None = None
) -> ScreenService:
    view = _view()
    return ScreenService(
        tmp_path,
        ttl=15.0,
        clock=lambda: 100.0,
        ledger=lambda _repo: view,
        ledger_online=lambda _repo: view,
        lock=_unlocked,
        recovery=_Facts(),
        route=_Facts(),
        publish_git=_Git(),
        pr_timings=pr_timings,
    )


def _batch(screens: ScreenService) -> dict[str, object]:
    page = asyncio.run(screens.orchestration())
    assert page.done
    batch = json.loads(page.text)["ledger"]["batches"][0]
    assert isinstance(batch, dict)
    return batch


def test_the_snapshot_carries_the_pr_the_tracker_confirms(tmp_path: Path) -> None:
    batch = _batch(_screens(tmp_path, pr_timings=_found))

    assert batch["pr_state"] == "found"
    assert batch["pr_url"] == PR_URL
    assert batch["pr_created_at"] == "2026-12-21T11:00:00+00:00"


def test_without_a_reader_or_with_a_failing_tracker_the_pr_stays_unknown(
    tmp_path: Path,
) -> None:
    def failing(_repo: Path, _view: LedgerView) -> LedgerView:
        raise OSError("tracker unavailable")

    assert _batch(_screens(tmp_path))["pr_state"] == "unknown"
    assert _batch(_screens(tmp_path, pr_timings=failing))["pr_state"] == "unknown"


def test_the_tracker_is_asked_at_most_once_a_minute(tmp_path: Path) -> None:
    calls: list[str] = []

    def counting(repo: Path, view: LedgerView) -> LedgerView:
        calls.append(str(repo))
        return _found(repo, view)

    screens = _screens(tmp_path, pr_timings=counting)
    _batch(screens)
    _batch(screens)

    assert len(calls) == 1


def test_enrichment_never_changes_the_cached_offline_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        pr_timings,
        "resolve_project_tracker",
        lambda _repo: type("_Resolved", (), {"effective": object()})(),
    )
    # A complete answer that names no PR of the branch.
    monkeypatch.setattr(pr_timings, "_pull_requests_bulk", lambda *_args: ({}, False))
    view = _view()

    enriched = pr_timings.enrich_pr_timings(tmp_path, view)

    assert enriched.batches[0].pr_state == "missing"
    assert view.batches[0].pr_state == "unknown"
