"""Tests for the unified Serilog-style console logger, redaction before sinks,
`redirect_in_tui`, file/SQLite sinks, and read-only runtime telemetry reader."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.console.backend.application.logs import (
    LogEntriesItem,
    LogStreamService,
)
from harness.console.backend.domain.logs import (
    LogEvent,
    LogFilter,
    VERBOSE_LEVEL,
    effective_minimum_level,
    log_context,
    redact_log_event,
    redact_log_text,
)
from harness.console.backend.infrastructure.logging_setup import (
    CONSOLE_LOGS_SUBDIR,
    configure_logging,
)
from harness.console.backend.infrastructure.runtime_telemetry import (
    RUNTIME_LOGS_SUBDIR,
    FileAndSqliteRuntimeTelemetrySource,
)
from harness.console.backend.server import ConsoleServer


class _CollectingSink:
    def __init__(self) -> None:
        self.events: list[LogEvent] = []

    def publish(self, event: LogEvent) -> None:
        self.events.append(event)


def _logging_cfg(
    *,
    redirect_in_tui: bool = True,
    file_enabled: bool = True,
    sqlite_enabled: bool = True,
    default_level: str = "Debug",
    overrides: dict[str, str] | None = None,
    max_size: int = 10_485_760,
    retained_files: int = 5,
    max_rows: int = 1000,
    redact_secrets: bool = True,
) -> dict[str, object]:
    return {
        "minimum_level": {
            "default": default_level,
            "override": overrides or {},
        },
        "enrich": [
            "saga_id",
            "step_id",
            "epic_id",
            "batch_id",
            "dispatch_id",
            "ticket",
            "correlation_id",
        ],
        "redact_secrets": redact_secrets,
        "redirect_in_tui": redirect_in_tui,
        "write_to": {
            "file": {
                "enabled": file_enabled,
                "max_size": max_size,
                "max_age": 14,
                "retained_files": retained_files,
            },
            "sqlite": {
                "enabled": sqlite_enabled,
                "retention_days": 14,
                "max_rows": max_rows,
            },
        },
    }


def test_secret_is_redacted_before_all_sinks_and_redirect_in_tui_suppresses_stdio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server_token = "srv_tok_9876543210abcdef"
    sink = _CollectingSink()
    managed = logging.getLogger("harness.console.test_redaction")
    leaked_stdout = logging.StreamHandler(sys.stdout)
    leaked_stderr = logging.StreamHandler(sys.stderr)
    managed.addHandler(leaked_stdout)
    managed.addHandler(leaked_stderr)
    try:
        handle = configure_logging(
            tmp_path,
            sink=sink,
            secret_supplier=lambda: (server_token,),
            config=_logging_cfg(redirect_in_tui=True),
        )
        try:
            with log_context(correlation_id="ws-abc123", dispatch_id="dispatch-1"):
                managed.info(
                    "auth failed token=SECRET_TEST_123 bearer=Bearer supersecret server=%s",
                    server_token,
                )
        finally:
            handle.close()
    finally:
        managed.removeHandler(leaked_stdout)
        managed.removeHandler(leaked_stderr)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""

    assert len(sink.events) == 1
    event = sink.events[0]
    assert "SECRET_TEST_123" not in event.message
    assert server_token not in event.message
    assert "supersecret" not in event.message
    assert "<redacted>" in event.message
    assert event.correlation_id == "ws-abc123"
    assert event.dispatch_id == "dispatch-1"
    assert event.source_context == "harness.console.test_redaction"

    console_dir = tmp_path / CONSOLE_LOGS_SUBDIR
    clef_files = sorted(console_dir.glob("console-*.clef.jsonl"))
    assert len(clef_files) == 1
    raw_clef = clef_files[0].read_text(encoding="utf-8")
    assert "SECRET_TEST_123" not in raw_clef
    assert server_token not in raw_clef
    assert "<redacted>" in raw_clef
    clef_obj = json.loads(raw_clef.strip())
    assert clef_obj["@l"] == "Information"
    assert clef_obj["SourceContext"] == "harness.console.test_redaction"
    assert clef_obj["correlation_id"] == "ws-abc123"
    if os.name == "posix":
        assert (clef_files[0].stat().st_mode & 0o777) == 0o600

    db_path = console_dir / "telemetry.sqlite3"
    assert db_path.is_file()
    if os.name == "posix":
        assert (db_path.stat().st_mode & 0o777) == 0o600
    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "telemetry_logs" in tables
        assert "audit" not in tables
        rows = conn.execute(
            "SELECT level, source_context, message, correlation_id FROM telemetry_logs"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "Information"
    assert rows[0][1] == "harness.console.test_redaction"
    assert "SECRET_TEST_123" not in rows[0][2]
    assert server_token not in rows[0][2]
    assert "<redacted>" in rows[0][2]
    assert rows[0][3] == "ws-abc123"


def test_redirect_in_tui_restores_handlers_and_propagate_on_close(
    tmp_path: Path,
) -> None:
    logger = logging.getLogger("harness")
    original_handlers = list(logger.handlers)
    original_propagate = logger.propagate
    sentinel = logging.NullHandler()
    logger.addHandler(sentinel)
    try:
        handle = configure_logging(
            tmp_path,
            config=_logging_cfg(
                redirect_in_tui=True, file_enabled=False, sqlite_enabled=False
            ),
        )
        assert logger.propagate is False
        handle.close()
        assert logger.propagate is original_propagate
        assert sentinel in logger.handlers
        assert len(logger.handlers) == len(original_handlers) + 1
    finally:
        logger.removeHandler(sentinel)


def test_longest_prefix_level_override_and_verbose_level(tmp_path: Path) -> None:
    assert (
        effective_minimum_level(
            "Information",
            {
                "harness": "Warning",
                "harness.console": "Debug",
                "harness.console.verbose": "Verbose",
            },
            "harness.console.verbose.sub",
        )
        == "Verbose"
    )
    assert (
        effective_minimum_level(
            "Information",
            {"harness.con": "Error"},
            "harness.console",
        )
        == "Information"
    )

    sink = _CollectingSink()
    handle = configure_logging(
        tmp_path,
        sink=sink,
        config=_logging_cfg(
            default_level="Warning",
            overrides={"harness.console.diag": "Verbose"},
            file_enabled=False,
            sqlite_enabled=False,
        ),
    )
    try:
        logging.getLogger("harness.other").info("suppressed info")
        logging.getLogger("harness.other").warning("kept warning")
        logging.getLogger("harness.console.diag").log(VERBOSE_LEVEL, "kept verbose")
    finally:
        handle.close()

    assert [(e.level, e.message) for e in sink.events] == [
        ("Warning", "kept warning"),
        ("Verbose", "kept verbose"),
    ]


def test_redaction_covers_tokens_urls_json_and_sensitive_property_keys() -> None:
    text = (
        "Authorization: Bearer abc.def.ghi "
        "https://x.test/ws?token=QS_SECRET_99&other=1 "
        '{"api_key":"JSON_SECRET_42","ok":"yes"} '
        "ghp_1234567890abcdef1234567890abcdef "
        "sk-1234567890abcdefghij "
        "AKIAIOSFODNN7EXAMPLE"
    )
    redacted = redact_log_text(text)
    for secret in (
        "abc.def.ghi",
        "QS_SECRET_99",
        "JSON_SECRET_42",
        "ghp_1234567890abcdef1234567890abcdef",
        "sk-1234567890abcdefghij",
        "AKIAIOSFODNN7EXAMPLE",
    ):
        assert secret not in redacted
    assert "other=1" in redacted
    assert '"ok":"yes"' in redacted

    event = LogEvent(
        seq=1,
        timestamp="2026-12-24T00:00:00Z",
        level="Information",
        source_context="harness.console",
        message="custom SECRET_CUSTOM_XYZ",
        properties={"password": "pw", "safe": "ok", "note": "token=NOTE_SECRET"},
    )
    cleaned = redact_log_event(event, extra_secrets=("SECRET_CUSTOM_XYZ",))
    assert cleaned.message == "custom <redacted>"
    assert cleaned.properties["password"] == "<redacted>"
    assert cleaned.properties["safe"] == "ok"
    assert "NOTE_SECRET" not in str(cleaned.properties["note"])


def test_log_filter_matches_level_prefix_enrichment_and_search() -> None:
    event = LogEvent(
        seq=7,
        timestamp="2026-12-24T00:00:00Z",
        level="Warning",
        source_context="harness.console.api.websocket",
        message="Slow send detected",
        source="console",
        correlation_id="ws-1",
        ticket="#1592",
        properties={"elapsed_ms": 1200, "reason": "slow_send"},
    )
    assert LogFilter(min_level="Information").matches(event)
    assert not LogFilter(min_level="Error").matches(event)
    assert LogFilter(source_context="harness.console.api").matches(event)
    assert not LogFilter(source_context="harness.console.ap").matches(event)
    assert LogFilter(correlation_id="ws-1", ticket="#1592").matches(event)
    assert LogFilter(search="slow_send").matches(event)
    assert not LogFilter(source="runtime").matches(event)


def test_file_sink_rotates_and_retains_bounded_files(tmp_path: Path) -> None:
    handle = configure_logging(
        tmp_path,
        config=_logging_cfg(
            redirect_in_tui=True,
            file_enabled=True,
            sqlite_enabled=False,
            max_size=250,
            retained_files=2,
        ),
    )
    try:
        logger = logging.getLogger("harness.console.rotate")
        for idx in range(15):
            logger.info("rotation payload index=%d %s", idx, "x" * 80)
    finally:
        handle.close()

    files = sorted((tmp_path / CONSOLE_LOGS_SUBDIR).glob("console-*.clef.jsonl"))
    assert 1 <= len(files) <= 2


def test_invalid_orchestration_logging_config_falls_back_with_warning(
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / ".harness"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "orchestration.json").write_text("{not json", encoding="utf-8")
    sink = _CollectingSink()
    handle = configure_logging(tmp_path, sink=sink)
    try:
        assert any(
            e.level == "Warning" and "logging" in e.message.lower() for e in sink.events
        )
    finally:
        handle.close()


def test_runtime_telemetry_returns_unavailable_when_absent(tmp_path: Path) -> None:
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        batch = source.read_new()
    finally:
        source.close()
    assert batch.status == "unavailable"
    assert batch.reason == "not_present"
    assert batch.events == ()


def test_runtime_telemetry_reads_clef_and_sqlite_and_skips_symlinks(
    tmp_path: Path,
) -> None:
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR
    runtime_dir.mkdir(parents=True)
    clef = runtime_dir / "runtime-20261224.clef.jsonl"
    clef.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "@t": "2026-12-24T05:00:00Z",
                        "@m": "runtime started token=RT_SECRET_1",
                        "@l": "Information",
                        "SourceContext": "harness.runtime.saga",
                        "correlation_id": "ws-rt-1",
                    }
                ),
                "{bad json line",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    db = runtime_dir / "telemetry.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            CREATE TABLE telemetry_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                level TEXT NOT NULL,
                source_context TEXT NOT NULL,
                message TEXT NOT NULL,
                correlation_id TEXT,
                properties_json TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO telemetry_logs (timestamp, level, source_context, message, correlation_id, properties_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-12-24T05:00:01Z",
                "Warning",
                "harness.runtime.ipc",
                "retry secret=SQL_RT_SECRET",
                "ws-rt-2",
                json.dumps({"attempt": 2}),
            ),
        )
        conn.commit()

    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        batch = source.read_new()
        assert batch.status == "available"
        assert batch.reason is None
        assert len(batch.events) == 2
        assert all(e.source == "runtime" for e in batch.events)
        assert all("RT_SECRET_1" not in e.message for e in batch.events)
        assert all("SQL_RT_SECRET" not in e.message for e in batch.events)
        assert any(e.properties.get("attempt") == 2 for e in batch.events)
        again = source.read_new(batch.cursor)
        assert again.status == "available"
        assert again.events == ()
    finally:
        source.close()

    if os.name == "posix":
        link_dir = tmp_path / "sym"
        link_target = tmp_path / "outside.clef.jsonl"
        link_target.write_text("{}\n", encoding="utf-8")
        bad_runtime = link_dir / RUNTIME_LOGS_SUBDIR
        bad_runtime.mkdir(parents=True)
        (bad_runtime / "evil.clef.jsonl").symlink_to(link_target)
        sym_source = FileAndSqliteRuntimeTelemetrySource(link_dir)
        try:
            sym_batch = sym_source.read_new()
        finally:
            sym_source.close()
        assert sym_batch.status == "available"
        assert sym_batch.events == ()


def _write_runtime_sinks(
    runtime_dir: Path,
    *,
    clef: Sequence[int],
    sqlite_rows: Sequence[int],
    clef_name: str = "runtime-20261229.clef.jsonl",
) -> None:
    """Write event ``n`` the way harness-runtime does: the same record in every enabled sink."""
    runtime_dir.mkdir(parents=True, exist_ok=True)
    if clef:
        with (runtime_dir / clef_name).open(
            "a", encoding="utf-8", newline="\n"
        ) as stream:
            for n in clef:
                record = {
                    "@t": f"2026-12-29T09:43:20.{n:06d}Z",
                    "@m": "saga step completed",
                    "@l": "Debug",
                    "SourceContext": "harness.runtime.saga.step",
                    "saga_id": "saga-1",
                    "step_id": f"saga-1:step-{n}",
                    "event": "saga.step_completed",
                }
                stream.write(json.dumps(record) + "\n")
    if sqlite_rows:
        with sqlite3.connect(runtime_dir / "telemetry.sqlite3") as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS telemetry_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    source_context TEXT NOT NULL,
                    message TEXT NOT NULL,
                    saga_id TEXT,
                    step_id TEXT,
                    properties_json TEXT
                )
                """
            )
            conn.executemany(
                "INSERT INTO telemetry_logs (timestamp, level, source_context, message,"
                " saga_id, step_id, properties_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        f"2026-12-29T09:43:20.{n:06d}Z",
                        "Debug",
                        "harness.runtime.saga.step",
                        "saga step completed",
                        "saga-1",
                        f"saga-1:step-{n}",
                        json.dumps({"event": "saga.step_completed"}),
                    )
                    for n in sqlite_rows
                ],
            )


def _steps(numbers: Sequence[int]) -> list[str]:
    return [f"saga-1:step-{n}" for n in numbers]


def _drain_runtime(
    source: FileAndSqliteRuntimeTelemetrySource, *, cursor: str | None = None
) -> tuple[list[str | None], str | None]:
    steps: list[str | None] = []
    while True:
        batch = source.read_new(cursor)
        steps.extend(event.step_id for event in batch.events)
        if batch.cursor == cursor:
            return steps, cursor
        cursor = batch.cursor


@pytest.mark.parametrize(
    ("clef", "sqlite_rows", "expected"),
    [
        (range(10), range(10), range(10)),
        (range(10), (), range(10)),
        ((), range(10), range(10)),
        # Each sink keeps its own retention: an event left in one of them is still shown.
        (range(8), range(2, 10), range(10)),
    ],
    ids=["both-sinks", "file-only", "sqlite-only", "different-retention"],
)
def test_runtime_telemetry_shows_each_event_once(
    tmp_path: Path,
    clef: Sequence[int],
    sqlite_rows: Sequence[int],
    expected: Sequence[int],
) -> None:
    _write_runtime_sinks(
        tmp_path / RUNTIME_LOGS_SUBDIR, clef=clef, sqlite_rows=sqlite_rows
    )
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        steps, _ = _drain_runtime(source)
    finally:
        source.close()
    assert sorted(steps, key=str) == [f"saga-1:step-{n}" for n in expected]


def test_runtime_telemetry_pairs_sinks_that_are_written_between_polls(
    tmp_path: Path,
) -> None:
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        _write_runtime_sinks(runtime_dir, clef=(1,), sqlite_rows=())
        first, cursor = _drain_runtime(source)
        _write_runtime_sinks(runtime_dir, clef=(2,), sqlite_rows=(1, 2))
        second, _ = _drain_runtime(source, cursor=cursor)
    finally:
        source.close()
    assert first == ["saga-1:step-1"]
    assert second == ["saga-1:step-2"]


@pytest.mark.parametrize(
    ("in_file", "in_sqlite"),
    [(True, True), (True, False), (False, True)],
    ids=["both-sinks", "file-only", "sqlite-only"],
)
def test_runtime_telemetry_reads_the_newest_events_at_once(
    tmp_path: Path, in_file: bool, in_sqlite: bool
) -> None:
    """A long history, or a long pause between two reads, never delays the newest events."""
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR

    def write(numbers: Sequence[int]) -> None:
        _write_runtime_sinks(
            runtime_dir,
            clef=numbers if in_file else (),
            sqlite_rows=numbers if in_sqlite else (),
        )

    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        write(range(50))
        first = source.read_new(limit=5)
        write(range(50, 52))
        live = source.read_new(first.cursor, limit=5)
        write(range(52, 90))
        after_pause = source.read_new(live.cursor, limit=5)
        idle = source.read_new(after_pause.cursor, limit=5)
    finally:
        source.close()
    assert [event.step_id for event in first.events] == _steps(range(45, 50))
    assert [event.step_id for event in live.events] == _steps(range(50, 52))
    assert [event.step_id for event in after_pause.events] == _steps(range(85, 90))
    assert idle.events == ()


def test_runtime_telemetry_reads_rotated_files_in_time_order(tmp_path: Path) -> None:
    """``.<n>`` files are older the higher ``n`` is; the file without a number is the current."""
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR
    for name, numbers in (
        ("runtime-20261228.clef.jsonl", range(0, 4)),
        ("runtime-20261229.10.clef.jsonl", range(4, 6)),
        ("runtime-20261229.2.clef.jsonl", range(6, 8)),
        ("runtime-20261229.1.clef.jsonl", range(8, 10)),
        ("runtime-20261229.clef.jsonl", range(10, 12)),
    ):
        _write_runtime_sinks(
            runtime_dir, clef=numbers, sqlite_rows=(), clef_name=name
        )
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        batch = source.read_new(limit=9)
        idle = source.read_new(batch.cursor, limit=9)
    finally:
        source.close()
    assert [event.step_id for event in batch.events] == _steps(range(3, 12))
    assert idle.events == ()


def test_runtime_telemetry_does_not_repeat_a_rotated_file(tmp_path: Path) -> None:
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR
    current = runtime_dir / "runtime-20261229.clef.jsonl"
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        _write_runtime_sinks(runtime_dir, clef=range(4), sqlite_rows=range(4))
        first, cursor = _drain_runtime(source)
        _write_runtime_sinks(runtime_dir, clef=(4,), sqlite_rows=(4,))
        current.rename(runtime_dir / "runtime-20261229.1.clef.jsonl")
        _write_runtime_sinks(runtime_dir, clef=(5,), sqlite_rows=(5,))
        second, _ = _drain_runtime(source, cursor=cursor)
    finally:
        source.close()
    assert first == _steps(range(4))
    assert second == _steps((4, 5))


def test_runtime_telemetry_waits_for_the_end_of_an_unfinished_line(
    tmp_path: Path,
) -> None:
    runtime_dir = tmp_path / RUNTIME_LOGS_SUBDIR
    _write_runtime_sinks(runtime_dir, clef=range(3), sqlite_rows=())
    path = runtime_dir / "runtime-20261229.clef.jsonl"
    complete = path.read_bytes()
    line = complete.splitlines(keepends=True)[-1].replace(b"step-2", b"step-3")
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    try:
        path.write_bytes(complete + line[:20])
        first = source.read_new(limit=2)
        path.write_bytes(complete + line)
        second = source.read_new(first.cursor, limit=2)
    finally:
        source.close()
    assert [event.step_id for event in first.events] == _steps((1, 2))
    assert [event.step_id for event in second.events] == _steps((3,))


def test_log_stream_has_the_newest_runtime_event_after_the_first_poll(
    tmp_path: Path,
) -> None:
    numbers = range(5000)
    _write_runtime_sinks(
        tmp_path / RUNTIME_LOGS_SUBDIR, clef=numbers, sqlite_rows=numbers
    )
    source = FileAndSqliteRuntimeTelemetrySource(tmp_path)
    stream = LogStreamService(runtime_source=source)

    async def first_entries() -> list[str | None]:
        subscription = stream.subscribe(log_filter=LogFilter(), backlog=3)
        try:
            await anext(subscription)
            item = await anext(subscription)
        finally:
            await subscription.aclose()
        assert isinstance(item, LogEntriesItem)
        return [entry.step_id for entry in item.entries]

    try:
        assert asyncio.run(first_entries()) == _steps(range(4997, 5000))
    finally:
        source.close()


def test_console_server_accepts_custom_logging_configurator(tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []

    class _Handle:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    handle = _Handle()

    def _fake_configure(
        repo: Path,
        *,
        sink: object = None,
        secret_supplier: object = None,
        config: object = None,
    ) -> _Handle:
        calls.append({"repo": repo, "sink": sink, "secret_supplier": secret_supplier})
        return handle

    server = ConsoleServer(tmp_path, configure_logging=_fake_configure)
    assert server._logging_handle is None
    assert calls == []
