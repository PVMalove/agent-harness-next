"""The live step feed of the web console over fakes: the roster from the journal view, the
allowlisted orchestration and agent steps, and which worker logs are read."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import cast

from harness.console.backend.application.events import JournalPage
from harness.console.backend.application.live_steps import (
    LiveSteps,
    RosterItem,
    StepsItem,
)
from harness.console.backend.application.worker_steps import WorkerNotFound
from harness.console.backend.domain.live_steps import (
    AgentStep,
    DispatchTiming,
    InProcessObservation,
    OrchestrationStep,
    RosterDispatch,
    SettledDispatch,
    chunks,
    dispatch_timing,
    followed,
    in_process_observation,
    orchestration_step,
    roster_from_view,
    timed,
)
from harness.console.backend.domain.worker_steps import StepsPage, WorkerStep

LIVE = ("dispatched", "working")
NOW = "2026-11-06T10:00:00+00:00"


def _view(states: dict[str, str]) -> dict[str, object]:
    return {
        "store": "file",
        "batches": {
            "batch-1": {
                "ticket": "#885",
                "state": "active",
                "dispatches": [
                    ["dispatch-a", "architect", "reported"],
                    ["dispatch-d", "developer", "dispatched"],
                    ["dispatch-q", "qa", "dispatched"],
                ],
                "decisions": 1,
            }
        },
        "dispatch_states": states,
        "qa_outcomes": {},
        "qa_attempts": {},
    }


class Journal:
    def __init__(
        self, view: dict[str, object], events: list[dict[str, object]]
    ) -> None:
        self.journal_id = "0123456789abcdef"
        self.floor = 0
        self.view = view
        self.events = events
        self.started = 0

    async def ensure_started(self) -> None:
        self.started += 1

    def read_after(self, position: int, limit: int) -> JournalPage | None:
        head = self.floor + len(self.events)
        inside = self.floor <= position <= head
        return JournalPage(
            journal_id=self.journal_id,
            floor=self.floor,
            head=head,
            events=self.events[position - self.floor :][:limit] if inside else [],
            view=self.view,
            available=True,
        )


def _page(
    dispatch_id: str, steps: list[WorkerStep], offset: int, **fields: object
) -> StepsPage:
    page = StepsPage(
        dispatch_id=dispatch_id,
        source="structured",
        structure="available",
        state="connected",
        reason=None,
        message="",
        offset=offset,
        reset=False,
        more=False,
        last_step_age_seconds=0,
        steps=tuple(steps),
    )
    return replace(page, **fields)  # type: ignore[arg-type]


class Workers:
    """Serves each dispatch's log once from offset 0, then nothing new."""

    def __init__(self, pages: dict[str, StepsPage]) -> None:
        self.pages = pages
        self.reads: list[tuple[str, int]] = []

    async def read(self, dispatch_id: str, offset: int) -> StepsPage:
        self.reads.append((dispatch_id, offset))
        page = self.pages.get(dispatch_id)
        if page is None:
            raise WorkerNotFound(dispatch_id)
        if offset >= page.offset:
            return replace(page, steps=())
        return page


async def _no_sleep(_: float) -> None:
    await asyncio.sleep(0)


def _feed(journal: Journal, workers: Workers, **options: object) -> LiveSteps:
    options.setdefault("sleep", _no_sleep)
    return LiveSteps(
        journal,
        workers,
        now=lambda: NOW,
        live_states=LIVE,
        **options,  # type: ignore[arg-type]
    )


async def _take(
    items: AsyncGenerator[RosterItem | StepsItem, None], count: int
) -> list[RosterItem | StepsItem]:
    taken: list[RosterItem | StepsItem] = []
    async for item in items:
        taken.append(item)
        if len(taken) == count:
            break
    await items.aclose()
    return taken


def test_the_roster_comes_from_the_compact_view_with_status_states_winning() -> None:
    roster = roster_from_view(_view({"dispatch-d": "working"}))

    assert [entry.to_wire() for entry in roster] == [
        {
            "dispatch_id": "dispatch-a",
            "batch_id": "batch-1",
            "ticket": "#885",
            "role": "architect",
            "state": "reported",
            "batch_state": "active",
            "batch_deletable": False,
            "batch_created_at": "",
            "branch": "",
            "started_at": "",
            "last_event_at": "",
            "silent": False,
            "observation": None,
            "purpose": "",
            "execution": None,
            "runtime": "",
            "commits": None,
            "decision": None,
        },
        {
            "dispatch_id": "dispatch-d",
            "batch_id": "batch-1",
            "ticket": "#885",
            "role": "developer",
            "state": "working",
            "batch_state": "active",
            "batch_deletable": False,
            "batch_created_at": "",
            "branch": "",
            "started_at": "",
            "last_event_at": "",
            "silent": False,
            "observation": None,
            "purpose": "",
            "execution": None,
            "runtime": "",
            "commits": None,
            "decision": None,
        },
        {
            "dispatch_id": "dispatch-q",
            "batch_id": "batch-1",
            "ticket": "#885",
            "role": "qa",
            "state": "dispatched",
            "batch_state": "active",
            "batch_deletable": False,
            "batch_created_at": "",
            "branch": "",
            "started_at": "",
            "last_event_at": "",
            "silent": False,
            "observation": None,
            "purpose": "",
            "execution": None,
            "runtime": "",
            "commits": None,
            "decision": None,
        },
    ]
    assert roster_from_view(None) == ()
    assert roster_from_view({"batches": {"b": {"dispatches": [["x"]]}}}) == ()


def _batch(
    ticket: str, created_at: str, *dispatches: list[str], state: str = "active"
) -> dict[str, object]:
    return {
        "ticket": ticket,
        "state": state,
        "created_at": created_at,
        "dispatches": list(dispatches),
        "decisions": 0,
    }


def test_the_roster_lists_tasks_by_descending_ticket_number_and_batches_newest_first() -> (
    None
):
    view = {
        "batches": {
            "batch-a": _batch(
                "#12",
                "2026-11-01T10:00:00+00:00",
                ["dispatch-old-arch", "architect", "reported"],
            ),
            "batch-b": _batch(
                "#1349",
                "2026-10-01T10:00:00+00:00",
                ["dispatch-z-arch", "architect", "reported"],
                ["dispatch-a-dev", "developer", "working"],
            ),
            "batch-c": _batch(
                "#12",
                "2026-11-20T10:00:00+00:00",
                ["dispatch-new-dev", "developer", "reported"],
                ["dispatch-new-qa", "qa", "dispatched"],
            ),
            "batch-d": _batch(
                "",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-none", "developer", "reported"],
            ),
            "batch-e": _batch("#7", "", ["dispatch-seven", "developer", "reported"]),
        },
        "dispatch_states": {},
    }

    roster = roster_from_view(view)

    assert [(entry.ticket, entry.batch_id, entry.dispatch_id) for entry in roster] == [
        ("#1349", "batch-b", "dispatch-z-arch"),
        ("#1349", "batch-b", "dispatch-a-dev"),
        ("#12", "batch-c", "dispatch-new-dev"),
        ("#12", "batch-c", "dispatch-new-qa"),
        ("#12", "batch-a", "dispatch-old-arch"),
        ("#7", "batch-e", "dispatch-seven"),
        ("", "batch-d", "dispatch-none"),
    ]
    created = {
        entry.dispatch_id: entry.to_wire()["batch_created_at"] for entry in roster
    }
    assert created["dispatch-new-qa"] == "2026-11-20T10:00:00+00:00"
    assert created["dispatch-old-arch"] == "2026-11-01T10:00:00+00:00"
    assert created["dispatch-seven"] == ""


def test_a_dispatch_of_a_closed_batch_takes_the_state_of_the_batch_record() -> None:
    view = {
        "batches": {
            "batch-x": _batch(
                "#1349",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-x", "developer", "abandoned"],
                state="abandoned",
            ),
            "batch-y": _batch(
                "#1350",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-y", "developer", "dispatched"],
            ),
        },
        "dispatch_states": {"dispatch-x": "working", "dispatch-y": "working"},
    }

    states = {entry.dispatch_id: entry.state for entry in roster_from_view(view)}

    assert states == {"dispatch-x": "abandoned", "dispatch-y": "working"}


def test_a_dispatch_marked_for_deletion_leaves_the_roster() -> None:
    view = {
        "batches": {
            "batch-x": _batch(
                "#1355",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-marked", "developer", "reported"],
                ["dispatch-kept", "qa", "reported"],
                state="completed",
            ),
            "batch-y": _batch(
                "#1356",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-entry-marked", "developer", "deleting"],
            ),
        },
        "dispatch_states": {"dispatch-marked": "deleting"},
    }

    ids = [entry.dispatch_id for entry in roster_from_view(view)]

    assert ids == ["dispatch-kept"]


def test_a_batch_being_deleted_keeps_its_state_and_settled_dispatches() -> None:
    view = {
        "batches": {
            "batch-x": _batch(
                "#1355",
                "2026-12-01T10:00:00+00:00",
                ["dispatch-settled", "developer", "reported"],
                ["dispatch-open", "qa", "deleting"],
                state="deleting",
            ),
        },
        "dispatch_states": {},
    }

    roster = roster_from_view(view)

    assert [(entry.dispatch_id, entry.batch_state) for entry in roster] == [
        ("dispatch-settled", "deleting")
    ]
    assert roster[0].batch_deletable is False


def test_only_a_closed_batch_is_deletable() -> None:
    states = [
        "completed",
        "not-required",
        "abandoned",
        "active",
        "blocked",
        "failed",
        "paused",
        "deleting",
    ]
    view = {
        "batches": {
            f"batch-{state}": _batch(
                "#1355",
                "2026-12-01T10:00:00+00:00",
                [f"dispatch-{state}", "developer", "reported"],
                state=state,
            )
            for state in states
        },
        "dispatch_states": {},
    }

    deletable = {
        entry.batch_state: entry.to_wire()["batch_deletable"]
        for entry in roster_from_view(view)
    }

    assert deletable == {
        "completed": True,
        "not-required": True,
        "abandoned": True,
        "active": False,
        "blocked": False,
        "failed": False,
        "paused": False,
        "deleting": False,
    }


def test_a_gate_decision_takes_its_role_and_ticket_from_the_roster() -> None:
    roster = roster_from_view(_view({}))
    step = orchestration_step(
        {
            "seq": 7,
            "observed_at": NOW,
            "event": "gate.decision",
            "batch_id": "batch-1",
            "dispatch_id": "dispatch-d",
            "decision": "accept",
            "next_role": "review",
            "approved_by": "policy:auto",
            "approved_at": NOW,
        },
        roster,
    )

    assert step is not None
    assert step.to_wire() == {
        "origin": "orchestration",
        "seq": 7,
        "observed_at": NOW,
        "event": "gate.decision",
        "batch_id": "batch-1",
        "dispatch_id": "dispatch-d",
        "ticket": "#885",
        "role": "developer",
        "from_state": None,
        "to_state": None,
        "decision": "accept",
        "next_role": "review",
        "outcome": None,
        "stage": None,
        "message": "",
        # The approver reaches the client: a person, or the auto policy as here (#1296).
        "approved_by": "policy:auto",
        "category": None,
    }
    batch = orchestration_step(
        {"seq": 1, "event": "batch.transition", "batch_id": "batch-1", "to": "active"},
        roster,
    )
    assert batch is not None and batch.role is None and batch.ticket == "#885"
    assert orchestration_step({"seq": 2, "event": "secret.dump"}, roster) is None


def test_ending_dispatches_are_read_first_and_the_cap_holds() -> None:
    roster = tuple(
        RosterDispatch(f"d{n}", "b", "#1", "developer", "working") for n in range(6)
    ) + (RosterDispatch("done", "b", "#1", "qa", "reported"),)

    chosen = followed(roster, {"done"}, LIVE, 4)

    assert [entry.dispatch_id for entry in chosen] == ["done", "d0", "d1", "d2"]


def test_chunks_keep_each_group_within_the_budget() -> None:
    step = AgentStep(
        "d", "b", "developer", "structured", "available", "log", "x" * 90, NOW
    )
    groups = chunks([step] * 10, budget=1000)

    assert sum(len(group) for group in groups) == 10
    assert len(groups) > 1
    assert all(isinstance(item, AgentStep) for group in groups for item in group)


def test_the_feed_sends_the_roster_then_orchestration_and_agent_steps() -> None:
    journal = Journal(
        _view({"dispatch-d": "working"}),
        [
            {
                "seq": 1,
                "observed_at": NOW,
                "event": "dispatch.transition",
                "batch_id": "batch-1",
                "dispatch_id": "dispatch-d",
                "role": "developer",
                "from": "dispatched",
                "to": "working",
            }
        ],
    )
    workers = Workers(
        {
            "dispatch-d": _page("dispatch-d", [WorkerStep("tool", "Read")], 120),
            "dispatch-q": _page(
                "dispatch-q",
                [WorkerStep("log", "Проверяю")],
                40,
                source="plain",
                structure="unavailable",
            ),
        }
    )

    items = asyncio.run(_take(_feed(journal, workers).subscribe(), 4))

    roster, events, developer, qa = items
    assert isinstance(roster, RosterItem) and roster.reset is True
    assert roster.orchestration == "available"
    assert isinstance(events, StepsItem)
    [transition] = events.steps
    assert isinstance(transition, OrchestrationStep)
    assert (transition.from_state, transition.to_state) == ("dispatched", "working")
    assert isinstance(developer, StepsItem) and isinstance(qa, StepsItem)
    assert [step.to_wire() for step in developer.steps] == [
        {
            "origin": "agent",
            "dispatch_id": "dispatch-d",
            "batch_id": "batch-1",
            "role": "developer",
            "source": "structured",
            "structure": "available",
            "kind": "tool",
            "text": "Read",
            "observed_at": NOW,
        }
    ]
    [plain] = qa.steps
    assert isinstance(plain, AgentStep)
    assert (plain.source, plain.structure, plain.role) == ("plain", "unavailable", "qa")
    assert journal.started == 1
    # The reported architect is never read: only live dispatches are followed.
    assert all(read[0] != "dispatch-a" for read in workers.reads)


def test_a_dispatch_that_left_a_live_state_is_read_to_the_end_and_dropped() -> None:
    journal = Journal(_view({"dispatch-d": "working", "dispatch-q": "reported"}), [])
    workers = Workers(
        {"dispatch-d": _page("dispatch-d", [WorkerStep("tool", "Edit")], 50)}
    )
    sleeps: list[float] = []
    drained = [10**6]

    async def sleep(seconds: float) -> None:
        # Three idle ticks after the drain, then a roster change ends the wait of the test.
        sleeps.append(seconds)
        if len(sleeps) == drained[0] + 3:
            journal.view = _view(
                {"dispatch-d": "reported", "dispatch-q": "reported", "dispatch-a": "x"}
            )
        await asyncio.sleep(0)

    async def scenario() -> list[tuple[str, int]]:
        items = _feed(journal, workers, sleep=sleep).subscribe()
        await anext(items)  # roster
        await anext(items)  # the developer steps
        journal.view = _view({"dispatch-d": "reported", "dispatch-q": "reported"})
        workers.pages["dispatch-d"] = _page(
            "dispatch-d", [WorkerStep("result", "done")], 80
        )
        roster = await anext(items)
        last = await anext(items)
        assert isinstance(roster, RosterItem) and roster.reset is False
        assert isinstance(last, StepsItem)
        assert [step.to_wire()["text"] for step in last.steps] == ["done"]
        reads = len(workers.reads)
        drained[0] = len(sleeps)
        changed = await anext(items)
        assert isinstance(changed, RosterItem)
        await items.aclose()
        return workers.reads[reads:]

    after = asyncio.run(scenario())

    assert after == []


def test_a_new_journal_resets_the_list_and_reads_the_logs_again() -> None:
    journal = Journal(_view({"dispatch-d": "working"}), [])
    workers = Workers(
        {"dispatch-d": _page("dispatch-d", [WorkerStep("tool", "Read")], 10)}
    )

    async def scenario() -> list[RosterItem | StepsItem]:
        items = _feed(journal, workers).subscribe()
        first = [await anext(items), await anext(items)]
        journal.journal_id = "fedcba9876543210"
        second = [await anext(items), await anext(items)]
        await items.aclose()
        return first + second

    roster, steps, again, replayed = asyncio.run(scenario())

    assert isinstance(roster, RosterItem) and roster.reset
    assert isinstance(again, RosterItem) and again.reset
    assert isinstance(steps, StepsItem) and isinstance(replayed, StepsItem)
    assert steps.steps == replayed.steps


def test_an_unknown_dispatch_is_skipped_without_ending_the_feed() -> None:
    journal = Journal(_view({"dispatch-d": "working"}), [])
    workers = Workers({})

    async def scenario() -> list[tuple[str, int]]:
        items = _feed(journal, workers).subscribe()
        await anext(items)
        for _ in range(5):
            await asyncio.sleep(0)
        journal.view = _view({"dispatch-d": "reported"})
        await anext(items)
        await items.aclose()
        return workers.reads

    reads = asyncio.run(scenario())

    assert ("dispatch-d", 0) in reads
    assert all(offset == 0 for _, offset in reads)


def test_a_live_dispatch_without_a_heartbeat_for_ten_minutes_is_silent() -> None:
    entry = roster_from_view(_view({"dispatch-d": "working"}))[1]
    timing = dispatch_timing(
        {"created_at": "2026-11-05T10:00:00+00:00"},
        {
            "heartbeat_at": "2026-11-05T10:05:00+00:00",
            "updated_at": "2026-11-05T10:01:00+00:00",
        },
    )
    assert timing == DispatchTiming(
        "2026-11-05T10:00:00+00:00", "2026-11-05T10:05:00+00:00"
    )
    quiet = timed(entry, timing, "2026-11-05T10:16:00+00:00")
    assert (quiet.started_at, quiet.last_event_at, quiet.silent) == (
        "2026-11-05T10:00:00+00:00",
        "2026-11-05T10:05:00+00:00",
        True,
    )
    assert not timed(entry, timing, "2026-11-05T10:10:00+00:00").silent
    assert timed(entry, None, "2026-11-05T10:16:00+00:00") == entry
    # No heartbeat yet: the dispatch's age decides.
    fresh = dispatch_timing({"created_at": "2026-11-05T10:00:00+00:00"}, None)
    assert fresh.runtime == ""
    assert fresh.last_event_at == ""
    assert timed(entry, fresh, "2026-11-05T10:30:00+00:00").silent


def test_the_roster_names_the_runtime_the_dispatch_record_resolved() -> None:
    entry = roster_from_view(_view({"dispatch-d": "working"}))[1]
    timing = dispatch_timing(
        {"created_at": "2026-11-05T10:00:00+00:00", "resolved_runtime": "codex"}, None
    )
    assert timing.runtime == "codex"
    shown = timed(entry, timing, "2026-11-05T10:01:00+00:00")
    assert shown.runtime == "codex"
    assert shown.to_wire()["runtime"] == "codex"
    # A record without a resolved runtime keeps the roster's empty one.
    assert (
        timed(entry, dispatch_timing({}, None), "2026-11-05T10:01:00+00:00").runtime
        == ""
    )


def test_the_feed_times_a_live_dispatch_every_tick_and_a_finished_one_once() -> None:
    asked: list[str] = []

    async def timing(dispatch_id: str) -> DispatchTiming | None:
        asked.append(dispatch_id)
        return DispatchTiming("2026-11-06T09:00:00+00:00", "2026-11-06T09:55:00+00:00")

    journal = Journal(_view({"dispatch-d": "working"}), [])
    feed = _feed(journal, Workers({}), timing=timing)
    roster = (
        roster_from_view(_view({"dispatch-d": "working"})),
        roster_from_view(_view({"dispatch-d": "working"})),
    )
    first, second = (asyncio.run(feed._timed(entries)) for entries in roster)
    by_id = {entry.dispatch_id: entry for entry in first}
    assert by_id["dispatch-d"].last_event_at == "2026-11-06T09:55:00+00:00"
    # A finished dispatch keeps when it started and ended, and is never silent.
    assert (by_id["dispatch-a"].started_at, by_id["dispatch-a"].last_event_at) == (
        "2026-11-06T09:00:00+00:00",
        "2026-11-06T09:55:00+00:00",
    )
    assert not by_id["dispatch-a"].silent
    assert second == first
    assert sorted(asked) == sorted(
        ["dispatch-a", "dispatch-d", "dispatch-q", "dispatch-d", "dispatch-q"]
    )


def test_a_finished_dispatch_is_read_once_for_its_timing_and_observation() -> None:
    # #1388: one ledger read per finished dispatch and state, not one per port, so the first
    # roster of a long ledger costs one read per dispatch.
    asked: list[str] = []
    ported: list[str] = []
    observed = in_process_observation(None, [])
    ended = DispatchTiming("2026-11-06T09:00:00+00:00", "2026-11-06T09:12:00+00:00")
    live = DispatchTiming("2026-11-06T09:30:00+00:00", "2026-11-06T09:55:00+00:00")

    async def settled(dispatch_id: str) -> SettledDispatch:
        asked.append(dispatch_id)
        return SettledDispatch(ended, observed)

    async def timing(dispatch_id: str) -> DispatchTiming | None:
        ported.append(f"timing {dispatch_id}")
        return live

    async def observation(dispatch_id: str) -> InProcessObservation | None:
        ported.append(f"observation {dispatch_id}")
        return None

    journal = Journal(_view({"dispatch-d": "working"}), [])
    feed = _feed(
        journal, Workers({}), timing=timing, observation=observation, settled=settled
    )

    first = asyncio.run(_take(feed.subscribe(), 1))[0]
    second = asyncio.run(_take(feed.subscribe(), 1))[0]

    assert isinstance(first, RosterItem) and isinstance(second, RosterItem)
    by_id = {entry.dispatch_id: entry for entry in second.dispatches}
    finished = by_id["dispatch-a"]
    assert (finished.started_at, finished.last_event_at, finished.silent) == (
        "2026-11-06T09:00:00+00:00",
        "2026-11-06T09:12:00+00:00",
        False,
    )
    assert finished.observation == observed
    assert by_id["dispatch-d"].last_event_at == "2026-11-06T09:55:00+00:00"
    assert asked == ["dispatch-a"]
    assert not any(name.endswith("dispatch-a") for name in ported)


def test_an_in_process_observation_shows_the_reason_heartbeat_self_report_and_checkpoints() -> (
    None
):
    status = {
        "heartbeat_at": "2026-11-06T09:58:00+00:00",
        "updated_at": "2026-11-06T09:50:00+00:00",
        "model_self_report": {
            "reported_model": "claude-opus-5-5",
            "expected_model": "claude-opus-5-5",
            "match": True,
            "reported_at": "2026-11-06T09:51:00+00:00",
        },
    }
    checkpoint = {
        "checkpoint_id": "cp-1",
        "commit_sha": "1111111aaaa",
        "created_at": "2026-11-06T09:55:00+00:00",
    }
    entry = roster_from_view(_view({"dispatch-d": "working"}))[1]

    sut = replace(entry, observation=in_process_observation(status, [checkpoint]))

    assert sut.to_wire()["observation"] == {
        "stream_reason": "in_process",
        "heartbeat_at": "2026-11-06T09:58:00+00:00",
        "self_report": {
            "reported_model": "claude-opus-5-5",
            "match": True,
            "reported_at": "2026-11-06T09:51:00+00:00",
        },
        "checkpoints": [
            {
                "checkpoint_id": "cp-1",
                "commit_sha": "1111111aaaa",
                "created_at": "2026-11-06T09:55:00+00:00",
            }
        ],
        "checkpoint_count": 1,
    }
    assert entry.to_wire()["observation"] is None


def test_an_observation_without_a_self_report_keeps_the_newest_twenty_checkpoints() -> (
    None
):
    checkpoints = [
        {
            "checkpoint_id": f"cp-{number}",
            "commit_sha": f"sha{number}",
            "created_at": "2026-11-06T09:55:00+00:00",
        }
        for number in range(1, 26)
    ]

    sut = in_process_observation({"model_self_report": "not a report"}, checkpoints)

    assert sut.self_report is None
    assert sut.heartbeat_at == ""
    assert sut.checkpoint_count == 25
    assert [item.checkpoint_id for item in sut.checkpoints] == [
        f"cp-{number}" for number in range(6, 26)
    ]


def test_the_feed_observes_in_process_dispatches_in_any_state_and_reads_a_settled_one_once() -> (
    None
):
    asked: list[str] = []
    observed = in_process_observation(None, [])

    async def observation(dispatch_id: str) -> InProcessObservation | None:
        asked.append(dispatch_id)
        return observed if dispatch_id in {"dispatch-a", "dispatch-d"} else None

    journal = Journal(_view({"dispatch-d": "working"}), [])
    feed = _feed(journal, Workers({}), observation=observation)

    first = asyncio.run(_take(feed.subscribe(), 1))[0]
    second = asyncio.run(_take(feed.subscribe(), 1))[0]

    assert isinstance(first, RosterItem) and isinstance(second, RosterItem)
    by_id = {entry.dispatch_id: entry for entry in second.dispatches}
    assert (by_id["dispatch-a"].state, by_id["dispatch-a"].observation) == (
        "reported",
        observed,
    )
    assert by_id["dispatch-d"].observation == observed
    assert by_id["dispatch-q"].observation is None
    assert sorted(asked) == [
        "dispatch-a",
        "dispatch-d",
        "dispatch-d",
        "dispatch-q",
        "dispatch-q",
    ]


def test_an_unavailable_ledger_skips_the_tick_without_ending_the_feed() -> None:
    from harness.console.backend.application.ports import WorkerLedgerUnavailable

    class Unavailable(Workers):
        async def read(self, dispatch_id: str, offset: int) -> StepsPage:
            self.reads.append((dispatch_id, offset))
            raise WorkerLedgerUnavailable("runtime_unavailable: no socket")

    async def timing(dispatch_id: str) -> DispatchTiming | None:
        raise WorkerLedgerUnavailable("runtime_unavailable: no socket")

    async def observation(dispatch_id: str) -> object:
        raise WorkerLedgerUnavailable("runtime_unavailable: no socket")

    journal = Journal(_view({"dispatch-d": "working"}), [])
    workers = Unavailable({})

    async def scenario() -> RosterItem | StepsItem:
        items = _feed(
            journal, workers, timing=timing, observation=observation
        ).subscribe()
        first = await anext(items)
        for _ in range(5):
            await asyncio.sleep(0)
        journal.view = _view({"dispatch-d": "reported"})
        await anext(items)
        await items.aclose()
        return first

    first = asyncio.run(scenario())

    assert isinstance(first, RosterItem)
    by_id = {entry.dispatch_id: entry for entry in first.dispatches}
    assert by_id["dispatch-d"].started_at == ""
    assert ("dispatch-d", 0) in workers.reads


def _two_batches(states: dict[str, str]) -> dict[str, object]:
    view = _view(states)
    batches = cast(dict[str, object], view["batches"])
    batches["batch-2"] = _batch(
        "#886", "2026-11-06T09:30:00+00:00", ["dispatch-n", "developer", "reported"]
    )
    return view


def test_the_roster_counts_commits_once_per_batch_until_a_state_changes() -> None:
    asked: list[str] = []

    async def commits(batch_id: str) -> dict[str, int] | None:
        asked.append(batch_id)
        return {"dispatch-a": 0, "dispatch-d": 2} if batch_id == "batch-1" else None

    feed = _feed(Journal(_view({}), []), Workers({}), commits=commits)
    first = asyncio.run(feed._counted(roster_from_view(_view({}))))
    again = asyncio.run(feed._counted(roster_from_view(_view({}))))

    assert {entry.dispatch_id: entry.commits for entry in first} == {
        "dispatch-a": 0,
        "dispatch-d": 2,
        "dispatch-q": None,
    }
    assert again == first
    assert asked == ["batch-1"]
    assert first[1].to_wire()["commits"] == 2

    asyncio.run(feed._counted(roster_from_view(_view({"dispatch-d": "reported"}))))
    assert asked == ["batch-1", "batch-1"]


def test_the_roster_counts_a_bounded_number_of_batches_per_tick_newest_first() -> None:
    asked: list[str] = []

    async def commits(batch_id: str) -> dict[str, int] | None:
        asked.append(batch_id)
        return {"dispatch-n": 1}

    view = _two_batches({})
    feed = _feed(Journal(view, []), Workers({}), commits=commits, commit_batches=1)
    first = asyncio.run(feed._counted(roster_from_view(view)))
    second = asyncio.run(feed._counted(roster_from_view(view)))

    assert asked == ["batch-2", "batch-1"]
    assert {entry.dispatch_id: entry.commits for entry in first}["dispatch-a"] is None
    assert {entry.dispatch_id: entry.commits for entry in second}["dispatch-n"] == 1


def test_an_unavailable_ledger_leaves_the_count_unknown_and_asks_again() -> None:
    from harness.console.backend.application.ports import WorkerLedgerUnavailable

    asked: list[str] = []

    async def commits(batch_id: str) -> dict[str, int] | None:
        asked.append(batch_id)
        raise WorkerLedgerUnavailable("runtime_unavailable: no socket")

    feed = _feed(Journal(_view({}), []), Workers({}), commits=commits)
    first = asyncio.run(feed._counted(roster_from_view(_view({}))))
    asyncio.run(feed._counted(roster_from_view(_view({}))))

    assert {entry.commits for entry in first} == {None}
    assert asked == ["batch-1", "batch-1"]


def test_steps_subscribe_logs_redacted_exception_details_on_collect_failed(
    caplog: object,
) -> None:
    import json
    import logging

    import pytest

    from harness.console.backend.api.protocol.steps import replies

    assert isinstance(caplog, pytest.LogCaptureFixture)

    class FailingFeed:
        async def subscribe(self) -> AsyncGenerator[RosterItem | StepsItem, None]:
            if False:
                yield  # pragma: no cover
            raise RuntimeError("boom token=super-secret-value")

    async def _run() -> dict[str, object]:
        stream = replies(
            json.dumps({"id": "req-42", "type": "steps.subscribe"}),
            cast(LiveSteps, FailingFeed()),
        )
        try:
            return cast(dict[str, object], json.loads(await anext(stream)))
        finally:
            await stream.aclose()

    with caplog.at_level(
        logging.ERROR, logger="harness.console.backend.api.protocol.steps"
    ):
        reply = asyncio.run(_run())

    assert reply["ok"] is False
    assert reply["error"] == {
        "code": "collect_failed",
        "message": "RuntimeError",
    }
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "req-42" in message
    assert "RuntimeError" in message
    assert "super-secret-value" not in message
    assert "<redacted>" in message


def test_direct_runs_merge_without_ledger_enrichment() -> None:
    direct = RosterDispatch(
        dispatch_id="fast-1",
        batch_id="should-be-cleared",
        ticket="#1616",
        role="developer",
        state="working",
        batch_state="active",
        batch_deletable=True,
        branch="feature/issue-1616",
        runtime="antigravity",
        purpose="fast-implement",
        silent=False,
        last_event_at=NOW,
    )
    enriched: list[str] = []

    async def _direct_runs() -> tuple[RosterDispatch, ...]:
        return (direct,)

    async def _timing(dispatch_id: str) -> DispatchTiming | None:
        enriched.append(dispatch_id)
        return None

    async def _run() -> RosterItem:
        feed = LiveSteps(
            Journal(
                {
                    "store": "file",
                    "batches": {},
                    "dispatch_states": {},
                    "qa_outcomes": {},
                    "qa_attempts": {},
                },
                [],
            ),
            Workers({}),
            now=lambda: NOW,
            live_states=LIVE,
            timing=_timing,
            direct_runs=_direct_runs,
        )
        stream = feed.subscribe()
        try:
            item = await anext(stream)
            assert isinstance(item, RosterItem)
            return item
        finally:
            await stream.aclose()

    roster = asyncio.run(_run())
    assert len(roster.dispatches) == 1
    entry = roster.dispatches[0]
    assert entry.dispatch_id == "fast-1"
    assert entry.purpose == "fast-implement"
    assert entry.batch_id == ""
    assert entry.batch_state == ""
    assert entry.batch_deletable is False
    assert enriched == []


def test_roster_from_view_carries_recorded_dispatch_decisions() -> None:
    view = {
        "batches": {
            "batch-1": {
                "ticket": "#1615",
                "state": "active",
                "dispatches": [
                    ["d-arch", "architect", "reported"],
                    ["d-dev", "developer", "reported"],
                ],
                "dispatch_decisions": {"d-arch": "accept"},
                "decisions": 1,
            }
        },
        "dispatch_states": {},
    }
    roster = roster_from_view(view)
    assert [(entry.dispatch_id, entry.decision) for entry in roster] == [
        ("d-arch", "accept"),
        ("d-dev", None),
    ]
