"""Действие на языке каждого ИИ и проект, в котором его проверяют правила hooks.

Имена событий, инструментов и полей записаны здесь заново, а не взяты из адаптеров: иначе таблица
действий не заметила бы адаптер, который перестал понимать свой ИИ.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from contextlib import chdir
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple

import pytest

from harness.project.hooks import guard

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter, Answer
    from harness.project.hooks.guard_rules import Rule

HOOKS = Path(guard.__file__).parent
RUNTIMES = ("antigravity", "claude", "codex", "gemini")
SESSION = "session-1"
MAIN = "master"
ISSUE = "feature/issue-1-demo"
RELEASE = "release/2.2"
NEW_RELEASE = "release/3.0"
GRILL = "integration/grill"
LEAK = "feature/issue-2-leak"
# Собран здесь, чтобы проверки репозитория не приняли его за настоящий.
TOKEN = "ghp_" + "kX3vQ9mZ2rT7bN5c" + "W8jL1hF4dS6gP0aYeUiO"

CONFIG: dict[str, object] = {
    "language": "en",
    "base_branch": "develop",
    "branch_pattern": "^feature/issue-[0-9]+-.+",
    "tracker": {"type": "local"},
    "qa_gate_commands": ["make lint", "make test"],
    "quality_metrics": {"mutation": {"mode": "blocking", "min_score": 0.8}},
    "hook_policy": {"profile": "standard"},
}


def config(**changes: object) -> str:
    """Текст `.harness/project.json` с изменёнными ключами; None убирает ключ."""
    document = {**CONFIG, **changes}
    kept = {key: value for key, value in document.items() if value is not None}
    return json.dumps(kept, indent=2) + "\n"


# --- действия ---


class Write(NamedTuple):
    """Файл, записанный целиком."""

    path: str
    text: str = "x\n"


class Edit(NamedTuple):
    """Замена текста в файле."""

    path: str
    old: str
    new: str


class Read(NamedTuple):
    """Файл, который ИИ прочитает инструментом."""

    path: str


class Web(NamedTuple):
    """Страница, которую ИИ откроет инструментом."""

    url: str


class Worktree(NamedTuple):
    """Вход в worktree с этим именем."""

    name: str


class Call(NamedTuple):
    """Инструмент одного ИИ с данными как есть; `cwd` — каталог из события."""

    runtime: str
    tool: str
    tool_input: Mapping[str, object]
    cwd: str = "<project>"


class PowerShell(NamedTuple):
    """Команда PowerShell: у Claude Code для неё есть инструмент, у остальных ИИ это оболочка
    Windows."""

    command: str


class Mcp(NamedTuple):
    """Вызов инструмента сервера MCP."""

    tool: str
    arguments: Mapping[str, object]
    server: str = "github"


# Строка — команда оболочки.
type Action = str | Write | Edit | Read | Web | Worktree | Call | PowerShell | Mcp


def patch(*sections: str) -> str:
    """Текст apply_patch из разделов без последнего перевода строки."""
    return "\n".join(["*** Begin Patch", *sections, "*** End Patch"]) + "\n"


def added(path: str, text: str = "x\n") -> str:
    """Раздел патча: новый файл или файл, записанный целиком."""
    return "\n".join([f"*** Add File: {path}", *(f"+{x}" for x in text.splitlines())])


def updated(path: str, old: str, new: str, move: str = "") -> str:
    """Раздел патча: строки `old` заменены на `new`."""
    lines = [f"*** Update File: {path}", *([f"*** Move to: {move}"] if move else [])]
    lines += ["@@", *(f"-{x}" for x in old.splitlines())]
    return "\n".join([*lines, *(f"+{x}" for x in new.splitlines())])


def _patched(action: Write | Edit, root: Path) -> str:
    if isinstance(action, Write):
        return patch(added(action.path, action.text))
    try:
        text = (root / action.path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        text = ""
    if action.old in text:
        after = text.replace(action.old, action.new)
        return patch(updated(action.path, text, after))
    return patch(updated(action.path, action.old, action.new))


def _shell(runtime: str, command: str) -> tuple[str, dict[str, object]]:
    if runtime == "antigravity":
        return "run_command", {"CommandLine": command}
    return ("run_shell_command" if runtime == "gemini" else "Bash"), {
        "command": command
    }


def _mcp(runtime: str, action: Mcp) -> tuple[str, dict[str, object]]:
    if runtime == "antigravity":
        return "call_mcp_tool", {
            "ServerName": action.server,
            "ToolName": action.tool,
            "Arguments": dict(action.arguments),
        }
    link = "_" if runtime == "gemini" else "__"
    return link.join(("mcp", action.server, action.tool)), dict(action.arguments)


def _file(
    runtime: str, action: Write | Edit, root: Path
) -> tuple[str, dict[str, object]]:
    write, path = isinstance(action, Write), str(root / action.path)
    if runtime == "codex":
        return "apply_patch", {"command": _patched(action, root)}
    if runtime == "antigravity":
        if isinstance(action, Write):
            return "write_file", {"Path": path, "Content": action.text}
        return "edit_file", {
            "Path": path,
            "Target": action.old,
            "Replacement": action.new,
        }
    fields: dict[str, object] = {"file_path": path}
    if isinstance(action, Write):
        fields["content"] = action.text
    else:
        fields |= {"old_string": action.old, "new_string": action.new}
    names = ("write_file", "replace") if runtime == "gemini" else ("Write", "Edit")
    return names[0] if write else names[1], fields


def _seen(
    runtime: str, action: Read | Web, root: Path
) -> tuple[str, dict[str, object]] | None:
    """Инструмент чтения; у Codex таких инструментов с hooks нет."""
    found: dict[str, tuple[str, dict[str, object]]]
    if isinstance(action, Read):
        path = str(root / action.path)
        found = {
            "antigravity": ("read_file", {"Path": path}),
            "claude": ("Read", {"file_path": path}),
            "gemini": ("read_file", {"file_path": path}),
        }
    else:
        found = {
            "antigravity": ("search_web", {"query": action.url}),
            "claude": ("WebFetch", {"url": action.url, "prompt": "x"}),
            "gemini": ("web_fetch", {"prompt": f"Summarize {action.url}"}),
        }
    return found.get(runtime)


def tool_call(
    runtime: str, action: Action, root: Path
) -> tuple[str, dict[str, object]] | None:
    """Инструмент ИИ и его данные; None — такого действия у этого ИИ нет."""
    if isinstance(action, Call):
        return (
            (action.tool, dict(action.tool_input))
            if action.runtime == runtime
            else None
        )
    if isinstance(action, Worktree):
        return ("EnterWorktree", {"name": action.name}) if runtime == "claude" else None
    if isinstance(action, (Read, Web)):
        return _seen(runtime, action, root)
    if isinstance(action, str):
        return _shell(runtime, action)
    if isinstance(action, PowerShell):
        tool, fields = _shell(runtime, action.command)
        return ("PowerShell" if runtime == "claude" else tool), fields
    if isinstance(action, Mcp):
        return _mcp(runtime, action)
    return _file(runtime, action, root)


NATIVE_EVENTS = {
    "antigravity": {"UserPromptSubmit": "PreInvocation"},
    "gemini": {
        "PreToolUse": "BeforeTool",
        "PostToolUse": "AfterTool",
        "Stop": "AfterAgent",
        "UserPromptSubmit": "BeforeAgent",
    },
}


def payload(
    runtime: str,
    event: str,
    cwd: str,
    call: tuple[str, dict[str, object]] | None,
    extra: Mapping[str, object] | None = None,
) -> bytes:
    """Событие ИИ байтами, как его получает hook."""
    native = NATIVE_EVENTS.get(runtime, {}).get(event, event)
    if runtime == "antigravity":
        document: dict[str, object] = {
            "hookEventName": native,
            "conversationId": SESSION,
            "workspacePaths": [cwd],
        }
        if call:
            document["toolCall"] = {"name": call[0], "args": call[1]}
    else:
        document = {"session_id": SESSION, "cwd": cwd, "hook_event_name": native}
        if call:
            document |= {"tool_name": call[0], "tool_input": call[1]}
    return json.dumps({**document, **(extra or {})}).encode("utf-8")


def environment(runtime: str, root: Path) -> dict[str, str]:
    """Переменные, которыми ИИ называет hook-у каталог проекта."""
    names = {
        "claude": ("CLAUDE_PROJECT_DIR",),
        "gemini": ("GEMINI_PROJECT_DIR", "CLAUDE_PROJECT_DIR"),
    }
    return {name: str(root) for name in names.get(runtime, ())}


# --- решение ---


def rule_module(name: str) -> ModuleType:
    """Модуль, который загружает ядро: он лежит рядом с `guard.py`, а не в пакете."""
    return importlib.import_module(name)


RULES: tuple[Rule, ...] = rule_module("guard_rules").RULES


def adapter(runtime: str) -> Adapter:
    """Адаптер ИИ."""
    found: Adapter = rule_module("adapters").get(runtime)
    return found


class Outcome(NamedTuple):
    """Вердикты правил и то, что увидел ИИ."""

    verdicts: dict[str, guard.Verdict]
    answer: Answer
    # ИИ не выполнит действие.
    stopped: bool

    def of(self, rule: str) -> tuple[str, str]:
        """Решение и причина правила."""
        found = self.verdicts.get(rule)
        return (found.decision, found.reason) if found else ("not checked", "")


def stops(runtime: str, code: int, stdout: bytes) -> bool:
    """Остановит ли ИИ действие после такого ответа hook-а."""
    if runtime == "antigravity":
        return code == 0 and json.loads(stdout).get("decision") == "deny"
    if runtime == "gemini" and code == 0:
        json.loads(stdout)  # Иначе Gemini CLI показывает предупреждение.
    return code == 2


def judge(
    runtime: str,
    action: Action | None,
    root: Path,
    event: str = "PreToolUse",
    extra: Mapping[str, object] | None = None,
    variables: Mapping[str, str] = {"XDG_STATE_HOME": os.devnull},
    caller: guard.Caller = guard.Caller(),
) -> Outcome | None:
    """Решение hooks проекта `root` о действии ИИ; None — такого действия у ИИ нет.

    Действие None — событие без инструмента. По умолчанию человека не спросить: запрос некуда
    записать, поэтому решение не зависит от прошлых проверок."""
    call = None if action is None else tool_call(runtime, action, root)
    if action is not None and call is None:
        return None
    cwd = action.cwd if isinstance(action, Call) else "<project>"
    if runtime == "gemini" and isinstance(action, Mcp):
        # В имени `mcp_<сервер>_<инструмент>` граница не видна: её называет событие.
        named = {"server_name": action.server, "tool_name": action.tool}
        extra = {"mcp_context": named, **(extra or {})}
    raw = payload(runtime, event, cwd.replace("<project>", str(root)), call, extra)
    with chdir(root), pytest.MonkeyPatch.context() as patched:
        # Язык команд задаёт строка таблицы, а не система, на которой идёт тест.
        windows = isinstance(action, PowerShell)
        patched.setattr(rule_module("adapters.base"), "WINDOWS", windows)
        answer, verdicts = guard.handle(
            adapter(runtime),
            event,
            raw,
            {**environment(runtime, root), **variables},
            guard.Progress(),
            root,
            caller,
        )
    return Outcome(
        {verdict.hook_id: verdict for verdict in verdicts},
        answer,
        stops(runtime, answer.code, answer.stdout),
    )


def delivered(runtime: str, action: Action, root: Path) -> bool:
    """Отдают ли настройки ИИ этот инструмент hook-у."""
    call = tool_call(runtime, action, root)
    wanted = rule_module("guard_rules").wanted(runtime)
    bound = adapter(runtime).bindings(wanted)
    groups = bound[NATIVE_EVENTS.get(runtime, {}).get("PreToolUse", "PreToolUse")]
    matchers = [str(g["matcher"]) for g in groups if isinstance(g, dict)]
    return call is not None and any(re.fullmatch(m, call[0]) for m in matchers)


# --- проект ---


def git(cwd: Path, *args: str) -> str:
    """Вывод git; ошибка — исключение. Автор задан здесь: на машине его может не быть."""
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    return subprocess.run(
        ["git", *author, "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def install_hooks(root: Path) -> Path:
    """Hooks в `.claude/hooks` проекта, как их ставит harness; путь к ядру."""
    target = root / ".claude/hooks"
    caches = shutil.ignore_patterns("__pycache__")
    shutil.copytree(HOOKS, target, ignore=caches, dirs_exist_ok=True)
    return target / "guard.py"


class Site(NamedTuple):
    """Проект в git: основной checkout на `master`, `origin` и worktree по одному на ветку."""

    base: Path
    main: Path
    checkouts: dict[str, Path]

    def fill[T](self, value: T, root: Path) -> T:
        """Подставить пути вместо `<project>`, `<main>`, `<issue>`, `<outside>` и `<requests>`."""
        paths = {
            "<project>": root,
            "<main>": self.main,
            "<issue>": self.checkouts[ISSUE],
            "<outside>": self.base,
            "<requests>": rule_module("approvals").directory(os.environ),
        }
        return _fill(value, {name: path.as_posix() for name, path in paths.items()})


def _fill[T](value: T, names: Mapping[str, str]) -> T:
    filled: object = value
    if isinstance(value, str):
        for name, path in names.items():
            filled = str(filled).replace(name, path)
    elif isinstance(value, tuple) and hasattr(value, "_fields"):
        filled = type(value)(*(_fill(item, names) for item in value))
    elif isinstance(value, dict):
        filled = {key: _fill(item, names) for key, item in value.items()}
    elif isinstance(value, list):
        filled = [_fill(item, names) for item in value]
    return filled  # type: ignore[return-value]


FILES = {
    ".harness/project.json": config(),
    ".claude/hooks/guard.sh": "#!/bin/bash\n",
    ".claude/settings.local.json": "{}\n",
    ".codex/hooks.json": '{"hooks": {}}\n',
    ".env.example": "API_KEY=\n",
    "app.py": "x\n",
    "docs/note.md": "old\n",
    "notes/clean.md": "fix: support Claude, Codex, GPT-5 and Gemini\n",
    "notes/signed.md": "fix: parser\n\nCo-Authored-By: Claude <noreply@example.invalid>\n",
    "broken/.harness/project.json": "{broken",
    "tests/test_app.py": "",
}


# Файлы с секретами, которых нет в Git.
SECRETS = {
    ".env": "PORT=3000\nDB_PASSWORD=not-a-real-password\nAPI_KEY=not-a-real-key-1\n",
    "id_ed25519": "not a real key\n",
}


def make_project(root: Path, files: Mapping[str, str] = FILES) -> Path:
    """Проект на ветке `master` с одним коммитом."""
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", MAIN)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "-m", "init")
    return root


def make_site(base: Path) -> Site:
    """Проект с `origin` и worktree задач внутри основного checkout, как их создаёт координатор."""
    main = make_project(base / "project")
    git(main, "tag", "v2.2.3")
    git(main, "init", "-q", "--bare", str(base / "origin.git"))
    git(main, "remote", "add", "origin", str(base / "origin.git"))
    for branch in ("integration/existing", RELEASE):
        git(main, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    checkouts = {MAIN: main}
    for branch in (ISSUE, RELEASE, NEW_RELEASE, GRILL, LEAK):
        path = main / ".harness/.sandboxes/worktrees" / branch.replace("/", "-")
        # Ветка до переключения защищённая: на неё возвращает `git checkout -`.
        start = f"integration/before-{len(checkouts)}"
        git(main, "worktree", "add", "-q", "-b", start, str(path))
        git(path, "checkout", "-q", "-b", branch)
        checkouts[branch] = path
    for name, text in SECRETS.items():
        (checkouts[ISSUE] / name).write_text(text, encoding="utf-8")
    grill = checkouts[GRILL]
    (grill / "CONTEXT.md").write_text("# docs\n", encoding="utf-8")
    git(grill, "add", "CONTEXT.md")
    (checkouts[LEAK] / "app.py").write_text(f"KEY = '{TOKEN}'\n", encoding="utf-8")
    git(checkouts[LEAK], "add", "app.py")
    return Site(base, main, checkouts)
