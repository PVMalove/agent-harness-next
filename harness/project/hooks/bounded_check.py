#!/usr/bin/env python3
"""Полный прогон проверок с неограниченным выводом: правило `require-bounded-check`.

Такой прогон — команда из `qa_gate_commands` проекта или полный pytest/unittest — раздувает историю
сессии. Обёртка `.harness/skills/qa-gate/scripts/test_summary.py` сокращает его вывод. Разрешены:

- прогон, вывод которого ограничивает сама команда: `| tail`, `| head`, `| grep`, `| wc`,
  `| sed -n '1,20p'`, stdout в файл; фильтр может стоять и после скобок или цикла с прогоном;
- точечный прогон: pytest с файлами тестов (`*.py`) или node-id (`::`) и без каталогов, полный
  dotted-путь теста unittest, `--version`/`--help`, перечень тестов `--co`.

Команду читает общий разбор оболочки: текст в аргументах, комментарии и тело обычного heredoc не
считаются командой, подстановки и вложенные оболочки — считаются. Без `.harness/project.json` правило
не работает: проект не под управлением harness.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, List, Mapping, Optional, Sequence

if TYPE_CHECKING:
    from harness.project.hooks import project_config
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import (
        Simple,
        only_shows,
        parse,
        positions,
        program,
    )
else:
    import project_config  # sibling in the installed hooks directory (sys.path[0])
    from guard_rules import Finding
    from shell_parser import Simple, only_shows, parse, positions, program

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
# А `sed` и `awk` ограничивают вывод только с таким выражением: `sed -n '1,20p'`, `awk 'NR<20'`.
CHOOSES = {
    **dict.fromkeys(
        ("sed", "gsed"), re.compile(r"-[A-Za-z]*n[A-Za-z]*|--quiet|--silent|\d+q")
    ),
    **dict.fromkeys(
        ("awk", "gawk", "mawk", "nawk"), re.compile(r"(?s).*\bNR\b.*|\s*!?/.*")
    ),
}
STDOUT_FILE = re.compile(r"1?>[>|]?|&>>?")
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
INFORMATION = frozenset({"--co", "--collect-only", "--help", "--version", "-V", "-h"})
REMEDY = (
    "Заблокировано: полносьютный тестовый/quality-gate прогон без bounded-враппера раздувает "
    "историю dispatch-сессии. Оберни вызов:\n"
    "  python .harness/skills/qa-gate/scripts/test_summary.py -- bash -lc '<исходная команда>'\n"
    "(PowerShell-эквивалент — .harness/skills/qa-gate/SKILL.md). Не блокируются: вывод, который "
    "ограничивает сама команда ('| tail -20', '> файл'), и точечный прогон — pytest с файлами "
    "тестов или node-id '::' без каталогов, полный dotted-путь unittest."
)


def _limits(argv: Sequence[str]) -> bool:
    """Оставит ли программа от своего ввода ограниченную часть."""
    name, args = program(argv[0]), argv[1:]
    if name in CHOOSES:
        return any(map(CHOOSES[name].fullmatch, args))
    every = UNLIMITED["tail" if name == "tail" else "grep"]
    return name in LIMITERS and not any(map(every.fullmatch, args))


def _to_file(found: Simple) -> bool:
    return any(
        STDOUT_FILE.fullmatch(sign)
        and (target == "/dev/null" or not target.startswith("/dev/"))
        for sign, target in found.redirects
    )


def _bounded(found: Simple, commands: Sequence[Simple]) -> bool:
    """Ограничен ли вывод команды: дальше в её конвейере или в конвейере скобок вокруг неё стоит
    фильтр либо stdout идёт в файл."""
    for pipeline, stage in ((found.pipeline, found.stage), *found.within):
        for other in commands:
            if other.pipeline != pipeline:
                continue
            if other.stage == stage and _to_file(other):
                return True
            if other.stage > stage and other.argv and _limits(other.argv):
                return True
    return False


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


def _gates(config: Mapping[str, object]) -> List[str]:
    """Команды `qa_gate_commands` проекта."""
    gates = config.get("qa_gate_commands")
    return (
        [gate for gate in gates if isinstance(gate, str)]
        if isinstance(gates, list)
        else []
    )


def _starts_with(argv: Sequence[str], gate: Sequence[str]) -> bool:
    """Начинается ли команда со слов QA-команды; свои опции между ними не мешают: `make -j4 test`."""
    words = iter(argv)
    for expected in gate:
        word = next(words, None)
        while word is not None and word != expected and word.startswith("-"):
            word = next(words, None)
        if word != expected:
            return False
    return True


def _runs_gate(gate: str, runnable: Sequence[Sequence[str]]) -> bool:
    """Запускает ли команда каждую часть QA-команды."""
    parts = [[program(argv[0]), *argv[1:]] for argv in parse(gate).commands]
    return bool(parts) and all(
        any(_starts_with(argv, part) for argv in runnable) for part in parts
    )


def unbounded_run(command: str, cwd: str, gates: Sequence[str]) -> bool:
    """Запускает ли команда полный прогон, вывод которого ничем не ограничен."""
    if WRAPPER in command:
        return False
    commands = parse(command).simple
    runnable = [
        [program(found.argv[start]), *found.argv[start + 1 :]]
        for found in commands
        if found.argv and not _bounded(found, commands)
        for start in positions(found.argv)
        if not only_shows(program(found.argv[start]), found.argv[start + 1 :])
    ]
    return any(_runs_gate(gate, runnable) for gate in gates) or any(
        _full_suite(argv, cwd) for argv in runnable
    )


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: полный прогон идёт через обёртку с ограниченным выводом."""
    try:
        config = project_config.read(Path(event.project))
    except ValueError:
        config = {}  # Команды проекта неизвестны, но полный pytest и unittest видны и без них.
    if config is None:
        return None
    try:
        found = unbounded_run(event.field("command"), event.text("cwd"), _gates(config))
    except Exception as exc:  # сбой разбора назван своей причиной: её чинит человек
        return Finding(
            "Невозможно проверить ограниченный прогон: ошибка Python или общего shell-парсера "
            f"shell_parser.py: {type(exc).__name__}: {exc}",
            "hook-check-crashed",
        )
    return Finding(REMEDY, "unbounded-check") if found else None
