"""Read-only telemetry log viewer screen for the TUI (ADR 0056).

Displays live structured console/runtime log entries via ``client.subscribe_logs(...)``,
supports pause/resume, ADR 0056 filtering, stage strip (explicit ``Known=false`` when no
stage events exist), Saga tree, JSON ``properties``/``exception`` inspection, correlation_id
filtering and ANSI-free clipboard copy through ``logtext.py``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, OptionList, Select, Static
from textual.widgets.option_list import Option

from ...kernel import brand
from ..client import ConsoleClientError, LogSubscription, ScreenClient
from ..logtext import (
    build_saga_tree,
    build_stage_strip,
    format_log_details,
    format_log_row,
    plain_log_line,
)
from ..shell import SHELL_CSS, ConsoleShell
from .commands import call_from_worker

MAX_TUI_LOG_ENTRIES = 2000
_LEVEL_RANK = {
    "Verbose": 5,
    "Debug": 10,
    "Information": 20,
    "Warning": 30,
    "Error": 40,
    "Fatal": 50,
}
_STAGE_GLYPHS = {
    "ok": "✔",
    "running": "▶",
    "warn": "⚠",
    "error": "✖",
    "unknown": "○",
}


class TelemetryScreen(ConsoleShell):
    """Read-only structured log viewer under Orchestration."""

    SECTION = "Orchestration"
    IS_SECTION_ROOT = False
    CRUMB = "Логи"
    CRUMBS = "Главная › Оркестрация › Логи"
    AUTO_FOCUS = "#telemetry-list"
    BINDINGS = [
        Binding("space", "toggle_pause", "Пауза"),
        Binding("enter", "inspect_selected", "JSON"),
        Binding("c", "filter_correlation", "corr_id"),
        Binding("x", "clear_filters", "Сброс"),
        Binding("y", "copy_line", "Копия"),
        Binding("r", "reconnect", "Обновить"),
    ]

    CSS = SHELL_CSS + brand.shell_css("""
    TelemetryScreen #telemetry-page { height: 1fr; padding: 0 2; }
    TelemetryScreen #telemetry-status { height: auto; min-height: 1; margin-bottom: 1; }
    TelemetryScreen #telemetry-status-text { width: 1fr; content-align: left middle; }
    TelemetryScreen #telemetry-status Button { margin-left: 1; }
    TelemetryScreen #telemetry-filters { height: auto; margin-bottom: 1; }
    TelemetryScreen #telemetry-filters Input { width: 1fr; min-width: 10; margin-right: 1; }
    TelemetryScreen #telemetry-level { width: 18; margin-right: 1; }
    TelemetryScreen #telemetry-stage-strip { height: auto; padding: 0 1; margin-bottom: 1; border: solid $border-subtle; }
    TelemetryScreen #telemetry-body { height: 1fr; }
    TelemetryScreen #telemetry-saga-tree { width: 28; height: 1fr; margin-right: 1; padding: 0 1; border: solid $border-subtle; overflow-y: auto; }
    TelemetryScreen #telemetry-main { width: 1fr; height: 1fr; }
    TelemetryScreen #telemetry-list { height: 1fr; border: solid $border-subtle; }
    TelemetryScreen #telemetry-detail { height: 10; margin-top: 1; padding: 0 1; border: solid $border-subtle; overflow-y: auto; }
    """)

    def __init__(
        self,
        repo: Path,
        client: ScreenClient | None = None,
        *,
        batch: str = "",
        dispatch: str = "",
        correlation_id: str = "",
        initial_entries: Sequence[Mapping[str, object]] = (),
    ) -> None:
        super().__init__()
        self.repo = repo
        self._client = client
        self._batch = batch
        self._dispatch = dispatch
        self._correlation_id = correlation_id
        self._entries: list[dict[str, object]] = [dict(e) for e in initial_entries]
        self._filtered: list[dict[str, object]] = []
        self._seen_seq: set[int] = {
            seq
            for e in self._entries
            if isinstance((seq := e.get("seq")), int) and not isinstance(seq, bool)
        }
        self._paused = False
        self._dropped = 0
        self._runtime_source = "unknown"
        self._runtime_reason: str | None = None
        self._error: str | None = None
        self._subscription: LogSubscription | None = None
        self._selected_index: int | None = None

    def compose_content(self) -> ComposeResult:
        with Vertical(id="telemetry-page"):
            with Horizontal(id="telemetry-status"):
                yield Static("", id="telemetry-status-text")
                yield Button("Пауза", id="telemetry-pause", compact=True)
                yield Button("Сбросить фильтры", id="telemetry-clear", compact=True)
            with Horizontal(id="telemetry-filters"):
                yield Select(
                    [("Все уровни", ""), *[(lvl, lvl) for lvl in brand.LOG_LEVELS]],
                    value="",
                    allow_blank=False,
                    id="telemetry-level",
                )
                yield Input(
                    value=self._batch, placeholder="batch_id", id="telemetry-batch"
                )
                yield Input(
                    value="",
                    placeholder="source_context",
                    id="telemetry-source-context",
                )
                yield Input(value="", placeholder="saga_id", id="telemetry-saga")
                yield Input(value="", placeholder="epic_id", id="telemetry-epic")
                yield Input(value="", placeholder="ticket", id="telemetry-ticket")
                yield Input(
                    value=self._correlation_id,
                    placeholder="correlation_id",
                    id="telemetry-corr",
                )
                yield Input(
                    value="", placeholder="Поиск по логам", id="telemetry-search"
                )
            yield Static("", id="telemetry-stage-strip")
            with Horizontal(id="telemetry-body"):
                yield Static("", id="telemetry-saga-tree")
                with Vertical(id="telemetry-main"):
                    yield OptionList(id="telemetry-list")
                    yield Static(
                        "Выберите запись лога для просмотра properties и exception.",
                        id="telemetry-detail",
                    )

    def on_mount(self) -> None:
        self._refresh_view()
        self._start_stream()

    def on_unmount(self) -> None:
        self._stop_stream()

    def _stop_stream(self) -> None:
        sub = self._subscription
        self._subscription = None
        if sub is not None:
            try:
                sub.stop()
            except Exception:
                pass

    def _start_stream(self) -> None:
        self._stop_stream()
        subscribe = getattr(self._client, "subscribe_logs", None)
        if not callable(subscribe):
            self._error = "no_server"
            self._refresh_status()
            return

        def on_state(
            _cursor: int, paused: bool, runtime_source: str, runtime_reason: str | None
        ) -> None:
            def apply() -> None:
                self._paused = paused
                self._runtime_source = runtime_source
                self._runtime_reason = runtime_reason
                self._error = None
                self._refresh_status()

            call_from_worker(self, apply)

        def on_entries(
            _cursor: int, dropped: int, entries: list[dict[str, object]]
        ) -> None:
            def apply() -> None:
                self.ingest_entries(entries, dropped=dropped)

            call_from_worker(self, apply)

        def on_error(code: str, message: str) -> None:
            def apply() -> None:
                self._error = f"{code}: {message}" if message else code
                self._refresh_status()

            call_from_worker(self, apply)

        try:
            self._subscription = subscribe(
                on_state=on_state,
                on_entries=on_entries,
                on_error=on_error,
            )
        except ConsoleClientError as exc:
            self._error = str(exc)
            self._refresh_status()

    def ingest_entries(
        self, entries: Sequence[Mapping[str, object]], *, dropped: int = 0
    ) -> None:
        """Append structured log entries (deduplicating by ``seq``) and refresh views."""
        if dropped > 0:
            self._dropped += dropped
        for raw in entries:
            entry = dict(raw)
            seq = entry.get("seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                if seq in self._seen_seq:
                    continue
                self._seen_seq.add(seq)
            self._entries.append(entry)
        if len(self._entries) > MAX_TUI_LOG_ENTRIES:
            self._entries = self._entries[-MAX_TUI_LOG_ENTRIES:]
            self._seen_seq = {
                seq
                for e in self._entries
                if isinstance((seq := e.get("seq")), int) and not isinstance(seq, bool)
            }
        self._refresh_view()

    def _current_filters(self) -> dict[str, str]:
        def val(selector: str) -> str:
            widget = self.query_one(selector, Input)
            return widget.value.strip()

        level_raw = self.query_one("#telemetry-level", Select).value
        level = str(level_raw) if isinstance(level_raw, str) else ""
        return {
            "level": level,
            "batch_id": val("#telemetry-batch"),
            "source_context": val("#telemetry-source-context"),
            "saga_id": val("#telemetry-saga"),
            "epic_id": val("#telemetry-epic"),
            "ticket": val("#telemetry-ticket"),
            "correlation_id": val("#telemetry-corr"),
            "search": val("#telemetry-search"),
        }

    def _matches(self, entry: Mapping[str, object], filters: dict[str, str]) -> bool:
        min_level = filters["level"]
        if min_level:
            rank = _LEVEL_RANK.get(str(entry.get("level") or ""), 0)
            if rank < _LEVEL_RANK.get(min_level, 0):
                return False
        if self._dispatch and not filters["batch_id"] and not filters["correlation_id"]:
            if entry.get("dispatch_id") != self._dispatch:
                return False
        for key in ("batch_id", "saga_id", "epic_id", "ticket", "correlation_id"):
            expected = filters[key]
            if expected and entry.get(key) != expected:
                return False
        src_ctx = filters["source_context"].lower()
        if src_ctx and src_ctx not in str(entry.get("source_context") or "").lower():
            return False
        search = filters["search"].lower()
        if search:
            haystack = " ".join(
                [
                    str(entry.get("message") or ""),
                    str(entry.get("source_context") or ""),
                    str(entry.get("correlation_id") or ""),
                    str(entry.get("properties") or ""),
                ]
            ).lower()
            if search not in haystack:
                return False
        return True

    def _refresh_status(self) -> None:
        state = "Пауза" if self._paused else "Live"
        parts = [f"{state}", f"{len(self._filtered)} из {len(self._entries)}"]
        if self._runtime_source == "unavailable":
            reason = f": {self._runtime_reason}" if self._runtime_reason else ""
            parts.append(f"runtime недоступен{reason}")
        elif self._runtime_source == "available":
            parts.append("runtime подключён")
        if self._dropped > 0:
            parts.append(f"пропущено: {self._dropped}")
        if self._dispatch:
            parts.append(f"dispatch={brand.short_dispatch(self._dispatch)}")
        if self._error:
            parts.append(f"ошибка: {self._error}")
        self.query_one("#telemetry-status-text", Static).update(" · ".join(parts))
        self.query_one("#telemetry-pause", Button).label = (
            "Возобновить" if self._paused else "Пауза"
        )

    def _refresh_view(self) -> None:
        filters = self._current_filters()
        self._filtered = [e for e in self._entries if self._matches(e, filters)]
        self._refresh_status()

        # Stage strip: explicit Known=false when no stage events match selected batch/Saga.
        strip = build_stage_strip(
            self._entries,
            batch_id=filters["batch_id"] or None,
            saga_id=filters["saga_id"] or None,
        )
        strip_text = Text()
        strip_text.append("Этапы: ", style=f"bold {brand.PALETTE['primary']}")
        if not strip.known:
            strip_text.append(
                "○ Неизвестно (Known=false): событий этапов для выбранного batch/Saga нет.",
                style=brand.PALETTE["muted"],
            )
        else:
            for idx, item in enumerate(strip.stages):
                if idx:
                    strip_text.append("  ")
                glyph = _STAGE_GLYPHS.get(item.status, "○")
                color = brand.STATUS_COLORS.get(item.status, brand.PALETTE["muted"])
                strip_text.append(f"{glyph} {item.stage} ({item.count})", style=color)
        self.query_one("#telemetry-stage-strip", Static).update(strip_text)

        # Saga tree.
        sagas = build_saga_tree(self._entries, batch_id=filters["batch_id"] or None)
        saga_text = Text()
        saga_text.append("Дерево Saga\n", style=f"bold {brand.PALETTE['primary']}")
        if not sagas:
            saga_text.append("Событий Saga в буфере нет.", style=brand.PALETTE["muted"])
        else:
            for node in sagas:
                glyph = _STAGE_GLYPHS.get(node.status, "○")
                color = brand.STATUS_COLORS.get(node.status, brand.PALETTE["muted"])
                saga_text.append(
                    f"{glyph} {node.saga_id} ({node.count})\n", style=color
                )
                if node.steps:
                    saga_text.append(
                        f"  {' → '.join(node.steps)}\n", style=brand.PALETTE["muted"]
                    )
        self.query_one("#telemetry-saga-tree", Static).update(saga_text)

        # Log rows.
        option_list = self.query_one("#telemetry-list", OptionList)
        option_list.clear_options()
        for idx, entry in enumerate(self._filtered):
            option_list.add_option(Option(format_log_row(entry), id=str(idx)))
        if self._filtered:
            selected = (
                self._selected_index
                if self._selected_index is not None
                and self._selected_index < len(self._filtered)
                else 0
            )
            option_list.highlighted = selected
            self._selected_index = selected
        else:
            self._selected_index = None

    def _highlighted_entry(self) -> dict[str, object] | None:
        option_list = self.query_one("#telemetry-list", OptionList)
        idx = option_list.highlighted
        if idx is None or not (0 <= idx < len(self._filtered)):
            return None
        return self._filtered[idx]

    def action_toggle_pause(self) -> None:
        target = not self._paused
        self._paused = target
        sub = self._subscription
        if sub is not None:
            if target:
                sub.pause()
            else:
                sub.resume()
        self._refresh_status()

    def action_inspect_selected(self) -> None:
        entry = self._highlighted_entry()
        if entry is None:
            return
        self.query_one("#telemetry-detail", Static).update(format_log_details(entry))

    def action_filter_correlation(self) -> None:
        entry = self._highlighted_entry()
        if entry is None:
            return
        corr = entry.get("correlation_id")
        if isinstance(corr, str) and corr.strip():
            self.query_one("#telemetry-corr", Input).value = corr.strip()
            self._refresh_view()

    def action_clear_filters(self) -> None:
        self._dispatch = ""
        self.query_one("#telemetry-level", Select).value = ""
        for selector in (
            "#telemetry-batch",
            "#telemetry-source-context",
            "#telemetry-saga",
            "#telemetry-epic",
            "#telemetry-ticket",
            "#telemetry-corr",
            "#telemetry-search",
        ):
            self.query_one(selector, Input).value = ""
        self._refresh_view()

    def action_copy_line(self) -> None:
        entry = self._highlighted_entry()
        if entry is None:
            return
        self.app.copy_to_clipboard(plain_log_line(entry))

    def action_reconnect(self) -> None:
        self._start_stream()

    @on(Button.Pressed, "#telemetry-pause")
    def _on_pause_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_toggle_pause()

    @on(Button.Pressed, "#telemetry-clear")
    def _on_clear_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_clear_filters()

    @on(Input.Changed)
    def _on_filter_changed(self, _event: Input.Changed) -> None:
        self._refresh_view()

    @on(Select.Changed, "#telemetry-level")
    def _on_level_changed(self, _event: Select.Changed) -> None:
        self._refresh_view()

    @on(OptionList.OptionSelected, "#telemetry-list")
    def _on_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._selected_index = event.option_index
        self.action_inspect_selected()
