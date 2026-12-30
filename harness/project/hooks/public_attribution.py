#!/usr/bin/env python3
"""Публичные Git-метаданные описывают только изменение проекта: правило `block-public-attribution`.

Имена runtime и моделей и соавторы-люди разрешены везде. Запрещены подпись ассистента в
`Co-Authored-By`, отметки «generated/written by <ассистент>», пометка AI-generated и ссылка на сессию
ассистента. Проверяются сообщение коммита, заголовок и тело PR/MR, issue и комментария, а при push и
создании PR — ещё и сообщения неотправленных коммитов.

Флаг с файлом проверяется по содержимому файла: путь должен быть literal, а файл записан до команды.
Короткий флаг читается так, как его понимает CLI этой команды: у `gh` `-d` — это `--draft`, у `glab`
`-b` — `--target-branch`.

Тело heredoc — данные stdin, а не слова оболочки: до поиска команд публикации оно вырезается, поэтому
скрипт, который лишь упоминает `git commit`, ничего не публикует. Тело проверяется только через
аргумент, в котором стоит его оператор: `-m "$(cat <<'EOF' …)"`.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from typing import (
    TYPE_CHECKING,
    Dict,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import program
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    from guard_rules import Finding
    from shell_parser import program  # sibling in the installed hooks directory

FORBIDDEN = re.compile(
    r"(?<![a-z0-9])co-authored[- ]by\s*:\s*(?:claude(?:\s+code)?|openai|chatgpt|copilot|gemini|codex"
    r"|gpt(?:[-_ ]?[0-9][a-z0-9._-]*)?)(?=\s*(?:<|_?(?:\r?\n|$)))"
    r"|(?<![a-z0-9])(generated|written|created|authored|produced)\s+(with|by|using|via)\s+"
    r"\[?(claude|chatgpt|openai|copilot|gemini|codex|gpt[-_ ]?[0-9]|ai(?![a-z0-9]))"
    r"|(?<![a-z0-9])ai[-_ ]?generated(?![a-z0-9])"
    r"|(?<![a-z0-9.-])(claude\.ai|chatgpt\.com|chat\.openai\.com)/",
    re.IGNORECASE,
)
# После имени программы может стоять расширение Windows и закрывающая кавычка её пути.
_END = r"(?:\.exe)?['\"]?\s+"
PR_COMMAND = (
    rf"(?:gh{_END}pr|glab{_END}mr)\s+(?:create|new|edit|update)"
    rf"|glab{_END}api\b[^\n]*/merge_requests(?![/\w-])"
)
# Команды, которые публикуют текст или коммиты; вторая — те, что отправляют коммиты.
PUBLISHES = re.compile(
    rf"git{_END}(?:commit|push)"
    rf"|(?:gh|glab){_END}(?:issue|pr|mr)\s+(?:create|new|edit|update|comment|note)"
    rf"|glab{_END}api|{PR_COMMAND}",
    re.IGNORECASE,
)
SENDS_COMMITS = re.compile(rf"git{_END}push|{PR_COMMAND}", re.IGNORECASE)
GIT_TIMEOUT_SECONDS = 20

NOT_CHECKED = "Невозможно проверить публичные Git-метаданные: "
METADATA = (
    "Публичные Git-метаданные должны содержать только сведения об изменении проекта: подписи "
    "автоматических агентов и session URL запрещены; имена runtime и соавторы-разработчики разрешены."
)
TRACKER = (
    "Публичный текст трекера не должен содержать автоматическую атрибуцию: подпись ассистента в "
    "Co-Authored-By, отметку generated/written by, пометку AI-generated и ссылки на сессии ассистента."
)
UNPUSHED = (
    "Публикация заблокирована: непереданный commit message содержит запрещённую автоматическую "
    "атрибуцию или ссылку на сессию."
)


class Flags(NamedTuple):
    """Флаги команды, которые несут текст: короткие и длинные; значение — вид текста.

    `text` — сам текст, `file` — путь к нему, `field` и `raw` — поле `glab api`. `ends` — короткие
    флаги со слитным значением (`-S<ключ>`): других флагов в этом слове нет."""

    shorts: Dict[str, str]
    longs: Dict[str, str]
    ends: str = ""


GIT_COMMIT = Flags(
    {"m": "text", "F": "file"},
    {"--message": "text", "--trailer": "text", "--file": "file"},
    "CScut",
)
GH = Flags(
    {"t": "text", "b": "text", "F": "file"},
    {"--title": "text", "--body": "text", "--body-file": "file"},
)
GLAB = Flags(
    {"t": "text", "d": "text"},
    {"--title": "text", "--description": "text", "--description-file": "file"},
)
NOTE = Flags({"m": "text"}, {"--message": "text"})
API = Flags({"F": "field", "f": "raw"}, {"--field": "field", "--raw-field": "raw"})
PUBLICATIONS: Tuple[Tuple[str, str, Flags], ...] = (
    ("git commit", METADATA, GIT_COMMIT),
    ("gh pr create|new|edit", METADATA, GH),
    ("glab mr create|new|edit|update", METADATA, GLAB),
    ("gh issue create|new|edit|comment", TRACKER, GH),
    ("gh pr comment", TRACKER, GH),
    ("glab issue create|new|update", TRACKER, GLAB),
    ("glab issue note", TRACKER, NOTE),
    ("glab mr note", TRACKER, NOTE),
    ("glab api", TRACKER, API),
)

QUOTE = "'"
METACHARACTERS = " \t\n|&;()<>"
# Метка на месте оператора heredoc: номер его тела.
MARKER = re.compile("\0([0-9]+)\0")


class Refusal(Exception):
    """Причина отказа; `reason` — проанализированный режим отказа или пусто."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


def _read_word(text: str, index: int) -> Tuple[str, int]:
    word = []
    while index < len(text) and text[index] not in METACHARACTERS:
        char = text[index]
        if char in (QUOTE, '"'):
            end = text.find(char, index + 1)
            if end < 0:
                return "", index
            word.append(text[index + 1 : end])
            index = end + 1
        elif char == "\\":
            word.append(text[index + 1 : index + 2])
            index += 2
        else:
            word.append(char)
            index += 1
    return "".join(word), index


def _read_body(
    text: str, index: int, delimiter: str, strip_tabs: bool
) -> Tuple[str, int]:
    lines = []
    while index < len(text):
        end = text.find("\n", index)
        end = len(text) if end < 0 else end
        line = text[index:end]
        index = end + 1
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            break
        lines.append(line)
    return "\n".join(lines), index


def cut_heredocs(text: str) -> Tuple[str, List[str]]:
    """Текст оболочки с метками вместо операторов heredoc и сами тела."""
    shell: List[str] = []
    bodies: List[str] = []
    pending: List[Tuple[str, bool]] = []
    stack: List[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        top = stack[-1] if stack else ""
        step = 1
        if top == QUOTE:
            if char == QUOTE:
                stack.pop()
        elif char == "\\":
            step = 2
        elif top == "((":
            if text.startswith("))", index):
                stack.pop()
                step = 2
        elif text.startswith("$((", index):
            stack.append("((")
            step = 3
        elif text.startswith("$(", index):
            stack.append("(")
            step = 2
        elif char == "`":
            if top == "`":
                stack.pop()
            else:
                stack.append(char)
        elif top == '"':
            if char == '"':
                stack.pop()
        elif char in (QUOTE, '"'):
            stack.append(char)
        elif char == "#" and (index == 0 or text[index - 1] in " \t\n;&|()"):
            end = text.find("\n", index)
            step = (len(text) if end < 0 else end) - index
        elif text.startswith("((", index):
            stack.append("((")
            step = 2
        elif char == "(":
            stack.append(char)
        elif char == ")" and top == "(":
            stack.pop()
        elif text.startswith("<<<", index):
            step = 3
        elif text.startswith("<<", index):
            start = index + 2
            strip_tabs = text.startswith("-", start)
            start += strip_tabs
            while text[start : start + 1] in (" ", "\t"):
                start += 1
            delimiter, end = _read_word(text, start)
            if delimiter:
                shell.append(f"\0{len(bodies) + len(pending)}\0")
                pending.append((delimiter, strip_tabs))
                index = end
                continue
            step = 2
        elif char == "\n" and pending:
            shell.append(char)
            index += 1
            for delimiter, strip_tabs in pending:
                body, index = _read_body(text, index, delimiter, strip_tabs)
                bodies.append(body)
            pending = []
            continue
        shell.append(text[index : index + step])
        index += step
    bodies.extend("" for _ in pending)
    return "".join(shell), bodies


def _words(shell: str) -> List[str]:
    lexer = shlex.shlex(shell, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    try:
        return list(lexer)
    except ValueError:
        raise Refusal(NOT_CHECKED + "команда содержит незакрытую кавычку.") from None


def flag_values(args: Sequence[str], flags: Flags) -> List[Tuple[str, str]]:
    """Пары (вид, значение) всех флагов с текстом, в любом прочтении, которое возможно у CLI.

    Короткий флаг вне таблицы считается логическим, а значение флага читается ещё раз как флаг,
    поэтому флаг со значением, которого нет в таблице, не прячет следующий за ним флаг с текстом.
    """
    found: List[Tuple[str, str]] = []
    taken = False
    for index, token in enumerate(args):
        kind = value = None
        if token.startswith("--"):
            name, equals, rest = token.partition("=")
            kind = flags.longs.get(name)
            value = rest if equals else None
        elif token.startswith("-"):
            for offset, flag in enumerate(token[1:], 2):
                kind = flags.shorts.get(flag)
                if flag in flags.ends:
                    break
                if kind:
                    rest = token[offset:]
                    value = (rest[1:] if rest.startswith("=") else rest) or None
                    break
        consumed, taken = taken, False
        if kind is None:
            continue
        if value is None:
            if index + 1 == len(args):
                if consumed:
                    continue
                raise Refusal(NOT_CHECKED + "у параметра сообщения нет значения.")
            value, taken = args[index + 1], True
        found.append((kind, value))
    return found


def _file_text(path: str, cwd: str) -> str:
    if path == "-":
        raise Refusal(
            NOT_CHECKED
            + "текст из stdin не проверяется, передай literal-путь к файлу.",
            "public-metadata-file-unreadable",
        )
    full = os.path.join(cwd, path)
    if not os.path.isfile(full):
        raise Refusal(
            f"{NOT_CHECKED}файл сообщения {path} не найден на момент проверки — путь должен быть "
            "literal, а файл записан до этой команды.",
            "public-metadata-file-unreadable",
        )
    try:
        with open(full, encoding="utf-8") as source:
            return source.read()
    except (OSError, UnicodeError):
        raise Refusal("Невозможно прочитать файл публичных Git-метаданных.") from None


def _published(kind: str, value: str, bodies: Sequence[str], cwd: str) -> str:
    """Текст, который опубликует флаг."""
    if kind in ("field", "raw"):
        field, _, value = value.partition("=")
        if field not in ("body", "description", "title"):
            return ""
        from_file = kind == "field" and value.startswith("@")
        kind, value = ("file", value[1:]) if from_file else ("text", value)
    if kind == "file":
        return _file_text(value, cwd)
    return MARKER.sub(lambda match: bodies[int(match.group(1))], value)


def _texts(command: str, cwd: str) -> Iterator[Tuple[str, str]]:
    """Тексты, которые опубликует команда: (что о них сказать при отказе, текст)."""
    shell, bodies = cut_heredocs(command)
    if not PUBLISHES.search(shell):
        return
    words = _words(shell)
    programs = [program(word) for word in words]
    for spec, message, flags in PUBLICATIONS:
        *start, verbs = spec.split()
        for verb in verbs.split("|"):
            key = [*start, verb]
            for index, name in enumerate(programs):
                if [name, *words[index + 1 : index + len(key)]] != key:
                    continue
                for kind, value in flag_values(words[index + len(key) :], flags):
                    yield message, _published(kind, value, bodies, cwd)


def published(command: str, cwd: str) -> List[str]:
    """Тексты, которые опубликует команда; нечитаемый останавливает само правило атрибуции."""
    found = []
    try:
        for _, text in _texts(command, cwd):
            found.append(text)
    except Refusal:
        pass
    return found


def _unpushed_messages(project: str) -> str:
    """Сообщения коммитов, которых ещё нет ни на одном remote."""
    query = ["log", "--format=%B", "--no-merges", "HEAD", "--not", "--remotes"]
    done = subprocess.run(
        ["git", "-C", project, *query],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=False,
    )
    return done.stdout.decode("utf-8", "replace")


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: в публикуемом тексте нет автоматической атрибуции."""
    command = event.field("command")
    if not PUBLISHES.search(command):
        return None
    try:
        for message, text in _texts(command, event.text("cwd")):
            if FORBIDDEN.search(text):
                raise Refusal(message, "public-attribution")
        sends = SENDS_COMMITS.search(cut_heredocs(command)[0])
        if sends and FORBIDDEN.search(_unpushed_messages(event.project)):
            raise Refusal(UNPUSHED, "public-attribution")
    except Refusal as refusal:
        return Finding(refusal.message, refusal.reason)
    return None
