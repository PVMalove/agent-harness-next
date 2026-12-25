"""Infrastructure reader that assembles a batch's redacted worker logs into a zip archive.

Reads ledger records without the ledger lock (same pattern as ``worker_steps.py``), resolves log
paths strictly through the existing ``worker_observation`` allowlist helpers, redacts secrets
line-by-line, and never writes to the project or follows symlinks outside allowed directories.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.runtime_client import RuntimeClient, read_state
from harness.orchestration.worker_observation import (
    external_log_path,
    qa_commands_dir,
    structured_log_path,
    supervised_log_path,
)

from ..domain.batch_logs import (
    MAX_BATCH_RAW_BYTES,
    MAX_LOG_FILE_BYTES,
    BatchLogArchive,
    BatchLogDispatch,
    BatchLogFile,
    BatchLogInvalid,
    BatchLogLedgerUnavailable,
    BatchLogNotFound,
    build_manifest,
    build_zip_archive,
    redact_log_bytes,
    safe_archive_filename,
)
from ..domain.worker_steps import WorkerFacts, select_source, valid_dispatch_id
from .state_store import read_store_records

STORE_READ_SECONDS = 2
_QA_STAGE_FILE = re.compile(
    r"([0-9]{3,}\.json|[A-Za-z0-9][A-Za-z0-9._-]*\.stdout\.log)"
)


def _records(repo: Path, paths: Sequence[str]) -> dict[str, Mapping[str, object]]:
    return read_store_records(
        repo,
        paths,
        operation_prefix="console.batch-logs",
        timeout_seconds=STORE_READ_SECONDS,
        unavailable_error=BatchLogLedgerUnavailable,
        client_factory=RuntimeClient,
        state_reader=read_state,
    )


def _str(record: Mapping[str, object], key: str) -> str:
    value = record.get(key)
    return value if isinstance(value, str) else ""


def _read_capped(path: Path, limit: int) -> tuple[bytes, bool]:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        return raw[:limit], True
    return raw, False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _single_log_entry(
    dispatch_id: str,
    source: str,
    path: Path | None,
    reason: str | None,
    remaining_budget: int,
) -> tuple[BatchLogFile, tuple[str, bytes] | None, int]:
    if path is None:
        status = "outside_storage" if reason == "log_outside_storage" else "missing"
        return (
            BatchLogFile(archive_path=None, status=status, reason=reason or "no_log"),
            None,
            remaining_budget,
        )
    ext = "jsonl" if source == "structured" else "log"
    archive_path = f"dispatches/{dispatch_id}/{source}.{ext}"
    if not path.exists():
        return (
            BatchLogFile(
                archive_path=archive_path, status="missing", reason="log_missing"
            ),
            None,
            remaining_budget,
        )
    if not path.is_file():
        return (
            BatchLogFile(
                archive_path=archive_path, status="unavailable", reason="log_unreadable"
            ),
            None,
            remaining_budget,
        )
    if remaining_budget <= 0:
        return (
            BatchLogFile(
                archive_path=archive_path,
                status="unavailable",
                reason="batch_size_limit",
                truncated=True,
            ),
            None,
            0,
        )
    limit = min(MAX_LOG_FILE_BYTES, remaining_budget)
    try:
        raw, truncated = _read_capped(path, limit)
    except OSError:
        return (
            BatchLogFile(
                archive_path=archive_path, status="unavailable", reason="log_unreadable"
            ),
            None,
            remaining_budget,
        )
    payload = redact_log_bytes(raw)
    return (
        BatchLogFile(
            archive_path=archive_path,
            status="included",
            bytes=len(payload),
            truncated=truncated,
        ),
        (archive_path, payload),
        max(0, remaining_budget - len(raw)),
    )


def _qa_stage_entries(
    dispatch_id: str,
    directory: Path | None,
    reason: str | None,
    remaining_budget: int,
) -> tuple[list[BatchLogFile], list[tuple[str, bytes]], int]:
    if directory is None:
        status = "outside_storage" if reason == "log_outside_storage" else "missing"
        return (
            [BatchLogFile(archive_path=None, status=status, reason=reason or "no_log")],
            [],
            remaining_budget,
        )
    if not directory.is_dir():
        return (
            [BatchLogFile(archive_path=None, status="missing", reason="log_missing")],
            [],
            remaining_budget,
        )
    resolved_root = directory.resolve()
    try:
        candidates = sorted(directory.iterdir(), key=lambda item: item.name)
    except OSError:
        return (
            [
                BatchLogFile(
                    archive_path=None, status="unavailable", reason="log_unreadable"
                )
            ],
            [],
            remaining_budget,
        )
    files_meta: list[BatchLogFile] = []
    payloads: list[tuple[str, bytes]] = []
    for entry in candidates:
        if not _QA_STAGE_FILE.fullmatch(entry.name):
            continue
        stage_id = (
            entry.name.removesuffix(".stdout.log")
            if entry.name.endswith(".stdout.log")
            else None
        )
        archive_path = f"dispatches/{dispatch_id}/stages/{entry.name}"
        resolved = entry.resolve()
        if not resolved.is_relative_to(resolved_root):
            files_meta.append(
                BatchLogFile(
                    archive_path=archive_path,
                    status="outside_storage",
                    reason="log_outside_storage",
                    stage_id=stage_id,
                )
            )
            continue
        if not resolved.is_file():
            files_meta.append(
                BatchLogFile(
                    archive_path=archive_path,
                    status="unavailable",
                    reason="log_unreadable",
                    stage_id=stage_id,
                )
            )
            continue
        if remaining_budget <= 0:
            files_meta.append(
                BatchLogFile(
                    archive_path=archive_path,
                    status="unavailable",
                    reason="batch_size_limit",
                    truncated=True,
                    stage_id=stage_id,
                )
            )
            continue
        limit = min(MAX_LOG_FILE_BYTES, remaining_budget)
        try:
            raw, truncated = _read_capped(resolved, limit)
        except OSError:
            files_meta.append(
                BatchLogFile(
                    archive_path=archive_path,
                    status="unavailable",
                    reason="log_unreadable",
                    stage_id=stage_id,
                )
            )
            continue
        payload = redact_log_bytes(raw)
        files_meta.append(
            BatchLogFile(
                archive_path=archive_path,
                status="included",
                bytes=len(payload),
                truncated=truncated,
                stage_id=stage_id,
            )
        )
        payloads.append((archive_path, payload))
        remaining_budget = max(0, remaining_budget - len(raw))
    if not files_meta:
        files_meta.append(
            BatchLogFile(archive_path=None, status="missing", reason="log_missing")
        )
    return files_meta, payloads, remaining_budget


def _resolve_dispatch_log(
    repo: Path, facts: WorkerFacts, source: str
) -> tuple[Path | None, str | None]:
    if source == "stages":
        return qa_commands_dir(repo / STATE_REL, facts.dispatch, facts.status)
    if source == "structured" and facts.dispatch.get("purpose") == "publish":
        return external_log_path(repo, facts.dispatch)
    if source == "structured" and facts.dispatch.get("execution"):
        return supervised_log_path(repo / STATE_REL, facts.dispatch)
    if source == "structured":
        receipt = facts.status.get("adapter_receipt") if facts.status else None
        return structured_log_path(repo, receipt, facts.dispatch_id)
    if source == "plain":
        return external_log_path(repo, facts.dispatch)
    return None, "no_log"


def _dispatch_ids(batch: Mapping[str, object]) -> list[str]:
    raw = batch.get("dispatches")
    if not isinstance(raw, list):
        return []
    found: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        value = entry.get("dispatch_id") if isinstance(entry, Mapping) else entry
        if isinstance(value, str) and valid_dispatch_id(value) and value not in seen:
            seen.add(value)
            found.append(value)
    return found


def build_batch_log_archive(repo: Path, batch_id: str) -> BatchLogArchive:
    """Read the batch and its dispatches from the store and build the redacted zip archive."""
    if not valid_dispatch_id(batch_id):
        raise BatchLogInvalid(f"invalid batch id: {batch_id!r}")
    batch_path = f"batches/{batch_id}.json"
    batch = _records(repo, [batch_path]).get(batch_path)
    if batch is None or batch.get("batch_id") != batch_id:
        raise BatchLogNotFound(batch_id)

    ids = _dispatch_ids(batch)
    record_paths = [
        path
        for dispatch_id in ids
        for path in (
            f"dispatches/{dispatch_id}.json",
            f"dispatch-status/{dispatch_id}.json",
        )
    ]
    records = _records(repo, record_paths) if record_paths else {}

    remaining_budget = MAX_BATCH_RAW_BYTES
    dispatch_entries: list[BatchLogDispatch] = []
    zip_files: list[tuple[str, bytes]] = []

    for dispatch_id in ids:
        dispatch = records.get(f"dispatches/{dispatch_id}.json")
        status = records.get(f"dispatch-status/{dispatch_id}.json")
        if dispatch is None:
            dispatch_entries.append(
                BatchLogDispatch(
                    dispatch_id=dispatch_id,
                    role="",
                    runtime="",
                    state="",
                    source="none",
                    files=(
                        BatchLogFile(
                            archive_path=None,
                            status="missing",
                            reason="dispatch_missing",
                        ),
                    ),
                )
            )
            continue
        facts = WorkerFacts(dispatch_id=dispatch_id, dispatch=dispatch, status=status)
        source = select_source(facts)
        path, reason = _resolve_dispatch_log(repo, facts, source)
        if source == "stages":
            files_meta, payloads, remaining_budget = _qa_stage_entries(
                dispatch_id, path, reason, remaining_budget
            )
            zip_files.extend(payloads)
        else:
            file_meta, payload, remaining_budget = _single_log_entry(
                dispatch_id, source, path, reason, remaining_budget
            )
            files_meta = [file_meta]
            if payload is not None:
                zip_files.append(payload)
        dispatch_entries.append(
            BatchLogDispatch(
                dispatch_id=dispatch_id,
                role=_str(dispatch, "role"),
                runtime=_str(dispatch, "resolved_runtime") or _str(dispatch, "runtime"),
                state=_str(status, "state") if status else _str(dispatch, "state"),
                source=source,
                files=tuple(files_meta),
            )
        )

    manifest = build_manifest(
        batch_id=batch_id,
        ticket=_str(batch, "ticket"),
        branch=_str(batch, "branch"),
        batch_state=_str(batch, "state"),
        batch_created_at=_str(batch, "created_at"),
        exported_at=_utc_now(),
        dispatches=dispatch_entries,
    )
    return BatchLogArchive(
        batch_id=batch_id,
        filename=safe_archive_filename(batch_id),
        data=build_zip_archive(manifest, zip_files),
        manifest=manifest,
    )
