"""The Orchestration tab lists every batch from `batch list` with its role progress (#1351)."""

from __future__ import annotations

from pathlib import Path

from harness.console.kernel.batch_history import History, HistoryBatch, ProgressSegment
from harness.console.tui.screens.orchestration import (
    batch_activity,
    history_batch_label,
    history_filter_items,
    history_rows,
)
from harness.console.tui.stats import ALL_STATES

PROGRESS = (
    ProgressSegment("architect", "done", 1),
    ProgressSegment("developer", "running", 2),
    ProgressSegment("publish", "waiting", 0),
)


def _batch(batch_id: str, state: str, progress: tuple[ProgressSegment, ...] = ()) -> HistoryBatch:
    return HistoryBatch(
        batch_id, "#1351", "br", state, "2026-12-03T08:00:00+00:00", False, 2, 1, "", progress
    )


HISTORY = History(
    tuple(
        _batch(f"b-{index}", state, PROGRESS)
        for index, state in enumerate(("active", "active", "completed", "abandoned", "active"))
    )
)


def test_every_batch_of_the_history_is_listed_not_only_the_ledgers() -> None:
    assert [item.batch_id for item in history_rows(HISTORY, ALL_STATES)] == [
        "b-0", "b-1", "b-2", "b-3", "b-4"
    ]
    assert [item.batch_id for item in history_rows(HISTORY, "completed")] == ["b-2"]


def test_the_state_filter_counts_the_history() -> None:
    items = dict(history_filter_items(HISTORY))
    assert items[ALL_STATES] == "все (5)"
    assert items["active"].endswith("(3)") and items["abandoned"].endswith("(1)")


def test_a_batch_row_carries_its_progress_bar() -> None:
    label = history_batch_label(_batch("b-1", "active", PROGRESS))
    assert label.splitlines()[1].strip() == "b-1"
    assert label.splitlines()[2].strip() == "■▶□ developer · попытки: 2"
    assert len(history_batch_label(_batch("b-2", "active")).splitlines()) == 2


def test_enter_on_a_batch_opens_agent_activity_scoped_to_it() -> None:
    screen = batch_activity(Path("."), "b-1")
    assert screen.batch_scope == "b-1" and screen.dispatch is None
