"""Read-only ledger and runtime-store loader for the console Reports view."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ...gate_runner.gate_runner import parse_command_log
from ...orchestration.core.constants import STATE_REL, TERMINAL_BATCH_STATES
from ...orchestration.core.state_view import read_with_batches
from ...orchestration.ledger.lifecycle import JsonObject, LifecycleLedger
from ...orchestration.ledger.repository import open_state_repository
from .json_fields import text
from .reports_format import select_stages
from .reports_models import (
    BatchSummary,
    LedgerView,
    QA_LOG_TAIL_LINES,
    QaAttempt,
    QaRun,
    ReportEntry,
    StageEntry,
    StoreUnreadable,
    _QA_SHA256,
    _objects,
)

if TYPE_CHECKING:
    from ...orchestration.runtime_client import RuntimeClient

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


def _read_directory(root: Path, directory: str) -> list[JsonObject]:
    """Считывает все валидные JSON-записи из указанной поддиректории ledger."""
    records: list[JsonObject] = []
    for path in sorted((root / directory).glob("*.json")):
        record = LifecycleLedger.read_record_lenient(path)
        if record is not None:
            records.append(record)
    return records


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


def load_ledger_view(
    repo: Path,
    *,
    store_read: StoreRead | None = None,
    read_timeout: float = STORE_READ_TIMEOUT_SECONDS,
    runtime_read_factory: Callable[[RuntimeClient, float], StoreRead] | None = None,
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

                make_read = runtime_read_factory or _runtime_read
                # The reads of one view share one connection and one ``hello``.
                with RuntimeClient(repo) as client:
                    records = _store_records(make_read(client, read_timeout))
        except StoreUnreadable as exc:
            return LedgerView(unavailable=str(exc))
        return _build_view(records, ())
    root = LifecycleLedger(state).records_root_lenient()
    if root is None:
        return LedgerView(
            unavailable="ledger оркестрации не найден или не инициализирован"
        )
    records = {
        directory: _read_directory(root, directory) for directory in _DIRECTORIES
    }
    return _build_view(records, _file_qa_logs(root))
