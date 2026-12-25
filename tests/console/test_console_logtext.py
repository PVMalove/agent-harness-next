"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import json
import re
from pathlib import Path

from rich.text import Text

from harness.console.kernel import brand
from harness.console.tui import logtext
from harness.console.tui.logtext import (
    build_saga_tree,
    build_stage_strip,
    colorize_diff,
    colorize_log,
    colorize_overview,
    format_log_details,
    format_log_row,
    plain_log_details,
    plain_log_line,
)

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def _styles(text: Text) -> dict[str, str]:
    return {text.plain[span.start : span.end]: str(span.style) for span in text.spans}


def test_log_colours_statuses_counters_exit_codes_and_commands() -> None:
    log = colorize_log(
        "$ harness update /x\n"
        "код выхода: 1\n"
        "Итого: ok=42 warn=0 fail=2 skipped=11\n"
        "Требует исправления: 2 — см. «Как исправить»\n"
        "[FAIL] files.lock: нет\n"
        "Traceback (most recent call last):"
    )
    styles = _styles(log)
    colors = brand.STATUS_COLORS
    assert log.plain.count("\n") == 5
    assert colors["fail"] in styles["1"] and "bold" in styles["1"]
    assert colors["ok"] in styles["ok=42"]
    assert brand.PALETTE["muted"] in styles["warn=0"]
    assert colors["fail"] in styles["fail=2"]
    assert colors["fail"] in styles["[FAIL]"]
    assert colors["fail"] in styles["Traceback (most recent call last):"]


def test_a_zero_exit_code_is_green_and_the_text_is_unchanged() -> None:
    text = "код выхода: 0\nготово"
    log = colorize_log(text)
    assert log.plain == text
    assert brand.STATUS_COLORS["ok"] in _styles(log)["0"]


def test_diff_colours_additions_removals_and_hunks() -> None:
    diff = colorize_diff("--- a\n+++ b\n@@ -1 +1 @@\n-old\n+new\n same")
    styles = _styles(diff)
    assert brand.STATUS_COLORS["fail"] in styles["-old"]
    assert brand.STATUS_COLORS["ok"] in styles["+new"]
    assert brand.PALETTE["secondary"] in styles["@@ -1 +1 @@"]
    assert diff.plain.endswith(" same")


def test_overview_keys_are_accented() -> None:
    overview = colorize_overview("Скиллов: 32\nбез двоеточия")
    assert brand.PALETTE["primary"] in _styles(overview)["Скиллов:"]
    assert overview.plain == "Скиллов: 32\nбез двоеточия"


def test_logtext_module_does_not_import_textual() -> None:
    source = Path(logtext.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:from|import)\s+textual\b", source, re.MULTILINE)


def test_format_log_row_covers_all_six_levels_roles_and_strips_ansi() -> None:
    for level in brand.LOG_LEVELS:
        entry = {
            "seq": 1,
            "timestamp": "2026-12-25T10:11:12.000Z",
            "level": level,
            "source_context": "runtime.saga",
            "source": "runtime",
            "correlation_id": "corr-42",
            "message": "\x1b[31mboom\x1b[0m message",
            "properties": {"role": "developer"},
        }
        row = format_log_row(entry)
        glyph, color, is_bold = brand.log_level_style(level)
        badge_styles = [
            str(span.style)
            for span in row.spans
            if glyph in row.plain[span.start : span.end]
        ]
        assert badge_styles
        assert any(color in style for style in badge_styles)
        if is_bold:
            assert any("bold" in style for style in badge_styles)
        else:
            assert all("bold" not in style for style in badge_styles)
        role_styles = [
            str(span.style)
            for span in row.spans
            if row.plain[span.start : span.end] == "developer"
        ]
        assert any(brand.ROLE_COLORS["developer"] in style for style in role_styles)
        plain = plain_log_line(entry)
        assert not _ANSI_RE.search(plain)
        assert "\x1b" not in plain
        assert "boom message" in plain
        assert "corr-42" in plain
        assert glyph in plain


def test_format_log_details_renders_pretty_json_and_exception_without_ansi() -> None:
    entry = {
        "seq": 2,
        "timestamp": "2026-12-25T10:11:13.000Z",
        "level": "Error",
        "source_context": "console.api",
        "source": "console",
        "message": "request failed\x1b[33m!\x1b[0m",
        "properties": {
            "attempt": 3,
            "exception": "ValueError: \x1b[31mbad\x1b[0m input",
        },
    }
    details = format_log_details(entry)
    plain = plain_log_details(entry)
    assert not _ANSI_RE.search(plain)
    assert (
        json.dumps({"attempt": 3}, ensure_ascii=False, indent=2)[1:-1].strip() in plain
    )
    assert "ValueError: bad input" in plain
    assert any(
        brand.PALETTE["error"] in str(span.style)
        for span in details.spans
        if "ValueError" in details.plain[span.start : span.end]
    )


def test_format_log_details_extracts_traceback_from_message() -> None:
    entry = {
        "level": "Fatal",
        "source_context": "runtime.worker",
        "message": "crashed\nTraceback (most recent call last):\n  File 'x.py', line 1\nRuntimeError: nope",
        "properties": {},
    }
    plain = plain_log_details(entry)
    assert "Traceback (most recent call last):" in plain
    assert "RuntimeError: nope" in plain


def test_build_stage_strip_reports_unknown_when_no_stage_events_exist() -> None:
    empty_strip = build_stage_strip([], batch_id="batch-1")
    assert empty_strip.known is False
    assert empty_strip.stages == ()

    non_stage_entries = [
        {
            "level": "Information",
            "source_context": "console.http",
            "batch_id": "batch-1",
            "message": "health check ok",
            "properties": {},
        }
    ]
    strip = build_stage_strip(non_stage_entries, batch_id="batch-1")
    assert strip.known is False
    assert strip.stages == ()


def test_build_stage_strip_tracks_stages_for_selected_batch_and_saga() -> None:
    entries = [
        {
            "timestamp": "2026-12-25T10:00:00Z",
            "level": "Information",
            "source_context": "runtime.saga",
            "batch_id": "batch-1",
            "saga_id": "saga-1",
            "step_id": "plan",
            "message": "completed",
            "properties": {"status": "completed"},
        },
        {
            "timestamp": "2026-12-25T10:01:00Z",
            "level": "Error",
            "source_context": "runtime.saga",
            "batch_id": "batch-1",
            "saga_id": "saga-1",
            "step_id": "verify",
            "message": "failed",
            "properties": {},
        },
        {
            "timestamp": "2026-12-25T10:02:00Z",
            "level": "Information",
            "source_context": "runtime.saga",
            "batch_id": "batch-2",
            "saga_id": "saga-2",
            "step_id": "publish",
            "message": "ok",
            "properties": {"status": "ok"},
        },
    ]
    strip = build_stage_strip(entries, batch_id="batch-1", saga_id="saga-1")
    assert strip.known is True
    assert [(s.stage, s.status, s.count) for s in strip.stages] == [
        ("plan", "ok", 1),
        ("verify", "error", 1),
    ]
    other = build_stage_strip(entries, batch_id="batch-missing")
    assert other.known is False
    assert other.stages == ()


def test_build_saga_tree_groups_by_saga_id_and_tracks_worst_status() -> None:
    entries: list[dict[str, object]] = [
        {
            "timestamp": "2026-12-25T10:00:00Z",
            "level": "Information",
            "saga_id": "saga-a",
            "batch_id": "batch-1",
            "ticket": "#1594",
            "step_id": "step-1",
            "properties": {"status": "ok"},
        },
        {
            "timestamp": "2026-12-25T10:01:00Z",
            "level": "Warning",
            "saga_id": "saga-a",
            "batch_id": "batch-1",
            "ticket": "#1594",
            "step_id": "step-2",
            "properties": {},
        },
        {
            "timestamp": "2026-12-25T10:02:00Z",
            "level": "Information",
            "batch_id": "batch-1",
            "message": "no saga id here",
        },
    ]
    tree = build_saga_tree(entries, batch_id="batch-1")
    assert len(tree) == 1
    node = tree[0]
    assert node.saga_id == "saga-a"
    assert node.count == 2
    assert node.status == "warn"
    assert node.steps == ("step-1", "step-2")
    assert node.ticket == "#1594"
