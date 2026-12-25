"""Unit tests for TelemetryScreen and entry points from Orchestration/WorkerObservation."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.text import Text
from textual.widgets import Button, Input, OptionList, Select, Static

from harness.console.kernel import brand
from harness.console.tui.screens.orchestration import OrchestrationScreen
from harness.console.tui.screens.telemetry import MAX_TUI_LOG_ENTRIES, TelemetryScreen
from harness.console.tui.screens.worker_observation import WorkerObservationScreen

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class _FakeSubscription:
    def __init__(self) -> None:
        self.paused_calls = 0
        self.resumed_calls = 0
        self.stopped = False

    def pause(self) -> bool:
        self.paused_calls += 1
        return True

    def resume(self) -> bool:
        self.resumed_calls += 1
        return True

    def stop(self) -> None:
        self.stopped = True


class _FakeLogClient:
    def __init__(self) -> None:
        self.subscription = _FakeSubscription()
        self.started = 0

    def subscribe_logs(
        self,
        *,
        on_state: object = None,
        on_entries: object = None,
        on_error: object = None,
        backlog: int = 500,
        cursor: int | None = None,
    ) -> _FakeSubscription:
        self.started += 1
        if callable(on_state):
            on_state(0, False, "available", None)
        return self.subscription


class _FakeStatic:
    def __init__(self) -> None:
        self.value: object = ""

    def update(self, content: object) -> None:
        self.value = content


class _FakeButton:
    def __init__(self) -> None:
        self.label = ""


class _FakeInput:
    def __init__(self, value: str = "") -> None:
        self.value = value


class _FakeSelect:
    def __init__(self, value: str = "") -> None:
        self.value = value


class _FakeOptionList:
    def __init__(self) -> None:
        self.options: list[object] = []
        self.highlighted: int | None = None

    def clear_options(self) -> None:
        self.options.clear()

    def add_option(self, option: object) -> None:
        self.options.append(option)


class _FakeApp:
    def __init__(self, client: object = None) -> None:
        self.home_client = client
        self.pushed: list[object] = []
        self.copied: list[str] = []

    def push_screen(self, screen: object) -> None:
        self.pushed.append(screen)

    def copy_to_clipboard(self, text: str) -> None:
        self.copied.append(text)


def _wire_screen(
    screen: TelemetryScreen, *, batch: str = "", monkeypatch: object
) -> dict[str, object]:
    widgets: dict[str, object] = {
        "#telemetry-status-text": _FakeStatic(),
        "#telemetry-pause": _FakeButton(),
        "#telemetry-stage-strip": _FakeStatic(),
        "#telemetry-saga-tree": _FakeStatic(),
        "#telemetry-detail": _FakeStatic(),
        "#telemetry-list": _FakeOptionList(),
        "#telemetry-level": _FakeSelect(""),
        "#telemetry-batch": _FakeInput(batch),
        "#telemetry-source-context": _FakeInput(""),
        "#telemetry-saga": _FakeInput(""),
        "#telemetry-epic": _FakeInput(""),
        "#telemetry-ticket": _FakeInput(""),
        "#telemetry-corr": _FakeInput(""),
        "#telemetry-search": _FakeInput(""),
    }

    def fake_query_one(selector: str, _type: object = None) -> object:
        return widgets[selector]

    monkeypatch.setattr(screen, "query_one", fake_query_one)  # type: ignore[attr-defined]
    app = _FakeApp(screen._client)
    monkeypatch.setattr(TelemetryScreen, "app", property(lambda _self: app))  # type: ignore[attr-defined]
    widgets["_app"] = app
    return widgets


def test_telemetry_screen_shows_known_false_without_stage_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeLogClient()
    screen = TelemetryScreen(
        Path("/tmp/repo"),
        client,  # type: ignore[arg-type]
        batch="batch-1",
        initial_entries=[
            {
                "seq": 1,
                "timestamp": "2026-12-25T10:00:00Z",
                "level": "Information",
                "source_context": "console.http",
                "source": "console",
                "batch_id": "batch-1",
                "message": "ping",
                "properties": {},
            }
        ],
    )
    widgets = _wire_screen(screen, batch="batch-1", monkeypatch=monkeypatch)
    screen._refresh_view()
    strip = widgets["#telemetry-stage-strip"].value  # type: ignore[attr-defined]
    assert isinstance(strip, Text)
    assert "Known=false" in strip.plain
    assert "Неизвестно" in strip.plain

    # Verify subscription cleanup on unmount.
    screen._subscription = client.subscription  # type: ignore[assignment]
    screen.on_unmount()
    assert client.subscription.stopped is True


def test_telemetry_screen_renders_levels_pauses_filters_inspects_and_copies_plain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeLogClient()
    entries = [
        {
            "seq": index + 1,
            "timestamp": f"2026-12-25T10:00:0{index}Z",
            "level": level,
            "source_context": "runtime.saga",
            "source": "runtime",
            "batch_id": "batch-1",
            "saga_id": "saga-1",
            "step_id": "verify" if level == "Error" else "plan",
            "correlation_id": "corr-err" if level == "Error" else "corr-ok",
            "message": f"\x1b[31mmsg-{level}\x1b[0m",
            "properties": {
                "role": "developer",
                "status": "completed" if level == "Information" else "error",
                **({"exception": "RuntimeError: boom"} if level == "Error" else {}),
            },
        }
        for index, level in enumerate(brand.LOG_LEVELS)
    ]
    screen = TelemetryScreen(
        Path("/tmp/repo"),
        client,  # type: ignore[arg-type]
        batch="batch-1",
    )
    widgets = _wire_screen(screen, batch="batch-1", monkeypatch=monkeypatch)
    screen._subscription = client.subscription  # type: ignore[assignment]
    screen.ingest_entries(entries, dropped=2)

    option_list = widgets["#telemetry-list"]
    assert isinstance(option_list, _FakeOptionList)
    assert len(option_list.options) == 6
    assert "пропущено: 2" in str(widgets["#telemetry-status-text"].value)  # type: ignore[attr-defined]

    strip = widgets["#telemetry-stage-strip"].value  # type: ignore[attr-defined]
    assert isinstance(strip, Text)
    assert "Known=false" not in strip.plain
    assert "verify" in strip.plain

    # Pause / resume.
    screen.action_toggle_pause()
    assert client.subscription.paused_calls == 1
    assert widgets["#telemetry-pause"].label == "Возобновить"  # type: ignore[attr-defined]
    screen.action_toggle_pause()
    assert client.subscription.resumed_calls == 1
    assert widgets["#telemetry-pause"].label == "Пауза"  # type: ignore[attr-defined]

    # Inspect selected Error row (index 4) and copy ANSI-free plain line.
    option_list.highlighted = 4
    screen.action_inspect_selected()
    detail = widgets["#telemetry-detail"].value  # type: ignore[attr-defined]
    assert isinstance(detail, Text)
    assert "RuntimeError: boom" in detail.plain

    app = widgets["_app"]
    assert isinstance(app, _FakeApp)
    screen.action_copy_line()
    assert len(app.copied) == 1
    assert not _ANSI_RE.search(app.copied[0])
    assert "msg-Error" in app.copied[0]

    # Filter by correlation_id and reset.
    screen.action_filter_correlation()
    assert len(option_list.options) == 1
    screen.action_clear_filters()
    assert len(option_list.options) == 6


def test_orchestration_and_worker_observation_open_telemetry_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeLogClient()
    app = _FakeApp(client)

    orch_screen = OrchestrationScreen(Path("/tmp/repo"), client=client)  # type: ignore[arg-type]
    monkeypatch.setattr(OrchestrationScreen, "app", property(lambda _self: app))
    monkeypatch.setattr(
        "harness.console.tui.screens.orchestration._highlighted_batch",
        lambda _screen: "batch-42",
    )
    orch_screen.action_open_logs_action()
    assert isinstance(app.pushed[-1], TelemetryScreen)
    assert app.pushed[-1]._batch == "batch-42"

    worker_screen = WorkerObservationScreen(
        Path("/tmp/repo"), "dispatch-7", batch="batch-9"
    )
    worker_screen.snapshot = {"batch_id": "batch-9"}
    monkeypatch.setattr(WorkerObservationScreen, "app", property(lambda _self: app))
    worker_screen.action_open_logs()
    assert isinstance(app.pushed[-1], TelemetryScreen)
    assert app.pushed[-1]._batch == "batch-9"
    assert app.pushed[-1]._dispatch == "dispatch-7"
    assert worker_screen.on_button_pressed is not None
    assert (Button, Input, OptionList, Select, Static, SimpleNamespace) is not None


def test_telemetry_screen_trims_seen_seq_with_entry_buffer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = TelemetryScreen(Path("/tmp/repo"))
    _wire_screen(screen, monkeypatch=monkeypatch)

    total = MAX_TUI_LOG_ENTRIES + 50
    entries = [
        {
            "seq": seq,
            "timestamp": "2026-12-25T10:00:00Z",
            "level": "Information",
            "source_context": "runtime.saga",
            "source": "runtime",
            "message": f"entry-{seq}",
            "properties": {},
        }
        for seq in range(total)
    ]
    screen.ingest_entries(entries)

    assert len(screen._entries) == MAX_TUI_LOG_ENTRIES
    assert len(screen._seen_seq) == MAX_TUI_LOG_ENTRIES
    assert 0 not in screen._seen_seq
    assert (total - 1) in screen._seen_seq
