"""Уведомить один раз за операцию: общее хранилище правил, которые советуют.

Операция — прогон одного агента в одной сессии. Её состояние лежит в
`<проект>/.harness/.sandboxes/hook-events/<operation_id>/`. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, NamedTuple

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event

STORE_PARTS = (".harness", ".sandboxes", "hook-events")
# Границы хранилища: каталогов операций и записей в одной операции.
MAX_OPERATIONS = 64
MAX_RECORDS = 2048


class HookInputError(Exception):
    """В событии нет `session_id`: операцию, к которой оно относится, не определить."""


class StoreFull(Exception):
    """Операция достигла `MAX_RECORDS`: новые записи не создаются."""


class Notice(NamedTuple):
    """Предупреждение о пути: текст и предмет дедупликации."""

    text: str
    subject: object
    path: str


def digest(value: object) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def operation(event: Event) -> str:
    """Идентичность прогона агента: сессия runtime и агент внутри неё (пусто — главный агент)."""
    session = event.text("session_id")
    if not session:
        raise HookInputError("в событии нет строки session_id")
    return digest(["hook-operation", session, event.text("agent_id")])[:32]


class Store:
    """Каталог операции: записи создаются через O_EXCL и не меняются, число записей ограничено."""

    def __init__(self, root: Path, operation: str) -> None:
        self.base = root.joinpath(*STORE_PARTS)
        self.directory = self.base / operation

    def _open(self) -> None:
        """Создать каталог операции; при переполнении удалить самые старые операции по mtime."""
        if self.directory.is_dir():
            return
        self.base.mkdir(parents=True, exist_ok=True)
        operations = sorted(
            (entry for entry in self.base.iterdir() if entry.is_dir()),
            key=lambda entry: entry.stat().st_mtime_ns,
        )
        while len(operations) >= MAX_OPERATIONS:
            shutil.rmtree(operations.pop(0), ignore_errors=True)
        self.directory.mkdir(exist_ok=True)

    def create(self, name: str, record: Dict[str, object]) -> bool:
        """Создать запись ``name``; False — запись уже есть. ``StoreFull`` — операция заполнена."""
        self._open()
        if len(os.listdir(self.directory)) >= MAX_RECORDS:
            raise StoreFull(
                f"в операции {self.directory.name} уже {MAX_RECORDS} записей"
            )
        path = self.directory / name
        try:
            descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
        return True

    def records(self, prefix: str) -> List[Dict[str, object]]:
        """Записи операции с префиксом имени; нет каталога — пусто."""
        if not self.directory.is_dir():
            return []
        found: List[Dict[str, object]] = []
        for path in sorted(self.directory.glob(f"{prefix}*.json")):
            record: object = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict):
                found.append(record)
        return found


def notify(event: Event, hook_id: str, notice: Notice) -> str:
    """Создать маркер уведомления и evidence-запись; "" — такое уведомление уже было.

    Ключ — (hook_id, событие, digest предмета, операция): повтор того же события молчит, а новый
    digest или новая операция дают новое уведомление. Маркер создаётся через O_EXCL, поэтому из
    параллельных вызовов уведомляет ровно один. Результат — путь evidence от корня проекта.
    """
    subject = digest(notice.subject)
    agent = operation(event)
    name = f"n-{digest([hook_id, event.name, subject, agent])[:32]}.json"
    record: Dict[str, object] = {
        "hook_id": hook_id,
        "event": event.name,
        "path": notice.path,
        "subject_digest": subject,
        "operation_id": agent,
        "session_id": event.text("session_id"),
        "agent_id": event.text("agent_id"),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    root = Path(event.root)
    store = Store(root, agent)
    if not store.create(name, record):
        return ""
    return (store.directory / name).relative_to(root).as_posix()
