"""Data models and constants for the console Reports and Orchestration ledger view."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ...orchestration.ledger.lifecycle import JsonObject, JsonValue
from .status import Status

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

ReportLine = tuple[Status | None, str]


class StoreUnreadable(Exception):
    """The runtime store did not answer a ``state.read`` of the view."""


def _objects(value: JsonValue | None) -> list[JsonObject]:
    """Извлекает список JSON-объектов (словарей) из произвольного JSON-значения."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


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
        from .reports_timeline import _build_timeline

        batch = self._batch_records.get(batch_id)
        if batch is None:
            return None
        return _build_timeline(self, batch)
