"""The live step feed of the web console: one stream that merges the orchestration events of the
console journal with the worker steps of the live dispatches.

One subscription takes one request slot, whatever the number of followed dispatches. The feed
only reads: the journal the poller of `OrchestrationEvents` writes and the worker logs through
`WorkerStepsQuery`. It runs no background task; the consumer drives every tick. The roster comes
first, again when it changes, and with ``reset`` when the list starts over: on a new journal or
after the position fell below the kept events, the backlog and the worker logs are sent again.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from typing import Protocol

from ..domain.live_steps import (
    DispatchTiming,
    ExecutionSummary,
    InProcessObservation,
    RosterDispatch,
    SettledDispatch,
    Step,
    agent_steps,
    chunks,
    followed,
    orchestration_step,
    roster_from_view,
    timed,
)
from ..domain.worker_steps import StepsPage
from .events import JournalPage
from .ports import WallClock, WorkerLedgerUnavailable
from .worker_steps import WorkerNotFound

POLL_SECONDS = 1.0
BACKLOG_EVENTS = 200
MAX_FOLLOWED = 4
# `execution.observe` makes the runtime reconcile: a live execution is asked at most this often,
# and an ended one for this long after its dispatch left the live states (exit and cleanup).
EXECUTION_SECONDS = 5.0
EXECUTION_AFTER_END_SECONDS = 60.0
# The batches whose commits are counted in one tick, the first in roster order (newest first);
# the rest keep an unknown count until a later tick.
COMMIT_BATCHES = 8
_BATCH_EVENTS = 32


class JournalSource(Protocol):
    async def ensure_started(self) -> None: ...

    def read_after(self, position: int, limit: int) -> JournalPage | None: ...


class WorkerPages(Protocol):
    async def read(self, dispatch_id: str, offset: int) -> StepsPage: ...


@dataclass(frozen=True)
class RosterItem:
    """The dispatches of the journal view and whether the orchestration source is readable;
    ``reset`` tells the client to drop the steps it holds."""

    dispatches: tuple[RosterDispatch, ...]
    orchestration: str
    reset: bool


@dataclass(frozen=True)
class StepsItem:
    """A non-empty group of steps in the order they were read."""

    steps: list[Step]


class LiveSteps:
    """The step feed of one console server; every subscription keeps its own positions."""

    def __init__(
        self,
        events: JournalSource,
        workers: WorkerPages,
        *,
        now: WallClock,
        live_states: Collection[str],
        poll_seconds: float = POLL_SECONDS,
        backlog: int = BACKLOG_EVENTS,
        max_followed: int = MAX_FOLLOWED,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timing: Callable[[str], Awaitable[DispatchTiming | None]] | None = None,
        observation: Callable[[str], Awaitable[InProcessObservation | None]]
        | None = None,
        execution: Callable[[str], Awaitable[ExecutionSummary | None]] | None = None,
        settled: Callable[[str], Awaitable[SettledDispatch]] | None = None,
        commits: Callable[[str], Awaitable[Mapping[str, int] | None]] | None = None,
        commit_batches: int = COMMIT_BATCHES,
        direct_runs: Callable[[], Awaitable[Sequence[RosterDispatch]]] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._direct_runs = direct_runs
        self._commits = commits
        self._commit_batches = commit_batches
        # batch -> (its state and the states of its dispatches when counted, the counts): a
        # dispatch's count changes only with its report, so only with a state of the batch.
        self._counts: dict[
            str,
            tuple[tuple[str, tuple[tuple[str, str], ...]], Mapping[str, int] | None],
        ] = {}
        self._settle_port = settled
        self._timing = timing
        self._observation = observation
        self._execution = execution
        self._monotonic = monotonic
        # dispatch -> (asked at, state when asked, ended at or None, summary)
        self._executions: dict[
            str, tuple[float, str, float | None, ExecutionSummary | None]
        ] = {}
        # A dispatch out of the live states records nothing new until its state changes.
        self._settled: dict[tuple[str, str], InProcessObservation | None] = {}
        # The timing of a dispatch out of the live states, read once until its state changes.
        self._ended: dict[tuple[str, str], DispatchTiming | None] = {}
        self._events = events
        self._workers = workers
        self._now = now
        self._live = frozenset(live_states)
        self._poll = poll_seconds
        self._backlog = backlog
        self._cap = max_followed
        self._sleep = sleep

    async def _settle(self, roster: tuple[RosterDispatch, ...]) -> None:
        """Read the timing and observation of every dispatch that is not live and not yet read
        in its state, once per dispatch, so `_timed` and `_observed` do not read it twice."""
        if self._settle_port is None:
            return
        for entry in roster:
            key = (entry.dispatch_id, entry.state)
            if entry.state in self._live or (
                key in self._ended and key in self._settled
            ):
                continue
            try:
                found = await self._settle_port(entry.dispatch_id)
            except WorkerLedgerUnavailable:
                continue  # Unknown this tick; read again on the next one.
            self._ended[key] = found.timing
            self._settled[key] = found.observation

    async def _timed(
        self, roster: tuple[RosterDispatch, ...]
    ) -> tuple[RosterDispatch, ...]:
        """The roster with the timing of its dispatches: a live one is read every tick, another
        once per state, so a finished dispatch keeps when it started and ended (#1388)."""
        if self._timing is None:
            return roster
        now = self._now()
        found: list[RosterDispatch] = []
        for entry in roster:
            live = entry.state in self._live
            key = (entry.dispatch_id, entry.state)
            if not live and key in self._ended:
                found.append(timed(entry, self._ended[key], now, live=False))
                continue
            try:
                timing = await self._timing(entry.dispatch_id)
            except WorkerLedgerUnavailable:
                # Unknown this tick; the roster goes on without the timing.
                found.append(entry)
                continue
            if not live:
                self._ended[key] = timing
            found.append(timed(entry, timing, now, live=live))
        return tuple(found)

    async def _observed(
        self, roster: tuple[RosterDispatch, ...]
    ) -> tuple[RosterDispatch, ...]:
        """The roster with the ledger observation of its in-process dispatches, in any state."""
        if self._observation is None and not self._settled:
            return roster
        found: list[RosterDispatch] = []
        for entry in roster:
            key = (entry.dispatch_id, entry.state)
            if key in self._settled:
                observation = self._settled[key]
            elif self._observation is None:
                found.append(entry)
                continue
            else:
                try:
                    observation = await self._observation(entry.dispatch_id)
                except WorkerLedgerUnavailable:
                    # Unknown this tick: never settled, so it is read again on the next one.
                    found.append(entry)
                    continue
                if entry.state not in self._live:
                    self._settled[key] = observation
            found.append(replace(entry, observation=observation))
        return tuple(found)

    async def _executed(
        self, roster: tuple[RosterDispatch, ...]
    ) -> tuple[RosterDispatch, ...]:
        """The roster with what the runtime observes of its executions (#1296): a live dispatch
        is asked at most every `EXECUTION_SECONDS`, one that ended while it was followed for
        `EXECUTION_AFTER_END_SECONDS` more; a dispatch never seen live is not asked."""
        if self._execution is None:
            return roster
        now = self._monotonic()
        found: list[RosterDispatch] = []
        for entry in roster:
            cached = self._executions.get(entry.dispatch_id)
            live = entry.state in self._live
            if cached is None and not live:
                found.append(entry)
                continue
            asked, state, ended, summary = cached or (0.0, entry.state, None, None)
            if not live and ended is None:
                ended = now
            due = (
                cached is None
                or state != entry.state
                or now - asked >= EXECUTION_SECONDS
            )
            if due and (
                live
                or (ended is not None and now - ended < EXECUTION_AFTER_END_SECONDS)
            ):
                try:
                    summary = await self._execution(entry.dispatch_id)
                except WorkerLedgerUnavailable:
                    pass  # Unknown this tick: keep the last summary.
                asked = now
            self._executions[entry.dispatch_id] = (asked, entry.state, ended, summary)
            found.append(replace(entry, execution=summary))
        return tuple(found)

    async def _counted(
        self, roster: tuple[RosterDispatch, ...]
    ) -> tuple[RosterDispatch, ...]:
        """The roster with the commits of its dispatches, counted once per batch state: at most
        `commit_batches` batches are read in one tick."""
        if self._commits is None:
            return roster
        keys: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
        for entry in roster:
            state, pairs = keys.get(entry.batch_id, (entry.batch_state, ()))
            keys[entry.batch_id] = (state, (*pairs, (entry.dispatch_id, entry.state)))
        for gone in self._counts.keys() - keys.keys():
            del self._counts[gone]
        budget = self._commit_batches
        for batch_id, key in keys.items():
            cached = self._counts.get(batch_id)
            if (cached is not None and cached[0] == key) or budget <= 0:
                continue
            budget -= 1
            try:
                self._counts[batch_id] = (key, await self._commits(batch_id))
            except WorkerLedgerUnavailable:
                continue  # Unknown this tick; counted again on a later one.
        found: list[RosterDispatch] = []
        for entry in roster:
            cached = self._counts.get(entry.batch_id)
            counts = cached[1] if cached is not None else None
            count = counts.get(entry.dispatch_id) if counts is not None else None
            found.append(entry if count is None else replace(entry, commits=count))
        return tuple(found)

    async def subscribe(self) -> AsyncGenerator[RosterItem | StepsItem, None]:
        """The roster and the steps until the subscriber stops."""
        await self._events.ensure_started()
        journal_id: str | None = None
        position = 0
        reset = True
        sent: tuple[tuple[RosterDispatch, ...], str] | None = None
        offsets: dict[str, int] = {}
        draining: set[str] = set()
        gone: set[str] = set()
        while True:
            more = False
            page = self._events.read_after(position, _BATCH_EVENTS)
            if page is not None and (
                page.journal_id != journal_id or not page.floor <= position <= page.head
            ):
                if journal_id is not None:
                    reset = True
                    offsets.clear()
                    draining.clear()
                    gone.clear()
                journal_id = page.journal_id
                position = max(page.floor, page.head - self._backlog)
                page = self._events.read_after(position, _BATCH_EVENTS)
            ledger_roster = roster_from_view(page.view if page is not None else None)
            await self._settle(ledger_roster)
            ledger_roster = await self._counted(
                await self._executed(
                    await self._observed(await self._timed(ledger_roster))
                )
            )
            direct: tuple[RosterDispatch, ...] = ()
            if self._direct_runs is not None:
                try:
                    found_direct = await self._direct_runs()
                    direct = tuple(
                        replace(
                            entry,
                            batch_id="",
                            batch_state="",
                            batch_deletable=False,
                            purpose="fast-implement",
                        )
                        for entry in found_direct
                    )
                except WorkerLedgerUnavailable:
                    direct = ()
            roster = (*direct, *ledger_roster)
            source = (
                "available" if page is not None and page.available else "unavailable"
            )
            if reset or sent != (roster, source):
                sent = (roster, source)
                yield RosterItem(roster, source, reset)
                reset = False
            if page is not None and page.events:
                position += len(page.events)
                more = len(page.events) >= _BATCH_EVENTS
                steps: list[Step] = []
                for event in page.events:
                    step = orchestration_step(event, roster)
                    if step is not None:
                        steps.append(step)
                for group in chunks(steps):
                    yield StepsItem(group)
            live = {entry.dispatch_id for entry in roster if entry.state in self._live}
            draining |= {key for key in offsets if key not in live and key not in gone}
            draining &= {entry.dispatch_id for entry in roster}
            for entry in followed(
                (entry for entry in roster if entry.dispatch_id not in gone),
                draining,
                self._live,
                self._cap,
            ):
                key = entry.dispatch_id
                try:
                    worker_page = await self._workers.read(key, offsets.get(key, 0))
                except WorkerNotFound:
                    # The ledger has no record yet or any more: read again on the next tick.
                    draining.discard(key)
                    continue
                except WorkerLedgerUnavailable:
                    continue  # The ledger cannot be read now: the same offset next tick.
                offsets[key] = worker_page.offset
                for group in chunks(agent_steps(worker_page, entry, self._now())):
                    yield StepsItem(group)
                if worker_page.more:
                    more = True
                elif key in draining:
                    draining.discard(key)
                    gone.add(key)
            if not more:
                await self._sleep(self._poll)
