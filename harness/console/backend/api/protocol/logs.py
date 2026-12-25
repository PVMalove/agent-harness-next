"""The ``logs.subscribe``, ``logs.pause`` and ``logs.resume`` WebSocket protocol handlers."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncGenerator
from typing import cast

from harness.orchestration.contract import LOGGING_LEVELS

from ....kernel.protocol import (
    LOGS_PAUSE_REQUEST,
    LOGS_RESUME_REQUEST,
    LOGS_SUBSCRIBE_REQUEST,
    MAX_ID_CHARS,
    MESSAGE_LIMIT,
    PROTOCOL_VERSION,
)
from ...application.logs import (
    DEFAULT_BACKLOG,
    MAX_BACKLOG,
    LogEntriesItem,
    LogStateItem,
    LogStreamService,
    LogSubscriptionControl,
)
from ...domain.logs import LogFilter, LogLevel, LogSource, MAX_SEARCH_CHARS
from . import Rejected, encode, error_reply, parse_envelope

_logger = logging.getLogger(__name__)

_SUBSCRIBE_FIELDS = frozenset(
    {
        "id",
        "type",
        "cursor",
        "backlog",
        "level",
        "source_context",
        "source",
        "correlation_id",
        "batch_id",
        "dispatch_id",
        "ticket",
        "saga_id",
        "step_id",
        "epic_id",
        "search",
    }
)
_CONTROL_FIELDS = frozenset({"id", "type", "request_id"})
_VALID_LEVELS = frozenset(LOGGING_LEVELS)
_VALID_SOURCES = frozenset({"console", "runtime"})
_STRING_FILTER_KEYS = (
    "source_context",
    "correlation_id",
    "batch_id",
    "dispatch_id",
    "ticket",
    "saga_id",
    "step_id",
    "epic_id",
)
NOT_FOUND_MESSAGE = "No active logs.subscribe stream has that request_id."
DUPLICATE_ID_MESSAGE = "An active logs.subscribe stream already uses that id."

LogControls = dict[str | int, LogSubscriptionControl]


def _is_valid_id(value: object) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= MAX_ID_CHARS) or (
        isinstance(value, int) and not isinstance(value, bool)
    )


def _ok(request_id: str | int | None, msg_type: str, /, **fields: object) -> str:
    return encode(
        {
            "v": PROTOCOL_VERSION,
            "id": request_id,
            "type": msg_type,
            "ok": True,
            **fields,
        }
    )


def respond_control(raw: str, controls: LogControls) -> str:
    """Handle ``logs.pause`` and ``logs.resume`` inline without taking a request slot."""
    try:
        body, request_id, kind = parse_envelope(raw)
    except Rejected as rejected:
        _logger.warning(
            "Rejected malformed logs control frame (%s)",
            rejected.code,
            extra={"event": "ws.logs_control_rejected", "code": rejected.code},
        )
        return error_reply(rejected.code, rejected.id, rejected.type)
    if kind not in {LOGS_PAUSE_REQUEST, LOGS_RESUME_REQUEST}:
        _logger.warning(
            "Unknown logs control frame type=%s",
            kind[:MAX_ID_CHARS],
            extra={"event": "ws.logs_control_rejected", "code": "unknown_type"},
        )
        return error_reply("unknown_type", request_id, kind[:MAX_ID_CHARS])
    target = body.get("request_id")
    if set(body) - _CONTROL_FIELDS or not _is_valid_id(target):
        _logger.warning(
            "Invalid logs control frame (%s)",
            kind,
            extra={"event": "ws.logs_control_rejected", "code": "bad_request"},
        )
        return error_reply("bad_request", request_id, kind)
    assert isinstance(target, (str, int))
    control = controls.get(target)
    if control is None:
        _logger.warning(
            "Unknown request_id for %s",
            kind,
            extra={
                "event": "ws.logs_control_not_found",
                "target_request_id": str(target),
            },
        )
        return error_reply("not_found", request_id, kind, NOT_FOUND_MESSAGE)
    paused = control.pause() if kind == LOGS_PAUSE_REQUEST else control.resume()
    return _ok(request_id, kind, paused=paused)


def _parse_filter(
    body: dict[str, object],
) -> tuple[LogFilter, int | None, int] | None:
    if set(body) - _SUBSCRIBE_FIELDS:
        return None
    cursor_raw = body.get("cursor")
    cursor: int | None
    if cursor_raw is None:
        cursor = None
    elif (
        isinstance(cursor_raw, int)
        and not isinstance(cursor_raw, bool)
        and cursor_raw >= 0
    ):
        cursor = cursor_raw
    else:
        return None

    backlog_raw = body.get("backlog", DEFAULT_BACKLOG)
    if (
        not isinstance(backlog_raw, int)
        or isinstance(backlog_raw, bool)
        or not (0 <= backlog_raw <= MAX_BACKLOG)
    ):
        return None

    level_raw = body.get("level")
    min_level: LogLevel | None
    if level_raw is None:
        min_level = None
    elif isinstance(level_raw, str) and level_raw in _VALID_LEVELS:
        min_level = cast(LogLevel, level_raw)
    else:
        return None

    source_raw = body.get("source")
    source: LogSource | None
    if source_raw is None:
        source = None
    elif isinstance(source_raw, str) and source_raw in _VALID_SOURCES:
        source = cast(LogSource, source_raw)
    else:
        return None

    str_values: dict[str, str | None] = {}
    for key in _STRING_FILTER_KEYS:
        val = body.get(key)
        if val is None:
            str_values[key] = None
        elif isinstance(val, str) and 0 < len(val) <= 200:
            str_values[key] = val
        else:
            return None

    search_raw = body.get("search")
    search: str | None
    if search_raw is None:
        search = None
    elif isinstance(search_raw, str) and len(search_raw) <= MAX_SEARCH_CHARS:
        search = search_raw
    else:
        return None

    log_filter = LogFilter(
        min_level=min_level,
        source_context=str_values["source_context"],
        source=source,
        correlation_id=str_values["correlation_id"],
        batch_id=str_values["batch_id"],
        dispatch_id=str_values["dispatch_id"],
        ticket=str_values["ticket"],
        saga_id=str_values["saga_id"],
        step_id=str_values["step_id"],
        epic_id=str_values["epic_id"],
        search=search,
    )
    return log_filter, cursor, backlog_raw


async def replies(
    raw: str,
    service: LogStreamService | None,
    controls: LogControls,
) -> AsyncGenerator[str, None]:
    """Stream filtered log entries for one ``logs.subscribe`` slot until disconnect."""
    try:
        body, request_id, kind = parse_envelope(raw)
    except Rejected as rejected:
        _logger.warning(
            "Rejected malformed logs.subscribe frame (%s)",
            rejected.code,
            extra={"event": "ws.logs_bad_request", "code": rejected.code},
        )
        yield error_reply(rejected.code, rejected.id, rejected.type)
        return
    if kind != LOGS_SUBSCRIBE_REQUEST or service is None:
        _logger.warning(
            "Unknown logs request type=%s",
            kind[:MAX_ID_CHARS],
            extra={"event": "ws.logs_bad_request", "code": "unknown_type"},
        )
        yield error_reply("unknown_type", request_id, kind[:MAX_ID_CHARS])
        return
    if not _is_valid_id(request_id):
        _logger.warning(
            "logs.subscribe missing valid id",
            extra={"event": "ws.logs_bad_request", "code": "bad_request"},
        )
        yield error_reply("bad_request", request_id, kind)
        return
    assert isinstance(request_id, (str, int))
    if request_id in controls:
        _logger.warning(
            "Duplicate logs.subscribe id=%s",
            request_id,
            extra={"event": "ws.logs_duplicate_id"},
        )
        yield error_reply("bad_request", request_id, kind, DUPLICATE_ID_MESSAGE)
        return
    parsed = _parse_filter(body)
    if parsed is None:
        _logger.warning(
            "Invalid logs.subscribe filter parameters",
            extra={"event": "ws.logs_bad_request", "code": "bad_request"},
        )
        yield error_reply("bad_request", request_id, kind)
        return
    log_filter, cursor, backlog = parsed
    control = LogSubscriptionControl()
    controls[request_id] = control
    try:
        stream = service.subscribe(
            log_filter=log_filter,
            cursor=cursor,
            backlog=backlog,
            control=control,
            chunk_budget=MESSAGE_LIMIT,
        )
        async with contextlib.aclosing(stream) as items:
            async for item in items:
                if isinstance(item, LogStateItem):
                    yield _ok(
                        request_id,
                        kind,
                        kind="state",
                        cursor=item.cursor,
                        paused=item.paused,
                        runtime_source=item.runtime_source,
                        runtime_reason=item.runtime_reason,
                    )
                elif isinstance(item, LogEntriesItem):
                    yield _ok(
                        request_id,
                        kind,
                        kind="entries",
                        cursor=item.cursor,
                        dropped=item.dropped,
                        entries=[entry.to_wire() for entry in item.entries],
                    )
    except Exception as exc:
        _logger.warning(
            "logs.subscribe stream failed (%s)",
            type(exc).__name__,
            extra={"event": "ws.logs_stream_failed"},
        )
        yield error_reply("collect_failed", request_id, kind, type(exc).__name__)
    finally:
        controls.pop(request_id, None)
