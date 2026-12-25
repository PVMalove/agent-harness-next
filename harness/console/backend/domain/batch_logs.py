"""Domain types and pure helpers for exporting a batch's redacted worker logs as a zip archive.

Logs are redacted line-by-line (chunking lines above 8 KiB) via ``redact_visible`` so secrets are
scrubbed without silently truncating normal log files at ``redact_visible``'s 8192-char cap.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from harness.orchestration.worker_observation import redact_visible

# Hard per-file read cap so a runaway worker log cannot exhaust server memory.
MAX_LOG_FILE_BYTES = 16 * 1024 * 1024
# Total archive raw-input cap across all dispatches of one batch.
MAX_BATCH_RAW_BYTES = 64 * 1024 * 1024
# Keep each redact_visible() call safely below its 8192-char internal slice.
_REDACT_CHUNK_CHARS = 4096
# Small overlap so a secret assignment straddling a chunk boundary is still caught.
_REDACT_OVERLAP_CHARS = 256


class BatchLogInvalid(ValueError):
    """The requested batch id is syntactically invalid."""


class BatchLogNotFound(LookupError):
    """No batch with the requested id exists in the ledger."""


class BatchLogLedgerUnavailable(RuntimeError):
    """The runtime store did not answer the read."""


@dataclass(frozen=True)
class BatchLogFile:
    """Metadata of one file entry (present or missing) recorded in ``manifest.json``."""

    archive_path: str | None
    status: str  # "included" | "missing" | "unavailable" | "outside_storage"
    bytes: int = 0
    truncated: bool = False
    reason: str | None = None
    stage_id: str | None = None

    def to_manifest(self) -> dict[str, object]:
        data: dict[str, object] = {
            "archive_path": self.archive_path,
            "status": self.status,
            "bytes": self.bytes,
            "truncated": self.truncated,
        }
        if self.reason is not None:
            data["reason"] = self.reason
        if self.stage_id is not None:
            data["stage_id"] = self.stage_id
        return data


@dataclass(frozen=True)
class BatchLogDispatch:
    """One dispatch entry in ``manifest.json``."""

    dispatch_id: str
    role: str
    runtime: str
    state: str
    source: str
    files: tuple[BatchLogFile, ...]

    @property
    def status(self) -> str:
        statuses = {item.status for item in self.files}
        if "included" in statuses:
            return "included"
        if "outside_storage" in statuses:
            return "outside_storage"
        if "unavailable" in statuses:
            return "unavailable"
        return "missing"

    def to_manifest(self) -> dict[str, object]:
        return {
            "dispatch_id": self.dispatch_id,
            "role": self.role,
            "runtime": self.runtime,
            "state": self.state,
            "source": self.source,
            "status": self.status,
            "files": [item.to_manifest() for item in self.files],
        }


@dataclass(frozen=True)
class BatchLogArchive:
    """The built zip archive and its download filename."""

    batch_id: str
    filename: str
    data: bytes
    manifest: Mapping[str, object]


def safe_archive_filename(batch_id: str) -> str:
    """Download filename for a validated batch id (only ``[A-Za-z0-9_-]``)."""
    return f"batch-{batch_id}-logs.zip"


def redact_line(line: str) -> str:
    """Scrub secrets from one log line without losing content past 8192 characters."""
    if not line:
        return ""
    if line.endswith("\r\n"):
        body, ending = line[:-2], "\r\n"
    elif line.endswith("\n"):
        body, ending = line[:-1], "\n"
    else:
        body, ending = line, ""
    if len(body) <= _REDACT_CHUNK_CHARS:
        return redact_visible(body) + ending
    parts: list[str] = []
    start = 0
    while start < len(body):
        end = min(len(body), start + _REDACT_CHUNK_CHARS)
        if end < len(body):
            # Include a small lookahead so a key=value split near the boundary still matches,
            # then redact the overlap slice separately only if needed.
            window_end = min(len(body), end + _REDACT_OVERLAP_CHARS)
            redacted = redact_visible(body[start:window_end])
            # Trim back to roughly the chunk length unless redaction replaced text inside it.
            parts.append(
                redacted
                if len(redacted) <= _REDACT_CHUNK_CHARS
                else redacted[:_REDACT_CHUNK_CHARS]
            )
            start = end
        else:
            parts.append(redact_visible(body[start:end]))
            start = end
    return "".join(parts) + ending


def redact_log_bytes(raw: bytes) -> bytes:
    """Decode UTF-8 bytes lossily, redact line-by-line, and re-encode as UTF-8."""
    decoded = raw.decode("utf-8", errors="replace")
    return "".join(
        redact_line(line) for line in decoded.splitlines(keepends=True)
    ).encode("utf-8")


def build_manifest(
    *,
    batch_id: str,
    ticket: str,
    branch: str,
    batch_state: str,
    batch_created_at: str,
    exported_at: str,
    dispatches: Sequence[BatchLogDispatch],
) -> dict[str, object]:
    """Build the ``manifest.json`` object stored at the root of the archive."""
    return {
        "batch_id": batch_id,
        "ticket": ticket,
        "branch": branch,
        "batch_state": batch_state,
        "batch_created_at": batch_created_at,
        "exported_at": exported_at,
        "dispatches": [item.to_manifest() for item in dispatches],
    }


def build_zip_archive(
    manifest: Mapping[str, object],
    files: Sequence[tuple[str, bytes]],
) -> bytes:
    """Build a deflated zip archive holding ``manifest.json`` and the redacted log files."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        )
        for archive_path, payload in files:
            archive.writestr(archive_path, payload)
    return buffer.getvalue()
