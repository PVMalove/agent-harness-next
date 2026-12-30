#!/usr/bin/env python3
"""Команда PowerShell в записи Bash: правила разбирают один язык.

У PowerShell другие кавычки, экранирование обратным апострофом, here-string, блоки `{ … }` и
присваивания, а `\\` разделяет каталоги в пути. Программы, их аргументы и разделители команд совпадают,
поэтому перевод меняет только запись. Выполнять переведённую команду нельзя: выражения PowerShell
остаются в ней текстом.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
import shlex
import sys
from typing import List, Tuple

# .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
sys.dont_write_bytecode = True

# Типографские кавычки PowerShell принимает как обычные.
QUOTES = str.maketrans("‘’‚‛“”„", "''''\"\"\"")
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "", "a": "", "b": "", "f": "", "v": ""}
HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n(.*?)\r?\n\1@", re.S)
VARIABLE = re.compile(
    r"\$(?:env:)?(?:([A-Za-z_]\w*)|\{(?:env:)?([A-Za-z_]\w*)\})", re.I
)
# Присваивание в начале команды. Значение-строка остаётся присваиванием, остальное — команда.
ASSIGNMENT = re.compile(r"\$(?:env:)?([A-Za-z_]\w*)[ \t]*=[ \t]*(?=(['\"]?))", re.I)
COMMAND_START = "\n;|&({"


def to_posix(command: str) -> str:
    """Та же команда в записи Bash."""
    return _translate(command.translate(QUOTES), 0, "")[0]


def _translate(text: str, index: int, closing: str) -> Tuple[str, int]:
    """Перевод от `index` до скобки `closing` этого уровня и индекс за ней."""
    out: List[str] = []
    depth = 0
    while index < len(text):
        char = text[index]
        before = "".join(out[-1:])[-1:]
        fresh = not before or before in " \t" + COMMAND_START
        if closing and char == closing and not depth:
            return "".join(out), index + 1
        if text.startswith("<#", index):
            end = text.find("#>", index)
            index = len(text) if end < 0 else end + 2
        elif char == "#" and fresh:
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
        elif char == "@" and (here := HERE_STRING.match(text, index)):
            body = here.group(2)
            value = shlex.quote(body) if here.group(1) == "'" else _expanded(body)
            out.append(_printer(out) + value)
            index = here.end()
        elif char == "'":
            value, index = _single(text, index + 1)
            out.append(_printer(out) + shlex.quote(value))
        elif char == '"':
            value, index = _double(text, index + 1)
            out.append(_printer(out) + value)
        elif char == "`":
            # Обратный апостроф в конце строки продолжает команду.
            if text[index + 1 : index + 3] == "\r\n":
                index += 3
            else:
                following = text[index + 1 : index + 2]
                out.append(shlex.quote(following) if following.strip() else " ")
                index += 2
        elif (
            char == "$"
            and _at_command(out)
            and (found := ASSIGNMENT.match(text, index))
        ):
            if found.group(2):
                out.append(f"{found.group(1)}=")
            index = found.end()
        elif char == "$" and (found := VARIABLE.match(text, index)):
            out.append(f"${found.group(1) or found.group(2)}")
            index = found.end()
        elif char in "{}" or text.startswith("@{", index):
            # Блок и таблица: внутри них свои команды.
            out.append(" ; ")
            index += 2 if char == "@" else 1
        elif char == "@" and text.startswith("@(", index):
            index += 1
        elif char == "\\":
            out.append("/")
            index += 1
        else:
            depth += (char == "(") - (char == ")") if closing == ")" else 0
            out.append(char)
            index += 1
    return "".join(out), index


def _at_command(out: List[str]) -> str:
    """Разделитель, после которого здесь начинается команда; "" — это её середина."""
    written = "".join(out[-3:]).rstrip(" \t\r")
    return "\n" if not written else written[-1] if written[-1] in COMMAND_START else ""


def _printer(out: List[str]) -> str:
    """Строка вместо команды идёт в конвейер, как у `echo`; `& '…'` — путь программы."""
    return "echo " if _at_command(out) not in ("", "&") else ""


def _single(text: str, index: int) -> Tuple[str, int]:
    """Строка в одинарных кавычках и индекс за ней; `''` внутри — кавычка."""
    value: List[str] = []
    while index < len(text):
        if text[index] == "'":
            if text[index + 1 : index + 2] != "'":
                return "".join(value), index + 1
            index += 1
        value.append(text[index])
        index += 1
    return "".join(value), index


def _double(text: str, index: int) -> Tuple[str, int]:
    """Строка в двойных кавычках в записи Bash и индекс за ней."""
    start = index
    while index < len(text):
        if text[index] == "`":
            index += 2
        elif text.startswith("$(", index):
            index = _translate(text, index + 2, ")")[1]
        elif text[index] == '"':
            if text[index + 1 : index + 2] != '"':
                return _expanded(text[start:index].replace('""', '`"')), index + 1
            index += 2
        else:
            index += 1
    return _expanded(text[start:]), index


def _expanded(body: str) -> str:
    """Текст с подстановками PowerShell как строка Bash в двойных кавычках."""
    out: List[str] = []
    index = 0
    while index < len(body):
        char = body[index]
        if char == "`" and index + 1 < len(body):
            following = body[index + 1]
            out.append(_literal(ESCAPES.get(following, following)))
            index += 2
        elif body.startswith("$(", index):
            inner, index = _translate(body, index + 2, ")")
            out.append(f"$({inner})")
        elif char == "$" and (found := VARIABLE.match(body, index)):
            out.append(f"${{{found.group(1) or found.group(2)}}}")
            index = found.end()
        else:
            out.append(_literal(char))
            index += 1
    return '"' + "".join(out) + '"'


def _literal(text: str) -> str:
    return re.sub(r'([\\"`$])', r"\\\1", text)
