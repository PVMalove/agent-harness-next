"""Regression tests for live WebSocket role-transition updates in Console backend and TUI (#1492)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable

import pytest

from harness.console.backend.application.events import OrchestrationEvents
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.application.snapshots import SnapshotService
from harness.console.backend.composition import compose
from harness.console.backend.domain.events import BatchFacts, Observation
from harness.console.backend.infrastructure.event_journal import opener
from harness.console.kernel import reports as console_reports
from harness.console.kernel.batch_history import History, HistoryBatch, ProgressSegment
from harness.console.kernel.home_snapshot import (
    SCHEMA_VERSION,
    HealthCounters,
    HomeSnapshot,
    MemoryCard,
    RepoMapCard,
)
from harness.console.tui.client import OrchestrationView
from harness.console.tui.screens.orchestration import OrchestrationScreen


class _FakeReader:
    def __init__(self) -> None:
        self.observations: list[Observation] = []
        self.index = 0

    def read(self) -> Observation:
        obs = self.observations[min(self.index, len(self.observations) - 1)]
        if self.index < len(self.observations) - 1:
            self.index += 1
        return obs


def _obs(dispatch_id: str, role: str, state: str) -> Observation:
    return Observation(
        store="runtime-store",
        batches={
            "batch-1": BatchFacts(
                ticket="#1",
                state="active",
                branch="feature/issue-1-demo",
                created_at="2026-12-14T10:00:00+00:00",
                dispatches=((dispatch_id, role, state),),
                decisions=(),
                auto_decisions=(),
                auto_stop=None,
            )
        },
        dispatch_states={dispatch_id: state},
        qa_outcomes={},
    )


def test_orchestration_events_invalidate_screen_and_home_caches(tmp_path: Path) -> None:
    async def scenario() -> None:
        reader = _FakeReader()
        reader.observations = [
            _obs("d-1", "developer", "dispatched"),
            _obs("d-2", "code-review", "dispatched"),
        ]
        now_time = [100.0]
        ledger_calls = 0
        home_calls = 0

        def collect_ledger(_repo: Path) -> console_reports.LedgerView:
            nonlocal ledger_calls
            ledger_calls += 1
            return console_reports.LedgerView(unavailable=f"rev-{ledger_calls}")

        def collect_home(_repo: Path) -> HomeSnapshot:
            nonlocal home_calls
            home_calls += 1
            return HomeSnapshot(
                version=SCHEMA_VERSION,
                health=HealthCounters(ok=1, warn=0, fail=0, skipped=0),
                problems=(),
                problems_total=0,
                harness_version="2.2.1",
                drift="clean",
                active_batches=home_calls,
                repo_map=RepoMapCard(tier="full", message="ok", head_map=None),
                memory=MemoryCard(state=None, policy=None),
            )

        events = OrchestrationEvents(
            tmp_path,
            reader=reader,
            open_journal=opener(tmp_path, path=tmp_path / "events.jsonl"),
            now=lambda: "2026-12-14T10:00:00+00:00",
            interval=60.0,
        )

        def read_lock(_repo: Path) -> dict[str, object]:
            return {"held": False}

        screens = ScreenService(
            tmp_path,
            ttl=60.0,
            clock=lambda: now_time[0],
            ledger=collect_ledger,
            ledger_online=collect_ledger,
            lock=read_lock,
            recovery=type("_Recovery", (), {"history": lambda _s, _r: History()})(),
            route=type("_Route", (), {})(),
            publish_git=type(
                "_Git",
                (),
                {
                    "branch_exists": lambda _s, _b: False,
                    "is_ancestor": lambda _s, _a, _b: False,
                    "ahead_count": lambda _s, _a, _b: 0,
                },
            )(),
        )
        snapshots = SnapshotService(
            tmp_path,
            ttl=60.0,
            clock=lambda: now_time[0],
            collect=collect_home,
            collect_online=collect_home,
        )
        compose(tmp_path, snapshots=snapshots, events=events, screens=screens)

        # Prime caches at initial state (rev-1)
        await events._poll()
        first_screen = await screens.orchestration(force=False)
        first_home = await snapshots.home(force=False)
        assert first_screen.cached is False
        assert first_home.cached is False
        assert ledger_calls == 1
        assert home_calls == 1

        # Without a role transition, cache stays warm.
        cached_screen = await screens.orchestration(force=False)
        cached_home = await snapshots.home(force=False)
        assert cached_screen.cached is True
        assert cached_home.cached is True

        # Role transitions from developer -> code-review in the next poll.
        await events._poll()
        after_screen = await screens.orchestration(force=False)
        after_home = await snapshots.home(force=False)
        assert after_screen.cached is False
        assert after_home.cached is False
        assert ledger_calls == 2
        assert home_calls == 2
        await events.close()

    asyncio.run(scenario())


class _FakeTuiClient:
    def __init__(self, views: list[OrchestrationView]) -> None:
        self._views = views
        self._index = 0
        self.callbacks: list[Callable[[list[dict[str, object]]], None]] = []
        self.unsubscribed = False

    def orchestration(self, *, force: bool = False) -> OrchestrationView:
        del force
        view = self._views[min(self._index, len(self._views) - 1)]
        return view

    def ledger_lock(self) -> dict[str, object]:
        return {"held": False}

    def subscribe_orchestration(
        self, on_events: Callable[[list[dict[str, object]]], None]
    ) -> Callable[[], None]:
        self.callbacks.append(on_events)

        def stop() -> None:
            self.unsubscribed = True

        return stop

    def push_transition(self) -> None:
        self._index = min(self._index + 1, len(self._views) - 1)
        for cb in list(self.callbacks):
            cb(
                [
                    {
                        "event": "dispatch.transition",
                        "role": "code-review",
                        "to": "dispatched",
                    }
                ]
            )


def _tui_view(role: str) -> OrchestrationView:
    batch = HistoryBatch(
        batch_id="batch-1",
        ticket="#1",
        branch="feature/issue-1-demo",
        state="active",
        created_at="2026-12-14T10:00:00+00:00",
        terminal=False,
        dispatches=1,
        open_dispatches=1,
        next_action="",
        progress=(ProgressSegment(role=role, status="running", attempts=1),),
    )
    return OrchestrationView(
        ledger=console_reports.LedgerView(),
        lock={"held": False},
        lock_error=None,
        history=History(batches=(batch,)),
    )


def test_tui_orchestration_screen_refreshes_on_live_ws_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _FakeTuiClient([_tui_view("developer"), _tui_view("code-review")])
    screen = OrchestrationScreen(
        tmp_path,
        client=client,  # type: ignore[arg-type]
        lock_refresh_seconds=60.0,
    )
    reloads: list[bool] = []
    monkeypatch.setattr(screen, "set_interval", lambda *_a, **_k: None)
    monkeypatch.setattr(screen, "call_after_refresh", lambda *_a, **_k: None)
    monkeypatch.setattr(
        screen,
        "_start_reload",
        lambda *, preserve_selection: reloads.append(preserve_selection),
    )
    monkeypatch.setattr(
        "harness.console.tui.screens.orchestration.call_from_worker",
        lambda _screen, fn: fn(),
    )

    screen.on_mount()
    assert reloads == [False]
    assert (
        client.callbacks
    ), "OrchestrationScreen must subscribe to live orchestration events"

    client.push_transition()
    assert reloads == [False, True]

    screen.on_unmount()
    assert client.unsubscribed is True


def test_tui_client_subscribe_orchestration_streams_events_and_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import websockets.sync.client as ws_sync
    from harness.console.kernel.discovery import ServerEndpoint
    from harness.console.tui.client import ConsoleClient

    sent: list[dict[str, object]] = []
    received_events: list[list[dict[str, object]]] = []
    got_event = threading.Event()
    closed = threading.Event()

    class _FakeConn:
        def __init__(self) -> None:
            self._frames = [
                json.dumps(
                    {
                        "v": 1,
                        "id": "tui-orch-sub",
                        "type": "orchestration.subscribe",
                        "ok": True,
                        "kind": "source",
                        "cursor": "0123456789abcdef-1",
                        "source": {"state": "available", "store": "runtime-store"},
                    }
                ),
                json.dumps(
                    {
                        "v": 1,
                        "id": "tui-orch-sub",
                        "type": "orchestration.subscribe",
                        "ok": True,
                        "kind": "events",
                        "cursor": "0123456789abcdef-2",
                        "events": [
                            {
                                "seq": 2,
                                "event": "dispatch.transition",
                                "batch_id": "batch-1",
                                "role": "code-review",
                                "to": "dispatched",
                            }
                        ],
                    }
                ),
            ]

        def send(self, payload: str) -> None:
            sent.append(json.loads(payload))

        def recv(self, timeout: float | None = None) -> str:
            if self._frames:
                return self._frames.pop(0)
            closed.wait(timeout or 0.1)
            raise TimeoutError

        def close(self) -> None:
            closed.set()

    monkeypatch.setattr(ws_sync, "connect", lambda *_a, **_k: _FakeConn())
    client = ConsoleClient(
        connection=object(),  # type: ignore[arg-type]
        endpoint=ServerEndpoint(port=18765, token="tok"),
    )

    def on_events(items: list[dict[str, object]]) -> None:
        received_events.append(items)
        got_event.set()

    stop = client.subscribe_orchestration(on_events)
    try:
        assert got_event.wait(
            timeout=2.0
        ), "expected live event from subscribe_orchestration"
    finally:
        stop()

    assert sent and sent[0]["type"] == "orchestration.subscribe"
    assert received_events == [
        [
            {
                "seq": 2,
                "event": "dispatch.transition",
                "batch_id": "batch-1",
                "role": "code-review",
                "to": "dispatched",
            }
        ]
    ]
    assert closed.is_set()
