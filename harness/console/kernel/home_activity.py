"""Per-link activity of the Home contour, counted from the orchestration events the console
observed: how many events per minute each link of the contour saw in the last window, how long
ago the last one was, and how many of them were failures and how long ago the last failure and
the last success were. A pure function of the events and the time; nothing here reads a file."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

# The window the counters cover. Events per minute = events in the window * 60 / window.
WINDOW_SECONDS = 300

type EventPredicate = Callable[[Mapping[str, object]], bool]


def _kind(*kinds: str) -> EventPredicate:
    return lambda event: event.get("event") in kinds


def _moved_to(state: str) -> EventPredicate:
    return lambda event: (
        event.get("event") == "dispatch.transition" and event.get("to") == state
    )


def _any_of(*predicates: EventPredicate) -> EventPredicate:
    return lambda event: any(predicate(event) for predicate in predicates)


# The links of the contour with the events each one sees; this is the one place of the mapping.
# decision: Python policy -> IPC; typed: IPC -> Rust runtime; write: runtime -> SQLite WAL;
# launch: runtime -> Supervisor; audit: runtime -> audit chain; receipts: Supervisor -> receipts.
_LINK_EVENTS: tuple[tuple[str, EventPredicate], ...] = (
    ("decision", _kind("gate.decision")),
    ("typed", _kind("batch.transition", "dispatch.transition", "gate.decision")),
    ("write", _kind("batch.transition", "dispatch.transition")),
    ("launch", _moved_to("working")),
    ("audit", lambda _event: True),
    ("receipts", _any_of(_kind("qa.run", "qa.attempt"), _moved_to("reported"))),
)
ACTIVITY_LINKS: tuple[str, ...] = tuple(link for link, _ in _LINK_EVENTS)

# The states that end a batch or a dispatch unsuccessfully, and the QA report outcomes that do.
_FAILED_STATES = frozenset({"failed", "blocked"})
_FAILED_OUTCOMES = frozenset({"failed", "blocked"})
# A dispatch that fails from one of these states failed before its worker was running.
_BEFORE_WORK = frozenset({"proposed", "approved", "dispatched"})


def _failed_transition(
    kind: str, *, before: frozenset[str] | None = None
) -> EventPredicate:
    """A move of `kind` into a failed state from a known state (of `before`, when given). A record
    first seen already failed has no previous state: it is history, not a failure of now."""

    def failed(event: Mapping[str, object]) -> bool:
        if event.get("event") != kind or event.get("to") not in _FAILED_STATES:
            return False
        source = event.get("from")
        return isinstance(source, str) and (before is None or source in before)

    return failed


def _gate_refused(event: Mapping[str, object]) -> bool:
    return event.get("event") == "gate.decision" and event.get("decision") in {
        "block",
        "fail",
    }


def _qa_failed(event: Mapping[str, object]) -> bool:
    kind = event.get("event")
    return kind == "qa.attempt" or (
        kind == "qa.run" and event.get("outcome") in _FAILED_OUTCOMES
    )


def _worker_failed(event: Mapping[str, object]) -> bool:
    return (
        event.get("event") == "dispatch.transition"
        and event.get("from") == "working"
        and event.get("to") in _FAILED_STATES
    )


def _never(_event: Mapping[str, object]) -> bool:
    return False


# The failures each link sees in the same events; this is the one place of that mapping. A gate
# that blocks or fails a stage, a stop of the automatic path and a failed batch are failures of
# the policy decision; a dispatch that fails before its worker runs is a launch failure; a failed
# QA lane attempt, a failed or blocked QA report and a worker that ends failed are failures of the
# execution receipts. The IPC, the store writes and the audit chain report no failure of their own
# in the events, so they never show one.
_LINK_FAILURES: dict[str, EventPredicate] = {
    "decision": _any_of(
        _gate_refused, _kind("auto.stop"), _failed_transition("batch.transition")
    ),
    "typed": _never,
    "write": _never,
    "launch": _failed_transition("dispatch.transition", before=_BEFORE_WORK),
    "audit": _never,
    "receipts": _any_of(_qa_failed, _worker_failed),
}


@dataclass(frozen=True)
class LinkActivity:
    link: str
    events_per_minute: float
    # None: the link saw no event in the window.
    last_event_age_seconds: float | None
    # The failures of the link in the window, the age of the last one and the age of the link's
    # last event that is not a failure; None: there was none in the window.
    failures_in_window: int = 0
    last_failure_age_seconds: float | None = None
    last_success_age_seconds: float | None = None


@dataclass(frozen=True)
class HomeActivity:
    window_seconds: int
    # All events of the window, whatever their link.
    events_per_minute: float
    links: tuple[LinkActivity, ...]
    last_event_age_seconds: float | None
    events_total_window: int

    def to_payload(self) -> dict[str, object]:
        return {
            "window_seconds": self.window_seconds,
            "events_per_minute": self.events_per_minute,
            "links": [
                {
                    "link": link.link,
                    "events_per_minute": link.events_per_minute,
                    "last_event_age_seconds": link.last_event_age_seconds,
                    "failures_in_window": link.failures_in_window,
                    "last_failure_age_seconds": link.last_failure_age_seconds,
                    "last_success_age_seconds": link.last_success_age_seconds,
                }
                for link in self.links
            ],
            "last_event_age_seconds": self.last_event_age_seconds,
            "events_total_window": self.events_total_window,
        }


def _observed(event: Mapping[str, object]) -> datetime | None:
    value = event.get("observed_at")
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def _round(value: float) -> float:
    return round(value, 1)


def build_activity(
    events: Iterable[Mapping[str, object]], now: datetime
) -> HomeActivity:
    """The activity of the last `WINDOW_SECONDS` before `now`. An event with no readable time is
    skipped; an event stamped after `now` counts as age 0. No event in the window gives zero
    counters and no age, never an age made up."""
    seen: list[tuple[Mapping[str, object], float]] = []
    for event in events:
        moment = _observed(event)
        if moment is None:
            continue
        age = max(0.0, (now - moment).total_seconds())
        if age <= WINDOW_SECONDS:
            seen.append((event, age))
    links = []
    for name, accepts in _LINK_EVENTS:
        failed = _LINK_FAILURES[name]
        ages = [age for event, age in seen if accepts(event)]
        failures = [age for event, age in seen if failed(event)]
        successes = [age for event, age in seen if accepts(event) and not failed(event)]
        links.append(
            LinkActivity(
                name,
                _round(len(ages) * 60 / WINDOW_SECONDS),
                _round(min(ages)) if ages else None,
                len(failures),
                _round(min(failures)) if failures else None,
                _round(min(successes)) if successes else None,
            )
        )
    return HomeActivity(
        WINDOW_SECONDS,
        _round(len(seen) * 60 / WINDOW_SECONDS),
        tuple(links),
        _round(min(age for _, age in seen)) if seen else None,
        len(seen),
    )
