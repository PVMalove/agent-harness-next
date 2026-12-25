"""In-memory ring buffer and async fan-out stream for console and runtime logs.

Thread-safe ``publish()`` accepts records from any Python logging caller (including worker
threads), applies defense-in-depth secret redaction, assigns a monotonic ``seq``, and wakes
subscribed WebSocket consumers via ``loop.call_soon_threadsafe``. Slow or paused subscribers
never block producers; evicted records are reported as ``dropped`` counts on resume.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import threading
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from ...kernel.protocol import MESSAGE_LIMIT
from ..domain.logs import LogEvent, LogFilter, redact_log_event
from .ports import RuntimeTelemetrySource

DEFAULT_BUFFER_SIZE = 2048
DEFAULT_BACKLOG = 100
MAX_BACKLOG = 500
DEFAULT_RUNTIME_POLL_SECONDS = 1.0
_ENVELOPE_RESERVE_BYTES = 512

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LogStateItem:
    """Initial frame of a ``logs.subscribe`` stream."""

    cursor: int
    paused: bool
    runtime_source: Literal["available", "unavailable"]
    runtime_reason: str | None


@dataclass(frozen=True)
class LogEntriesItem:
    """One chunked batch of filtered log entries with an explicit ``dropped`` counter."""

    cursor: int
    dropped: int
    entries: tuple[LogEvent, ...]


class LogSubscriptionControl:
    """Connection-local pause/resume controller for one ``logs.subscribe`` stream."""

    def __init__(self) -> None:
        self._paused = False
        self._event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def paused(self) -> bool:
        return self._paused

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if self._event is None:
            self._event = asyncio.Event()

    def pause(self) -> bool:
        self._paused = True
        return True

    def resume(self) -> bool:
        self._paused = False
        self.notify()
        return False

    def notify(self) -> None:
        loop = self._loop
        event = self._event
        if loop is None or event is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            event.set()
        else:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass

    async def wait(self, timeout: float | None = None) -> None:
        if self._event is None:
            self._event = asyncio.Event()
        event = self._event
        if timeout is None:
            await event.wait()
        else:
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout)
            except TimeoutError:
                pass
        event.clear()


def _estimate_entry_bytes(event: LogEvent) -> int:
    return (
        len(
            json.dumps(
                event.to_wire(), separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8", errors="replace")
        )
        + 2
    )


def _chunk_entries(
    entries: Sequence[LogEvent], budget: int
) -> list[tuple[LogEvent, ...]]:
    """Split ``entries`` into batches whose serialized JSON stays under ``budget`` bytes."""
    if not entries:
        return []
    safe_budget = max(256, budget - _ENVELOPE_RESERVE_BYTES)
    chunks: list[tuple[LogEvent, ...]] = []
    current: list[LogEvent] = []
    used = 0
    for entry in entries:
        cost = _estimate_entry_bytes(entry)
        if current and used + cost > safe_budget:
            chunks.append(tuple(current))
            current = [entry]
            used = cost
        else:
            current.append(entry)
            used += cost
    if current:
        chunks.append(tuple(current))
    return chunks


class LogStreamService:
    """Bounded in-memory log stream shared by all WebSocket connections of one server."""

    def __init__(
        self,
        *,
        buffer_size: int = DEFAULT_BUFFER_SIZE,
        runtime_source: RuntimeTelemetrySource | None = None,
        runtime_poll_seconds: float = DEFAULT_RUNTIME_POLL_SECONDS,
        secret_supplier: Callable[[], Sequence[str]] | None = None,
    ) -> None:
        self._buffer: collections.deque[LogEvent] = collections.deque(
            maxlen=max(1, buffer_size)
        )
        self._lock = threading.Lock()
        self._next_seq = 1
        self._subscribers: set[LogSubscriptionControl] = set()
        self._runtime_source = runtime_source
        self._runtime_poll_seconds = runtime_poll_seconds
        self._secret_supplier = secret_supplier
        self._runtime_lock = threading.Lock()
        self._runtime_status: Literal["available", "unavailable"] = "unavailable"
        self._runtime_reason: str | None = (
            "not_present" if runtime_source is not None else "disabled"
        )
        self._runtime_cursor: str | None = None
        self._warned_runtime_error = False

    def publish(self, event: LogEvent) -> None:
        """Redact (defense in depth), sequence, buffer, and notify active subscribers."""
        extra: Sequence[str] = ()
        if self._secret_supplier is not None:
            try:
                extra = tuple(self._secret_supplier())
            except Exception:
                extra = ()
        cleaned = redact_log_event(event, extra_secrets=extra)
        with self._lock:
            seq = self._next_seq
            self._next_seq += 1
            sequenced = cleaned.with_seq(seq)
            self._buffer.append(sequenced)
            subscribers = list(self._subscribers)
        for sub in subscribers:
            sub.notify()

    def poll_runtime(self) -> None:
        """Read newly appended runtime telemetry records without touching ``audit``."""
        source = self._runtime_source
        if source is None:
            return
        if not self._runtime_lock.acquire(blocking=False):
            return
        try:
            batch = source.read_new(self._runtime_cursor)
            self._runtime_status = batch.status
            self._runtime_reason = batch.reason
            if batch.cursor is not None:
                self._runtime_cursor = batch.cursor
            for event in batch.events:
                self.publish(event)
            self._warned_runtime_error = False
        except Exception as exc:
            self._runtime_status = "unavailable"
            self._runtime_reason = "unreadable"
            if not self._warned_runtime_error:
                self._warned_runtime_error = True
                _logger.warning(
                    "Runtime telemetry poll failed (%s)",
                    type(exc).__name__,
                    extra={"event": "runtime_telemetry.poll_error"},
                )
        finally:
            self._runtime_lock.release()

    def _snapshot(self) -> tuple[int, int, list[LogEvent]]:
        with self._lock:
            head = self._next_seq - 1
            if not self._buffer:
                return head, head, []
            floor = self._buffer[0].seq - 1
            return floor, head, list(self._buffer)

    async def subscribe(
        self,
        *,
        log_filter: LogFilter,
        cursor: int | None = None,
        backlog: int = DEFAULT_BACKLOG,
        control: LogSubscriptionControl | None = None,
        chunk_budget: int = MESSAGE_LIMIT,
    ) -> AsyncGenerator[LogStateItem | LogEntriesItem, None]:
        """Yield initial ``LogStateItem`` then chunked filtered ``LogEntriesItem`` batches."""
        ctrl = LogSubscriptionControl() if control is None else control
        ctrl.bind_loop(asyncio.get_running_loop())
        if self._runtime_source is not None:
            await asyncio.to_thread(self.poll_runtime)

        with self._lock:
            self._subscribers.add(ctrl)
        try:
            floor, head, snapshot = self._snapshot()
            dropped = 0
            initial_entries: list[LogEvent] = []
            if cursor is not None:
                if cursor < floor:
                    dropped = floor - cursor
                    last_seq = floor
                    _logger.warning(
                        "Log subscription cursor fell behind ring buffer",
                        extra={
                            "event": "ws.backpressure",
                            "reason": "log_queue_overflow",
                            "dropped": dropped,
                        },
                    )
                else:
                    last_seq = cursor
                start_cursor = last_seq
            else:
                if backlog > 0 and snapshot:
                    matching = [e for e in snapshot if log_filter.matches(e)]
                    initial_entries = matching[-backlog:]
                last_seq = head
                start_cursor = head

            yield LogStateItem(
                cursor=start_cursor,
                paused=ctrl.paused,
                runtime_source=self._runtime_status,
                runtime_reason=self._runtime_reason,
            )

            if not ctrl.paused and (initial_entries or dropped > 0):
                for batch in _chunk_entries(initial_entries, chunk_budget):
                    yield LogEntriesItem(
                        cursor=batch[-1].seq,
                        dropped=dropped,
                        entries=batch,
                    )
                    dropped = 0

            timeout = (
                self._runtime_poll_seconds if self._runtime_source is not None else None
            )
            while True:
                floor, head, snapshot = self._snapshot()
                if not ctrl.paused:
                    if last_seq < floor:
                        newly_dropped = floor - last_seq
                        dropped += newly_dropped
                        last_seq = floor
                        _logger.warning(
                            "Log subscription ring buffer overflowed",
                            extra={
                                "event": "ws.backpressure",
                                "reason": "log_queue_overflow",
                                "dropped": newly_dropped,
                            },
                        )
                    pending = [e for e in snapshot if e.seq > last_seq]
                    if pending:
                        last_seq = pending[-1].seq
                        matched = [e for e in pending if log_filter.matches(e)]
                    else:
                        matched = []
                    if matched or dropped > 0:
                        if matched:
                            chunks = _chunk_entries(matched, chunk_budget)
                            for idx, chunk in enumerate(chunks):
                                chunk_cursor = (
                                    last_seq
                                    if idx == len(chunks) - 1
                                    else chunk[-1].seq
                                )
                                yield LogEntriesItem(
                                    cursor=chunk_cursor,
                                    dropped=dropped,
                                    entries=chunk,
                                )
                                dropped = 0
                        else:
                            yield LogEntriesItem(
                                cursor=last_seq,
                                dropped=dropped,
                                entries=(),
                            )
                            dropped = 0

                await ctrl.wait(timeout=timeout)
                if self._runtime_source is not None:
                    await asyncio.to_thread(self.poll_runtime)
        finally:
            with self._lock:
                self._subscribers.discard(ctrl)

    def close(self) -> None:
        if self._runtime_source is not None:
            self._runtime_source.close()
