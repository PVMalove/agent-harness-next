"""Verify that every defensive refusal and guard in console logging, ``logs.subscribe``,
runtime telemetry, and ``/ws`` logs at ``Warning`` or ``Error`` (never ``Debug``/``Verbose``),
and validate the ADR 0053 changelog fragment ``changelog.d/1592.md``."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import cast

from harness.console.backend.api.protocol import logs as logs_protocol
from harness.console.backend.api.request_router import (
    MAX_SUBSCRIPTIONS,
    MAX_UNFINISHED_REQUESTS,
    RequestRouter,
)
from harness.console.backend.application.decisions import DecisionService
from harness.console.backend.application.events import OrchestrationEvents
from harness.console.backend.application.jobs import JobService
from harness.console.backend.application.live_steps import LiveSteps
from harness.console.backend.application.logs import LogStreamService
from harness.console.backend.application.ports import RuntimeTelemetryBatch
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.application.snapshots import SnapshotService
from harness.console.backend.application.worker_steps import WorkerStepsQuery
from harness.console.backend.domain.logs import (
    LEVEL_TO_STDLIB,
    LogEvent,
    LogFilter,
    utc_now_rfc3339,
)
from harness.console.backend.infrastructure.logging_setup import configure_logging
from harness.console.backend.infrastructure.runtime_telemetry import (
    RUNTIME_LOGS_SUBDIR,
    FileAndSqliteRuntimeTelemetrySource,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _attach(tmp_path: Path, sink: _CollectingSink) -> object:
    return configure_logging(
        tmp_path,
        sink=sink,
        config={
            "minimum_level": {"default": "Verbose", "override": {}},
            "enrich": ["correlation_id"],
            "redact_secrets": True,
            "redirect_in_tui": True,
            "write_to": {"file": {"enabled": False}, "sqlite": {"enabled": False}},
        },
    )


def _assert_warn_or_error(events: list[LogEvent], expected_event: str) -> None:
    matched = [e for e in events if e.properties.get("event") == expected_event]
    assert matched, f"Expected event={expected_event!r}, got {[e.properties.get('event') for e in events]}"
    for entry in matched:
        assert (
            LEVEL_TO_STDLIB[entry.level] >= 30
        ), f"Event {expected_event!r} logged at {entry.level}, expected Warning/Error"


def test_router_slot_refusals_log_warning_not_debug(tmp_path: Path) -> None:
    sink = _CollectingSink()
    handle = _attach(tmp_path, sink)
    try:

        async def scenario() -> None:
            logs = LogStreamService(runtime_source=_EmptyTelemetry())
            router = RequestRouter(
                cast(SnapshotService, object()),
                cast(JobService, object()),
                cast(DecisionService, object()),
                cast(OrchestrationEvents, object()),
                cast(ScreenService, object()),
                cast(WorkerStepsQuery, object()),
                cast(LiveSteps, object()),
                logs=logs,
            )
            sent: list[str] = []

            async def send(reply: str) -> bool:
                sent.append(reply)
                return True

            conn = router.open(send)
            for idx in range(MAX_SUBSCRIPTIONS + 1):
                await conn.submit(
                    json.dumps(
                        {"id": f"sub-{idx}", "type": "logs.subscribe", "backlog": 0}
                    )
                )
            await asyncio.sleep(0.02)

            # Occupy request slots using a blocking coroutine patch on _answer.
            gate = asyncio.Event()

            async def hold(raw: str, kind: str | None) -> None:
                await gate.wait()

            conn._answer = hold  # type: ignore[method-assign]
            for idx in range(MAX_UNFINISHED_REQUESTS + 1):
                await conn.submit(
                    json.dumps({"id": f"req-{idx}", "type": "home.snapshot"})
                )
            gate.set()
            await conn.aclose()

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    _assert_warn_or_error(sink.events, "ws.backpressure")
    reasons = {
        str(e.properties.get("reason"))
        for e in sink.events
        if e.properties.get("event") == "ws.backpressure"
    }
    assert "subscription_slots_full" in reasons
    assert "request_slots_full" in reasons


def test_logs_protocol_guards_and_overflow_log_warning_not_debug(
    tmp_path: Path,
) -> None:
    sink = _CollectingSink()
    handle = _attach(tmp_path, sink)
    try:

        async def scenario() -> None:
            logs = LogStreamService(buffer_size=2, runtime_source=_EmptyTelemetry())
            controls: logs_protocol.LogControls = {}

            # Invalid logs.subscribe without id.
            out = [
                m
                async for m in logs_protocol.replies(
                    json.dumps({"type": "logs.subscribe"}), logs, controls
                )
            ]
            assert json.loads(out[0])["error"]["code"] == "bad_request"

            # Duplicate active id.
            from harness.console.backend.application.logs import LogSubscriptionControl

            controls["dup-1"] = LogSubscriptionControl()
            out_dup = [
                m
                async for m in logs_protocol.replies(
                    json.dumps({"id": "dup-1", "type": "logs.subscribe"}),
                    logs,
                    controls,
                )
            ]
            assert json.loads(out_dup[0])["error"]["code"] == "bad_request"

            # Unknown pause request_id & malformed control frame.
            miss = json.loads(
                logs_protocol.respond_control(
                    json.dumps(
                        {"id": "p1", "type": "logs.pause", "request_id": "nope"}
                    ),
                    controls,
                )
            )
            assert miss["error"]["code"] == "not_found"
            bad_ctrl = json.loads(
                logs_protocol.respond_control(
                    json.dumps({"id": "p2", "type": "logs.pause"}),
                    controls,
                )
            )
            assert bad_ctrl["error"]["code"] == "bad_request"

            # Ring buffer overflow when cursor falls behind floor.
            for idx in range(6):
                logs.publish(
                    LogEvent(
                        seq=0,
                        timestamp=utc_now_rfc3339(),
                        level="Information",
                        source_context="harness.console.ovf",
                        message=f"m-{idx}",
                    )
                )
            stream = logs.subscribe(log_filter=LogFilter(), cursor=0, backlog=0)
            await anext(stream)
            await stream.aclose()

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    for event_name in (
        "ws.logs_bad_request",
        "ws.logs_duplicate_id",
        "ws.logs_control_not_found",
        "ws.logs_control_rejected",
        "ws.backpressure",
    ):
        _assert_warn_or_error(sink.events, event_name)


def test_runtime_telemetry_guards_log_warning_not_debug(tmp_path: Path) -> None:
    sink = _CollectingSink()
    handle = _attach(tmp_path, sink)
    try:
        rt_dir = tmp_path / RUNTIME_LOGS_SUBDIR
        rt_dir.mkdir(parents=True)
        (rt_dir / "bad.clef.jsonl").write_text("{broken json\n", encoding="utf-8")
        if os.name == "posix":
            outside = tmp_path / "outside.jsonl"
            outside.write_text("{}\n", encoding="utf-8")
            (rt_dir / "link.clef.jsonl").symlink_to(outside)

        source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
        try:
            source.read_new()
        finally:
            source.close()
    finally:
        handle.close()  # type: ignore[attr-defined]

    _assert_warn_or_error(sink.events, "runtime_telemetry.malformed_line")
    if os.name == "posix":
        _assert_warn_or_error(sink.events, "runtime_telemetry.unsafe_symlink")


def test_changelog_fragment_1592_matches_adr_0053_format() -> None:
    fragment = REPO_ROOT / "changelog.d" / "1592.md"
    if not fragment.is_file():
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        assert "(#1592)" in changelog
        return
    text = fragment.read_text(encoding="utf-8")
    match = re.match(
        r"\A---\nbump: (patch|minor|major)\ncategory: (Breaking Changes|Added|Changed|Deprecated|Removed|Fixed|Security)\n---\n\n- \*\*\[[^\]]+\]:\*\* .+ \(#1592\)\n\Z",
        text,
        re.DOTALL,
    )
    assert match is not None, f"Unexpected changelog fragment format: {text!r}"


def test_security_middleware_rejections_log_warning_without_leaking_secrets(
    tmp_path: Path,
) -> None:
    import sqlite3
    from collections.abc import MutableMapping
    from types import SimpleNamespace
    from harness.console.backend.api.security import SecurityMiddleware

    secret = "bootstrap-token-secret-1597-abcdef"
    sink = _CollectingSink()
    handle = configure_logging(
        tmp_path,
        sink=sink,
        secret_supplier=lambda: (secret,),
        config={
            "minimum_level": {"default": "Debug", "override": {}},
            "enrich": ["correlation_id"],
            "redact_secrets": True,
            "redirect_in_tui": True,
            "write_to": {"file": {"enabled": True}, "sqlite": {"enabled": True}},
        },
    )
    try:

        async def noop_app(scope: object, receive: object, send: object) -> None:
            return None

        runtime = SimpleNamespace(port=12345, token=secret, closing=False)
        middleware = SecurityMiddleware(noop_app, runtime)

        sent: list[MutableMapping[str, object]] = []

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg: MutableMapping[str, object]) -> None:
            sent.append(msg)

        async def scenario() -> None:
            await middleware(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/",
                    "query_string": f"token=wrong-{secret}".encode(),
                    "headers": [
                        (b"host", b"127.0.0.1:12345"),
                        (b"authorization", f"Bearer {secret}".encode()),
                    ],
                },
                receive,
                send,
            )
            await middleware(
                {
                    "type": "websocket",
                    "path": "/ws",
                    "query_string": f"token={secret}".encode(),
                    "headers": [
                        (b"host", b"127.0.0.1:12345"),
                        (b"cookie", f"console_12345={secret}".encode()),
                    ],
                },
                receive,
                send,
            )

        asyncio.run(scenario())
    finally:
        handle.close()

    _assert_warn_or_error(sink.events, "http.rejected")
    _assert_warn_or_error(sink.events, "ws.handshake_rejected")
    for ev in sink.events:
        assert secret not in json.dumps(ev.to_wire())

    logs_dir = tmp_path / ".harness" / ".sandboxes" / "logs" / "console"
    for path in logs_dir.glob("*.clef.jsonl"):
        assert secret not in path.read_text(encoding="utf-8")
    with sqlite3.connect(logs_dir / "telemetry.sqlite3") as conn:
        for msg, props in conn.execute(
            "SELECT message, properties_json FROM telemetry_logs"
        ).fetchall():
            assert secret not in msg
            assert secret not in (props or "")


def test_discovery_guards_log_warning(tmp_path: Path, monkeypatch: object) -> None:
    import pytest
    from harness.console.backend.infrastructure import discovery as discovery_mod
    from harness.console.backend.infrastructure.discovery import (
        Discovery,
        DiscoveryBusyError,
    )

    monkeypatch.setattr(  # type: ignore[attr-defined]
        discovery_mod,
        "discovery_path",
        lambda repo: repo / ".harness" / ".sandboxes" / "console" / "server.json",
    )

    sink = _CollectingSink()
    handle = _attach(tmp_path, sink)
    try:
        first = Discovery(tmp_path)
        first.acquire()
        second = Discovery(tmp_path)
        with pytest.raises(DiscoveryBusyError):
            second.acquire()
        first.close()

        if os.name == "posix":
            sym_repo = tmp_path / "sym-repo"
            sym_repo.mkdir()
            d = Discovery(sym_repo)
            d.path.parent.mkdir(parents=True, exist_ok=True)
            lock = d.path.parent / "server.lock"
            target = tmp_path / "real.lock"
            target.write_text("", encoding="utf-8")
            lock.symlink_to(target)
            with pytest.raises(ValueError, match="link"):
                d.acquire()
    finally:
        handle.close()  # type: ignore[attr-defined]

    _assert_warn_or_error(sink.events, "discovery.busy")
    if os.name == "posix":
        _assert_warn_or_error(sink.events, "discovery.symlink_refused")


def test_request_router_propagates_enrich_fields_and_shares_contextvar(
    tmp_path: Path,
) -> None:
    from harness.console.backend.domain.logs import (
        _LOG_CONTEXT as console_ctx,
        current_log_context,
    )
    from harness.orchestration.core.logging_context import (
        _LOG_CONTEXT as orch_ctx,
        log_context as orch_log_context,
    )

    assert console_ctx is orch_ctx
    sink = _CollectingSink()
    handle = _attach(tmp_path, sink)
    try:

        async def scenario() -> None:
            logs = LogStreamService(runtime_source=_EmptyTelemetry())
            router = RequestRouter(
                cast(SnapshotService, object()),
                cast(JobService, object()),
                cast(DecisionService, object()),
                cast(OrchestrationEvents, object()),
                cast(ScreenService, object()),
                cast(WorkerStepsQuery, object()),
                cast(LiveSteps, object()),
                logs=logs,
            )
            seen: dict[str, str] = {}

            async def send(reply: str) -> bool:
                return True

            conn = router.open(send)

            async def capture(raw: str, kind: str | None) -> None:
                seen.update(current_log_context())

            conn._dispatch = capture  # type: ignore[method-assign]
            with orch_log_context(epic_id="epic-99"):
                await conn.submit(
                    json.dumps(
                        {
                            "id": "req-1",
                            "type": "home.snapshot",
                            "values": {
                                "batch_id": "batch-ws",
                                "dispatch_id": "dispatch-ws",
                                "ticket": "#1597",
                            },
                        }
                    )
                )
                await asyncio.sleep(0.02)
            assert seen["epic_id"] == "epic-99"
            assert seen["batch_id"] == "batch-ws"
            assert seen["dispatch_id"] == "dispatch-ws"
            assert seen["ticket"] == "#1597"

            # Malformed frame must log Warning.
            await conn.submit("{invalid")
            await conn.aclose()

        asyncio.run(scenario())
    finally:
        handle.close()  # type: ignore[attr-defined]

    _assert_warn_or_error(sink.events, "ws.frame_rejected")
