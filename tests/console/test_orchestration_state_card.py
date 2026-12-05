"""The state card of the TUI «Оркестрация»: the lock in one paragraph and the pipeline statistics
as aligned pairs (#1388)."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table
from rich.text import Text

from harness.console.kernel.reports import BatchSummary, LedgerView
from harness.console.tui.screens.orchestration import lock_panel, stats_line


def _rendered(renderable: Table | Text) -> list[str]:
    console = Console(record=True, width=120, color_system=None)
    console.print(renderable)
    return [line.rstrip() for line in console.export_text().splitlines()]


def test_the_lock_is_one_line_with_its_state_icon_and_the_details_after_it() -> None:
    panel = lock_panel("warn", "Ledger занят\n  owner: coordinator\n\n  pid: 4242\n")

    assert panel.plain == "▲ Ledger занят · owner: coordinator · pid: 4242"


def test_a_lock_without_details_is_its_first_line_alone() -> None:
    assert lock_panel("ok", "Ledger свободен").plain == "● Ledger свободен"


def test_without_a_ledger_view_the_statistics_give_its_reason() -> None:
    line = stats_line(LedgerView(unavailable="ledger недоступен"), "ru")

    assert isinstance(line, Text) and line.plain == "ledger недоступен"


def test_an_empty_ledger_says_the_pipeline_has_not_run() -> None:
    line = stats_line(LedgerView(), "ru")

    assert isinstance(line, Text)
    assert line.plain == "Конвейер ещё не запускался: batch в ledger нет."


def test_the_statistics_are_two_label_and_value_pairs_a_row() -> None:
    view = LedgerView(
        batches=[
            BatchSummary("b-1", "#1351", "completed", "2026-12-01T10:00:00Z"),
            BatchSummary("b-2", "#1352", "active", "2026-12-02T10:00:00Z"),
        ]
    )

    grid = stats_line(view, "ru")

    assert isinstance(grid, Table)
    assert (len(grid.columns), grid.row_count) == (4, 3)
    lines = _rendered(grid)
    first = lines[0]
    assert first.startswith("Запусков (batch)")
    assert "2, тикетов: 2" in first and "По состояниям" in first
    assert first.index("Запусков") < first.index("По состояниям")
    assert lines[2].startswith("QA-прогонов") and "Период" in lines[2]
