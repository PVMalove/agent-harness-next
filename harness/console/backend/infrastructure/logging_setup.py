"""Unified Serilog-style Python logging for the console server.

Configures one handler pipeline over managed loggers (``harness``, ``uvicorn``,
``uvicorn.error``, ``uvicorn.access``): resolves minimum level per ``source_context``
by longest segment prefix, enriches records from ``contextvars``, redacts secrets
BEFORE writing to any sink, fans out to rotating CLEF JSONL files, a dedicated
``telemetry.sqlite3`` (never ``audit``), and an optional in-memory stream sink, and
suppresses stdout/stderr when ``redirect_in_tui`` is enabled.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

from harness.configuration import parse_config_json, read_config_file
from harness.orchestration.contract import (
    DEFAULT_LOGGING_FILE_SINK,
    DEFAULT_LOGGING_OVERRIDES,
    DEFAULT_LOGGING_SQLITE_SINK,
    LOGGING_ENRICH_FIELDS,
)
from harness.orchestration.core.config import _logging_config
from harness.orchestration.core.utils import CoordinatorError
from harness.json_types import JsonObject

from ..application.ports import LogStreamSink
from ..domain.logs import (
    ENRICH_FIELDS,
    VERBOSE_LEVEL,
    LogEvent,
    LogLevel,
    LogScalar,
    current_log_context,
    effective_minimum_level,
    is_level_enabled,
    normalize_log_level,
    redact_log_event,
    stdlib_to_log_level,
    utc_now_rfc3339,
)

CONSOLE_LOGS_SUBDIR = Path(".harness/.sandboxes/logs/console")
MANAGED_LOGGERS: tuple[str, ...] = (
    "harness",
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
)
SQLITE_FILENAME = "telemetry.sqlite3"
_FILE_PREFIX = "console-"
_FILE_SUFFIX = ".clef.jsonl"

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
        "source_context",
        *ENRICH_FIELDS,
    }
)


@dataclass(frozen=True)
class _ResolvedConfig:
    default_level: LogLevel
    overrides: dict[str, str]
    enrich: frozenset[str]
    redact_secrets: bool
    redirect_in_tui: bool
    file_enabled: bool
    file_max_size: int
    file_max_age_days: int
    file_retained: int
    sqlite_enabled: bool
    sqlite_retention_days: int
    sqlite_max_rows: int


def _default_config_dict() -> dict[str, object]:
    return {
        "minimum_level": {
            "default": "Information",
            "override": dict(DEFAULT_LOGGING_OVERRIDES),
        },
        "enrich": list(LOGGING_ENRICH_FIELDS),
        "redact_secrets": True,
        "redirect_in_tui": True,
        "write_to": {
            "file": dict(DEFAULT_LOGGING_FILE_SINK),
            "sqlite": dict(DEFAULT_LOGGING_SQLITE_SINK),
        },
    }


def _as_int(value: object, default: int, minimum: int = 1) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= minimum:
        return value
    return default


def _resolve_config(
    repo: Path, override_config: Mapping[str, object] | None
) -> tuple[_ResolvedConfig, str | None]:
    warning: str | None = None
    raw_doc: JsonObject = {}
    if override_config is not None:
        raw_doc = {"logging": dict(override_config)}
    else:
        cfg_path = repo / ".harness" / "orchestration.json"
        try:
            raw_text = read_config_file(cfg_path)
            if raw_text is not None:
                parsed = parse_config_json(raw_text)
                if not isinstance(parsed, dict):
                    warning = "Invalid orchestration.json root for logging config; using defaults."
                else:
                    raw_doc = cast(JsonObject, parsed)
        except (OSError, ValueError) as exc:
            warning = f"Could not read orchestration.json logging config ({type(exc).__name__}); using defaults."

    try:
        validated = _logging_config(raw_doc)
    except CoordinatorError as exc:
        warning = f"Invalid logging configuration ({exc.message}); using defaults."
        validated = cast(JsonObject, _default_config_dict())

    minimum = cast(Mapping[str, object], validated["minimum_level"])
    overrides_raw = cast(Mapping[str, object], minimum["override"])
    overrides = {str(k): str(v) for k, v in overrides_raw.items()}
    enrich_raw = cast(Sequence[object], validated["enrich"])
    enrich = frozenset(str(item) for item in enrich_raw if str(item) in ENRICH_FIELDS)
    write_to = cast(Mapping[str, object], validated["write_to"])
    file_cfg = cast(Mapping[str, object], write_to["file"])
    sqlite_cfg = cast(Mapping[str, object], write_to["sqlite"])
    return (
        _ResolvedConfig(
            default_level=normalize_log_level(minimum.get("default", "Information")),
            overrides=overrides,
            enrich=enrich,
            redact_secrets=bool(validated.get("redact_secrets", True)),
            redirect_in_tui=bool(validated.get("redirect_in_tui", True)),
            file_enabled=bool(file_cfg.get("enabled", True)),
            file_max_size=_as_int(file_cfg.get("max_size"), 10_485_760),
            file_max_age_days=_as_int(file_cfg.get("max_age"), 14),
            file_retained=_as_int(file_cfg.get("retained_files"), 10),
            sqlite_enabled=bool(sqlite_cfg.get("enabled", True)),
            sqlite_retention_days=_as_int(sqlite_cfg.get("retention_days"), 14),
            sqlite_max_rows=_as_int(sqlite_cfg.get("max_rows"), 100_000),
        ),
        warning,
    )


def _ensure_private_dir(directory: Path) -> bool:
    """Create ``directory`` securely; return False if symlink or foreign owner."""
    if directory.is_symlink():
        return False
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        return False
    if sys.platform != "win32":
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            return False
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    return True


def _is_safe_regular_target(path: Path) -> bool:
    """True when ``path`` either does not exist or is an unlinked regular file owned by us."""
    if path.is_symlink():
        return False
    if not path.exists():
        return True
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if sys.platform != "win32" and info.st_uid != os.getuid():
        return False
    return True


class _ClefFileSink:
    """Rotating daily CLEF JSONL sink with ``O_NOFOLLOW``, ``0o600``, and retention."""

    def __init__(
        self, directory: Path, *, max_size: int, max_age_days: int, retained_files: int
    ) -> None:
        self._dir = directory
        self._max_size = max_size
        self._max_age_days = max_age_days
        self._retained = retained_files
        self._lock = threading.Lock()
        self._fd: int | None = None
        self._active_date = ""
        self._active_size = 0

    def write(self, event: LogEvent) -> None:
        payload = (
            json.dumps(event.to_clef(), separators=(",", ":"), ensure_ascii=False)
            + "\n"
        ).encode("utf-8", errors="replace")
        today = datetime.now(timezone.utc).strftime("%Y%m%d")
        with self._lock:
            if not _ensure_private_dir(self._dir):
                return
            if self._fd is None or self._active_date != today:
                self._open_locked(today)
            if self._fd is None:
                return
            if (
                self._active_size > 0
                and self._active_size + len(payload) > self._max_size
            ):
                self._rotate_locked(today)
                if self._fd is None:
                    return
            os.write(self._fd, payload)
            self._active_size += len(payload)

    def _active_path(self, day: str) -> Path:
        return self._dir / f"{_FILE_PREFIX}{day}{_FILE_SUFFIX}"

    def _open_locked(self, day: str) -> None:
        self._close_locked()
        path = self._active_path(day)
        if not _is_safe_regular_target(path):
            return
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                os.close(fd)
                return
            if sys.platform != "win32":
                if info.st_uid != os.getuid():
                    os.close(fd)
                    return
                os.fchmod(fd, 0o600)
            self._fd = fd
            self._active_date = day
            self._active_size = info.st_size
        except BaseException:
            os.close(fd)
            raise
        self._prune_locked()

    def _rotate_locked(self, day: str) -> None:
        self._close_locked()
        current = self._active_path(day)
        if current.exists() and not current.is_symlink():
            for index in range(self._retained, 0, -1):
                src = (
                    current
                    if index == 1
                    else self._dir / f"{_FILE_PREFIX}{day}.{index - 1}{_FILE_SUFFIX}"
                )
                dst = self._dir / f"{_FILE_PREFIX}{day}.{index}{_FILE_SUFFIX}"
                if index == self._retained:
                    dst.unlink(missing_ok=True)
                elif src.exists() and not src.is_symlink():
                    src.replace(dst)
        self._open_locked(day)

    def _prune_locked(self) -> None:
        cutoff = time.time() - (self._max_age_days * 86400)
        candidates: list[tuple[float, Path]] = []
        for path in self._dir.glob(f"{_FILE_PREFIX}*{_FILE_SUFFIX}"):
            if path.is_symlink():
                continue
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_mtime < cutoff:
                path.unlink(missing_ok=True)
                continue
            candidates.append((info.st_mtime, path))
        candidates.sort(key=lambda item: (item[0], item[1].name), reverse=True)
        for _, old_path in candidates[self._retained :]:
            old_path.unlink(missing_ok=True)

    def _close_locked(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
            self._active_size = 0

    def close(self) -> None:
        with self._lock:
            self._close_locked()


class _SqliteTelemetrySink:
    """Dedicated ``telemetry.sqlite3`` sink (table ``telemetry_logs``, never ``audit``)."""

    def __init__(self, directory: Path, *, retention_days: int, max_rows: int) -> None:
        self._dir = directory
        self._path = directory / SQLITE_FILENAME
        self._retention_days = retention_days
        self._max_rows = max_rows
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._writes = 0

    def write(self, event: LogEvent) -> None:
        with self._lock:
            conn = self._ensure_conn_locked()
            if conn is None:
                return
            props_json = json.dumps(
                dict(event.properties), separators=(",", ":"), ensure_ascii=False
            )
            conn.execute(
                """
                INSERT INTO telemetry_logs (
                    timestamp, level, source_context, message, source,
                    correlation_id, saga_id, step_id, epic_id,
                    batch_id, dispatch_id, ticket, properties_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.timestamp,
                    event.level,
                    event.source_context,
                    event.message,
                    event.source,
                    event.correlation_id,
                    event.saga_id,
                    event.step_id,
                    event.epic_id,
                    event.batch_id,
                    event.dispatch_id,
                    event.ticket,
                    props_json,
                ),
            )
            self._writes += 1
            if self._writes % 100 == 0:
                self._prune_locked(conn)
            conn.commit()

    def _ensure_conn_locked(self) -> sqlite3.Connection | None:
        if self._conn is not None:
            return self._conn
        if not _ensure_private_dir(self._dir):
            return None
        if not _is_safe_regular_target(self._path):
            return None
        if not self._path.exists():
            flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self._path, flags, 0o600)
            os.close(fd)
        elif os.name == "posix":
            os.chmod(self._path, 0o600)
        conn = sqlite3.connect(str(self._path), timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                level TEXT NOT NULL,
                source_context TEXT NOT NULL,
                message TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'console',
                correlation_id TEXT,
                saga_id TEXT,
                step_id TEXT,
                epic_id TEXT,
                batch_id TEXT,
                dispatch_id TEXT,
                ticket TEXT,
                properties_json TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_telemetry_logs_ts ON telemetry_logs(timestamp)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_telemetry_logs_corr ON telemetry_logs(correlation_id)"
        )
        conn.commit()
        self._conn = conn
        return conn

    def _prune_locked(self, conn: sqlite3.Connection) -> None:
        cutoff = (
            (datetime.now(timezone.utc) - timedelta(days=self._retention_days))
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        conn.execute("DELETE FROM telemetry_logs WHERE timestamp < ?", (cutoff,))
        conn.execute(
            """
            DELETE FROM telemetry_logs
            WHERE id NOT IN (
                SELECT id FROM telemetry_logs ORDER BY id DESC LIMIT ?
            )
            """,
            (self._max_rows,),
        )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None


class UnifiedLogHandler(logging.Handler):
    """Single Serilog-style handler: filter, enrich, redact, then fan out to all sinks."""

    def __init__(
        self,
        config: _ResolvedConfig,
        *,
        file_sink: _ClefFileSink | None,
        sqlite_sink: _SqliteTelemetrySink | None,
        stream_sink: LogStreamSink | None,
        stderr_enabled: bool,
        secret_supplier: Callable[[], Sequence[str]] | None = None,
    ) -> None:
        super().__init__(level=VERBOSE_LEVEL)
        self._config = config
        self._file_sink = file_sink
        self._sqlite_sink = sqlite_sink
        self._stream_sink = stream_sink
        self._stderr_enabled = stderr_enabled
        self._secret_supplier = secret_supplier
        self._seq = 0
        self._seq_lock = threading.Lock()
        self._guard = threading.local()
        self.sink_errors = 0

    def _next_seq(self) -> int:
        with self._seq_lock:
            self._seq += 1
            return self._seq

    def _build_event(self, record: logging.LogRecord) -> LogEvent | None:
        raw_ctx = getattr(record, "source_context", None)
        source_context = (
            raw_ctx if isinstance(raw_ctx, str) and raw_ctx else record.name
        )
        level = stdlib_to_log_level(record.levelno)
        minimum = effective_minimum_level(
            self._config.default_level,
            self._config.overrides,
            source_context,
        )
        if not is_level_enabled(level, minimum):
            return None

        ctx_fields = current_log_context()
        enrich_values: dict[str, str | None] = {}
        for field_name in ENRICH_FIELDS:
            allowed = (
                field_name in self._config.enrich or field_name == "correlation_id"
            )
            if not allowed:
                enrich_values[field_name] = None
                continue
            attr = getattr(record, field_name, None)
            if attr is not None:
                enrich_values[field_name] = str(attr)
            else:
                enrich_values[field_name] = ctx_fields.get(field_name)

        props: dict[str, LogScalar] = {}
        for key, value in record.__dict__.items():
            if key in _STANDARD_RECORD_ATTRS or key.startswith("_"):
                continue
            if value is None or isinstance(value, (bool, int, float, str)):
                props[key] = value
            else:
                props[key] = str(value)

        message = record.getMessage()
        template = str(record.msg) if record.args else None
        if record.exc_info:
            formatter = logging.Formatter()
            exc_text = formatter.formatException(record.exc_info)
            message = f"{message}\n{exc_text}"

        return LogEvent(
            seq=self._next_seq(),
            timestamp=utc_now_rfc3339(),
            level=level,
            source_context=source_context,
            message=message,
            source="console",
            correlation_id=enrich_values["correlation_id"],
            saga_id=enrich_values["saga_id"],
            step_id=enrich_values["step_id"],
            epic_id=enrich_values["epic_id"],
            batch_id=enrich_values["batch_id"],
            dispatch_id=enrich_values["dispatch_id"],
            ticket=enrich_values["ticket"],
            properties=props,
            message_template=template,
        )

    def emit_event(self, event: LogEvent) -> None:
        if getattr(self._guard, "active", False):
            return
        self._guard.active = True
        try:
            if self._config.redact_secrets:
                extra: Sequence[str] = ()
                if self._secret_supplier is not None:
                    try:
                        extra = tuple(self._secret_supplier())
                    except Exception:
                        extra = ()
                event = redact_log_event(event, extra_secrets=extra)
            if self._file_sink is not None:
                try:
                    self._file_sink.write(event)
                except OSError:
                    self.sink_errors += 1
            if self._sqlite_sink is not None:
                try:
                    self._sqlite_sink.write(event)
                except (OSError, sqlite3.Error):
                    self.sink_errors += 1
            if self._stream_sink is not None:
                try:
                    self._stream_sink.publish(event)
                except Exception:
                    self.sink_errors += 1
            if self._stderr_enabled:
                try:
                    line = (
                        f"{event.timestamp} [{event.level}] {event.source_context}: "
                        f"{event.message}\n"
                    )
                    sys.stderr.write(line)
                except OSError:
                    self.sink_errors += 1
        finally:
            self._guard.active = False

    def emit(self, record: logging.LogRecord) -> None:
        try:
            event = self._build_event(record)
            if event is not None:
                self.emit_event(event)
        except Exception:
            self.sink_errors += 1


@dataclass(frozen=True)
class _LoggerSnapshot:
    logger: logging.Logger
    handlers: list[logging.Handler]
    propagate: bool
    level: int


class ConfiguredLoggingHandle:
    """Restores managed loggers and closes all sinks cleanly on server shutdown."""

    def __init__(
        self,
        snapshots: list[_LoggerSnapshot],
        handler: UnifiedLogHandler,
        file_sink: _ClefFileSink | None,
        sqlite_sink: _SqliteTelemetrySink | None,
    ) -> None:
        self._snapshots = snapshots
        self.handler = handler
        self._file_sink = file_sink
        self._sqlite_sink = sqlite_sink
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for snap in self._snapshots:
            snap.logger.handlers = list(snap.handlers)
            snap.logger.propagate = snap.propagate
            snap.logger.setLevel(snap.level)
        if self._file_sink is not None:
            self._file_sink.close()
        if self._sqlite_sink is not None:
            self._sqlite_sink.close()


def _is_stdio_handler(handler: logging.Handler) -> bool:
    if isinstance(handler, logging.StreamHandler) and not isinstance(
        handler, logging.FileHandler
    ):
        stream = getattr(handler, "stream", None)
        return stream in {sys.stdout, sys.stderr}
    return False


def configure_logging(
    repo: Path,
    *,
    sink: LogStreamSink | None = None,
    secret_supplier: Callable[[], Sequence[str]] | None = None,
    config: Mapping[str, object] | None = None,
) -> ConfiguredLoggingHandle:
    """Install the unified Serilog-style logging pipeline for the console server."""
    resolved, config_warning = _resolve_config(repo, config)
    logs_dir = repo / CONSOLE_LOGS_SUBDIR
    file_sink = (
        _ClefFileSink(
            logs_dir,
            max_size=resolved.file_max_size,
            max_age_days=resolved.file_max_age_days,
            retained_files=resolved.file_retained,
        )
        if resolved.file_enabled
        else None
    )
    sqlite_sink = (
        _SqliteTelemetrySink(
            logs_dir,
            retention_days=resolved.sqlite_retention_days,
            max_rows=resolved.sqlite_max_rows,
        )
        if resolved.sqlite_enabled
        else None
    )
    handler = UnifiedLogHandler(
        resolved,
        file_sink=file_sink,
        sqlite_sink=sqlite_sink,
        stream_sink=sink,
        stderr_enabled=not resolved.redirect_in_tui,
        secret_supplier=secret_supplier,
    )

    snapshots: list[_LoggerSnapshot] = []
    seen_loggers: set[str] = set()
    for name in MANAGED_LOGGERS:
        logger = logging.getLogger(name)
        seen_loggers.add(name)
        snapshots.append(
            _LoggerSnapshot(
                logger=logger,
                handlers=list(logger.handlers),
                propagate=logger.propagate,
                level=logger.level,
            )
        )
        if resolved.redirect_in_tui:
            logger.handlers = [
                existing
                for existing in logger.handlers
                if not _is_stdio_handler(existing)
            ]
            logger.propagate = False
        if logger.level == logging.NOTSET or logger.level > VERBOSE_LEVEL:
            logger.setLevel(VERBOSE_LEVEL)
        logger.addHandler(handler)

    if resolved.redirect_in_tui:
        # Strip direct stdout/stderr handlers from any already-created child loggers too.
        for child_name, candidate in list(logging.Logger.manager.loggerDict.items()):
            if child_name in seen_loggers or not isinstance(candidate, logging.Logger):
                continue
            if not any(
                child_name.startswith(prefix + ".") for prefix in MANAGED_LOGGERS
            ):
                continue
            stdio_handlers = [h for h in candidate.handlers if _is_stdio_handler(h)]
            if stdio_handlers:
                snapshots.append(
                    _LoggerSnapshot(
                        logger=candidate,
                        handlers=list(candidate.handlers),
                        propagate=candidate.propagate,
                        level=candidate.level,
                    )
                )
                candidate.handlers = [
                    h for h in candidate.handlers if not _is_stdio_handler(h)
                ]

    if config_warning is not None:
        handler.emit_event(
            LogEvent(
                seq=handler._next_seq(),
                timestamp=utc_now_rfc3339(),
                level="Warning",
                source_context="harness.console.backend.infrastructure.logging_setup",
                message=config_warning,
                source="console",
                properties={"event": "logging.config_fallback"},
            )
        )

    return ConfiguredLoggingHandle(snapshots, handler, file_sink, sqlite_sink)
