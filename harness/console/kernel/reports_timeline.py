"""Batch chronology builder for the console Reports ledger view."""

from __future__ import annotations

from typing import cast

from ...orchestration.ledger.lifecycle import JsonObject
from .json_fields import strings, text
from .reports_models import BatchTimeline, LedgerView, TimelineEvent, _objects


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
