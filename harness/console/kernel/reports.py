"""Данные для раздела Reports консоли средствами только стандартной библиотеки: отчёты о завершении
из выбранного поколения ledger жизненного цикла, их фильтры и секции, а также хронология batch.

Все операции представляют собой нестрогое чтение данных с диска (`LifecycleLedger.records_root_lenient`
и `read_record_lenient` — те же вызовы только для чтения, которые используют проверки health
`orchestration.*` и `delivery_stats`): отсутствующая, неполная или повреждённая запись приводит к отсутствию
значения вместо сбоя экрана. Модуль ничего не записывает, не мигрирует и не блокирует ledger.

Отчёт о завершении не содержит собственной метки времени (см. `_persist_report` в
harness/orchestration/workflow/reports.py), поэтому его датой служит запись журнала аудита для
`reports/<dispatch_id>.json`; изменения состояния batch считываются из записей `transition` того же аудита.
Логи QA gate (`qa-artifacts/<sha256>.log`) связываются с отчётом QA через `sha256:<digest>` в поле Output;
неудачные попытки qa-lane (`qa-lane/attempts/*.json`) — по `dispatch_id`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from ...gate_runner.gate_runner import parse_command_log
from ...orchestration.core.constants import STATE_REL, TERMINAL_BATCH_STATES
from ...orchestration.core.report_evidence import evidence_is_none
from ...orchestration.core.state_view import read_with_batches
from ...orchestration.ledger.lifecycle import (
    JsonObject,
    JsonValue,
    LifecycleLedger,
)
from ...orchestration.ledger.repository import open_state_repository
from .duration import compact_duration
from .export import MarkdownDocument, MarkdownSection
from .home_snapshot import _bool, _fields, _int, _list, _optional, _str
from .json_fields import strings, text
from .status import Status

if TYPE_CHECKING:
    from ...orchestration.runtime_client import RuntimeClient

REPORT_SECTIONS = ("Output", "Checks", "Risks", "Blockers", "Next action")
# The Russian title a screen shows for each section; the English name stays the section's key in
# the ledger reader, the Markdown export and the web console.
REPORT_SECTION_TITLES = {
    "Output": "Вывод",
    "Checks": "Проверки",
    "Review": "Ревью",
    "Risks": "Риски",
    "Blockers": "Блокеры",
    "Next action": "Следующее действие",
    "QA log": "Лог QA",
}
QA_LOG_TAIL_LINES = 15
_QA_SHA256 = re.compile(r"sha256:([0-9a-f]{64})")
_ROLE_FLOW_SEPARATOR = " → "


@dataclass(frozen=True)
class ReportEntry:
    """Отчёт о завершении задачи вместе с атрибутами ledger для фильтрации и отображения в списке."""

    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    outcome: str
    reported_at: str
    report: JsonObject


@dataclass(frozen=True)
class StageEntry:
    """A recorded dispatch, with its completion report when one is available."""

    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    state: str
    at: str
    report: ReportEntry | None = None
    # When the dispatch was created and when its worker last sent a heartbeat; "" when unknown.
    started_at: str = ""
    heartbeat_at: str = ""

    @property
    def finished(self) -> bool:
        return self.report is not None or self.state in {
            "reported",
            "cancelled",
            "failed",
            "abandoned",
        }


@dataclass(frozen=True)
class BatchSummary:
    """Краткая сводка по batch (идентификатор, тикет, состояние, время создания)."""

    batch_id: str
    ticket: str
    state: str
    created_at: str
    branch: str = ""
    pr_created_at: str = ""
    pr_url: str = ""
    pr_state: str = "unknown"
    # The ticket title the tracker gives; "" while it is unknown (the ledger records none).
    title: str = ""
    # When the batch first entered a finished state, from its audited transition; "" while it is
    # open or when the audit records no such transition.
    completed_at: str = ""


@dataclass(frozen=True)
class TimelineEvent:
    """Событие хронологии выполнения batch (смена состояния, dispatch, отчёт, решение координатора, оценка риска)."""

    at: str
    kind: str
    text: str
    role: str | None = None


@dataclass(frozen=True)
class BatchTimeline:
    """Полная хронология batch: сводка, последовательность ролей (role flow) и список событий."""

    batch: BatchSummary
    role_flow: list[str]
    events: list[TimelineEvent]


@dataclass(frozen=True)
class QaAttempt:
    """Попытка выполнения в qa-lane, завершившаяся сбоем до сохранения отчёта QA."""

    dispatch_id: str
    stage: str
    failed_at: str
    message: str


@dataclass(frozen=True)
class QaRun:
    """Лог прогона QA gate с результатами команд и хвостом вывода."""

    artifact: str
    logged_at: str
    dispatch_id: str | None
    ticket: str
    outcome: str
    commands: list[tuple[str, int]]
    tail: list[str]
    total_lines: int


@dataclass(frozen=True)
class LedgerView:
    """Полный снимок записей ledger оркестрации, считанный для раздела Reports.

    Поля не переназначаются: `load_ledger_view` только заполняет их контейнеры при чтении.
    """

    reports: list[ReportEntry] = field(default_factory=list)
    batches: list[BatchSummary] = field(default_factory=list)
    qa_runs: list[QaRun] = field(default_factory=list)
    qa_attempts: list[QaAttempt] = field(default_factory=list)
    unavailable: str | None = None
    # The Reports KPIs the server computed; `pipeline_kpi.reports_kpi_from_payload` reads them.
    reports_kpi: dict[str, int | None] | None = None
    _batch_records: dict[str, JsonObject] = field(default_factory=dict)
    _dispatches: dict[str, JsonObject] = field(default_factory=dict)
    _risks: dict[str, JsonObject] = field(default_factory=dict)
    _audit: dict[str, list[JsonObject]] = field(default_factory=dict)
    stages: list[StageEntry] = field(default_factory=list)

    def dispatch_records(self) -> list[JsonObject]:
        """Все записи dispatch ledger (для статистики по ролям)."""
        return list(self._dispatches.values())

    def dispatches_by_id(self) -> Mapping[str, JsonObject]:
        """The ledger's dispatch records by dispatch id, read-only."""
        return MappingProxyType(self._dispatches)

    def timeline(self, batch_id: str) -> BatchTimeline | None:
        """Строит хронологию для указанного batch либо возвращает None, если batch не найден."""
        batch = self._batch_records.get(batch_id)
        if batch is None:
            return None
        return _build_timeline(self, batch)


def _objects(value: JsonValue | None) -> list[JsonObject]:
    """Извлекает список JSON-объектов (словарей) из произвольного JSON-значения."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _read_directory(root: Path, directory: str) -> list[JsonObject]:
    """Считывает все валидные JSON-записи из указанной поддиректории ledger."""
    records: list[JsonObject] = []
    for path in sorted((root / directory).glob("*.json")):
        record = LifecycleLedger.read_record_lenient(path)
        if record is not None:
            records.append(record)
    return records


# The record directories of one generation that the view reads, by their path under the root.
_DIRECTORIES = (
    "audit",
    "batches",
    "dispatches",
    "dispatch-status",
    "reports",
    "risk-assessments",
    "qa-lane/attempts",
)
# The runtime store answers each of these collections in one frame; all of them together, or the
# batches, dispatches and reports collections of a long-lived project, would not fit one. The
# batches are read by path through their plans (``read_with_batches``).
_STORE_COLLECTIONS = ("dispatch-status", "risk-assessments", "qa-lane")
# The audit of a long-lived project outgrows one frame, so it is read by pages (ADR 0049). The view
# uses it only for the first write timestamps: it is read last, and a failure to read it (a runtime
# older than paged reads, whose whole answer would not fit one frame) leaves the view without them.
_AUDIT_COLLECTION = "audit"
# The dispatch and report records are read by path, this many paths per ``state.read``.
STORE_PATH_CHUNK = 100
STORE_READ_TIMEOUT_SECONDS = 10
# A caller that waits on the UI thread bounds its reads shorter: a runtime that is down or busy
# then costs a moment, not the whole retry window of a background read.
INTERACTIVE_STORE_READ_TIMEOUT_SECONDS = 2

# ``state.read`` of the runtime store: the records by path of the collections and the paths.
type StoreRead = Callable[[Sequence[str], Sequence[str]], Mapping[str, object]]
# A QA gate log: its path under the records root and its lines.
type QaLog = tuple[str, list[str]]


class StoreUnreadable(Exception):
    """The runtime store did not answer a ``state.read`` of the view."""


def _runtime_read(client: RuntimeClient, timeout_seconds: float) -> StoreRead:
    """``state.read`` through the project's runtime; the console never starts the runtime."""
    from ...orchestration.runtime_client import (
        RuntimeClientError,
        read_state,
        read_state_pages,
    )

    def read(collections: Sequence[str], paths: Sequence[str]) -> Mapping[str, object]:
        # The audit is read by pages; every other read fits one frame.
        paged = list(collections) == [_AUDIT_COLLECTION] and not paths
        try:
            return (read_state_pages if paged else read_state)(
                client,
                {"collections": list(collections), "paths": list(paths)},
                operation_id=f"console.ledger-{uuid.uuid4().hex}",
                timeout_seconds=timeout_seconds,
            ).records
        except RuntimeClientError as exc:
            raise StoreUnreadable(
                f"runtime store не ответил на state.read ({exc.code})"
            ) from exc

    return read


def _store_records(read: StoreRead) -> dict[str, list[JsonObject]]:
    """The records of the view from the runtime store, by directory and in path order.

    Every batch is read by path through its plan; a dispatch and its report are read by the id
    that a batch entry or a dispatch status names."""
    found: dict[str, list[JsonObject]] = {directory: [] for directory in _DIRECTORIES}

    def add(records: Mapping[str, object]) -> None:
        for path, record in sorted(records.items()):
            directory = path.rpartition("/")[0]
            if directory in found and isinstance(record, dict):
                found[directory].append(cast(JsonObject, record))

    add(read_with_batches(read))
    for collection in _STORE_COLLECTIONS:
        add(read([collection], []))
    ids = {
        text(entry.get("dispatch_id"))
        for batch in found["batches"]
        for entry in _objects(batch.get("dispatches"))
    } | {text(status.get("dispatch_id")) for status in found["dispatch-status"]}
    paths = [
        f"{directory}/{dispatch_id}.json"
        for directory in ("dispatches", "reports")
        for dispatch_id in sorted(ids - {""})
    ]
    for start in range(0, len(paths), STORE_PATH_CHUNK):
        add(read([], paths[start : start + STORE_PATH_CHUNK]))
    try:
        add(read([_AUDIT_COLLECTION], []))
    except StoreUnreadable:
        found["audit"] = []
    return found


def _file_qa_logs(root: Path) -> Iterable[QaLog]:
    """The QA gate logs of a file generation, read one at a time."""
    for path in sorted((root / "qa-artifacts").glob("*.log")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        yield f"qa-artifacts/{path.name}", lines


def _audit_index(events: list[JsonObject]) -> dict[str, list[JsonObject]]:
    """Строит индекс событий аудита ledger, сгруппированных по относительному пути файла."""
    index: dict[str, list[JsonObject]] = {}
    for event in events:
        details = event.get("details")
        if not isinstance(details, dict) or not isinstance(event.get("at"), str):
            continue
        path = details.get("path")
        if isinstance(path, str):
            index.setdefault(path, []).append(event)
    for items in index.values():
        items.sort(key=lambda item: text(item.get("at")))
    return index


def _completed_at(view: LedgerView, batch_id: str, record: JsonObject) -> str:
    """When a finished batch first moved into a finished state, by its audited transition."""
    if record.get("state") not in TERMINAL_BATCH_STATES:
        return ""
    for event in view._audit.get(f"batches/{batch_id}.json", []):
        details = event.get("details")
        if (
            event.get("action") == "transition"
            and isinstance(details, dict)
            and details.get("to") in TERMINAL_BATCH_STATES
            and details.get("from") not in TERMINAL_BATCH_STATES
        ):
            return text(event.get("at"))
    return ""


def _first_write_at(view: LedgerView, relative: str) -> str:
    """Определяет временную метку первой записи неизменяемого объекта по событиям аудита."""
    for event in view._audit.get(relative, []):
        if event.get("action") in {"immutable-record", "immutable-artifact"}:
            return text(event.get("at"))
    return ""


def load_ledger_view(
    repo: Path,
    *,
    store_read: StoreRead | None = None,
    read_timeout: float = STORE_READ_TIMEOUT_SECONDS,
) -> LedgerView:
    """Загружает полное представление данных ledger оркестрации для указанного репозитория.

    In the runtime-store epoch the records come from the store (``store_read``, by default the
    project's runtime), never from the archived file generation; the store answers no QA gate log
    to ``state.read``, so the view then has no QA runs. ``read_timeout`` bounds each runtime
    read; a caller on the UI thread passes ``INTERACTIVE_STORE_READ_TIMEOUT_SECONDS``."""
    state = repo / STATE_REL
    if open_state_repository(state).is_runtime_store:
        try:
            if store_read is not None:
                records = _store_records(store_read)
            else:
                from ...orchestration.runtime_client import RuntimeClient

                # The reads of one view share one connection and one ``hello``.
                with RuntimeClient(repo) as client:
                    records = _store_records(_runtime_read(client, read_timeout))
        except StoreUnreadable as exc:
            return LedgerView(unavailable=str(exc))
        return _build_view(records, ())
    root = LifecycleLedger(state).records_root_lenient()
    if root is None:
        return LedgerView(
            unavailable="ledger оркестрации не найден или не инициализирован"
        )
    records = {directory: _read_directory(root, directory) for directory in _DIRECTORIES}
    return _build_view(records, _file_qa_logs(root))


def _build_view(
    records: Mapping[str, list[JsonObject]], qa_logs: Iterable[QaLog]
) -> LedgerView:
    """The view of the records of one generation, by directory, and of its QA gate logs."""
    view = LedgerView(_audit=_audit_index(records["audit"]))
    for record in records["dispatches"]:
        dispatch_id = record.get("dispatch_id")
        if isinstance(dispatch_id, str):
            view._dispatches[dispatch_id] = record
    for record in records["risk-assessments"]:
        risk_id = record.get("risk_assessment_id")
        if isinstance(risk_id, str):
            view._risks[risk_id] = record
    for record in records["batches"]:
        batch_id = record.get("batch_id")
        if not isinstance(batch_id, str):
            continue
        view._batch_records[batch_id] = record
        view.batches.append(
            BatchSummary(
                batch_id=batch_id,
                ticket=text(record.get("ticket"), "?"),
                state=text(record.get("state"), "?"),
                created_at=text(record.get("created_at")),
                branch=text(record.get("branch")),
                completed_at=_completed_at(view, batch_id, record),
            )
        )
    view.batches.sort(key=lambda batch: batch.created_at, reverse=True)
    for report in records["reports"]:
        dispatch_id = report.get("dispatch_id")
        if not isinstance(dispatch_id, str):
            continue
        dispatch = view._dispatches.get(dispatch_id, {})
        view.reports.append(
            ReportEntry(
                dispatch_id=dispatch_id,
                batch_id=text(dispatch.get("batch_id")),
                ticket=text(report.get("ticket"), "?"),
                role=text(report.get("role"), "?"),
                outcome=text(report.get("outcome"), "?"),
                reported_at=_first_write_at(view, f"reports/{dispatch_id}.json"),
                report=report,
            )
        )
    view.reports.sort(key=lambda entry: entry.reported_at, reverse=True)
    _load_stages(view, records["dispatch-status"])
    _load_qa(view, qa_logs, records["qa-lane/attempts"])
    return view


def timestamp(value: str) -> datetime | None:
    """Parse a recorded, timezone-aware time; missing/invalid times remain unknown."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def batch_start_text(batch: BatchSummary) -> str:
    start = timestamp(batch.created_at)
    return start.strftime("%d.%m.%Y %H:%M UTC") if start else "начало: неизвестно"


def batch_timing_text(batch: BatchSummary, *, language: str = "ru") -> str:
    """Elapsed wall time to PR creation, never inferred from publish or merge."""
    if batch.pr_state == "missing":
        return "PR has not been created" if language == "en" else "PR ещё не создан"
    if batch.pr_state != "found":
        return "to PR: unknown" if language == "en" else "до PR: неизвестно"
    start, end = timestamp(batch.created_at), timestamp(batch.pr_created_at)
    if start is None or end is None or end < start:
        return "to PR: unknown" if language == "en" else "до PR: неизвестно"
    seconds = int((end - start).total_seconds())
    return ("to PR: " if language == "en" else "до PR: ") + compact_duration(
        seconds, language
    )


# Outcome of a completion report -> its status kind and Russian/English label.
_OUTCOMES = {
    "completed": ("accepted", "завершено", "completed"),
    "blocked": ("warning", "заблокировано", "blocked"),
    "failed": ("error", "ошибка", "failed"),
}
# State of a batch -> its status kind and Russian/English label.
_BATCH_STATES = {
    "planned": ("not_started", "запланирован", "planned"),
    "awaiting-approval": ("not_started", "ждёт подтверждения", "awaiting approval"),
    "active": ("running", "в работе", "in progress"),
    "blocked": ("warning", "заблокирован", "blocked"),
    "completed": ("accepted", "завершён", "completed"),
    "failed": ("error", "провален", "failed"),
    "not-required": ("not_started", "не требуется", "not required"),
    "abandoned": ("paused", "отменён", "abandoned"),
}


def stage_status(entry: StageEntry, *, narrow: bool = False) -> Status:
    """A stage row's status, a symbol and a label: `✔ отчёт получен · завершено`, or
    `▶ в работе · отчёта ещё нет` while a worker runs without a report. A value the console does
    not know is shown as the ledger wrote it. A narrow terminal drops `получен`."""
    if entry.report is None:
        if entry.state == "working":
            return Status("running", "в работе · отчёта ещё нет", "in progress · no report yet")
        return Status(
            "warning", f"{entry.state} · отчёта ещё нет", f"{entry.state} · no report yet"
        )
    outcome = entry.report.outcome
    kind, ru, en = _OUTCOMES.get(outcome, ("warning", outcome, outcome))
    word_ru, word_en = (
        ("отчёт", "report") if narrow else ("отчёт получен", "report received")
    )
    return Status(kind, f"{word_ru} · {ru}", f"{word_en} · {en}")


def batch_status(batch: BatchSummary) -> Status:
    """A batch row's status, a symbol and a label; an unknown state is shown as recorded."""
    kind, ru, en = _BATCH_STATES.get(batch.state, ("warning", batch.state, batch.state))
    return Status(kind, ru, en)


def outcome_status(outcome: str) -> Status:
    """A report outcome as a symbol and a word: `✔ завершено`; an unknown one as the ledger
    wrote it."""
    kind, ru, en = _OUTCOMES.get(outcome, ("warning", outcome, outcome))
    return Status(kind, ru, en)


def qa_run_status(run: QaRun) -> Status:
    """The verdict of a QA gate run: `passed` unless a command exited non-zero."""
    if any(code != 0 for _, code in run.commands):
        return Status("error", "не пройден", "failed")
    return Status("accepted", "пройден", "passed")


ReportLine = tuple[Status | None, str]
_REVIEW_SEVERITIES = {
    "none": "accepted",
    "clean": "accepted",
    "warning": "warning",
    "blocker": "error",
}
_CHECK_RESULTS = {
    "pass": "accepted",
    "fail": "error",
    "not_run": "not_started",
}
# The words of a check result and of a review axis severity: (Russian, English).
_CHECK_WORDS = {
    "pass": ("пройдена", "passed"),
    "fail": ("не пройдена", "failed"),
    "not_run": ("не запускалась", "not run"),
}
_SEVERITY_WORDS = {
    "none": ("нет замечаний", "no findings"),
    "clean": ("чисто", "clean"),
    "warning": ("замечания", "warnings"),
    "blocker": ("блокер", "blocker"),
}


def _check_lines(report: JsonObject) -> list[ReportLine]:
    lines: list[ReportLine] = []
    for check in _objects(report.get("checks_run")):
        result = text(check.get("result"), "?")
        kind = _CHECK_RESULTS.get(result, "warning")
        ru, en = _CHECK_WORDS.get(result, (result, result))
        evidence = text(check.get("evidence"))
        command = text(check.get("command"), "?")
        lines.append(
            (
                Status(kind, ru, en),
                f"{command} — {evidence}" if evidence else command,
            )
        )
    return lines or [(None, _checks_text(report))]


def _review_lines(review: JsonObject) -> list[ReportLine]:
    lines: list[ReportLine] = [
        (None, f"candidate: {text(review.get('candidate_commit'), '?')}")
    ]
    for axis in ("standards", "spec"):
        evidence = review.get(axis)
        if not isinstance(evidence, dict):
            continue
        findings = _objects(evidence.get("findings"))
        severity = text(evidence.get("severity"), "?")
        ru, en = _SEVERITY_WORDS.get(severity, (severity, severity))
        status = Status(_REVIEW_SEVERITIES.get(severity, "warning"), ru, en)
        lines.append((status, f"{axis} · находок: {len(findings)}"))
        lines.extend(
            (
                None,
                f"  [{text(item.get('severity'), '?')}] {text(item.get('summary'))}: "
                f"{text(item.get('evidence'))}",
            )
            for item in findings
        )
    return lines


def _evidence_line(body: str) -> ReportLine:
    if body == "none":
        return (Status("accepted", "нет", "none"), "")
    if body:
        return (Status("warning", "есть", "present"), body)
    return (Status("not_started", "не указано", "not stated"), "")


def report_section_lines(report: JsonObject) -> list[tuple[str, list[ReportLine]]]:
    """The sections of `report_sections`, each as lines a screen can draw: a check, a review axis,
    and a risk or blocker line carry a status (symbol and label); the rest is plain text. The text
    of `report_sections` itself, and the Markdown export built from it, do not change."""
    sections: list[tuple[str, list[ReportLine]]] = []
    for title, body in report_sections(report):
        lines: list[ReportLine]
        review = report.get("review")
        if title == "Checks":
            lines = _check_lines(report)
        elif title == "Review" and isinstance(review, dict):
            lines = _review_lines(review)
        elif title in ("Risks", "Blockers"):
            lines = [_evidence_line(body)]
        else:
            lines = [(None, body or "—")]
        sections.append((title, lines))
    return sections


def _load_stages(view: LedgerView, status_records: list[JsonObject]) -> None:
    statuses = {text(record.get("dispatch_id")): record for record in status_records}
    dispatches = dict(view._dispatches)
    entries: dict[str, JsonObject] = {}
    for batch_id, batch in view._batch_records.items():
        for entry in _objects(batch.get("dispatches")):
            dispatch_id = text(entry.get("dispatch_id"))
            if dispatch_id:
                entries[dispatch_id] = entry
                dispatches.setdefault(dispatch_id, {**entry, "batch_id": batch_id})
    reports = {entry.dispatch_id: entry for entry in view.reports}
    for dispatch_id in reports:
        dispatches.setdefault(dispatch_id, {})
    for dispatch_id, dispatch in dispatches.items():
        report = reports.get(dispatch_id)
        batch_id = text(dispatch.get("batch_id")) or (report.batch_id if report else "")
        batch = view._batch_records.get(batch_id, {})
        status = statuses.get(dispatch_id, {})
        view.stages.append(
            StageEntry(
                dispatch_id=dispatch_id,
                batch_id=batch_id,
                ticket=report.ticket
                if report
                else text(dispatch.get("ticket")) or text(batch.get("ticket"), "?"),
                role=report.role if report else text(dispatch.get("role"), "?"),
                state=text(status.get("state"))
                or text(entries.get(dispatch_id, {}).get("state"), "неизвестно"),
                at=report.reported_at
                if report
                else text(dispatch.get("created_at"))
                or _first_write_at(view, f"dispatches/{dispatch_id}.json"),
                report=report,
                started_at=text(dispatch.get("created_at"))
                or _first_write_at(view, f"dispatches/{dispatch_id}.json"),
                heartbeat_at=text(status.get("heartbeat_at")),
            )
        )
    view.stages[:] = select_stages(view.stages)


def select_stages(
    stages: list[StageEntry],
    *,
    ticket: str = "",
    role: str = "",
    outcome: str = "",
    date: str = "",
    state: str = "",
    completion: str = "all",
    sort_by: str = "time",
    descending: bool = True,
) -> list[StageEntry]:
    """Apply combined filters and stable ordering; unknown times always go last."""
    ticket, role, state = (value.strip().lower() for value in (ticket, role, state))
    outcome, date = outcome.strip().lower(), date.strip()
    shown = [
        entry
        for entry in stages
        if (not ticket or ticket in entry.ticket.lower())
        and (not role or role in entry.role.lower())
        and (not state or state == entry.state.lower())
        and (
            not outcome
            or entry.report is not None
            and outcome == entry.report.outcome.lower()
        )
        and (not date or entry.at.startswith(date))
        and (completion != "open" or not entry.finished)
        and (completion != "finished" or entry.finished)
    ]
    shown.sort(key=lambda entry: entry.dispatch_id)
    if sort_by == "time":
        known = [entry for entry in shown if timestamp(entry.at) is not None]
        unknown = [entry for entry in shown if timestamp(entry.at) is None]
        known.sort(
            key=lambda entry: timestamp(entry.at) or datetime.min.replace(tzinfo=UTC),
            reverse=descending,
        )
        return known + unknown
    if sort_by == "ticket":

        def ticket_key(entry: StageEntry) -> tuple[int, int, str]:
            match = re.fullmatch(r"#?(\d+)", entry.ticket)
            return (0, int(match[1]), "") if match else (1, 0, entry.ticket.lower())

        shown.sort(key=ticket_key, reverse=descending)
    else:
        shown.sort(
            key=lambda entry: (
                entry.role if sort_by == "role" else entry.state
            ).lower(),
            reverse=descending,
        )
    return shown


def _load_qa(
    view: LedgerView, qa_logs: Iterable[QaLog], attempts: list[JsonObject]
) -> None:
    """Загружает логи запусков QA gate и записи неудавшихся попыток qa-lane."""
    reports_by_sha = {
        match.group(1): entry
        for entry in view.reports
        if entry.role == "qa"
        and (match := _QA_SHA256.search(text(entry.report.get("output")))) is not None
    }
    for relative, lines in qa_logs:
        entry = reports_by_sha.get(Path(relative).stem)
        view.qa_runs.append(
            QaRun(
                artifact=relative,
                logged_at=_first_write_at(view, relative),
                dispatch_id=entry.dispatch_id if entry else None,
                ticket=entry.ticket if entry else "?",
                outcome=entry.outcome if entry else "нет отчёта",
                commands=parse_command_log(lines),
                tail=lines[-QA_LOG_TAIL_LINES:],
                total_lines=len(lines),
            )
        )
    view.qa_runs.sort(key=lambda run: run.logged_at, reverse=True)
    for record in attempts:
        view.qa_attempts.append(
            QaAttempt(
                dispatch_id=text(record.get("dispatch_id"), "?"),
                stage=text(record.get("stage"), "?"),
                failed_at=text(record.get("failed_at")),
                message=text(record.get("message")),
            )
        )
    view.qa_attempts.sort(key=lambda attempt: attempt.failed_at, reverse=True)


def qa_run_text(run: QaRun) -> str:
    """Формирует текстовое резюме запуска QA gate (вердикт, список команд и хвост лога)."""
    failed = [(command, code) for command, code in run.commands if code != 0]
    verdict = "failed" if failed else "passed"
    summary = f"итог: {verdict} — команд {len(run.commands)}, с ошибкой {len(failed)}"
    if failed:
        summary += (
            " ("
            + ", ".join(f"{command}: exit {code}" for command, code in failed)
            + ")"
        )
    lines = [
        f"{run.artifact} · {run.logged_at or 'время ?'} · "
        f"{run.dispatch_id or 'без отчёта'} · {run.ticket} · отчёт: {run.outcome}",
        summary,
        f"хвост лога (последние {len(run.tail)} из {run.total_lines} строк):",
        *(f"  {line}" for line in run.tail),
    ]
    return "\n".join(lines)


def qa_attempts_text(attempts: list[QaAttempt]) -> str:
    """Формирует текстовое описание списка неудавшихся попыток qa-lane."""
    return "\n".join(
        [f"попытки qa-lane: {len(attempts)}"]
        + [
            f"  {attempt.failed_at or 'время ?'} · {attempt.dispatch_id} · "
            f"{attempt.stage}: {attempt.message}"
            for attempt in attempts
        ]
    )


def qa_log_text(view: LedgerView, dispatch_id: str) -> str:
    """Формирует полный текст логов QA для указанного dispatch_id."""
    runs = [run for run in view.qa_runs if run.dispatch_id == dispatch_id]
    attempts = [item for item in view.qa_attempts if item.dispatch_id == dispatch_id]
    if not runs and not attempts:
        return ""
    return "\n\n".join(
        [qa_attempts_text(attempts), *(qa_run_text(run) for run in runs)]
    )


def filter_reports(
    reports: list[ReportEntry],
    *,
    ticket: str = "",
    role: str = "",
    outcome: str = "",
    date: str = "",
) -> list[ReportEntry]:
    """Фильтрует список отчётов по тикету, роли, итогу (outcome) и префиксу даты."""
    ticket, role = ticket.strip().lower(), role.strip().lower()
    outcome, date = outcome.strip().lower(), date.strip()
    return [
        entry
        for entry in reports
        if (not ticket or ticket in entry.ticket.lower())
        and (not role or role in entry.role.lower())
        and (not outcome or outcome == entry.outcome.lower())
        and (not date or entry.reported_at.startswith(date))
    ]


def _checks_text(report: JsonObject) -> str:
    """Формирует текстовое описание запущенных проверок из тела отчёта."""
    checks = _objects(report.get("checks_run"))
    if not checks:
        return "проверки не запускались"
    return "\n".join(
        f"• {text(check.get('command'), '?')} — {text(check.get('result'), '?')}: "
        f"{text(check.get('evidence'))}"
        for check in checks
    )


def _review_text(review: JsonObject) -> str:
    """Формирует текстовое описание результатов ревью кандидатов из отчёта."""
    lines = [f"candidate: {text(review.get('candidate_commit'), '?')}"]
    for axis in ("standards", "spec"):
        evidence = review.get(axis)
        if not isinstance(evidence, dict):
            continue
        findings = _objects(evidence.get("findings"))
        lines.append(
            f"{axis}: {text(evidence.get('severity'), '?')}, находок: {len(findings)}"
        )
        lines.extend(
            f"  [{text(item.get('severity'), '?')}] {text(item.get('summary'))}: "
            f"{text(item.get('evidence'))}"
            for item in findings
        )
    return "\n".join(lines)


def _evidence_summary(value: JsonValue) -> str:
    if evidence_is_none(value):
        return "none"
    if isinstance(value, dict) and value.get("status") == "present":
        return text(value.get("details"))
    return ""


def report_sections(report: JsonObject) -> list[tuple[str, str]]:
    """Формирует список именованных секций отчёта в порядке чтения."""
    sections = [
        ("Output", text(report.get("output"))),
        ("Checks", _checks_text(report)),
    ]
    review = report.get("review")
    if isinstance(review, dict):
        sections.append(("Review", _review_text(review)))
    sections.extend(
        [
            ("Risks", _evidence_summary(report.get("risks"))),
            ("Blockers", _evidence_summary(report.get("blockers"))),
            ("Next action", text(report.get("next_coordinator_action"))),
        ]
    )
    return sections


def report_header(entry: ReportEntry) -> str:
    """Формирует сводный заголовок для экрана просмотра отчёта о завершении."""
    files = ", ".join(strings(entry.report.get("changed_files")))
    return (
        f"{entry.ticket} · {entry.role} · {entry.outcome} · {entry.reported_at or 'дата неизвестна'}\n"
        f"dispatch: {entry.dispatch_id}  batch: {entry.batch_id or '?'}\n"
        f"commit: {text(entry.report.get('commit_sha'), '—')}  файлы: {files or '—'}"
    )


def _build_timeline(view: LedgerView, batch: JsonObject) -> BatchTimeline:
    """Собирает структурированную хронологию событий batch из записей ledger."""
    batch_id = cast(str, batch["batch_id"])
    summary = next(item for item in view.batches if item.batch_id == batch_id)
    events: list[TimelineEvent] = [
        TimelineEvent(at=summary.created_at, kind="state", text="batch создан")
    ]
    for audit in view._audit.get(f"batches/{batch_id}.json", []):
        details = audit.get("details")
        if audit.get("action") != "transition" or not isinstance(details, dict):
            continue
        before, after = text(details.get("from")), text(details.get("to"))
        if before and after and before != after:
            events.append(
                TimelineEvent(
                    at=text(audit.get("at")),
                    kind="state",
                    text=f"состояние: {before} → {after}",
                )
            )

    role_flow: list[str] = []
    report_times: dict[str, str] = {}
    for entry in _objects(batch.get("dispatches")):
        dispatch_id = text(entry.get("dispatch_id"))
        dispatch = view._dispatches.get(dispatch_id, {})
        role = text(entry.get("role")) or text(dispatch.get("role"), "?")
        role_flow.append(role)
        purpose = text(dispatch.get("purpose"))
        events.append(
            TimelineEvent(
                at=text(dispatch.get("created_at")),
                kind="dispatch",
                role=role,
                text=f"{role}{f' ({purpose})' if purpose and purpose != 'work' else ''}: "
                f"{dispatch_id}, итог: {text(entry.get('state'), '?')}",
            )
        )
        report = next(
            (item for item in view.reports if item.dispatch_id == dispatch_id), None
        )
        if report is not None:
            report_times[dispatch_id] = report.reported_at
            events.append(
                TimelineEvent(
                    at=report.reported_at,
                    kind="report",
                    role=role,
                    text=f"отчёт {role}: {report.outcome}",
                )
            )

    for decision in _objects(batch.get("coordinator_decisions")):
        parts = [f"решение coordinator: {text(decision.get('decision'), '?')}"]
        next_role = text(decision.get("next_role"))
        if next_role:
            parts.append(f"→ {next_role}")
        approved_by = text(decision.get("approved_by"))
        if approved_by:
            parts.append(f"({approved_by})")
        note = text(decision.get("note"))
        if note and note != "none":
            parts.append(f"— {note}")
        events.append(
            TimelineEvent(
                at=text(decision.get("approved_at")),
                kind="decision",
                text=" ".join(parts),
            )
        )

    # The automatic path (#1296): each approval of the `auto` policy, its stop, and each
    # recovery event (a pause, a resume, a restart) with who approved it.
    for record in _objects(batch.get("auto_decisions")):
        evidence = record.get("evidence")
        decided = text(evidence.get("decision")) if isinstance(evidence, dict) else ""
        dispatch_id = text(record.get("dispatch_id"))
        rationale = text(record.get("rationale"))
        events.append(
            TimelineEvent(
                at=text(record.get("approved_at")),
                kind="decision",
                text=f"политика auto: {decided or text(record.get('kind'), '?')}"
                + (f" ({dispatch_id})" if dispatch_id else "")
                + (f" — {rationale}" if rationale else ""),
            )
        )
    stop = batch.get("auto_stop")
    if isinstance(stop, dict):
        events.append(
            TimelineEvent(
                at=text(stop.get("detected_at")),
                kind="state",
                text=f"автоматический путь остановлен: {text(stop.get('category'), '?')}"
                f" — {text(stop.get('reason'), '?')}",
            )
        )
    for recovery in _objects(batch.get("recovery_events")):
        note = text(recovery.get("note"))
        events.append(
            TimelineEvent(
                at=text(recovery.get("approved_at")),
                kind="decision",
                text=f"восстановление: {text(recovery.get('kind'), '?')} "
                f"({text(recovery.get('approved_by'), '?')})"
                + (f" — {note}" if note else ""),
            )
        )

    for assessment in _objects(batch.get("risk_assessments")):
        risk = view._risks.get(text(assessment.get("risk_assessment_id")), {})
        triggers = strings(assessment.get("matched_triggers"))
        review = (
            "нужен review" if assessment.get("review_required") else "review не нужен"
        )
        events.append(
            TimelineEvent(
                at=text(risk.get("created_at")),
                kind="risk",
                text=f"оценка риска: {', '.join(triggers) or 'триггеров нет'}; {review}",
            )
        )
    for escalation in _objects(batch.get("risk_escalations")):
        triggers = strings(escalation.get("triggers"))
        events.append(
            TimelineEvent(
                at=report_times.get(text(escalation.get("dispatch_id")), ""),
                kind="risk",
                role="developer",
                text=f"эскалация риска: {', '.join(triggers)}",
            )
        )

    # Stable sort: events with no recorded time keep their order and go last.
    events.sort(key=lambda event: (event.at == "", event.at))
    return BatchTimeline(batch=summary, role_flow=role_flow, events=events)


def role_flow_text(timeline: BatchTimeline) -> str:
    """Формирует строку последовательности перехода между ролями через стрелки."""
    return _ROLE_FLOW_SEPARATOR.join(timeline.role_flow) or "dispatch ещё не было"


def _cell(value: str) -> str:
    """Экранирует специальные символы для ячейки таблицы Markdown."""
    return value.replace("|", "\\|").replace("\n", " ")


def report_document(view: LedgerView, entry: ReportEntry) -> MarkdownDocument:
    """Формирует структурированный MarkdownDocument для экспорта отчёта о завершении."""
    report = entry.report
    checks = _objects(report.get("checks_run"))
    sections: list[MarkdownSection] = []
    for title, body in report_sections(report):
        if title == "Checks" and checks:
            body = "\n".join(
                f"- `{text(check.get('command'), '?')}` — {text(check.get('result'), '?')}: "
                f"{text(check.get('evidence'))}"
                for check in checks
            )
        sections.append(MarkdownSection(title, body, preformatted=title == "Review"))
    qa_log = qa_log_text(view, entry.dispatch_id)
    if qa_log:
        sections.append(MarkdownSection("QA log", qa_log, preformatted=True))
    return MarkdownDocument(
        title=f"Completion report {entry.dispatch_id}",
        slug=f"report-{entry.dispatch_id}",
        ticket=entry.ticket,
        meta=[
            ("Ticket", entry.ticket),
            ("Role", entry.role),
            ("Outcome", entry.outcome),
            ("Reported at", entry.reported_at or "неизвестно"),
            ("Dispatch", entry.dispatch_id),
            ("Batch", entry.batch_id or "?"),
            ("Commit", text(report.get("commit_sha"), "—")),
            ("Changed files", ", ".join(strings(report.get("changed_files"))) or "—"),
        ],
        sections=sections,
    )


def timeline_document(timeline: BatchTimeline) -> MarkdownDocument:
    """Формирует структурированный MarkdownDocument для экспорта хронологии batch."""
    batch = timeline.batch
    rows = [
        "| Время | Тип | Роль | Событие |",
        "| --- | --- | --- | --- |",
        *(
            f"| {_cell(event.at or '?')} | {event.kind} | {_cell(event.role or '—')} "
            f"| {_cell(event.text)} |"
            for event in timeline.events
        ),
    ]
    return MarkdownDocument(
        title=f"Хронология batch {batch.batch_id}",
        slug=f"timeline-{batch.batch_id}",
        ticket=batch.ticket,
        meta=[
            ("Ticket", batch.ticket),
            ("Batch", batch.batch_id),
            ("State", batch.state),
            ("Начало", batch_start_text(batch)),
            ("До PR", batch_timing_text(batch)),
            ("PR", batch.pr_url or "неизвестно"),
            ("Маршрут", role_flow_text(timeline)),
        ],
        sections=[MarkdownSection("События", "\n".join(rows))],
    )


# The wire codec of the Reports and Orchestration snapshots: the view without report bodies and raw
# ledger records, small enough to page over the console server. A body and a chronology are read
# with their own requests.
LEDGER_PAYLOAD_VERSION = 2

_LEDGER_KEYS = frozenset(
    {
        "version",
        "batches",
        "reports",
        "stages",
        "qa_runs",
        "qa_attempts",
        "unavailable",
        "dispatches",
    }
)
# A payload may also carry the Reports KPIs the server computed beside the ledger, the
# read-only publication view (`publish_view.publish_payload`) and the evidence matrix
# (`pipeline_kpi.evidence_payload`), which a TUI does not decode.
_OPTIONAL_LEDGER_KEYS = frozenset({"reports_kpi", "publish", "evidence"})


def _present(value: object) -> bool:
    return isinstance(value, dict) and value.get("status") == "present"


def _report_head(entry: ReportEntry) -> dict[str, object]:
    """The report without its body, with whether the body records a risk and a blocker."""
    head = asdict(entry)
    del head["report"]
    head["has_risks"] = _present(entry.report.get("risks"))
    head["has_blockers"] = _present(entry.report.get("blockers"))
    return head


def _stage_head(stage: StageEntry) -> dict[str, object]:
    head = {item.name: getattr(stage, item.name) for item in fields(StageEntry)}
    head["report"] = stage.report.dispatch_id if stage.report else None
    return head


def ledger_payload(view: LedgerView) -> dict[str, object]:
    """The JSON-safe projection of `view`: report bodies dropped, a stage names its report by
    dispatch id, and every dispatch record is reduced to its role."""
    return {
        "version": LEDGER_PAYLOAD_VERSION,
        "batches": [asdict(batch) for batch in view.batches],
        "reports": [_report_head(entry) for entry in view.reports],
        "stages": [_stage_head(stage) for stage in view.stages],
        "qa_runs": [
            {**asdict(run), "commands": [[name, code] for name, code in run.commands]}
            for run in view.qa_runs
        ],
        "qa_attempts": [asdict(attempt) for attempt in view.qa_attempts],
        "unavailable": view.unavailable,
        "dispatches": {
            dispatch_id: (
                {"role": record["role"]} if isinstance(record.get("role"), str) else {}
            )
            for dispatch_id, record in view._dispatches.items()
        },
    }


def _strings_of(
    value: object, kind: type, optional: frozenset[str] = frozenset()
) -> dict[str, str | None]:
    """The fields of a dataclass `kind` whose fields are all strings (`optional` ones may be
    null)."""
    found = _fields(value, kind)
    return {
        name: _optional(item, _str) if name in optional else _str(item)
        for name, item in found.items()
    }


def _batch_from(value: object) -> BatchSummary:
    return BatchSummary(**cast(dict[str, str], _strings_of(value, BatchSummary)))


def _report_from(value: object) -> ReportEntry:
    """A report head; its risk and blocker flags are checked and dropped, the body stays empty."""
    if not isinstance(value, dict) or "report" in value:
        raise ValueError("ReportEntry: not a report head")
    head = dict(value)
    for name in ("has_risks", "has_blockers"):
        _bool(head.pop(name, None))
    found = cast(dict[str, str], _strings_of({**head, "report": ""}, ReportEntry))
    del found["report"]
    return ReportEntry(**found, report={})


def _stage_from(value: object, reports: dict[str, ReportEntry]) -> StageEntry:
    found = _fields(value, StageEntry)
    reference = _optional(found.pop("report"), _str)
    if reference is not None and reference not in reports:
        raise ValueError(f"StageEntry: unknown report {reference!r}")
    return StageEntry(
        **{name: _str(item) for name, item in found.items()},
        report=reports[reference] if reference is not None else None,
    )


def _command_from(value: object) -> tuple[str, int]:
    pair = _list(value)
    if len(pair) != 2:
        raise ValueError(f"not a command pair: {value!r}")
    return _str(pair[0]), _int(pair[1])


def _qa_run_from(value: object) -> QaRun:
    found = _fields(value, QaRun)
    return QaRun(
        artifact=_str(found["artifact"]),
        logged_at=_str(found["logged_at"]),
        dispatch_id=_optional(found["dispatch_id"], _str),
        ticket=_str(found["ticket"]),
        outcome=_str(found["outcome"]),
        commands=[_command_from(item) for item in _list(found["commands"])],
        tail=[_str(item) for item in _list(found["tail"])],
        total_lines=_int(found["total_lines"]),
    )


def _attempt_from(value: object) -> QaAttempt:
    return QaAttempt(**cast(dict[str, str], _strings_of(value, QaAttempt)))


def _dispatches_from(value: object) -> dict[str, JsonObject]:
    if not isinstance(value, dict):
        raise ValueError("dispatches: not an object")
    found: dict[str, JsonObject] = {}
    for dispatch_id, record in value.items():
        if not isinstance(record, dict) or set(record) - {"role"}:
            raise ValueError(f"dispatches: bad record {record!r}")
        found[_str(dispatch_id)] = (
            {"role": _str(record["role"])} if "role" in record else {}
        )
    return found


def ledger_from_payload(payload: object) -> LedgerView:
    """The view a `ledger_payload` result (read back from JSON) describes: report bodies are empty
    and only the dispatch roles are known. Any schema break is `ValueError`."""
    if not isinstance(payload, dict) or not (
        _LEDGER_KEYS <= set(payload) <= _LEDGER_KEYS | _OPTIONAL_LEDGER_KEYS
    ):
        raise ValueError("ledger payload: unexpected fields")
    kpi = payload.get("reports_kpi")
    if kpi is not None and not isinstance(kpi, dict):
        raise ValueError("ledger payload: reports_kpi is not an object")
    version = _int(payload["version"])
    if version != LEDGER_PAYLOAD_VERSION:
        raise ValueError(f"unsupported ledger payload version: {version!r}")
    view = LedgerView(
        reports=[_report_from(item) for item in _list(payload["reports"])],
        batches=[_batch_from(item) for item in _list(payload["batches"])],
        qa_runs=[_qa_run_from(item) for item in _list(payload["qa_runs"])],
        qa_attempts=[_attempt_from(item) for item in _list(payload["qa_attempts"])],
        unavailable=_optional(payload["unavailable"], _str),
        reports_kpi=kpi,
        _dispatches=_dispatches_from(payload["dispatches"]),
    )
    by_id = {entry.dispatch_id: entry for entry in view.reports}
    view.stages.extend(_stage_from(item, by_id) for item in _list(payload["stages"]))
    return view


def timeline_payload(timeline: BatchTimeline) -> dict[str, object]:
    """The JSON-safe form of one batch chronology."""
    return asdict(timeline)


def _event_from(value: object) -> TimelineEvent:
    found = _strings_of(value, TimelineEvent, frozenset({"role"}))
    return TimelineEvent(
        at=cast(str, found["at"]),
        kind=cast(str, found["kind"]),
        text=cast(str, found["text"]),
        role=found["role"],
    )


def timeline_from_payload(payload: object) -> BatchTimeline:
    """The chronology a `timeline_payload` result describes; any schema break is `ValueError`."""
    found = _fields(payload, BatchTimeline)
    return BatchTimeline(
        batch=_batch_from(found["batch"]),
        role_flow=[_str(item) for item in _list(found["role_flow"])],
        events=[_event_from(item) for item in _list(found["events"])],
    )
