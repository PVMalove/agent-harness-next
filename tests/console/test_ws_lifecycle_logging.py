"""Tests for structured `/ws` lifecycle logging: open, clean close, non-text refusal (1003),
unhandled handler failure (1011), and slow-send/slot backpressure with correlation_id."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import cast

from fastapi import FastAPI

from harness.console.backend.api.request_router import (
    MAX_SUBSCRIPTIONS,
    RequestRouter,
)
from harness.console.backend.api.security import SecurityMiddleware
from harness.console.backend.api.websocket import register_websocket
from harness.console.backend.application.decisions import DecisionService
from harness.console.backend.application.events import OrchestrationEvents
from harness.console.backend.application.jobs import JobService
from harness.console.backend.application.live_steps import LiveSteps
from harness.console.backend.application.logs import LogStreamService
from harness.console.backend.application.ports import RuntimeTelemetryBatch
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.application.snapshots import SnapshotService
from harness.console.backend.application.worker_steps import WorkerStepsQuery
from harness.console.backend.domain.logs import LogEvent
from harness.console.backend.infrastructure.logging_setup import configure_logging

from ._asgi_ws import AsgiWebSocket, Message

PORT = 43211
TOKEN = "ws-lifecycle-token-1592"


class _CollectingSink:
    def __init__(self) -> None:
        self.events: list[LogEvent] = []

    def publish(self, event: LogEvent) -> None:
        self.events.append(event)


class _EmptyTelemetry:
    def read_new(
        self, cursor: str | None = None, *, limit: int = 200
    ) -> RuntimeTelemetryBatch:
        return RuntimeTelemetryBatch("unavailable", "not_present", (), cursor)

    def close(self) -> None:
        return None


class _FakeRuntime:
    def __init__(self, router: RequestRouter) -> None:
        self.port = PORT
        self.token = TOKEN
        self.closing = False
        self.static_root = Path("/nonexistent")
        self.router = router

    def client_opened(self) -> None:
        return None

    def client_closed(self) -> None:
        return None


def _build_app(
    runtime: _FakeRuntime, *, slow_send_seconds: float = 1.0
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    register_websocket(app, runtime, slow_send_seconds=slow_send_seconds)
    app.add_middleware(SecurityMiddleware, runtime=runtime)
    return app


def _make_router(logs: LogStreamService | None = None) -> RequestRouter:
    return RequestRouter(
        cast(SnapshotService, object()),
        cast(JobService, object()),
        cast(DecisionService, object()),
        cast(OrchestrationEvents, object()),
        cast(ScreenService, object()),
        cast(WorkerStepsQuery, object()),
        cast(LiveSteps, object()),
        logs=logs,
    )


def _capture(tmp_path: Path, sink: _CollectingSink) -> object:
    return configure_logging(
        tmp_path,
        sink=sink,
        config={
            "minimum_level": {"default": "Debug", "override": {}},
            "enrich": ["correlation_id"],
            "redact_secrets": True,
            "redirect_in_tui": True,
            "write_to": {"file": {"enabled": False}, "sqlite": {"enabled": False}},
        },
    )


def test_ws_open_and_clean_close_log_structured_events(tmp_path: Path) -> None:
    sink = _CollectingSink()
    handle = _capture(tmp_path, sink)
    try:
        runtime = _FakeRuntime(_make_router())
        app = _build_app(runtime)

        async def scenario() -> None:
            async with AsgiWebSocket(app, PORT, TOKEN):
                await asyncio.sleep(0)

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    ws_events = [
        e
        for e in sink.events
        if e.source_context == "harness.console.backend.api.websocket"
    ]
    events_by_name = {e.properties.get("event"): e for e in ws_events}
    assert "ws.open" in events_by_name
    assert "ws.close" in events_by_name
    opened = events_by_name["ws.open"]
    closed = events_by_name["ws.close"]
    assert opened.level == "Information"
    assert closed.level == "Information"
    assert closed.properties.get("close_code") == 1000
    assert closed.properties.get("reason") == "clean"
    assert opened.correlation_id is not None
    assert opened.correlation_id.startswith("ws-")
    assert closed.correlation_id == opened.correlation_id


def test_ws_non_text_frame_closes_1003_and_logs_warning(tmp_path: Path) -> None:
    sink = _CollectingSink()
    handle = _capture(tmp_path, sink)
    try:
        runtime = _FakeRuntime(_make_router())
        app = _build_app(runtime)
        outgoing: list[Message] = []

        async def scenario() -> None:
            incoming: asyncio.Queue[Message] = asyncio.Queue()
            out_q: asyncio.Queue[Message] = asyncio.Queue()
            scope: Message = {
                "type": "websocket",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "ws",
                "http_version": "1.1",
                "path": "/ws",
                "raw_path": b"/ws",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", f"127.0.0.1:{PORT}".encode()),
                    (b"authorization", f"Bearer {TOKEN}".encode()),
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", PORT),
                "subprotocols": [],
                "extensions": {},
                "state": {},
            }
            await incoming.put({"type": "websocket.connect"})
            await incoming.put({"type": "websocket.receive", "bytes": b"\x00\x01"})

            async def recv() -> Message:
                return await incoming.get()

            async def send(msg: Message) -> None:
                outgoing.append(msg)
                await out_q.put(msg)

            await app(scope, recv, send)

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    close_frames = [m for m in outgoing if m["type"] == "websocket.close"]
    assert len(close_frames) == 1
    assert close_frames[0]["code"] == 1003
    assert close_frames[0]["reason"] == "No application protocol"

    refused = [
        e
        for e in sink.events
        if e.properties.get("event") == "ws.refused_non_text"
    ]
    assert len(refused) == 1
    assert refused[0].level == "Warning"
    assert refused[0].properties.get("close_code") == 1003
    assert refused[0].correlation_id is not None


def test_ws_unhandled_failure_closes_1011_and_logs_error(
    tmp_path: Path, monkeypatch: object
) -> None:
    from harness.console.backend.api import request_router

    sink = _CollectingSink()
    handle = _capture(tmp_path, sink)
    try:

        async def explode(raw: str, snapshots: object, activity: object = None) -> str:
            raise RuntimeError("boom")

        monkeypatch.setattr(request_router, "respond", explode)  # type: ignore[attr-defined]
        runtime = _FakeRuntime(_make_router())
        app = _build_app(runtime)
        outgoing: list[Message] = []

        async def scenario() -> None:
            incoming: asyncio.Queue[Message] = asyncio.Queue()
            out_q: asyncio.Queue[Message] = asyncio.Queue()
            scope: Message = {
                "type": "websocket",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "ws",
                "http_version": "1.1",
                "path": "/ws",
                "raw_path": b"/ws",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", f"127.0.0.1:{PORT}".encode()),
                    (b"authorization", f"Bearer {TOKEN}".encode()),
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", PORT),
                "subprotocols": [],
                "extensions": {},
                "state": {},
            }
            await incoming.put({"type": "websocket.connect"})
            await incoming.put(
                {
                    "type": "websocket.receive",
                    "text": json.dumps({"id": 1, "type": "home.snapshot"}),
                }
            )

            async def recv() -> Message:
                return await incoming.get()

            async def send(msg: Message) -> None:
                outgoing.append(msg)
                await out_q.put(msg)

            task = asyncio.create_task(app(scope, recv, send))
            for _ in range(10):
                await asyncio.sleep(0.02)
                if any(m["type"] == "websocket.close" for m in outgoing):
                    break
            await incoming.put({"type": "websocket.disconnect", "code": 1000})
            await task

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    close_frames = [m for m in outgoing if m["type"] == "websocket.close"]
    assert len(close_frames) == 1
    assert close_frames[0]["code"] == 1011

    errors = [e for e in sink.events if e.properties.get("event") == "ws.error"]
    assert len(errors) == 1
    assert errors[0].level == "Error"
    assert errors[0].properties.get("close_code") == 1011
    assert errors[0].correlation_id is not None


def test_ws_slow_send_and_slot_overflow_log_backpressure_warnings(
    tmp_path: Path,
) -> None:
    sink = _CollectingSink()
    handle = _capture(tmp_path, sink)
    try:
        logs = LogStreamService(runtime_source=_EmptyTelemetry())
        runtime = _FakeRuntime(_make_router(logs))
        app = _build_app(runtime, slow_send_seconds=0.0)

        async def scenario() -> None:
            async with AsgiWebSocket(app, PORT, TOKEN) as socket:
                for idx in range(MAX_SUBSCRIPTIONS + 1):
                    await socket.send_text(
                        json.dumps(
                            {
                                "id": f"l-{idx}",
                                "type": "logs.subscribe",
                                "backlog": 0,
                            }
                        )
                    )
                for _ in range(MAX_SUBSCRIPTIONS + 1):
                    await socket.receive_text()

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    bp = [e for e in sink.events if e.properties.get("event") == "ws.backpressure"]
    reasons = {str(e.properties.get("reason")) for e in bp}
    assert "slow_send" in reasons
    assert "subscription_slots_full" in reasons
    assert all(e.level == "Warning" for e in bp)
    assert all(e.correlation_id is not None for e in bp)
    # Every correlation_id matches the connection's ws-open event.
    opened = next(e for e in sink.events if e.properties.get("event") == "ws.open")
    assert all(e.correlation_id == opened.correlation_id for e in bp)
    assert logging.getLogger("harness.console.backend.api.websocket").name == (
        "harness.console.backend.api.websocket"
    )
