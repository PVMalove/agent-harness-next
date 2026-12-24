"""The /ws route: a thin adapter between Starlette's WebSocket and the request router."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from ..domain.logs import log_context
from . import Runtime

DEFAULT_SLOW_SEND_SECONDS = 1.0
_CLEAN_CLOSE_CODES = frozenset({1000, 1001})

_logger = logging.getLogger(__name__)


def register_websocket(
    app: FastAPI,
    runtime: Runtime,
    *,
    slow_send_seconds: float = DEFAULT_SLOW_SEND_SECONDS,
) -> None:
    @app.websocket("/ws")
    async def console_socket(websocket: WebSocket) -> None:
        await websocket.accept()
        correlation_id = f"ws-{uuid.uuid4().hex[:12]}"
        closing: set[asyncio.Task[None]] = set()

        with log_context(correlation_id=correlation_id):
            _logger.info(
                "Console /ws connection opened",
                extra={"event": "ws.open"},
            )

            async def send(reply: str) -> bool:
                started = time.monotonic()
                try:
                    await websocket.send_text(reply)
                except (WebSocketDisconnect, RuntimeError):
                    _logger.warning(
                        "Console /ws send failed",
                        extra={"event": "ws.send_failed"},
                    )
                    return False
                elapsed = time.monotonic() - started
                if elapsed >= slow_send_seconds:
                    _logger.warning(
                        "Console /ws slow send detected (%.1f ms)",
                        elapsed * 1000.0,
                        extra={
                            "event": "ws.backpressure",
                            "reason": "slow_send",
                            "elapsed_ms": int(elapsed * 1000),
                        },
                    )
                return True

            async def abort() -> None:
                _logger.error(
                    "Console /ws aborted on unhandled error",
                    extra={"event": "ws.error", "close_code": 1011},
                )
                try:
                    await websocket.close(1011)
                except (WebSocketDisconnect, RuntimeError):
                    pass

            def on_failure() -> None:
                task = asyncio.create_task(abort())
                closing.add(task)
                task.add_done_callback(closing.discard)

            connection = runtime.router.open(send, on_failure)
            runtime.client_opened()
            try:
                while True:
                    message = await websocket.receive()
                    if message["type"] != "websocket.receive":
                        raw_code = message.get("code")
                        close_code = raw_code if isinstance(raw_code, int) else 1000
                        if close_code in _CLEAN_CLOSE_CODES:
                            _logger.info(
                                "Console /ws connection closed cleanly (code=%d)",
                                close_code,
                                extra={
                                    "event": "ws.close",
                                    "close_code": close_code,
                                    "reason": "clean",
                                },
                            )
                        else:
                            _logger.warning(
                                "Console /ws connection closed abnormally (code=%d)",
                                close_code,
                                extra={
                                    "event": "ws.close",
                                    "close_code": close_code,
                                    "reason": "disconnect_error",
                                },
                            )
                        return
                    text = message.get("text")
                    if text is None:
                        _logger.warning(
                            "Console /ws refused non-text frame (code=1003)",
                            extra={"event": "ws.refused_non_text", "close_code": 1003},
                        )
                        async with connection.lock:
                            await websocket.close(1003, "No application protocol")
                        return
                    await connection.submit(text)
            except WebSocketDisconnect as exc:
                close_code = exc.code
                if close_code in _CLEAN_CLOSE_CODES:
                    _logger.info(
                        "Console /ws connection closed cleanly (code=%d)",
                        close_code,
                        extra={
                            "event": "ws.close",
                            "close_code": close_code,
                            "reason": "clean",
                        },
                    )
                else:
                    _logger.warning(
                        "Console /ws connection disconnected abnormally (code=%d)",
                        close_code,
                        extra={
                            "event": "ws.close",
                            "close_code": close_code,
                            "reason": "disconnect_error",
                        },
                    )
            except RuntimeError as exc:
                _logger.warning(
                    "Console /ws connection closed on runtime error (%s)",
                    type(exc).__name__,
                    extra={
                        "event": "ws.close",
                        "close_code": 1006,
                        "reason": "disconnect_error",
                    },
                )
            finally:
                runtime.client_closed()
                await connection.aclose()
                await asyncio.gather(*closing, return_exceptions=True)
