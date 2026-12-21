"""Данные для раздела Reports консоли средствами только стандартной библиотеки.

Тонкий фасад поверх разделённых модулей:
- ``reports_models`` — модели данных и константы;
- ``reports_loader`` — нестрогое чтение записей ledger и runtime store;
- ``reports_format`` — форматирование статусов, фильтрация, сортировка и экспорт Markdown;
- ``reports_timeline`` — сборка хронологии batch;
- ``reports_codec`` — JSON-кодек снимков Reports и Orchestration.
"""

from __future__ import annotations

from pathlib import Path

from .reports_codec import (
    LEDGER_PAYLOAD_VERSION as LEDGER_PAYLOAD_VERSION,
    _LEDGER_KEYS as _LEDGER_KEYS,
    _OPTIONAL_LEDGER_KEYS as _OPTIONAL_LEDGER_KEYS,
    _attempt_from as _attempt_from,
    _batch_from as _batch_from,
    _command_from as _command_from,
    _dispatches_from as _dispatches_from,
    _event_from as _event_from,
    _present as _present,
    _qa_run_from as _qa_run_from,
    _report_from as _report_from,
    _report_head as _report_head,
    _stage_from as _stage_from,
    _stage_head as _stage_head,
    _strings_of as _strings_of,
    ledger_from_payload as ledger_from_payload,
    ledger_payload as ledger_payload,
    timeline_from_payload as timeline_from_payload,
    timeline_payload as timeline_payload,
)
from .reports_format import (
    _BATCH_STATES as _BATCH_STATES,
    _CHECK_RESULTS as _CHECK_RESULTS,
    _CHECK_WORDS as _CHECK_WORDS,
    _OUTCOMES as _OUTCOMES,
    _REVIEW_SEVERITIES as _REVIEW_SEVERITIES,
    _SEVERITY_WORDS as _SEVERITY_WORDS,
    _cell as _cell,
    _check_lines as _check_lines,
    _checks_text as _checks_text,
    _evidence_line as _evidence_line,
    _evidence_summary as _evidence_summary,
    _review_lines as _review_lines,
    _review_text as _review_text,
    batch_start_text as batch_start_text,
    batch_status as batch_status,
    batch_timing_text as batch_timing_text,
    filter_reports as filter_reports,
    outcome_status as outcome_status,
    qa_attempts_text as qa_attempts_text,
    qa_log_text as qa_log_text,
    qa_run_status as qa_run_status,
    qa_run_text as qa_run_text,
    report_document as report_document,
    report_header as report_header,
    report_section_lines as report_section_lines,
    report_sections as report_sections,
    role_flow_text as role_flow_text,
    select_stages as select_stages,
    stage_status as stage_status,
    timeline_document as timeline_document,
    timestamp as timestamp,
)
from .reports_loader import (
    INTERACTIVE_STORE_READ_TIMEOUT_SECONDS as INTERACTIVE_STORE_READ_TIMEOUT_SECONDS,
    STORE_PATH_CHUNK as STORE_PATH_CHUNK,
    STORE_READ_TIMEOUT_SECONDS as STORE_READ_TIMEOUT_SECONDS,
    QaLog as QaLog,
    StoreRead as StoreRead,
    _AUDIT_COLLECTION as _AUDIT_COLLECTION,
    _DIRECTORIES as _DIRECTORIES,
    _STORE_COLLECTIONS as _STORE_COLLECTIONS,
    _audit_index as _audit_index,
    _build_view as _build_view,
    _completed_at as _completed_at,
    _file_qa_logs as _file_qa_logs,
    _first_write_at as _first_write_at,
    _load_qa as _load_qa,
    _load_stages as _load_stages,
    _read_directory as _read_directory,
    _runtime_read as _runtime_read,
    _store_records as _store_records,
    load_ledger_view as _load_ledger_view_impl,
)
from .reports_models import (
    QA_LOG_TAIL_LINES as QA_LOG_TAIL_LINES,
    REPORT_SECTIONS as REPORT_SECTIONS,
    REPORT_SECTION_TITLES as REPORT_SECTION_TITLES,
    BatchSummary as BatchSummary,
    BatchTimeline as BatchTimeline,
    LedgerView as LedgerView,
    QaAttempt as QaAttempt,
    QaRun as QaRun,
    ReportEntry as ReportEntry,
    ReportLine as ReportLine,
    StageEntry as StageEntry,
    StoreUnreadable as StoreUnreadable,
    TimelineEvent as TimelineEvent,
    _QA_SHA256 as _QA_SHA256,
    _ROLE_FLOW_SEPARATOR as _ROLE_FLOW_SEPARATOR,
    _objects as _objects,
)
from .reports_timeline import _build_timeline as _build_timeline


def load_ledger_view(
    repo: Path,
    *,
    store_read: StoreRead | None = None,
    read_timeout: float = STORE_READ_TIMEOUT_SECONDS,
) -> LedgerView:
    """Load the orchestration ledger view, forwarding ``_runtime_read`` for testability."""
    return _load_ledger_view_impl(
        repo,
        store_read=store_read,
        read_timeout=read_timeout,
        runtime_read_factory=_runtime_read,
    )
