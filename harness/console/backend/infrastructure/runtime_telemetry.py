"""Read-only incremental reader for ``harness-runtime`` telemetry under
``.harness/.sandboxes/logs/runtime/`` (CLEF/JSONL files and/or dedicated
``telemetry.sqlite3`` with table ``telemetry_logs``). Never reads ``audit``.

The runtime writes every event to each enabled sink (ADR 0055), so with both sinks on the same
event arrives twice; ``_SinkPairing`` lets only the first copy through.

The log view is live, so a read returns the newest events of each sink. Older ones that did not fit
are skipped instead of delaying the newest: the history stays in the files.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import stat
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Literal

from ..application.ports import RuntimeTelemetryBatch
from ..domain.logs import (
    ENRICH_FIELDS,
    LogEvent,
    LogScalar,
    normalize_log_level,
    redact_log_event,
    utc_now_rfc3339,
)

RUNTIME_LOGS_SUBDIR = Path(".harness/.sandboxes/logs/runtime")
_SQLITE_NAME = "telemetry.sqlite3"
_ENRICH_SET = frozenset(ENRICH_FIELDS)
_CLEF_META = frozenset({"@t", "@m", "@mt", "@l", "SourceContext", "Source"})

# Copies that wait for their pair. With one enabled sink no pair ever comes, so the queue is capped
# and the oldest wait is given up.
_MAX_UNPAIRED = 10_000

# `runtime-YYYYMMDD.clef.jsonl` is written now, `runtime-YYYYMMDD.<n>.clef.jsonl` was rotated away:
# a rotation renames `<n>` to `<n + 1>`, so a higher number is older.
_CLEF_NAME = re.compile(r"(?P<stem>.+?)(?:\.(?P<rotated>[0-9]+))?\.clef\.jsonl")
_TAIL_BLOCK_BYTES = 65_536
_READ_BYTES = 1_048_576

_Sink = Literal["file", "sqlite"]
_EventKey = tuple[str, str, str, str | None, str | None]

_logger = logging.getLogger(__name__)


class _SinkPairing:
    """Matches the two copies of one event across the file and SQLite sinks.

    A copy is dropped only against an unmatched copy of the *other* sink: identical events that
    one sink holds twice are two events and both stay.
    """

    def __init__(self) -> None:
        self._unpaired: dict[_Sink, OrderedDict[_EventKey, int]] = {
            "file": OrderedDict(),
            "sqlite": OrderedDict(),
        }

    def admit(self, sink: _Sink, events: list[LogEvent]) -> list[LogEvent]:
        """Return the events of ``sink`` whose other copy was not admitted before."""
        own = self._unpaired[sink]
        other = self._unpaired["sqlite" if sink == "file" else "file"]
        admitted: list[LogEvent] = []
        for event in events:
            key = (
                event.timestamp,
                event.source_context,
                event.message,
                event.correlation_id,
                event.step_id,
            )
            waiting = other.get(key, 0)
            if waiting:
                if waiting == 1:
                    del other[key]
                else:
                    other[key] = waiting - 1
                continue
            own[key] = own.get(key, 0) + 1
            admitted.append(event)
        while len(own) > _MAX_UNPAIRED:
            own.popitem(last=False)
        return admitted


def _parse_cursor(cursor: str | None) -> tuple[dict[str, int], int]:
    if not cursor:
        return {}, 0
    try:
        raw = json.loads(cursor)
    except ValueError:
        return {}, 0
    if not isinstance(raw, dict):
        return {}, 0
    files_raw = raw.get("files")
    files: dict[str, int] = {}
    if isinstance(files_raw, dict):
        for key, value in files_raw.items():
            if isinstance(key, str) and type(value) is int and value >= 0:
                files[key] = value
    sqlite_id = raw.get("sqlite_id")
    rowid = sqlite_id if type(sqlite_id) is int and sqlite_id >= 0 else 0
    return files, rowid


def _format_cursor(files: dict[str, int], sqlite_id: int) -> str:
    return json.dumps(
        {"files": files, "sqlite_id": sqlite_id},
        sort_keys=True,
        separators=(",", ":"),
    )


def _file_age(path: Path) -> tuple[str, int]:
    """Sort key of a CLEF file: the oldest first."""
    match = _CLEF_NAME.fullmatch(path.name)
    if match is None:
        return path.name, 0
    return match["stem"], -int(match["rotated"] or 0)


def _tail_start(fd: int, start: int, end: int, lines: int) -> int:
    """Offset of the last ``lines`` complete lines between ``start`` and ``end``."""
    found = 0
    position = end
    while position > start:
        block_start = max(start, position - _TAIL_BLOCK_BYTES)
        os.lseek(fd, block_start, os.SEEK_SET)
        block = os.read(fd, position - block_start)
        index = len(block)
        while (index := block.rfind(b"\n", 0, index)) >= 0:
            if found == lines:
                return block_start + index + 1
            found += 1
        position = block_start
    return start


def _is_safe_file(path: Path) -> bool:
    if path.is_symlink():
        _logger.warning(
            "Skipping symlink runtime telemetry source: %s",
            path.name,
            extra={"event": "runtime_telemetry.unsafe_symlink"},
        )
        return False
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if sys.platform != "win32" and info.st_uid != os.getuid():
        _logger.warning(
            "Skipping foreign-owned runtime telemetry source: %s",
            path.name,
            extra={"event": "runtime_telemetry.foreign_owner"},
        )
        return False
    return True


def _clef_to_event(obj: dict[str, object]) -> LogEvent:
    ts = obj.get("@t")
    timestamp = ts if isinstance(ts, str) and ts else utc_now_rfc3339()
    level = normalize_log_level(obj.get("@l", "Information"))
    sc = obj.get("SourceContext")
    source_context = sc if isinstance(sc, str) and sc else "harness.runtime"
    msg = obj.get("@m")
    mt = obj.get("@mt")
    if isinstance(msg, str):
        message = msg
    elif isinstance(mt, str):
        message = mt
    else:
        message = ""
    props: dict[str, LogScalar] = {}
    for key, value in obj.items():
        if key in _CLEF_META or key in _ENRICH_SET:
            continue
        if value is None or isinstance(value, (bool, int, float, str)):
            props[key] = value
        else:
            props[key] = json.dumps(value, ensure_ascii=False)

    def _opt(name: str) -> str | None:
        val = obj.get(name)
        return val if isinstance(val, str) else None

    return redact_log_event(
        LogEvent(
            seq=0,
            timestamp=timestamp,
            level=level,
            source_context=source_context,
            message=message,
            source="runtime",
            correlation_id=_opt("correlation_id"),
            saga_id=_opt("saga_id"),
            step_id=_opt("step_id"),
            epic_id=_opt("epic_id"),
            batch_id=_opt("batch_id"),
            dispatch_id=_opt("dispatch_id"),
            ticket=_opt("ticket"),
            properties=props,
            message_template=mt if isinstance(mt, str) else None,
        )
    )


class FileAndSqliteRuntimeTelemetrySource:
    """Read-only incremental source for runtime CLEF JSONL files and ``telemetry.sqlite3``."""

    def __init__(self, repo: Path) -> None:
        self._dir = repo / RUNTIME_LOGS_SUBDIR
        self._warned_parse = False
        self._pairing = _SinkPairing()

    def read_new(
        self, cursor: str | None = None, *, limit: int = 512
    ) -> RuntimeTelemetryBatch:
        """Return the newest ``limit`` events of each sink that were written after ``cursor``."""
        if not self._dir.exists():
            return RuntimeTelemetryBatch(
                status="unavailable",
                reason="not_present",
                events=(),
                cursor=cursor,
            )
        if self._dir.is_symlink():
            _logger.warning(
                "Runtime telemetry directory is a symlink",
                extra={"event": "runtime_telemetry.unsafe_symlink"},
            )
            return RuntimeTelemetryBatch(
                status="unavailable",
                reason="unsafe_source",
                events=(),
                cursor=cursor,
            )
        try:
            dir_info = os.lstat(self._dir)
        except OSError:
            return RuntimeTelemetryBatch(
                status="unavailable",
                reason="unreadable",
                events=(),
                cursor=cursor,
            )
        if not stat.S_ISDIR(dir_info.st_mode) or (
            sys.platform != "win32" and dir_info.st_uid != os.getuid()
        ):
            _logger.warning(
                "Runtime telemetry directory is unsafe",
                extra={"event": "runtime_telemetry.unsafe_dir"},
            )
            return RuntimeTelemetryBatch(
                status="unavailable",
                reason="unsafe_source",
                events=(),
                cursor=cursor,
            )

        if cursor is None:
            self._pairing = _SinkPairing()
        file_offsets, sqlite_id = _parse_cursor(cursor)
        next_offsets = dict(file_offsets)
        collected: list[LogEvent] = []

        jsonl_files = sorted(
            (p for p in self._dir.iterdir() if p.name.endswith(".jsonl")),
            key=_file_age,
        )
        db_path = self._dir / _SQLITE_NAME
        has_any_source = bool(jsonl_files) or db_path.exists()
        if not has_any_source:
            return RuntimeTelemetryBatch(
                status="unavailable",
                reason="not_present",
                events=(),
                cursor=cursor,
            )

        # From the newest file back: an older one gets what is left of the limit, and with nothing
        # left its offset still moves to the end.
        remaining = max(1, limit)
        file_events: list[LogEvent] = []
        for path in reversed(jsonl_files):
            if not _is_safe_file(path):
                continue
            read_events = self._read_jsonl(path, next_offsets, remaining)
            file_events[:0] = read_events
            remaining -= len(read_events)
        collected.extend(self._pairing.admit("file", file_events))

        # Each sink has its own limit: both advance together and pair up within one read.
        next_sqlite_id = sqlite_id
        if db_path.exists() and _is_safe_file(db_path):
            sql_events, next_sqlite_id = self._read_sqlite(
                db_path, sqlite_id, max(1, limit)
            )
            collected.extend(self._pairing.admit("sqlite", sql_events))

        return RuntimeTelemetryBatch(
            status="available",
            reason=None,
            events=tuple(collected),
            cursor=_format_cursor(next_offsets, next_sqlite_id),
        )

    def _read_jsonl(
        self, path: Path, offsets: dict[str, int], limit: int
    ) -> list[LogEvent]:
        """Read the newest ``limit`` lines of one file and move its offset in ``offsets``."""
        events: list[LogEvent] = []
        # O_BINARY: offsets are bytes, and Windows would translate line ends in text mode.
        flags = (
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        )
        try:
            fd = os.open(path, flags)
        except OSError:
            return events
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return events
            # The file keeps its identity when a rotation renames it, so it is not read again.
            key = f"{_file_age(path)[0]}:{info.st_ino}"
            offset = offsets.get(key, 0)
            start = _tail_start(
                fd, 0 if info.st_size < offset else offset, info.st_size, limit
            )
            os.lseek(fd, start, os.SEEK_SET)
            raw = os.read(fd, min(info.st_size - start, _READ_BYTES))
        except OSError:
            return events
        finally:
            os.close(fd)

        pos = start
        for line in raw.splitlines(keepends=True):
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except ValueError:
                if not self._warned_parse:
                    self._warned_parse = True
                    _logger.warning(
                        "Skipping malformed runtime telemetry line in %s",
                        path.name,
                        extra={"event": "runtime_telemetry.malformed_line"},
                    )
                continue
            if isinstance(parsed, dict):
                events.append(_clef_to_event(parsed))
        offsets[key] = pos
        return events

    def _read_sqlite(
        self, path: Path, after_id: int, limit: int
    ) -> tuple[list[LogEvent], int]:
        events: list[LogEvent] = []
        last_id = after_id
        uri = f"{path.resolve().as_uri()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        except sqlite3.Error as exc:
            _logger.warning(
                "Could not open runtime telemetry sqlite (%s)",
                type(exc).__name__,
                extra={"event": "runtime_telemetry.sqlite_error"},
            )
            return events, last_id
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='telemetry_logs'"
            ).fetchone()
            if exists is None:
                return events, last_id
            cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(telemetry_logs)").fetchall()
            }
            opt_cols = [
                c
                for c in (
                    "correlation_id",
                    "saga_id",
                    "step_id",
                    "epic_id",
                    "batch_id",
                    "dispatch_id",
                    "ticket",
                    "properties_json",
                )
                if c in cols
            ]
            select_cols = [
                "id",
                "timestamp",
                "level",
                "source_context",
                "message",
                *opt_cols,
            ]
            sql = (
                f"SELECT {', '.join(select_cols)} FROM telemetry_logs "
                "WHERE id > ? ORDER BY id DESC LIMIT ?"
            )
            rows = conn.execute(sql, (after_id, limit)).fetchall()[::-1]
        except sqlite3.Error as exc:
            _logger.warning(
                "Could not query runtime telemetry sqlite (%s)",
                type(exc).__name__,
                extra={"event": "runtime_telemetry.sqlite_error"},
            )
            return events, last_id
        finally:
            conn.close()

        for row in rows:
            data = dict(zip(select_cols, row, strict=True))
            last_id = int(data["id"])
            props: dict[str, LogScalar] = {}
            props_raw = data.get("properties_json")
            if isinstance(props_raw, str) and props_raw:
                try:
                    loaded = json.loads(props_raw)
                    if isinstance(loaded, dict):
                        for k, v in loaded.items():
                            if v is None or isinstance(v, (bool, int, float, str)):
                                props[str(k)] = v
                            else:
                                props[str(k)] = str(v)
                except ValueError:
                    pass

            def _s(name: str) -> str | None:
                v = data.get(name)
                return v if isinstance(v, str) else None

            events.append(
                redact_log_event(
                    LogEvent(
                        seq=0,
                        timestamp=str(data["timestamp"]),
                        level=normalize_log_level(data["level"]),
                        source_context=str(data["source_context"]),
                        message=str(data["message"]),
                        source="runtime",
                        correlation_id=_s("correlation_id"),
                        saga_id=_s("saga_id"),
                        step_id=_s("step_id"),
                        epic_id=_s("epic_id"),
                        batch_id=_s("batch_id"),
                        dispatch_id=_s("dispatch_id"),
                        ticket=_s("ticket"),
                        properties=props,
                    )
                )
            )
        return events, last_id

    def close(self) -> None:
        return None
