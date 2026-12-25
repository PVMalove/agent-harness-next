"""Colour for log-like text: health reports, command output and exit codes.

The text itself is never changed - only styled - so a shown log still copies, exports and compares
as the plain string it was. Stdlib plus rich, no textual."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
import re

from rich.text import Text

from ..kernel import brand

_COLORS = brand.STATUS_COLORS
_MARKERS = {"[OK]": "ok", "[WARN]": "warn", "[FAIL]": "fail"}
_COUNTER = re.compile(r"\b(ok|warn|fail|skipped)=(\d+)")
_COUNT_LINE = re.compile(r"^(Требует исправления|Не проверено): (\d+)")
_EXIT_CODE = re.compile(r"^(код выхода: )(\d+)$")
_ERROR_WORDS = re.compile(r"(?i)\b(traceback|error|ошибка|не удалось|сбой|failed)\b")
_WARNING_WORDS = re.compile(r"(?i)\b(warning|предупреждение)\b")
_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_STAGE_STATUS_RANK = {"unknown": 0, "ok": 1, "running": 2, "warn": 3, "error": 4}
_SHORT_LEVEL = {
    "Verbose": "VRB",
    "Debug": "DBG",
    "Information": "INF",
    "Warning": "WRN",
    "Error": "ERR",
    "Fatal": "FTL",
}
_LEVEL_LOOKUP = {
    **{level.lower(): level for level in brand.LOG_LEVELS},
    "info": "Information",
    "warn": "Warning",
    "critical": "Fatal",
}


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI/OSC escape sequences so copied text stays plain."""
    return _ANSI_ESCAPE.sub("", text)


def _as_str(value: object) -> str:
    return strip_ansi(value) if isinstance(value, str) else ""


def _properties(entry: Mapping[str, object]) -> Mapping[str, object]:
    raw = entry.get("properties")
    return raw if isinstance(raw, Mapping) else {}


def _canonical_level(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _LEVEL_LOOKUP.get(value.strip().lower(), value.strip())


def _compact_timestamp(value: object) -> str:
    raw = _as_str(value).strip()
    if "T" in raw:
        _, _, time_part = raw.partition("T")
        time_part = time_part.rstrip("Z").split("+", 1)[0]
        return time_part[:8]
    return raw[:19]


def _entry_role(entry: Mapping[str, object]) -> str | None:
    direct = entry.get("role")
    if isinstance(direct, str) and direct.strip():
        return strip_ansi(direct.strip())
    props = _properties(entry)
    prop_role = props.get("role")
    if isinstance(prop_role, str) and prop_role.strip():
        return strip_ansi(prop_role.strip())
    return None


def extract_exception(entry: Mapping[str, object]) -> str | None:
    """Extract an exception/traceback block from properties or the message tail."""
    props = _properties(entry)
    for key in ("exception", "@x", "traceback"):
        raw = props.get(key)
        if isinstance(raw, str) and raw.strip():
            return strip_ansi(raw.strip())
    message = _as_str(entry.get("message"))
    marker = "Traceback (most recent call last):"
    idx = message.find(marker)
    if idx != -1:
        return message[idx:].strip()
    return None


def format_log_row(entry: Mapping[str, object]) -> Text:
    """Format one structured log entry using brand level colours, glyphs and role colours."""
    palette = brand.PALETTE
    row = Text()
    ts = _compact_timestamp(entry.get("timestamp"))
    if ts:
        row.append(ts, style=palette["muted"])
        row.append(" ")

    level_raw = _canonical_level(entry.get("level"))
    glyph, color, is_bold = brand.log_level_style(level_raw)
    short_code = _SHORT_LEVEL.get(level_raw, (level_raw[:3].upper() or "LOG"))
    badge_style = f"bold {color}" if is_bold else color
    row.append(f"{glyph} {short_code}", style=badge_style)

    role = _entry_role(entry)
    if role:
        row.append(" ")
        row.append(role, style=brand.role_color(role))

    source_context = _as_str(entry.get("source_context")) or _as_str(
        entry.get("source")
    )
    if source_context:
        row.append(" ")
        row.append(source_context, style=palette["muted"])

    message = _as_str(entry.get("message")).replace("\r", " ").replace("\n", " ")
    if message:
        row.append("  ")
        row.append(message)

    correlation_id = _as_str(entry.get("correlation_id"))
    if correlation_id:
        row.append(f"  corr={correlation_id}", style=palette["muted"])
    return row


def plain_log_line(entry: Mapping[str, object]) -> str:
    """Plain ANSI-free representation of a single structured log row for copying."""
    return strip_ansi(format_log_row(entry).plain)


def format_log_details(entry: Mapping[str, object]) -> Text:
    """Render structured metadata, pretty JSON ``properties`` and optional ``exception``."""
    palette = brand.PALETTE
    out = Text()
    meta_fields = (
        ("timestamp", "Время"),
        ("level", "Уровень"),
        ("source", "Источник"),
        ("source_context", "SourceContext"),
        ("correlation_id", "correlation_id"),
        ("saga_id", "saga_id"),
        ("step_id", "step_id"),
        ("epic_id", "epic_id"),
        ("batch_id", "batch_id"),
        ("dispatch_id", "dispatch_id"),
        ("ticket", "ticket"),
    )
    wrote_line = False
    for key, label in meta_fields:
        value = entry.get(key)
        if value is None or value == "":
            continue
        if wrote_line:
            out.append("\n")
        out.append(f"{label}: ", style=f"bold {palette['primary']}")
        if key == "level":
            glyph, color, is_bold = brand.log_level_style(str(value))
            style = f"bold {color}" if is_bold else color
            out.append(f"{glyph} {strip_ansi(str(value))}", style=style)
        else:
            out.append(strip_ansi(str(value)))
        wrote_line = True

    message = _as_str(entry.get("message"))
    if message:
        if wrote_line:
            out.append("\n\n")
        out.append("Сообщение:\n", style=f"bold {palette['primary']}")
        out.append(message)
        wrote_line = True

    props = dict(_properties(entry))
    clean_props: dict[str, object] = {
        str(k): strip_ansi(v) if isinstance(v, str) else v for k, v in props.items()
    }
    if clean_props:
        if wrote_line:
            out.append("\n\n")
        out.append("properties:\n", style=f"bold {palette['primary']}")
        out.append(
            json.dumps(clean_props, ensure_ascii=False, indent=2, sort_keys=True)
        )
        wrote_line = True

    exc_text = extract_exception(entry)
    if exc_text:
        if wrote_line:
            out.append("\n\n")
        out.append("exception:\n", style=f"bold {palette['error']}")
        out.append(exc_text, style=palette["error"])
    return out


def plain_log_details(entry: Mapping[str, object]) -> str:
    """Plain ANSI-free representation of a log entry's inspection details."""
    return strip_ansi(format_log_details(entry).plain)


@dataclass(frozen=True)
class StageEntry:
    stage: str
    status: str
    count: int
    last_timestamp: str | None = None
    last_message: str | None = None


@dataclass(frozen=True)
class StageStrip:
    known: bool
    stages: tuple[StageEntry, ...]
    reason: str | None = None


@dataclass(frozen=True)
class SagaNode:
    saga_id: str
    count: int
    status: str
    batch_id: str | None = None
    epic_id: str | None = None
    ticket: str | None = None
    last_timestamp: str | None = None
    steps: tuple[str, ...] = ()
    children: tuple[SagaNode, ...] = ()


def _matches_scope(
    entry: Mapping[str, object], *, batch_id: str | None, saga_id: str | None
) -> bool:
    if batch_id is not None and entry.get("batch_id") != batch_id:
        return False
    if saga_id is not None and entry.get("saga_id") != saga_id:
        return False
    return True


def _stage_name(entry: Mapping[str, object]) -> str | None:
    step_id = entry.get("step_id")
    if isinstance(step_id, str) and step_id.strip():
        return strip_ansi(step_id.strip())
    props = _properties(entry)
    for key in ("stage", "stage_name", "phase"):
        raw = props.get(key)
        if isinstance(raw, str) and raw.strip():
            return strip_ansi(raw.strip())
    return None


def _derive_status(entry: Mapping[str, object]) -> str:
    props = _properties(entry)
    for key in ("status", "outcome", "state"):
        raw = props.get(key)
        if isinstance(raw, str):
            val = raw.strip().lower()
            if val in {"error", "fail", "failed", "fatal", "blocked", "aborted"}:
                return "error"
            if val in {"warn", "warning", "degraded"}:
                return "warn"
            if val in {"running", "started", "working", "in_progress", "active"}:
                return "running"
            if val in {
                "ok",
                "done",
                "completed",
                "complete",
                "passed",
                "succeeded",
                "success",
            }:
                return "ok"
    level = _canonical_level(entry.get("level"))
    if level in {"Error", "Fatal"}:
        return "error"
    if level == "Warning":
        return "warn"
    return "unknown"


def _worst_status(current: str, candidate: str) -> str:
    return (
        candidate
        if _STAGE_STATUS_RANK.get(candidate, 0) > _STAGE_STATUS_RANK.get(current, 0)
        else current
    )


def build_stage_strip(
    entries: Iterable[Mapping[str, object]],
    *,
    batch_id: str | None = None,
    saga_id: str | None = None,
) -> StageStrip:
    """Build a compact stage strip; returns ``known=False`` when no stage events exist."""
    buckets: dict[str, dict[str, object]] = {}
    for entry in entries:
        if not _matches_scope(entry, batch_id=batch_id, saga_id=saga_id):
            continue
        stage = _stage_name(entry)
        if stage is None:
            continue
        status = _derive_status(entry)
        ts = _as_str(entry.get("timestamp")) or None
        msg = _as_str(entry.get("message")) or None
        bucket = buckets.get(stage)
        if bucket is None:
            buckets[stage] = {
                "status": status,
                "count": 1,
                "last_timestamp": ts,
                "last_message": msg,
            }
        else:
            bucket["status"] = _worst_status(str(bucket["status"]), status)
            bucket["count"] = int(bucket["count"]) + 1  # type: ignore[call-overload]
            if ts:
                bucket["last_timestamp"] = ts
            if msg:
                bucket["last_message"] = msg
    if not buckets:
        return StageStrip(known=False, stages=(), reason="no_stage_events")
    stages = tuple(
        StageEntry(
            stage=name,
            status=str(data["status"]),
            count=int(data["count"]),  # type: ignore[call-overload]
            last_timestamp=data["last_timestamp"]
            if isinstance(data["last_timestamp"], str)
            else None,
            last_message=data["last_message"]
            if isinstance(data["last_message"], str)
            else None,
        )
        for name, data in buckets.items()
    )
    return StageStrip(known=True, stages=stages)


def build_saga_tree(
    entries: Iterable[Mapping[str, object]],
    *,
    batch_id: str | None = None,
    saga_id: str | None = None,
) -> tuple[SagaNode, ...]:
    """Group matching entries into Saga nodes with steps and worst observed status."""
    grouped: dict[str, dict[str, object]] = {}
    for entry in entries:
        if not _matches_scope(entry, batch_id=batch_id, saga_id=saga_id):
            continue
        raw_saga = entry.get("saga_id")
        if not isinstance(raw_saga, str) or not raw_saga.strip():
            continue
        sid = strip_ansi(raw_saga.strip())
        status = _derive_status(entry)
        ts = _as_str(entry.get("timestamp")) or None
        step = _as_str(entry.get("step_id")) or None
        node = grouped.get(sid)
        if node is None:
            grouped[sid] = {
                "count": 1,
                "status": status,
                "batch_id": _as_str(entry.get("batch_id")) or None,
                "epic_id": _as_str(entry.get("epic_id")) or None,
                "ticket": _as_str(entry.get("ticket")) or None,
                "last_timestamp": ts,
                "steps": [step] if step else [],
            }
        else:
            node["count"] = int(node["count"]) + 1  # type: ignore[call-overload]
            node["status"] = _worst_status(str(node["status"]), status)
            if ts:
                node["last_timestamp"] = ts
            steps_list = node["steps"]
            if step and isinstance(steps_list, list) and step not in steps_list:
                steps_list.append(step)
            for field_name in ("batch_id", "epic_id", "ticket"):
                if not node[field_name]:
                    val = _as_str(entry.get(field_name)) or None
                    if val:
                        node[field_name] = val
    return tuple(
        SagaNode(
            saga_id=sid,
            count=int(data["count"]),  # type: ignore[call-overload]
            status=str(data["status"]),
            batch_id=data["batch_id"] if isinstance(data["batch_id"], str) else None,
            epic_id=data["epic_id"] if isinstance(data["epic_id"], str) else None,
            ticket=data["ticket"] if isinstance(data["ticket"], str) else None,
            last_timestamp=data["last_timestamp"]
            if isinstance(data["last_timestamp"], str)
            else None,
            steps=tuple(data["steps"]) if isinstance(data["steps"], list) else (),
        )
        for sid, data in sorted(grouped.items())
    )


def _line(out: Text, line: str) -> None:
    palette = brand.PALETTE
    for marker, status in _MARKERS.items():
        if line.startswith(marker + " "):
            out.append(marker, style=f"bold {_COLORS[status]}")
            out.append(line[len(marker) :])
            return
    exit_code = _EXIT_CODE.match(line)
    if exit_code:
        status = "ok" if exit_code.group(2) == "0" else "fail"
        out.append(exit_code.group(1), style=palette["muted"])
        out.append(exit_code.group(2), style=f"bold {_COLORS[status]}")
        return
    count_line = _COUNT_LINE.match(line)
    if count_line:
        status = "fail" if count_line.group(1).startswith("Требует") else "warn"
        number_color = (
            _COLORS[status] if count_line.group(2) != "0" else palette["muted"]
        )
        out.append(f"{count_line.group(1)}: ", style="bold")
        out.append(count_line.group(2), style=f"bold {number_color}")
        out.append(line[count_line.end() :])
        return
    if line.startswith("Итого:"):
        position = 0
        for counter in _COUNTER.finditer(line):
            out.append(line[position : counter.start()], style="bold")
            color = (
                _COLORS[counter.group(1)]
                if counter.group(2) != "0"
                else palette["muted"]
            )
            out.append(counter.group(0), style=f"bold {color}")
            position = counter.end()
        out.append(line[position:], style="bold")
        return
    if line.startswith(("$ ", "$json ")):
        out.append(line, style=f"bold {palette['secondary']}")
    elif line.startswith("  -> "):
        out.append(line, style=palette["secondary"])
    elif line.startswith(("     ", "  - ", "- ")) or line.endswith("…"):
        out.append(line, style=palette["muted"])
    elif _ERROR_WORDS.search(line):
        out.append(line, style=_COLORS["fail"])
    elif _WARNING_WORDS.search(line):
        out.append(line, style=_COLORS["warn"])
    else:
        out.append(line)


def colorize_log(text: str) -> Text:
    """`text` as a `Text` with statuses, counters, exit codes, commands and errors coloured."""
    styled = Text()
    for index, line in enumerate(text.split("\n")):
        if index:
            styled.append("\n")
        _line(styled, line)
    return styled


def colorize_diff(text: str) -> Text:
    """A unified diff with additions green, removals red and hunk headers highlighted."""
    palette = brand.PALETTE
    styled = Text()
    for index, line in enumerate(text.split("\n")):
        if index:
            styled.append("\n")
        if line.startswith(("+++", "---")):
            styled.append(line, style=f"bold {palette['muted']}")
        elif line.startswith("@@"):
            styled.append(line, style=palette["secondary"])
        elif line.startswith("+"):
            styled.append(line, style=_COLORS["ok"])
        elif line.startswith("-"):
            styled.append(line, style=_COLORS["fail"])
        elif line.startswith("…"):
            styled.append(line, style=palette["muted"])
        else:
            styled.append(line)
    return styled


def colorize_overview(text: str) -> Text:
    """`Key: value` lines with the key in the accent colour, as on the dashboard's details."""
    palette = brand.PALETTE
    styled = Text()
    for index, line in enumerate(text.split("\n")):
        if index:
            styled.append("\n")
        key, separator, value = line.partition(": ")
        if separator and len(key) <= 40:
            styled.append(f"{key}:", style=f"bold {palette['primary']}")
            styled.append(f" {value}")
        else:
            styled.append(line)
    return styled
