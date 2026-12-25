"""Tests for ``logs.subscribe``, ``logs.pause``, ``logs.resume``, ``MAX_SUBSCRIPTIONS = 6``,
server-side filtering, pause/resume overflow handling, redaction on `/ws`, and schema sync."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import cast

from harness.console.backend.api.app import create_app
from harness.console.backend.api.request_router import (
    MAX_SUBSCRIPTIONS,
    MAX_UNFINISHED_REQUESTS,
    RequestRouter,
)
from harness.console.backend.api.schemas import REPLIES, REQUESTS
from harness.console.backend.application.advisor import AdvisorService
from harness.console.backend.application.decisions import DecisionService
from harness.console.backend.application.events import OrchestrationEvents
from harness.console.backend.application.jobs import JobService
from harness.console.backend.application.live_steps import LiveSteps
from harness.console.backend.application.logs import LogStreamService
from harness.console.backend.application.ports import RuntimeTelemetryBatch
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.application.snapshots import SnapshotService
from harness.console.backend.application.worker_steps import WorkerStepsQuery
from harness.console.backend.domain.logs import LogEvent, LogFilter, utc_now_rfc3339
from harness.console.backend.infrastructure.logging_setup import configure_logging
from harness.console.kernel.protocol import MESSAGE_LIMIT

from ._asgi_ws import AsgiWebSocket

PORT = 43210
TOKEN = "console-test-token-1592"


class _FakeRuntime:
    def __init__(self, router: RequestRouter) -> None:
        self.port = PORT
        self.token = TOKEN
        self.closing = False
        self.static_root = Path("/nonexistent")
        self.router = router
        self.opened = 0
        self.closed = 0

    def client_opened(self) -> None:
        self.opened += 1

    def client_closed(self) -> None:
        self.closed += 1


class _EmptyRuntimeTelemetry:
    def read_new(
        self, cursor: str | None = None, *, limit: int = 200
    ) -> RuntimeTelemetryBatch:
        return RuntimeTelemetryBatch(
            status="unavailable", reason="not_present", events=(), cursor=cursor
        )

    def close(self) -> None:
        return None


class _BlockingJobs:
    async def subscribe(self, job_id: str, cursor: int = 0) -> object:
        await asyncio.sleep(3600)
        return None


def _make_router(logs: LogStreamService) -> RequestRouter:
    return RequestRouter(
        cast(SnapshotService, object()),
        cast(JobService, _BlockingJobs()),
        cast(DecisionService, object()),
        cast(OrchestrationEvents, object()),
        cast(ScreenService, object()),
        cast(WorkerStepsQuery, object()),
        cast(LiveSteps, object()),
        advisor=cast(AdvisorService, None),
        logs=logs,
    )


def _event(
    message: str,
    *,
    level: str = "Information",
    source_context: str = "harness.console.test",
    correlation_id: str | None = None,
    source: str = "console",
) -> LogEvent:
    return LogEvent(
        seq=0,
        timestamp=utc_now_rfc3339(),
        level=cast(
            "LogEvent.__annotations__['level']",  # type: ignore[valid-type]
            level,
        ),
        source_context=source_context,
        message=message,
        source=cast(
            "LogEvent.__annotations__['source']",  # type: ignore[valid-type]
            source,
        ),
        correlation_id=correlation_id,
    )


def test_subscription_and_request_slot_constants() -> None:
    assert MAX_SUBSCRIPTIONS == 6
    assert MAX_UNFINISHED_REQUESTS == 8


def test_five_existing_subscriptions_plus_sixth_logs_subscribe_and_seventh_busy(
    monkeypatch: object,
) -> None:
    from harness.console.backend.api import request_router

    logs = LogStreamService(runtime_source=_EmptyRuntimeTelemetry())
    router = _make_router(logs)
    runtime = _FakeRuntime(router)

    async def hanging_steps(raw: str, steps: LiveSteps):  # type: ignore[no-untyped-def]
        req = json.loads(raw)
        yield json.dumps(
            {
                "v": 1,
                "id": req["id"],
                "type": "steps.subscribe",
                "ok": True,
                "kind": "roster",
                "reset": True,
                "orchestration": "unavailable",
                "dispatches": [],
            }
        )
        await asyncio.sleep(3600)

    monkeypatch.setattr(request_router, "step_replies", hanging_steps)  # type: ignore[attr-defined]

    async def scenario() -> None:
        async with AsgiWebSocket(create_app(runtime), PORT, TOKEN) as socket:
            # Open 5 existing subscriptions (steps.subscribe).
            for idx in range(5):
                await socket.send_text(
                    json.dumps({"id": f"st-{idx}", "type": "steps.subscribe"})
                )
            seen_steps: set[str] = set()
            while len(seen_steps) < 5:
                msg = json.loads(await socket.receive_text())
                assert msg["ok"] is True
                seen_steps.add(str(msg["id"]))

            # Open 6th subscription: logs.subscribe with level/source_context filters.
            sub_req = {
                "id": "logs-1",
                "type": "logs.subscribe",
                "backlog": 0,
                "level": "Warning",
                "source_context": "harness.console.target",
            }
            REQUESTS.validate_python(sub_req)
            await socket.send_text(json.dumps(sub_req))
            state = json.loads(await socket.receive_text())
            REPLIES.validate_python(state)
            assert state["id"] == "logs-1"
            assert state["kind"] == "state"
            assert state["paused"] is False
            assert state["runtime_source"] == "unavailable"
            assert state["runtime_reason"] == "not_present"

            # Attempt 7th subscription -> typed busy refusal without crashing /ws.
            await socket.send_text(
                json.dumps({"id": "st-overflow", "type": "steps.subscribe"})
            )
            busy_msg = json.loads(await socket.receive_text())
            REPLIES.validate_python(busy_msg)
            assert busy_msg["id"] == "st-overflow"
            assert busy_msg["ok"] is False
            assert busy_msg["error"]["code"] == "busy"

            # Pause works inline while all 6 subscription slots are occupied.
            pause_req = {"id": "p-1", "type": "logs.pause", "request_id": "logs-1"}
            REQUESTS.validate_python(pause_req)
            await socket.send_text(json.dumps(pause_req))
            paused = json.loads(await socket.receive_text())
            REPLIES.validate_python(paused)
            assert paused["id"] == "p-1"
            assert paused["ok"] is True
            assert paused["paused"] is True

            # Emit mixed events while paused: non-matching and matching.
            logs.publish(
                _event(
                    "ignored info",
                    level="Information",
                    source_context="harness.console.target",
                )
            )
            logs.publish(
                _event(
                    "ignored wrong ctx",
                    level="Error",
                    source_context="harness.console.other",
                )
            )
            logs.publish(
                _event(
                    "kept warning token=WIRE_SECRET_999",
                    level="Warning",
                    source_context="harness.console.target.sub",
                    correlation_id="ws-42",
                )
            )
            await asyncio.sleep(0.05)

            # Resume inline -> receives ONLY matching redacted event.
            resume_req = {"id": "r-1", "type": "logs.resume", "request_id": "logs-1"}
            REQUESTS.validate_python(resume_req)
            await socket.send_text(json.dumps(resume_req))
            resumed = json.loads(await socket.receive_text())
            REPLIES.validate_python(resumed)
            assert resumed["id"] == "r-1"
            assert resumed["paused"] is False

            entries_msg = json.loads(await socket.receive_text())
            REPLIES.validate_python(entries_msg)
            assert entries_msg["id"] == "logs-1"
            assert entries_msg["kind"] == "entries"
            assert entries_msg["dropped"] == 0
            entries = entries_msg["entries"]
            assert len(entries) == 1
            assert entries[0]["level"] == "Warning"
            assert entries[0]["correlation_id"] == "ws-42"
            assert "WIRE_SECRET_999" not in entries[0]["message"]
            assert "<redacted>" in entries[0]["message"]

    asyncio.run(scenario())


def test_logs_subscribe_reports_dropped_on_ring_buffer_overflow() -> None:
    logs = LogStreamService(buffer_size=5, runtime_source=_EmptyRuntimeTelemetry())
    router = _make_router(logs)
    runtime = _FakeRuntime(router)

    async def scenario() -> None:
        async with AsgiWebSocket(create_app(runtime), PORT, TOKEN) as socket:
            await socket.send_text(
                json.dumps({"id": "l", "type": "logs.subscribe", "backlog": 0})
            )
            state = json.loads(await socket.receive_text())
            assert state["kind"] == "state"

            await socket.send_text(
                json.dumps({"id": "p", "type": "logs.pause", "request_id": "l"})
            )
            assert json.loads(await socket.receive_text())["paused"] is True

            for idx in range(12):
                logs.publish(_event(f"msg-{idx}"))
            await asyncio.sleep(0.05)

            await socket.send_text(
                json.dumps({"id": "r", "type": "logs.resume", "request_id": "l"})
            )
            assert json.loads(await socket.receive_text())["paused"] is False

            batch = json.loads(await socket.receive_text())
            assert batch["kind"] == "entries"
            assert batch["dropped"] == 7
            assert [e["message"] for e in batch["entries"]] == [
                "msg-7",
                "msg-8",
                "msg-9",
                "msg-10",
                "msg-11",
            ]

    asyncio.run(scenario())


def test_logs_subscribe_redacts_secrets_from_python_logger_end_to_end(
    tmp_path: Path,
) -> None:
    logs = LogStreamService(
        runtime_source=_EmptyRuntimeTelemetry(),
        secret_supplier=lambda: ("RUNTIME_TOKEN_ABCDE",),
    )
    router = _make_router(logs)
    runtime = _FakeRuntime(router)
    handle = configure_logging(
        tmp_path,
        sink=logs,
        secret_supplier=lambda: ("RUNTIME_TOKEN_ABCDE",),
        config={
            "minimum_level": {"default": "Debug", "override": {}},
            "enrich": ["correlation_id", "dispatch_id"],
            "redact_secrets": True,
            "redirect_in_tui": True,
            "write_to": {
                "file": {"enabled": False},
                "sqlite": {"enabled": False},
            },
        },
    )
    try:

        async def scenario() -> None:
            async with AsgiWebSocket(create_app(runtime), PORT, TOKEN) as socket:
                await socket.send_text(
                    json.dumps({"id": "stream", "type": "logs.subscribe", "backlog": 0})
                )
                assert json.loads(await socket.receive_text())["kind"] == "state"
                logging.getLogger("harness.console.e2e").warning(
                    "leak attempt RUNTIME_TOKEN_ABCDE password=PW_SECRET_12"
                )
                frame = json.loads(await socket.receive_text())
                assert frame["kind"] == "entries"
                assert len(frame["entries"]) == 1
                msg = frame["entries"][0]["message"]
                assert "RUNTIME_TOKEN_ABCDE" not in msg
                assert "PW_SECRET_12" not in msg
                assert "<redacted>" in msg

        asyncio.run(scenario())
    finally:
        handle.close()


def test_logs_subscribe_chunks_large_backlog_below_message_limit() -> None:
    logs = LogStreamService(buffer_size=100, runtime_source=_EmptyRuntimeTelemetry())
    for idx in range(30):
        logs.publish(_event(f"{idx}-" + "a" * 4000))
    router = _make_router(logs)
    runtime = _FakeRuntime(router)

    async def scenario() -> None:
        async with AsgiWebSocket(create_app(runtime), PORT, TOKEN) as socket:
            await socket.send_text(
                json.dumps({"id": "big", "type": "logs.subscribe", "backlog": 30})
            )
            state = json.loads(await socket.receive_text())
            assert state["kind"] == "state"
            received = 0
            while received < 30:
                raw = await socket.receive_text()
                assert len(raw.encode("utf-8")) <= MESSAGE_LIMIT
                frame = json.loads(raw)
                assert frame["kind"] == "entries"
                received += len(frame["entries"])
            assert received == 30

    asyncio.run(scenario())


def test_logs_subscribe_refuses_duplicate_id_and_unknown_pause_id() -> None:
    logs = LogStreamService(runtime_source=_EmptyRuntimeTelemetry())
    router = _make_router(logs)
    runtime = _FakeRuntime(router)

    async def scenario() -> None:
        async with AsgiWebSocket(create_app(runtime), PORT, TOKEN) as socket:
            await socket.send_text(
                json.dumps({"id": "dup", "type": "logs.subscribe", "backlog": 0})
            )
            assert json.loads(await socket.receive_text())["kind"] == "state"

            await socket.send_text(
                json.dumps({"id": "dup", "type": "logs.subscribe", "backlog": 0})
            )
            err = json.loads(await socket.receive_text())
            assert err["ok"] is False
            assert err["error"]["code"] == "bad_request"

            await socket.send_text(
                json.dumps(
                    {"id": "p-miss", "type": "logs.pause", "request_id": "missing"}
                )
            )
            not_found = json.loads(await socket.receive_text())
            assert not_found["ok"] is False
            assert not_found["error"]["code"] == "not_found"

    asyncio.run(scenario())


def test_log_filter_search_matches_message() -> None:
    filt = LogFilter(search="needle")
    assert filt.matches(_event("found the Needle here"))
    assert not filt.matches(_event("nothing here"))
