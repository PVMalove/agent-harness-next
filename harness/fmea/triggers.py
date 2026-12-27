"""Журнал срабатываний FMEA и бюджет попыток восстановления (ADR 0041, ADR 0046).

Журнал ``.harness/.sandboxes/logs/fmea-triggers.jsonl`` главного checkout проекта — локальный,
только дописываемый JSON Lines. Его пишут два источника, и ни один не пишет ввод инструмента,
командную строку, сообщение или remedy ошибки: только id, коды и время.

- Конверт хуков ``harness/project/hooks/hook_response.py`` (stdlib, этот модуль не импортирует):
  ``{"kind": "trigger", "source": "hook", "hook_id", "reason_code", "fmea", "decision", "runtime",
  "event", "tool", "at"}`` для вердикта deny/warn с ``fmea``; ``{"kind": "recovery", "source":
  "hook", "hook_id", "fmea", "runtime", "at"}`` для следующего allow того же hook.
- Верхние обработчики CLI (``record_error``/``record_success``): ``{"kind": "trigger", "source",
  "command", "fmea", "title", "code", "batch", "dispatch", "at"}`` для ``HarnessError`` с ``fmea``,
  которая завершила команду; ``{"kind": "recovery", "source", "command", "fmea", "at"}`` для
  следующего успеха той же команды. ``source`` — ``coordinator``, ``harness``, ``repo-map`` или
  ``delivery-stats``; ``command`` — имена команды и подкоманды argparse. ``HarnessError`` без
  ``fmea`` по ADR 0046 останавливает работу сразу: ``{"kind": "stop", "source", "command",
  "code", "batch", "dispatch", "at"}``, без маркера и без записи восстановления.

Файл больше ``JOURNAL_BYTES`` перед записью переименовывается в ``fmea-triggers.jsonl.1`` (одно
поколение). Запись идёт только при существующем ``.harness/.sandboxes`` и никогда не роняет
команду: ``OSError`` и прочие сбои записи поглощаются, как в ``observe()`` конверта хуков.
Открытые срабатывания команды CLI помнит маркер ``fmea-pending/<source>.<command>.json``; успех
команды без маркера стоит одной проверки существования файла.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.errors import HarnessError

# ADR 0046: не больше двух попыток восстановления на одну ошибку с FMEA; третье появление —
# остановка и фаза RCA.
RECOVERY_ATTEMPTS = 2
JOURNAL_REL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
ROTATED_SUFFIX = ".1"
JOURNAL_BYTES = 256 * 1024
PENDING_REL = ".harness/.sandboxes/logs/fmea-pending"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:#/-]{0,127}")
_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def main_checkout(repo: Path) -> Path:
    """The main checkout of ``repo``: a linked worktree journals where its project reads."""
    marker = repo / ".git"
    try:
        if not marker.is_file():
            return repo
        text = marker.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return repo
        gitdir = (repo / text.removeprefix("gitdir:").strip()).resolve()
        common = (
            gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()
        ).resolve()
    except (OSError, ValueError):
        return repo
    return common.parent if common.name == ".git" else repo


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _append(root: Path, record: Mapping[str, object]) -> None:
    """Append one record; rotate first when the journal reached its cap."""
    path = root / JOURNAL_REL
    path.parent.mkdir(exist_ok=True)
    try:
        if path.stat().st_size >= JOURNAL_BYTES:
            path.replace(path.with_name(path.name + ROTATED_SUFFIX))
    except FileNotFoundError:
        pass
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        )


def _root(repo: Path) -> Path | None:
    """The main checkout that keeps the journal, or None when it has no ``.harness/.sandboxes``."""
    root = main_checkout(Path(repo).resolve())
    return root if (root / JOURNAL_REL).parent.parent.is_dir() else None


def _pending(root: Path, source: str, command: str) -> Path:
    key = re.sub(r"[^a-z0-9-]+", "-", f"{source}.{command}".lower()).strip("-")
    return root / PENDING_REL / f"{key}.json"


def _id(value: object) -> str | None:
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def record_error(
    repo: Path,
    exc: HarnessError,
    *,
    source: str,
    command: str,
    batch: object = None,
    dispatch: object = None,
) -> None:
    """Journal ``exc``: a trigger when it carries an FMEA id, else a stop; never raises."""
    try:
        root = _root(repo)
        if root is None:
            return
        code = getattr(exc, "code", None)
        code = (
            code
            if isinstance(code, str) and _CODE.fullmatch(code)
            else type(exc).__name__
        )
        if exc.fmea is None:
            # ADR 0046: an error without FMEA stops at once, so no recovery ever follows it.
            _append(
                root,
                {
                    "kind": "stop",
                    "source": source,
                    "command": command,
                    "code": code,
                    "batch": _id(batch),
                    "dispatch": _id(dispatch),
                    "at": _now(),
                },
            )
            return
        fmea = str(exc.fmea.value)
        _append(
            root,
            {
                "kind": "trigger",
                "source": source,
                "command": command,
                "fmea": fmea,
                "title": exc.fmea_title,
                "code": code,
                "batch": _id(batch),
                "dispatch": _id(dispatch),
                "at": _now(),
            },
        )
        marker = _pending(root, source, command)
        marker.parent.mkdir(exist_ok=True)
        try:
            known = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = []
        opened = (
            [item for item in known if isinstance(item, str)]
            if isinstance(known, list)
            else []
        )
        marker.write_text(
            json.dumps(list(dict.fromkeys([*opened, fmea]))), encoding="utf-8"
        )
    except (OSError, ValueError, RuntimeError):
        pass  # The journal has no authority over the command.


def record_success(repo: Path, *, source: str, command: str) -> None:
    """Journal the recovery of every open trigger of ``command``; never raises."""
    try:
        root = _root(repo)
        if root is None:
            return
        marker = _pending(root, source, command)
        if not marker.is_file():
            return
        try:
            opened = json.loads(marker.read_text(encoding="utf-8"))
        finally:
            marker.unlink(missing_ok=True)
        for fmea in opened if isinstance(opened, list) else []:
            if isinstance(fmea, str):
                _append(
                    root,
                    {
                        "kind": "recovery",
                        "source": source,
                        "command": command,
                        "fmea": fmea,
                        "at": _now(),
                    },
                )
    except (OSError, ValueError, RuntimeError):
        pass  # The journal has no authority over the command.
