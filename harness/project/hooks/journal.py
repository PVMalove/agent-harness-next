"""Журнал hooks: что решено, почему и что ответил человек.

Файлы лежат в `.harness/.sandboxes/logs` основного checkout, общего для всех worktree:

- `hook-decisions.jsonl` — каждое решение одной строкой: ядра, обёртки программы и Git-hook-а;
- `hook-observations/<правило>.json` — последнее решение правила, его показывает `harness health`;
- `fmea-triggers.jsonl` — срабатывания и восстановления режимов отказа (`harness/fmea/triggers.py`).

Текст действия попадает только в `hook-decisions.jsonl` и только без секретов, если действие
остановлено или вызвало замечание. Запрос человека не записывается никогда. Без каталога
`.harness/.sandboxes` журнала нет, а сбой записи на решение не влияет: его гасит вызывающий.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Dict,
    Iterator,
    List,
    Mapping,
    NamedTuple,
    Sequence,
)

if TYPE_CHECKING:
    from harness.project.hooks.guard import Verdict

LOGS = ".harness/.sandboxes/logs"
DECISIONS = f"{LOGS}/hook-decisions.jsonl"
DECISIONS_BYTES = 4 * 1024 * 1024
OBSERVATIONS = f"{LOGS}/hook-observations"
# Формат этого журнала описан в `harness/fmea/triggers.py`, который модуль не импортирует: путь и
# предел сверяет тест.
FMEA = f"{LOGS}/fmea-triggers.jsonl"
FMEA_BYTES = 256 * 1024
ACTION_CHARS = 500
TAIL_BYTES = 256 * 1024


class Source(NamedTuple):
    """О каком действии решение и кто его выполнял."""

    # ИИ; "" — человек.
    runtime: str
    event: str
    tool: str = ""
    session: str = ""
    agent: str = ""
    dispatch: str = ""
    cwd: str = ""
    # Действие без секретов: таким его увидел бы человек.
    action: str = ""
    # Код запроса на одобрение и ответ человека: `allowed`, `denied` или `asked`.
    code: str = ""
    human: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _opens(root: Path) -> bool:
    """Есть ли у проекта каталог состояния; ссылка наружу не считается."""
    logs = root / LOGS
    return logs.parent.is_dir() and logs.resolve() == logs


def _append(path: Path, records: Sequence[Mapping[str, object]], limit: int) -> None:
    """Дописать журнал; полный файл уходит в `.1`."""
    if not records:
        return
    path.parent.mkdir(exist_ok=True)
    if path.is_file() and path.stat().st_size >= limit:
        path.replace(path.with_name(path.name + ".1"))
    lines = [
        json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in records
    ]
    with path.open("a", encoding="utf-8", errors="replace") as handle:
        handle.write("".join(f"{line}\n" for line in lines))


# --- решения ---


def log(
    root: Path,
    source: Source,
    decision: str,
    findings: Sequence[Mapping[str, object]] = (),
) -> None:
    """Записать решение; `findings` — замечания, из которых оно сложилось."""
    if not _opens(root):
        return
    named = {key: value for key, value in source._asdict().items() if value}
    if "action" in named:
        named["action"] = source.action[:ACTION_CHARS]
    record = {"at": _now(), "decision": decision, **named}
    if findings:
        record["findings"] = list(findings)
    _append(root / DECISIONS, [record], DECISIONS_BYTES)


def _parsed(path: Path, tail: int) -> Iterator[Dict[str, object]]:
    """Записи последних `tail` байт журнала, начиная со старых."""
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - tail))
            lines = stream.read().decode("utf-8", "replace").split("\n")
    except OSError:
        return
    for line in lines:
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            continue  # Начало файла отрезано посреди строки.
        if isinstance(item, dict):
            yield item


def recent(root: Path, session: str) -> List[Dict[str, object]]:
    """Последние решения сессии с замечаниями, начиная со старых."""
    return [
        item
        for item in _parsed(root / DECISIONS, TAIL_BYTES)
        if item.get("session") == session and isinstance(item.get("findings"), list)
    ]


def records(root: Path) -> Iterator[Dict[str, object]]:
    """Весь журнал решений, начиная со старых."""
    for name in (f"{DECISIONS}.1", DECISIONS):
        yield from _parsed(root / name, 2 * DECISIONS_BYTES)


# --- последнее решение правила и журнал FMEA ---


def _open_fmea(path: Path) -> List[str]:
    """Режимы отказа прошлого наблюдения, после которых правило ещё не разрешило действие."""
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        return [str(item) for item in previous["fmea_open"]]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []


def observe(
    root: Path, source: Source, verdicts: Sequence[Verdict], profile: str
) -> None:
    """Последнее решение каждого правила: без ввода инструмента, путей и сообщений.

    Вердикт с `fmea` открывает срабатывание в журнале FMEA, следующее разрешение того же правила его
    закрывает."""
    if not _opens(root):
        return
    directory = root / OBSERVATIONS
    directory.mkdir(parents=True, exist_ok=True)
    now, runtime = _now(), source.runtime
    triggers: List[Dict[str, object]] = []
    for verdict in verdicts:
        path = directory / f"{verdict.hook_id}.json"
        opened = _open_fmea(path)
        common = {"source": "hook", "hook_id": verdict.hook_id}
        if verdict.fmea:
            opened = list(dict.fromkeys([*opened, verdict.fmea]))
            triggers.append(
                {
                    "kind": "trigger",
                    **common,
                    "reason_code": verdict.reason,
                    "fmea": verdict.fmea,
                    "decision": verdict.decision,
                    "runtime": runtime,
                    "event": source.event,
                    "tool": source.tool or None,
                    "at": now,
                }
            )
        elif verdict.decision == "allow":
            triggers += [
                {
                    "kind": "recovery",
                    **common,
                    "fmea": item,
                    "runtime": runtime,
                    "at": now,
                }
                for item in opened
            ]
            opened = []
        found: Dict[str, object] = {
            "hook_id": verdict.hook_id,
            "profile": profile,
            "decision": verdict.decision,
            "reason_code": verdict.reason,
            "observed_at": now,
            "body_executed": verdict.executed,
            "runtime": runtime,
            "event": source.event,
            "fmea_open": opened,
        }
        if source.tool:
            found["tool"] = source.tool
        temporary = directory / f".{verdict.hook_id}.{os.getpid()}"
        temporary.write_text(json.dumps(found), encoding="utf-8")
        temporary.replace(path)
    _append(root / FMEA, triggers, FMEA_BYTES)
