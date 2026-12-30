#!/usr/bin/env python3
"""Полный прогон проверок с неограниченным выводом: правило `require-bounded-check`.

Такой прогон — команда из `qa_gate_commands` проекта или полный pytest/unittest — раздувает историю
сессии. Обёртка `.harness/skills/qa-gate/scripts/test_summary.py` сокращает его вывод. Разрешены:

- прогон, вывод которого ограничивает сама команда: `| tail`, `| head`, `| grep`, `| wc`, stdout в файл;
- точечный прогон: pytest с файлами тестов (`*.py`) или node-id (`::`) и без каталогов, полный
  dotted-путь теста unittest, `--version`/`--help`.

Команду читает общий разбор оболочки: текст в аргументах, комментарии и тело обычного heredoc не
считаются командой, подстановки и вложенные оболочки — считаются. Без `.harness/project.json` правило
не работает: проект не под управлением harness.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Iterator, List, Optional, Sequence

if TYPE_CHECKING:
    from harness.project.hooks import pr_commands
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])
    from guard_rules import Finding

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")

WRAPPER = "test_summary.py"
PYTHON = re.compile(r"python[0-9.]*")
UNITTEST_TEST = re.compile(
    r"unittest\s+[A-Za-z0-9_.]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+"
)
# Программы, которые оставляют от своего ввода ограниченную часть.
LIMITERS = frozenset(
    {"egrep", "fgrep", "grep", "head", "rg", "tail", "wc"}
    # Они же в PowerShell; `Out-File` и `Set-Content` пишут вывод в файл.
    | {
        "measure-object",
        "out-file",
        "out-null",
        "select",
        "select-object",
        "select-string",
    }
    | {"set-content"}
)
# С этими аргументами проходит каждая строка: `tail -n +1`, `grep -v`.
UNLIMITED = {
    "tail": re.compile(r"(?:-[nc]|--(?:lines|bytes)=)?\+.*"),
    "grep": re.compile(r"-[A-Za-z]*v[A-Za-z]*|--invert-match"),
}
STDOUT_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>"})
# Опции pytest, значение которых — следующее слово: оно может выглядеть как путь теста.
VALUE_OPTIONS = frozenset(
    {
        "--basetemp",
        "--config-file",
        "--confcutdir",
        "--cov",
        "--cov-config",
        "--cov-report",
        "--deselect",
        "--ignore",
        "--ignore-glob",
        "--junitxml",
        "--rootdir",
        "-W",
        "-c",
        "-k",
        "-m",
        "-o",
        "-p",
    }
)
# Программы и подкоманды, которые получают имя программы как текст и не запускают её.
NAMING = frozenset(
    {
        ("command", "-V"),
        ("command", "-v"),
        ("pgrep",),
        ("pip",),
        ("pip3",),
        ("pkill",),
        ("poetry", "add"),
        ("type",),
        ("uv", "add"),
        ("uv", "pip"),
        ("uv", "remove"),
        ("whereis",),
        ("which",),
    }
)
INFORMATION = frozenset({"--help", "--version", "-V", "-h"})
REMEDY = (
    "Заблокировано: полносьютный тестовый/quality-gate прогон без bounded-враппера раздувает "
    "историю dispatch-сессии. Оберни вызов:\n"
    "  python .harness/skills/qa-gate/scripts/test_summary.py -- bash -lc '<исходная команда>'\n"
    "(PowerShell-эквивалент — .harness/skills/qa-gate/SKILL.md). Не блокируются: вывод, который "
    "ограничивает сама команда ('| tail -20', '> файл'), и точечный прогон — pytest с файлами "
    "тестов или node-id '::' без каталогов, полный dotted-путь unittest."
)


def _limits(argv: Sequence[str]) -> bool:
    name = pr_commands.program(argv[0])
    every = UNLIMITED["tail" if name == "tail" else "grep"]
    return name in LIMITERS and not any(map(every.fullmatch, argv[1:]))


def _bounded(steps: Sequence[pr_commands.Step], index: int) -> bool:
    """Сама ли команда ограничивает вывод шага: дальше стоит фильтр или stdout идёт в файл."""
    if not steps[index].argv:
        return True
    for position in range(index, len(steps)):
        step = steps[position]
        if position > index:
            if step.link.strip() not in ("|", "|&"):
                return False
            if step.argv and _limits(step.argv):
                return True
        if any(
            operator in STDOUT_REDIRECTS
            and descriptor in ("", "1")
            and (target == "/dev/null" or not target.startswith("/dev/"))
            for operator, target, descriptor in step.redirects
        ):
            return True
    return False


def _unbounded(command: str, depth: int = 0) -> str:
    """Команда без шагов, вывод которых она ограничивает сама."""
    steps = (
        pr_commands.variable_steps(command) if depth < pr_commands.MAX_DEPTH else None
    )
    # A shell that reads its commands from stdin runs a heredoc body, which the steps do not hold.
    if steps is None or pr_commands.parse(command).stdin_shells:
        return command
    texts = []
    for index, step in enumerate(steps):
        if not _bounded(steps, index):
            texts.append(shlex.join(step.argv))
        texts += [_unbounded(body, depth + 1) for body in step.substitutions]
    return "\n".join(texts)


def _programs(argv: Sequence[str]) -> Iterator[List[str]]:
    """argv запускаемых программ, в том числе через обёртки, но не слова текстовых аргументов."""
    for start in pr_commands.positions(list(argv)):
        part = [pr_commands.program(argv[start]), *argv[start + 1 :]]
        yield part
        if (
            part[0] in pr_commands.PRINTERS
            or tuple(part[:2]) in pr_commands.TEXT_COMMANDS
            or tuple(part[:3]) in pr_commands.TEXT_COMMANDS
            or tuple(part[:1]) in NAMING
            or tuple(part[:2]) in NAMING
            or (PYTHON.fullmatch(part[0]) and part[1:3] == ["-m", "pip"])
        ):
            break


def _point_run(args: Sequence[str], cwd: str) -> bool:
    """Получает ли pytest только файлы тестов и node-id или печатает справку вместо прогона."""
    if INFORMATION & set(args):
        return True
    targets = [
        arg
        for before, arg in zip(["", *args], args)
        if before not in VALUE_OPTIONS and not arg.startswith("-")
    ]
    return any(arg.endswith(".py") or "::" in arg for arg in targets) and not any(
        os.path.isdir(os.path.join(cwd, arg)) for arg in targets
    )


def _full_suite(argv: Sequence[str], cwd: str) -> bool:
    """Полный ли это прогон pytest или unittest."""
    module = list(argv[1:3]) if PYTHON.fullmatch(argv[0]) else []
    if argv[0] == "pytest":
        return not _point_run(argv[1:], cwd)
    if module == ["-m", "pytest"]:
        return not _point_run(argv[3:], cwd)
    return module == ["-m", "unittest"] and not UNITTEST_TEST.search(" ".join(argv))


def _gates(config: Path) -> List[str]:
    """Команды `qa_gate_commands` проекта."""
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    gates = data.get("qa_gate_commands") if isinstance(data, dict) else None
    return (
        [gate for gate in gates if isinstance(gate, str)]
        if isinstance(gates, list)
        else []
    )


def _runs_gate(gate: str, runnable: Sequence[Sequence[str]]) -> bool:
    """Запускает ли команда каждую часть QA-команды."""
    parts = [
        [pr_commands.program(argv[0]), *argv[1:]]
        for argv in pr_commands.parse(gate).commands
    ]
    return bool(parts) and all(
        any(list(argv[: len(part)]) == part for argv in runnable) for part in parts
    )


def unbounded_run(command: str, cwd: str, config: Path) -> bool:
    """Запускает ли команда полный прогон, вывод которого ничем не ограничен."""
    if WRAPPER in command:
        return False
    commands = pr_commands.parse(_unbounded(command)).commands
    runnable = [part for argv in commands for part in _programs(argv)]
    return any(_runs_gate(gate, runnable) for gate in _gates(config)) or any(
        _full_suite(argv, cwd) for argv in runnable
    )


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: полный прогон идёт через обёртку с ограниченным выводом."""
    config = Path(event.project) / ".harness" / "project.json"
    if not config.is_file():
        return None
    try:
        found = unbounded_run(event.field("command"), event.text("cwd"), config)
    except Exception as exc:  # сбой разбора назван своей причиной: её чинит человек
        return Finding(
            "Невозможно проверить ограниченный прогон: ошибка Python или общего shell-парсера "
            f"pr_commands.py: {type(exc).__name__}: {exc}",
            "hook-check-crashed",
        )
    return Finding(REMEDY, "unbounded-check") if found else None
