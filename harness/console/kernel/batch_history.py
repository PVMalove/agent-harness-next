"""Store-aware batch history for the 'Open recovery' entry. Textual-free.

The file-ledger view the Orchestration screen reads is empty on the runtime-store epoch, where
recovery lives. This source lists batches from `batch list` (which reads both epochs through the
core) and, for the one batch the operator selected, asks `recovery status` once whether the core
reports a suspension or an unfinished operation. Nothing is probed for unselected batches, and a
status the core did not give is shown as not checked, never as 'no recovery needed'.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .container_route.model import JsonObject, State, _text
from .coordinator_api import ApiResult, CoordinatorApi, CoordinatorCalls, Outcome
from .home_snapshot import _bool, _fields, _int, _list, _str
from .json_fields import items_or_empty
from .json_fields import mapping_or_empty
from .runner import CommandRunner, capturing_runner


@dataclass(frozen=True)
class ProgressSegment:
    """One role of the coordinator's `progress` field: its status enum and attempt count."""

    role: str
    status: str
    attempts: int


# One glyph per coordinator status; the console reads the statuses, never derives them.
PROGRESS_GLYPHS = {
    "done": "■",
    "running": "▶",
    "awaiting-decision": "◆",
    "rejected": "✗",
    "blocked": "!",
    "cancelled": "–",
    "waiting": "□",
}


def _progress_of(value: object) -> tuple[ProgressSegment, ...]:
    """The segments of a `batch list` `progress` object; a broken segment is dropped."""
    segments = []
    for item in items_or_empty(mapping_or_empty(value).get("segments")):
        data = mapping_or_empty(item)
        role, status, attempts = (
            data.get("role"),
            data.get("status"),
            data.get("attempts"),
        )
        if (
            isinstance(role, str)
            and isinstance(status, str)
            and isinstance(attempts, int)
            and not isinstance(attempts, bool)
        ):
            segments.append(ProgressSegment(role, status, attempts))
    return tuple(segments)


@dataclass(frozen=True)
class HistoryBatch:
    batch_id: str
    ticket: str
    branch: str
    state: str
    created_at: str
    terminal: bool
    dispatches: int
    open_dispatches: int
    next_action: str
    progress: tuple[ProgressSegment, ...] = ()

    @classmethod
    def of(cls, item: JsonObject) -> "HistoryBatch":
        return cls(
            batch_id=_text(item.get("batch_id")),
            ticket=_text(item.get("ticket"), "—"),
            branch=_text(item.get("branch")),
            state=_text(item.get("state"), "не сообщается"),
            created_at=_text(item.get("created_at")),
            terminal=item.get("terminal") is True,
            dispatches=_count(item.get("dispatches")),
            open_dispatches=_count(item.get("open_dispatches")),
            next_action=_text(item.get("next_action")),
            progress=_progress_of(item.get("progress")),
        )

    @property
    def label(self) -> str:
        """`#711 · active · batch-1 · 2 открытых`: one line for the history list."""
        parts = [self.ticket, self.state, self.batch_id]
        if self.open_dispatches:
            parts.append(f"{self.open_dispatches} открытых")
        return " · ".join(parts)


def progress_line(batch: HistoryBatch) -> str:
    """`■▶□□□ developer · попытки: 2`: a glyph per role and the first role not yet done."""
    if not batch.progress:
        return ""
    bar = "".join(PROGRESS_GLYPHS.get(item.status, "?") for item in batch.progress)
    current = next(
        (item for item in batch.progress if item.status != "done"), batch.progress[-1]
    )
    return f"{bar} {current.role} · попытки: {current.attempts}"


def _count(value: object) -> int:
    if isinstance(value, list):
        return len(value)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass(frozen=True)
class History:
    batches: tuple[HistoryBatch, ...] = ()
    unavailable: str = ""  # the core's own text when the list could not be read

    def find(self, batch_id: str) -> HistoryBatch | None:
        return next((item for item in self.batches if item.batch_id == batch_id), None)

    def in_state(self, state: str) -> tuple[HistoryBatch, ...]:
        return tuple(item for item in self.batches if item.state == state)

    def state_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.batches:
            counts[item.state] = counts.get(item.state, 0) + 1
        return counts

    def to_payload(self) -> dict[str, object]:
        """The JSON-safe form a console server reply carries."""
        return {
            "batches": [
                {**asdict(item), "progress": [asdict(step) for step in item.progress]}
                for item in self.batches
            ],
            "unavailable": self.unavailable,
        }

    @classmethod
    def from_payload(cls, payload: object) -> History:
        """The history a `to_payload` result describes; any schema break is `ValueError`."""
        found = _fields(payload, cls)
        return cls(
            batches=tuple(
                _history_batch_from(item) for item in _list(found["batches"])
            ),
            unavailable=_str(found["unavailable"]),
        )


def _history_batch_from(value: object) -> HistoryBatch:
    found = _fields(value, HistoryBatch)
    return HistoryBatch(
        batch_id=_str(found["batch_id"]),
        ticket=_str(found["ticket"]),
        branch=_str(found["branch"]),
        state=_str(found["state"]),
        created_at=_str(found["created_at"]),
        terminal=_bool(found["terminal"]),
        dispatches=_int(found["dispatches"]),
        open_dispatches=_int(found["open_dispatches"]),
        next_action=_str(found["next_action"]),
        progress=tuple(_segment_from(item) for item in _list(found["progress"])),
    )


def _segment_from(value: object) -> ProgressSegment:
    found = _fields(value, ProgressSegment)
    return ProgressSegment(
        role=_str(found["role"]),
        status=_str(found["status"]),
        attempts=_int(found["attempts"]),
    )


@dataclass(frozen=True)
class RecoveryEntry:
    """Whether 'Open recovery' is offered for a batch, and why."""

    batch_id: str
    enabled: bool
    state: State
    reason: str


def load_history(api: CoordinatorCalls) -> History:
    """`batch list`, newest first. A failed or unreadable answer is `unavailable` text."""
    result = api.call(("batch", "list"))
    if not result.ok or result.document is None:
        return History(unavailable=result.problem_text or result.outcome.value)
    items = [
        HistoryBatch.of(mapping_or_empty(item))
        for item in items_or_empty(result.document.get("batches"))
    ]
    items = [item for item in items if item.batch_id]
    items.sort(key=lambda item: item.created_at, reverse=True)
    return History(tuple(items))


def recovery_reason(document: JsonObject) -> str:
    """Why the core wants recovery for this batch, or `` `` when it reports nothing unfinished:
    a hold, an unfinished or interrupted action, a stopped batch or one needing attention, or any
    diagnostic."""
    hold = mapping_or_empty(document.get("hold"))
    if hold:
        return _text(
            hold.get("message"), _text(hold.get("reason"), "удержание runtime")
        )
    intent = mapping_or_empty(document.get("intent"))
    if _text(intent.get("status")) in ("pending", "interrupted"):
        return f"незавершённое действие recovery: {_text(intent.get('action'), '—')} ({_text(intent.get('status'))})"
    lifecycle = mapping_or_empty(document.get("lifecycle"))
    if lifecycle.get("stopped") is True:
        return "batch остановлен"
    if lifecycle.get("needs_attention") is True:
        return _text(lifecycle.get("attention_reason"), "batch требует внимания")
    for item in items_or_empty(document.get("diagnostics")):
        data = mapping_or_empty(item)
        return _text(data.get("message"), _text(data.get("code"), "есть диагностика"))
    return ""


class BatchHistorySource:
    """The history and a lazy, per-batch recovery gate over one client."""

    def __init__(
        self,
        repo: Path,
        runner: CommandRunner = capturing_runner,
        *,
        api: CoordinatorCalls | None = None,
    ) -> None:
        self.api: CoordinatorCalls = api or CoordinatorApi(repo, runner)
        self._entries: dict[str, RecoveryEntry] = {}
        self.history = History()

    def reload(self) -> History:
        self.history = load_history(self.api)
        self._entries.clear()
        return self.history

    def recovery_entry(self, batch_id: str) -> RecoveryEntry:
        """Asks `recovery status` for `batch_id` on first use and remembers the answer."""
        cached = self._entries.get(batch_id)
        if cached is not None:
            return cached
        result = self.api.call(
            ("recovery", "status"), {"batch": batch_id, "json": True}
        )
        entry = self._entry_from(batch_id, result)
        self._entries[batch_id] = entry
        return entry

    def forget(self, batch_id: str) -> None:
        self._entries.pop(batch_id, None)

    @staticmethod
    def _entry_from(batch_id: str, result: ApiResult) -> RecoveryEntry:
        return recovery_entry_from(batch_id, result)


def recovery_entry_from(batch_id: str, result: ApiResult) -> RecoveryEntry:
    """Whether 'Open recovery' is offered for `batch_id` after its `recovery status` answer."""
    # A refusal is a document too: the core printed its findings and exited 2.
    if (
        result.outcome not in (Outcome.DOCUMENT, Outcome.REFUSED)
        or result.document is None
    ):
        text = result.problem_text or result.outcome.value
        return RecoveryEntry(
            batch_id, False, State.NOT_CHECKED, f"не проверено: {text}"
        )
    reason = recovery_reason(result.document)
    if reason:
        return RecoveryEntry(batch_id, True, State.WARN, reason)
    return RecoveryEntry(
        batch_id,
        False,
        State.OK,
        "ядро не сообщает приостановки или незавершённой операции",
    )
