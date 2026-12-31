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
import os
import re
import sys
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

SHELL = "shell"
MODIFY = "file.modify"
# Действие, которое ядро узнаёт по имени инструмента и его данным: вызов сервера MCP или
# инструмент, для которого в описании ИИ нет своих полей.
MCP = "mcp"
READ = "file.read"
WEB = "web.fetch"
WORKTREE = "worktree"
SKILL = "skill"
POWERSHELL = "powershell"
WINDOWS = sys.platform == "win32"
# События, на которых действие ещё можно остановить.
BLOCKING_EVENTS = ("PreToolUse",)
# Сколько hook worker-а ждёт ответа человека.
HUMAN_SECONDS = 300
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
    `fields` — откуда берутся поля: пары (поле для правил, поле ИИ). `dialect` — язык команды, если
    это не Bash. Имя `mcp` — действие выполняет сервер MCP."""

    native: str
    name: str
    profile: str
    fields: Tuple[Tuple[str, str], ...] = ()
    dialect: str = ""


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
    dialect: str = ""
    # Действие выполняет сервер MCP: путь в нём может быть путём на другой машине.
    remote: bool = False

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


def parse(raw: bytes) -> Dict[str, object]:
    """Событие из stdin; нечитаемое — `PayloadError`. В Windows перед ним бывает метка BOM."""
    try:
        parsed = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except (ValueError, RecursionError):
        raise PayloadError("событие hook не разбирается как JSON") from None
    if not isinstance(parsed, dict):
        raise PayloadError("событие hook не является JSON-объектом")
    return parsed


def acting(
    payload: Mapping[str, object], tool: str, fields: Mapping[str, object]
) -> Dict[str, object]:
    """Данные события с действием `fields` инструмента `tool`.

    Каталог, который команда назвала сама (`workdir`), становится каталогом события: правила читают
    только `cwd`."""
    given, cwd = dict(fields), payload["cwd"]
    if isinstance(given.get("workdir"), str):
        where = str(given.pop("workdir"))
        cwd = os.path.join(str(cwd), where) if where else cwd
    return {**payload, "cwd": cwd, "tool_name": tool, "tool_input": given}


def to_json(document: Mapping[str, object]) -> bytes:
    return (json.dumps(document, ensure_ascii=False) + "\n").encode("utf-8")


class Switch(NamedTuple):
    """Настройка ИИ, которая выключает hooks: шаблон файла, путь ключа и значение."""

    file: str
    keys: Tuple[str, ...]
    value: object


class Adapter:
    """Описание одного ИИ.

    Основа повторяет протокол Claude Code. Наследник задаёт данные и переопределяет только то, чем
    отличается его ИИ."""

    runtime = ""
    # Как этот ИИ называют люди.
    title = ""
    # Файл настроек с hooks, его запись в каталоге интеграций и ручная проверка после установки.
    config = ""
    integration_id = ""
    verify = ""
    # Событие правил -> событие ИИ. Инструменты перечислены в порядке настроек.
    events: Mapping[str, str] = {}
    tools: Tuple[Tool, ...] = ()
    # Полного списка инструментов этот ИИ не публикует: перед действием hook получает каждый.
    every_tool = False
    # Поля, которые есть в событиях только этого ИИ: по ним ядро узнаёт его, даже если он запустил
    # hooks из настроек другого ИИ.
    signature: Tuple[str, ...] = ()
    # От чьего имени он запускает hook; "" — от своего. ИИ, который читает и настройки Claude Code,
    # повторяет его команду: одинаковые он запускает один раз.
    launched_as = ""
    # Сколько секунд ИИ ждёт hook и в каких единицах это пишется в настройках. Зависшее правило
    # отвечает запретом раньше.
    timeout_seconds = 60
    timeout_unit = 1
    # Ещё столько он ждёт hook worker-а, пока отвечает человек; hook узнаёт срок из своей команды
    # запуска (`--wait`). 0 — hooks worker-а запускает harness, потому что сессия ACP своих не
    # запускает и причину отказа модели не передаёт.
    patience_seconds = 0
    # Hook, который не запустился, должен запретить действие. ИИ либо читает это из записи hook-а
    # (`failure_policy`), либо получает отказ от самой команды запуска: `on_failure` дописывается к
    # ней.
    failure_policy: Mapping[str, object] = {}
    on_failure = ""
    # Язык команд оболочки этого ИИ в Windows.
    windows_dialect = ""
    # Раздел настроек с hooks и события, записи которых лежат в нём без групп: `matcher` такой
    # записи — её собственное поле.
    hooks_key = "hooks"
    flat_events: Tuple[str, ...] = ()
    # Команда запуска; `{}` — место аргументов, `{failure}` — место `on_failure`. ИИ отдаёт её sh,
    # PowerShell или cmd.exe: внутренних двойных кавычек в ней нет, поэтому все трое понимают её
    # одинаково. Worktree, в котором hooks не установлены, проверяют hooks основного checkout.
    launcher = (
        'bash -c "cd ./$(git rev-parse --show-cdup) && if [ -d .claude/hooks ]; '
        "then bash .claude/hooks/guard.sh {}; "
        "else bash $(git rev-parse --git-common-dir)/../.claude/hooks/guard.sh {}; "
        'fi{failure}"'
    )
    # Этот ИИ понимает отказ только из JSON в stdout: последний аргумент команды — `json`.
    refuses_in_json = False
    # Сколько символов причины отказа он показывает модели; 0 — все.
    reason_limit = 0
    # Переменные окружения с каталогом проекта в порядке доверия. ИИ, который своей не задаёт,
    # получает её от worker-а.
    project_variables: Tuple[str, ...] = ("HARNESS_PROJECT_DIR",)
    # Переменные, которыми ИИ помечает команды своей сессии.
    session_variables: Tuple[str, ...] = ()
    # Переменная, в которой эти команды видят `session_id` событий; "" — ИИ его не сообщает.
    session_id_variable = ""
    # Файлы, которые решают, какие hooks и команды ИИ запустит сам: шаблоны путей от корня проекта или
    # домашнего каталога. В `mcp_files` он читает список серверов MCP.
    settings_files: Tuple[str, ...] = ()
    mcp_files: Tuple[str, ...] = ()
    # Значения в этих файлах, которые выключают все hooks проекта.
    switches: Tuple[Switch, ...] = ()
    # Личный каталог ИИ: переменная, которая его называет, и имя в домашнем каталоге. `memory` —
    # каталоги памяти внутри него: шаблон пути.
    home: Tuple[str, str] = ("", "")
    memory = ""
    # Как называется общий каталог временных каталогов, которые ИИ назначает сессиям.
    session_temp = "(?!)"
    # Файлы домашнего каталога, где ИИ хранит вход пользователя.
    logins: Tuple[str, ...] = ()
    # Как ИИ запускают из консоли и какие опции отключают ему подтверждения, песочницу или hooks.
    programs: Tuple[str, ...] = ()
    unrestricted = "(?!)"

    # --- событие -> общий вид ---

    def event(
        self,
        name: str,
        given: Dict[str, object],
        env: Mapping[str, str],
        root: str,
        project: str,
    ) -> Event:
        """Событие `given` в общем виде; непонятное — `PayloadError`.

        `project` — каталог проекта на случай, если ИИ не назвал его сам."""
        payload = {**self.canonical(given), "hook_event_name": name}
        project = next(
            (env[key] for key in self.project_variables if env.get(key)), project
        )
        if not isinstance(payload.get("cwd"), str) or not payload["cwd"]:
            payload["cwd"] = project
        tool = profile = dialect = ""
        if name in ("PreToolUse", "PostToolUse"):
            native = payload.get("tool_name")
            if not isinstance(native, str) or not native:
                raise PayloadError("в событии hook нет имени инструмента")
            tool = native
            found = self.tool(native)
            if found is None and name in BLOCKING_EVENTS:
                found = Tool(native, native, MCP)
                if not isinstance(payload.get("tool_input"), dict):
                    payload["tool_input"] = {"input": payload.get("tool_input")}
            if found is not None:
                fields = self._tool_input(found, payload)
                if found.name == "mcp":
                    fields = self.mcp_call(native, payload, fields)
                elif found.profile == MCP:
                    fields = {"server": "", "tool": native, "arguments": fields}
                tool, profile, dialect = found.name, found.profile, found.dialect
                if profile == SHELL and WINDOWS:
                    dialect = dialect or self.windows_dialect
                payload = acting(payload, tool, fields)
        return Event(
            self.runtime,
            name,
            tool,
            profile,
            payload,
            project,
            root,
            dialect,
            remote=tool == "mcp",
        )

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        """Данные события под именами Claude Code."""
        return dict(payload)

    def tool(self, native: str) -> Optional[Tool]:
        """Инструмент по имени ИИ; None — в описании его нет."""
        return next((t for t in self.tools if re.fullmatch(t.native, native)), None)

    def tools_for(self, name: str, profiles: Sequence[str]) -> Tuple[Tool, ...]:
        """Инструменты события, которые выполняют такие действия. Сервер MCP может всё, что может
        оболочка и правка файлов, поэтому до выполнения его вызов нужен тем же правилам."""
        remote = name in BLOCKING_EVENTS and {SHELL, MODIFY} & set(profiles)
        return tuple(
            tool
            for tool in self.tools
            if tool.profile in profiles or (tool.profile == MCP and remote)
        )

    def mcp_call(
        self, native: str, payload: Mapping[str, object], fields: Dict[str, object]
    ) -> Dict[str, object]:
        """Сервер MCP (`server`), его инструмент (`tool`) и данные вызова (`arguments`)."""
        server, _, tool = native[len("mcp__") :].partition("__")
        return {"server": server, "tool": tool, "arguments": fields}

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

    def asks(self, env: Mapping[str, str], payload: Mapping[str, object]) -> bool:
        """Спросит ли ИИ человека сам; иначе вопрос остаётся отказом."""
        return False

    def answer(self, event: Event, decision: Decision) -> Answer:
        """Ответ в протоколе Claude Code: отказ — код 2 и причина в stderr, остальное — JSON."""
        stderr = self.report(decision)
        if decision.action == "block":
            return Answer(b"", stderr, 2)
        output = self.output(event.name, decision)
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

    # --- пробный запуск установленных hooks ---

    @property
    def shell_tool(self) -> Tool:
        """Инструмент, которым ИИ запускает команды."""
        return next(tool for tool in self.tools if tool.profile == SHELL)

    def shell_event(self, command: str, project: str) -> Dict[str, object]:
        """Событие, которое ИИ присылает перед командой оболочки."""
        return {
            "session_id": "trial",
            "cwd": project,
            "hook_event_name": self.events["PreToolUse"],
            "tool_name": self.shell_tool.native,
            "tool_input": {"command": command},
        }

    def refused(self, code: int, stdout: bytes) -> bool:
        """Остановит ли ИИ действие после такого ответа hook-а."""
        return code == 2

    # --- настройки ИИ ---

    def matcher(self, name: str, profiles: Sequence[str]) -> str:
        """Какие инструменты отдавать hook-у: регулярное выражение для настроек; "" — любые.

        ИИ ищет совпадение в любой части имени, поэтому выражение закреплено с обеих сторон."""
        if not profiles or (self.every_tool and name in BLOCKING_EVENTS):
            return ""
        natives = "|".join(tool.native for tool in self.tools_for(name, profiles))
        return f"^({natives})$"

    def handler(self, name: str) -> Dict[str, object]:
        """Запись одного hook в настройках."""
        blocking = name in BLOCKING_EVENTS
        patience = self.patience_seconds * blocking
        called = self.launched_as or self.runtime
        arguments = f"{called} {name}" + " json" * self.refuses_in_json
        if patience:
            arguments += f" --wait {patience}"
        command = self.launcher.replace("{failure}", self.on_failure * blocking)
        handler: Dict[str, object] = {
            "type": "command",
            "command": command.replace("{}", arguments),
            "timeout": (self.timeout_seconds + patience) * self.timeout_unit,
        }
        if blocking:
            handler.update(self.failure_policy)
        return handler

    def bindings(self, wanted: Mapping[str, Sequence[str]]) -> Dict[str, List[object]]:
        """События ИИ с hook-ом; `wanted` — событие правил и профили действий, которые они
        проверяют (пусто — событие без инструмента)."""
        found: Dict[str, List[object]] = {}
        for name, native in self.events.items():
            if name not in wanted:
                continue
            profiles = wanted[name]
            if profiles and not self.tools_for(name, profiles):
                continue
            matcher, handler = self.matcher(name, profiles), self.handler(name)
            entry: Dict[str, object] = {"matcher": matcher} if matcher else {}
            entry.update(
                handler if native in self.flat_events else {"hooks": [handler]}
            )
            found[native] = [entry]
        return found

    def settings(
        self, wanted: Mapping[str, Sequence[str]], hooks_dir: str
    ) -> Dict[str, object]:
        """Файл настроек ИИ целиком; `hooks_dir` — абсолютный путь hooks проекта."""
        return {self.hooks_key: self.bindings(wanted)}
