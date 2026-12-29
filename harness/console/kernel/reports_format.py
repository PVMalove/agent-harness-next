"""Formatting, status labels, filtering, sorting, and Markdown export for console reports."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from ...orchestration.core.report_evidence import evidence_is_none
from ...orchestration.ledger.lifecycle import JsonObject, JsonValue
from .duration import compact_duration
from .export import MarkdownDocument, MarkdownSection
from .json_fields import strings, text
from .reports_models import (
    BatchSummary,
    BatchTimeline,
    LedgerView,
    QaAttempt,
    QaRun,
    ReportEntry,
    ReportLine,
    StageEntry,
    _ROLE_FLOW_SEPARATOR,
    _objects,
)
from .status import Status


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
            return Status(
                "running", "в работе · отчёта ещё нет", "in progress · no report yet"
            )
        return Status(
            "warning",
            f"{entry.state} · отчёта ещё нет",
            f"{entry.state} · no report yet",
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
