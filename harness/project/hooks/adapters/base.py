"""Общий вид события hooks и основа адаптера одного ИИ.

Ядро (`guard.py`) и правила не знают, какой ИИ их вызвал. Адаптер переводит его событие в `Event`,
а решение ядра — обратно в его протокол. Действие описывает профиль открытого стандарта Agent
Plugins 1.1 (`shell`, `file.modify`, …) и ещё два своих: `worktree` и `skill`. Поля действия
называются так, как у инструментов Claude Code: их читают правила.

Модуль использует только стандартную библиотеку и Python 3.9+. Из соседних модулей hooks он ничего
не импортирует, поэтому описание ИИ читает и пакет harness: установка, `harness health`, Console.
"""

from __future__ import annotations

import json
import re
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

SHELL = "shell"
MODIFY = "file.modify"
WORKTREE = "worktree"
SKILL = "skill"
# События, на которых действие ещё можно остановить.
BLOCKING_EVENTS = ("PreToolUse",)
# Поля инструмента, без которых правила не могут его проверить: хотя бы одно из них — строка.
REQUIRED_FIELDS: Dict[str, Tuple[str, ...]] = {
    SHELL: ("command",),
    MODIFY: ("file_path", "notebook_path", "command"),
}


class PayloadError(ValueError):
    """Событие нельзя прочитать: неизвестно, что собирается сделать ИИ."""


class Tool(NamedTuple):
    """Инструмент ИИ в общем виде.

    `native` — имя в настройках и событиях ИИ (регулярное выражение), `name` — имя для правил,
    `fields` — откуда берутся поля: пары (поле для правил, поле ИИ)."""

    native: str
    name: str
    profile: str
    fields: Tuple[Tuple[str, str], ...] = ()


class Event(NamedTuple):
    """Событие ИИ в общем виде: `payload` — его данные под именами Claude Code."""

    runtime: str
    name: str
    tool: str
    profile: str
    payload: Dict[str, object]
    # Каталог проекта, который назвал ИИ, и проект, чьи hooks работают.
    project: str
    root: str

    def field(self, name: str) -> str:
        """Строковое поле инструмента; "" — его нет."""
        tool_input = self.payload.get("tool_input")
        value = tool_input.get(name) if isinstance(tool_input, dict) else None
        return value if isinstance(value, str) else ""

    def text(self, name: str) -> str:
        """Строковое поле самого события (`cwd`, `session_id`); "" — его нет."""
        value = self.payload.get(name)
        return value if isinstance(value, str) else ""


class Decision(NamedTuple):
    """Решение ядра по событию: `allow`, `warn`, `ask` или `block`."""

    action: str = "allow"
    # Причина для ИИ и человека; строка журнала с тем же решением; подсказка модели; сообщение
    # человеку.
    message: str = ""
    record: str = ""
    context: str = ""
    notice: str = ""


class Answer(NamedTuple):
    """Ответ hook-а на языке ИИ."""

    stdout: bytes = b""
    stderr: bytes = b""
    code: int = 0


def to_json(document: Mapping[str, object]) -> bytes:
    return (json.dumps(document, ensure_ascii=False) + "\n").encode("utf-8")


class Adapter:
    """Описание одного ИИ.

    Основа повторяет протокол Claude Code. Наследник задаёт данные и переопределяет только то, чем
    отличается его ИИ."""

    runtime = ""
    # Файл настроек с hooks, его запись в каталоге интеграций и ручная проверка после установки.
    config = ""
    integration_id = ""
    verify = ""
    # Событие правил -> событие ИИ. Инструменты перечислены в порядке настроек.
    events: Mapping[str, str] = {}
    tools: Tuple[Tool, ...] = ()
    # Сколько секунд ИИ ждёт hook. Зависшее правило отвечает запретом раньше.
    timeout_seconds = 60
    # Раздел настроек с hooks и события, записи которых лежат в нём без групп с `matcher`.
    hooks_key = "hooks"
    flat_events: Tuple[str, ...] = ()
    # Команда запуска. `json` в конце: этот ИИ понимает отказ только из JSON в stdout.
    launcher = 'cd "$(git rev-parse --show-toplevel)" && bash ".claude/hooks/guard.sh"'
    refuses_in_json = False
    # Переменные окружения с каталогом проекта в порядке доверия.
    project_variables: Tuple[str, ...] = ()

    # --- событие -> общий вид ---

    def event(
        self, name: str, raw: bytes, env: Mapping[str, str], root: str, project: str
    ) -> Event:
        """Событие в общем виде; нечитаемое — `PayloadError`.

        `project` — каталог проекта на случай, если ИИ не назвал его сам."""
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            raise PayloadError("событие hook не разбирается как JSON") from None
        if not isinstance(parsed, dict):
            raise PayloadError("событие hook не является JSON-объектом")
        payload = {**self.canonical(parsed), "hook_event_name": name}
        project = next(
            (env[key] for key in self.project_variables if env.get(key)), project
        )
        if not isinstance(payload.get("cwd"), str) or not payload["cwd"]:
            payload["cwd"] = project
        tool = profile = ""
        if name in ("PreToolUse", "PostToolUse"):
            native = payload.get("tool_name")
            if not isinstance(native, str) or not native:
                raise PayloadError("в событии hook нет имени инструмента")
            tool = native
            found = self.tool(native)
            if found is not None:
                tool, profile = found.name, found.profile
                payload["tool_name"] = tool
                payload["tool_input"] = self._tool_input(found, payload)
        return Event(self.runtime, name, tool, profile, payload, project, root)

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        """Данные события под именами Claude Code."""
        return dict(payload)

    def tool(self, native: str) -> Optional[Tool]:
        """Инструмент по имени ИИ; None — правил для него нет."""
        return next((t for t in self.tools if re.fullmatch(t.native, native)), None)

    @staticmethod
    def _tool_input(tool: Tool, payload: Mapping[str, object]) -> Dict[str, object]:
        given = payload.get("tool_input")
        if not isinstance(given, dict):
            raise PayloadError(f"в событии hook нет данных инструмента {tool.native}")
        fields: Dict[str, object] = dict(given)
        for name, native in tool.fields:
            if native in fields:
                fields[name] = fields[native]
        required = REQUIRED_FIELDS.get(tool.profile, ())
        if required and not any(isinstance(fields.get(key), str) for key in required):
            raise PayloadError(
                f"в событии hook нет поля {' или '.join(required)} инструмента {tool.native}"
            )
        return fields

    # --- решение -> ответ ИИ ---

    def asks(self, env: Mapping[str, str]) -> bool:
        """Умеет ли ИИ сам спросить человека; иначе вопрос остаётся отказом."""
        return False

    def answer(self, name: str, decision: Decision) -> Answer:
        """Ответ в протоколе Claude Code: отказ — код 2 и причина в stderr, остальное — JSON."""
        stderr = self.report(decision)
        if decision.action == "block":
            return Answer(b"", stderr, 2)
        output = self.output(name, decision)
        return Answer(to_json(output) if output else b"", stderr, 0)

    def output(self, name: str, decision: Decision) -> Dict[str, object]:
        """JSON для stdout: вопрос человеку, подсказка модели, сообщение человеку."""
        specific: Dict[str, object] = {}
        if decision.action == "ask":
            specific["permissionDecision"] = "ask"
            specific["permissionDecisionReason"] = decision.message
        if decision.context:
            specific["additionalContext"] = decision.context
        output: Dict[str, object] = {}
        if specific:
            output["hookSpecificOutput"] = {
                "hookEventName": self.events.get(name, name),
                **specific,
            }
        if decision.notice:
            output["systemMessage"] = decision.notice
        return output

    @staticmethod
    def report(decision: Decision) -> bytes:
        """Причина и строка вердикта для stderr; обычное разрешение ничего не печатает."""
        lines = [line for line in (decision.message, decision.record) if line]
        return "".join(f"{line}\n" for line in lines).encode("utf-8")

    # --- настройки ИИ ---

    def matcher(self, profiles: Sequence[str]) -> str:
        """Какие инструменты отдавать hook-у: регулярное выражение для настроек."""
        return "|".join(t.native for t in self.tools if t.profile in profiles)

    def handler(self, name: str) -> Dict[str, object]:
        """Запись одного hook в настройках."""
        parts = [self.launcher, self.runtime, name]
        if self.refuses_in_json:
            parts.append("json")
        return {"type": "command", "command": " ".join(parts)}

    def bindings(self, wanted: Mapping[str, Sequence[str]]) -> Dict[str, List[object]]:
        """События ИИ с hook-ом; `wanted` — событие правил и профили действий, которые они
        проверяют (пусто — событие без инструмента)."""
        found: Dict[str, List[object]] = {}
        for name, native in self.events.items():
            if name not in wanted:
                continue
            matcher = self.matcher(wanted[name])
            if wanted[name] and not matcher:
                continue
            if native in self.flat_events:
                found[native] = [self.handler(name)]
                continue
            group: Dict[str, object] = {"matcher": matcher} if matcher else {}
            found[native] = [{**group, "hooks": [self.handler(name)]}]
        return found

    def settings(
        self, wanted: Mapping[str, Sequence[str]], hooks_dir: str
    ) -> Dict[str, object]:
        """Файл настроек ИИ целиком; `hooks_dir` — абсолютный путь hooks проекта."""
        return {self.hooks_key: self.bindings(wanted)}
