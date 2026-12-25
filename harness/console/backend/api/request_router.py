"""Routes console request frames to the services; slots, busy replies and answer tasks.

The transport hands over decoded text frames and an async ``send`` that returns False once the
peer is gone. No transport or framework module is imported here.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable

from harness.orchestration.core.logging_context import (
    extract_enrich_fields,
    log_context,
    log_guard_event,
)

from ...kernel.protocol import (
    ADVISOR_ASK_REQUEST,
    ADVISOR_CANCEL_REQUEST,
    LOGS_PAUSE_REQUEST,
    LOGS_RESUME_REQUEST,
    LOGS_SUBSCRIBE_REQUEST,
    WORKER_SUBSCRIBE_REQUEST,
)
from ..application.advisor import AdvisorService
from ..application.batch_logs import BatchLogsQuery
from ..application.decisions import DecisionService
from ..application.events import OrchestrationEvents
from ..application.jobs import JobService
from ..application.live_steps import LiveSteps
from ..application.logs import LogStreamService
from ..application.ports import ActivitySource
from ..application.screens import ScreenService
from ..application.snapshots import SnapshotService
from ..application.worker_steps import WorkerStepsQuery
from .protocol import Rejected, parse_envelope
from .protocol.advisor import ADVISOR_TYPES, Pending
from .protocol.advisor import respond as respond_advisor
from .protocol.decisions import DECISIONS_REQUEST
from .protocol.decisions import respond as respond_decisions
from .protocol.events import ORCHESTRATION_SUBSCRIBE
from .protocol.events import replies as event_replies
from .protocol.jobs import replies as job_replies
from .protocol.logs import LogControls
from .protocol.logs import replies as log_replies
from .protocol.logs import respond_control as respond_log_control
from .protocol.screens import SCREEN_TYPES
from .protocol.screens import respond as respond_screens
from .protocol.snapshots import busy, respond
from .protocol.steps import STEPS_SUBSCRIBE
from .protocol.steps import replies as step_replies
from .protocol.workers import WORKER_TYPES
from .protocol.workers import replies as worker_replies

_logger = logging.getLogger(__name__)
_SOURCE_CONTEXT = "harness.console.backend.api.request_router"

# On `open` the shell alone sends Home, the job list and the section catalog, and a route adds
# the project header and up to three screens of its own. A cached screen is rebuilt by one
# collect at a time whatever the number of requests, so a slot adds no work of its own.
MAX_UNFINISHED_REQUESTS = 8
# A subscription stays unfinished while its job runs or its stream is open, so it never takes a
# request slot.
MAX_SUBSCRIPTIONS = 6

Send = Callable[[str], Awaitable[bool]]

# Request types that hold a subscription slot (long-lived streams and bounded CLI asks).
_SUBSCRIPTION_KINDS: frozenset[str] = frozenset(
    {
        "job.subscribe",
        ORCHESTRATION_SUBSCRIBE,
        WORKER_SUBSCRIBE_REQUEST,
        STEPS_SUBSCRIBE,
        ADVISOR_ASK_REQUEST,
        LOGS_SUBSCRIBE_REQUEST,
    }
)


def _frame_kind(raw: str) -> str | None:
    """Parse the envelope once to classify the request type; malformed frames return None."""
    try:
        _, _, kind = parse_envelope(raw)
    except Rejected:
        log_guard_event(
            _logger,
            "ws.frame_rejected",
            "Console /ws rejected malformed request frame",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
        return None
    return kind


def _frame_enrich_fields(raw: str) -> dict[str, str]:
    """Safely extract enrich fields from a valid envelope and its nested ``values`` mapping."""
    try:
        decoded = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(decoded, dict):
        return {}
    values = decoded.get("values")
    return extract_enrich_fields(
        decoded,
        values if isinstance(values, dict) else None,
    )


type _StreamFactory = Callable[[RequestRouter, str], AsyncGenerator[str, None]]
type _ReplyFactory = Callable[[RequestRouter, Pending, str], Awaitable[str]]


def _stream_routes() -> dict[str, _StreamFactory]:
    routes: dict[str, _StreamFactory] = {
        ORCHESTRATION_SUBSCRIBE: lambda router, raw: event_replies(raw, router.events),
        STEPS_SUBSCRIBE: lambda router, raw: step_replies(raw, router.steps),
    }
    for kind in WORKER_TYPES:
        routes[kind] = lambda router, raw: worker_replies(raw, router.workers)
    return routes


def _reply_routes() -> dict[str, _ReplyFactory]:
    routes: dict[str, _ReplyFactory] = {
        DECISIONS_REQUEST: lambda router, _advice, raw: respond_decisions(
            raw, router.decisions
        ),
    }
    for kind in ADVISOR_TYPES:
        routes[kind] = lambda router, advice, raw: respond_advisor(
            raw, router.advisor, advice
        )
    for kind in SCREEN_TYPES:
        routes[kind] = lambda router, _advice, raw: respond_screens(raw, router.screens)
    return routes


_STREAM_ROUTES: dict[str, _StreamFactory] = _stream_routes()
_REPLY_ROUTES: dict[str, _ReplyFactory] = _reply_routes()


class RouterConnection:
    """The request slots of one WebSocket connection."""

    def __init__(
        self,
        router: RequestRouter,
        send: Send,
        on_failure: Callable[[], None] | None,
    ) -> None:
        self._router = router
        self._send = send
        self._on_failure = on_failure
        self.lock = asyncio.Lock()
        self._requests: set[asyncio.Task[None]] = set()
        self._subscriptions: set[asyncio.Task[None]] = set()
        # The advice requests of this connection; only they can be cancelled from it.
        self._advice: Pending = {}
        # Active logs.subscribe streams on this connection for inline pause/resume.
        self._log_controls: LogControls = {}

    @property
    def unfinished(self) -> int:
        return len(self._requests) + len(self._subscriptions)

    async def submit(self, raw: str) -> None:
        """Start answering one text frame, or reply busy when its slots are full."""
        kind = _frame_kind(raw)
        if kind == ADVISOR_CANCEL_REQUEST:
            # A cancel only sets an event and never awaits the CLI, so it takes no slot: a
            # connection with every request slot busy can still stop its advice request.
            await self._reply(
                await respond_advisor(raw, self._router.advisor, self._advice)
            )
            return
        if kind in {LOGS_PAUSE_REQUEST, LOGS_RESUME_REQUEST}:
            # Pause/resume mutate an in-memory flag and never block, so they take no slot.
            await self._reply(respond_log_control(raw, self._log_controls))
            return
        is_subscription = kind in _SUBSCRIPTION_KINDS
        pending, limit = (
            (self._subscriptions, MAX_SUBSCRIPTIONS)
            if is_subscription
            else (self._requests, MAX_UNFINISHED_REQUESTS)
        )
        if len(pending) >= limit:
            log_guard_event(
                _logger,
                "ws.backpressure",
                "Console /ws slot limit reached (kind=%s active=%d limit=%d)",
                kind,
                len(pending),
                limit,
                level=logging.WARNING,
                source_context=_SOURCE_CONTEXT,
                reason=(
                    "subscription_slots_full"
                    if is_subscription
                    else "request_slots_full"
                ),
                kind=kind or "unknown",
                active=len(pending),
                limit=limit,
            )
            await self._reply(busy(raw))
            return
        task = asyncio.create_task(self._answer(raw, kind))
        pending.add(task)
        task.add_done_callback(pending.discard)

    async def _reply(self, reply: str) -> bool:
        async with self.lock:
            return await self._send(reply)

    async def _stream(self, replies: AsyncIterator[str]) -> None:
        async for reply in replies:
            if not await self._reply(reply):
                return

    async def _dispatch(self, raw: str, kind: str | None) -> None:
        router = self._router
        if kind is not None and kind.startswith("job."):
            async with contextlib.aclosing(job_replies(raw, router.jobs)) as replies:
                await self._stream(replies)
        elif kind == LOGS_SUBSCRIBE_REQUEST:
            async with contextlib.aclosing(
                log_replies(raw, router.logs, self._log_controls)
            ) as replies:
                await self._stream(replies)
        elif (
            kind is not None and (stream_route := _STREAM_ROUTES.get(kind)) is not None
        ):
            async with contextlib.aclosing(stream_route(router, raw)) as replies:
                await self._stream(replies)
        elif kind is not None and (reply_route := _REPLY_ROUTES.get(kind)) is not None:
            await self._reply(await reply_route(router, self._advice, raw))
        else:
            await self._reply(await respond(raw, router.snapshots, router.activity))

    async def _answer(self, raw: str, kind: str | None) -> None:
        """Answer one request beside the transport, so a slow check never stalls Ping or Close."""
        fields = _frame_enrich_fields(raw)
        try:
            with log_context(**fields):
                await self._dispatch(raw, kind)
        except Exception:
            _logger.exception(
                "Unhandled error answering console frame (type=%s)",
                kind,
                extra={
                    **fields,
                    "source_context": _SOURCE_CONTEXT,
                    "event": "ws.handler_error",
                },
            )
            # A reply that cannot be produced or sent ends the connection.
            if self._on_failure is not None:
                self._on_failure()

    async def aclose(self) -> None:
        """Cancel and await every unfinished answer of this connection."""
        unfinished = self._requests | self._subscriptions
        for cancel in self._advice.values():
            cancel.set()
        self._log_controls.clear()
        for task in unfinished:
            task.cancel()
        await asyncio.gather(*unfinished, return_exceptions=True)


class RequestRouter:
    """Shared services of one console server; open() gives each connection its own slots."""

    def __init__(
        self,
        snapshots: SnapshotService,
        jobs: JobService,
        decisions: DecisionService,
        events: OrchestrationEvents,
        screens: ScreenService,
        workers: WorkerStepsQuery,
        steps: LiveSteps,
        activity: ActivitySource | None = None,
        *,
        advisor: AdvisorService | None = None,
        batch_logs: BatchLogsQuery | None = None,
        logs: LogStreamService | None = None,
    ) -> None:
        self.activity = activity
        self.advisor = advisor
        self.batch_logs = batch_logs
        self.logs = logs
        self.snapshots = snapshots
        self.jobs = jobs
        self.decisions = decisions
        self.events = events
        self.screens = screens
        self.workers = workers
        self.steps = steps

    def open(
        self, send: Send, on_failure: Callable[[], None] | None = None
    ) -> RouterConnection:
        return RouterConnection(self, send, on_failure)
