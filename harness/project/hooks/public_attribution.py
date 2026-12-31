#!/usr/bin/env python3
"""Публичные Git-метаданные описывают только изменение проекта: правило `block-public-attribution`.

Имена runtime и моделей и соавторы-люди разрешены везде. Запрещены подпись ассистента в
`Co-Authored-By`, отметки «generated/written by <ассистент>», пометка AI-generated и ссылка на сессию
ассистента. Проверяются сообщение коммита, заголовок и тело PR/MR, issue и комментария, а при push и
создании PR — ещё и сообщения неотправленных коммитов.

Флаг с файлом проверяется по содержимому файла: путь должен быть literal, а файл записан до команды.
Короткий флаг читается так, как его понимает CLI этой команды: у `gh` `-d` — это `--draft`, у `glab`
`-b` — `--target-branch`.

Команды публикации находит общий разбор оболочки, поэтому скрипт, который лишь упоминает `git commit`,
ничего не публикует. Тело heredoc проверяется только через аргумент, в котором стоит его оператор:
`-m "$(cat <<'EOF' …)"`. Путь файла считается от каталога, в котором работает команда (`cd`, `git -C`).
"""

from __future__ import annotations

import os
import re
import subprocess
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
    from harness.project.hooks.git_calls import read
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.pr_commands import CREATES, forge_call, reads_only
    from harness.project.hooks.shell_parser import Simple, parse, positions, program
    from harness.project.hooks.shell_paths import Paths, Unknown
else:
    from git_calls import read  # sibling in the installed hooks directory
    from guard_rules import Finding
    from pr_commands import CREATES, forge_call, reads_only
    from shell_parser import Simple, parse, positions, program
    from shell_paths import Paths, Unknown

FORBIDDEN = re.compile(
    r"(?<![a-z0-9])co-authored[- ]by\s*:\s*(?:claude(?:\s+code)?|openai|chatgpt|copilot|gemini|codex"
    r"|gpt(?:[-_ ]?[0-9][a-z0-9._-]*)?)(?=\s*(?:<|_?(?:\r?\n|$)))"
    r"|(?<![a-z0-9])(generated|written|created|authored|produced)\s+(with|by|using|via)\s+"
    r"\[?(claude|chatgpt|openai|copilot|gemini|codex|gpt[-_ ]?[0-9]|ai(?![a-z0-9]))"
    r"|(?<![a-z0-9])ai[-_ ]?generated(?![a-z0-9])"
    r"|(?<![a-z0-9.-])(claude\.ai|chatgpt\.com|chat\.openai\.com)/",
    re.IGNORECASE,
)
# Без этих слов команда ничего не публикует: разбирать её незачем.
PUBLISHES = re.compile(r"\b(?:git|gh|glab)\b", re.I)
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
UNREAD = (
    "Публикация остановлена: git не показал сообщения коммитов, которых нет на remote."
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


GIT_MESSAGE = Flags(
    {"m": "text", "F": "file"},
    {"--message": "text", "--trailer": "text", "--file": "file"},
    "CScut",
)
GH = Flags(
    {"t": "text", "b": "text", "F": "file", "c": "text"},
    {
        "--title": "text",
        "--body": "text",
        "--body-file": "file",
        "--comment": "text",
    },
)
GH_REVIEW = Flags({"b": "text", "F": "file"}, {"--body": "text", "--body-file": "file"})
GH_RELEASE = Flags(
    {"t": "text", "n": "text", "F": "file"},
    {"--title": "text", "--notes": "text", "--notes-file": "file"},
)
GLAB = Flags(
    {"t": "text", "d": "text"},
    {"--title": "text", "--description": "text", "--description-file": "file"},
)
NOTE = Flags({"m": "text"}, {"--message": "text"})
API = Flags({"F": "field", "f": "raw"}, {"--field": "field", "--raw-field": "raw"})
PUBLICATIONS: Dict[str, Tuple[str, Flags]] = {
    f"{start} {verb}": (message, flags)
    for start, verbs, message, flags in (
        ("git", "commit merge tag", METADATA, GIT_MESSAGE),
        ("gh pr", "create new edit", METADATA, GH),
        ("glab mr", "create new edit update", METADATA, GLAB),
        ("gh issue", "create new edit comment close", TRACKER, GH),
        ("gh pr", "comment close", TRACKER, GH),
        ("gh pr", "review", TRACKER, GH_REVIEW),
        ("gh release", "create edit", TRACKER, GH_RELEASE),
        ("glab issue", "create new update", TRACKER, GLAB),
        ("glab issue", "note", TRACKER, NOTE),
        ("glab mr", "note", TRACKER, NOTE),
        ("gh", "api", TRACKER, API),
        ("glab", "api", TRACKER, API),
    )
    for verb in verbs.split()
}
# Вместе с PR/MR на сервер уходят и коммиты его ветки.
SENDS_COMMITS = re.compile(
    r"git push|(?:gh pr|glab mr) (?:create|new|edit|update)|glab api .*/merge_requests(?![/\w-]).*"
)


class Refusal(Exception):
    """Причина отказа; `reason` — проанализированный режим отказа или пусто."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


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
    full = os.path.join(cwd, os.path.expanduser(path))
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


def _published(kind: str, value: str, cwd: str) -> str:
    """Текст, который опубликует флаг."""
    if kind in ("field", "raw"):
        field, _, value = value.partition("=")
        if field not in ("body", "description", "title"):
            return ""
        from_file = kind == "field" and value.startswith("@")
        kind, value = ("file", value[1:]) if from_file else ("text", value)
    return _file_text(value, cwd) if kind == "file" else value


class Publication(NamedTuple):
    """Команда публикации: `gh issue comment`, её слова и каталог, где она работает."""

    name: str
    words: List[str]
    folder: str


def _publication(found: Simple, start: int, paths: Paths) -> Publication:
    folder = paths.folder(found.place.moves) or paths.cwd
    if program(found.argv[start]) != "git":
        call = forge_call(found.argv, start)
        return Publication(f"{call.name} {call.verbs}", call.words, folder)
    git = read(found, start)
    for option, value in zip(git.location, git.location[1:]):
        if option == "-C":
            try:
                folder = paths.path(value, folder)
            except Unknown:
                pass
    return Publication(f"git {git.action}", git.words, folder)


def _publications(command: str, cwd: str) -> Iterator[Publication]:
    """Вызовы git, gh и glab, которые выполнит команда."""
    if not PUBLISHES.search(command):
        return
    parsed, paths = parse(command), Paths(command, cwd)
    found = [
        _publication(simple, start, paths)
        for simple in parsed.simple
        for start in positions(simple.argv)
        if program(simple.argv[start]) in ("git", *CREATES)
    ]
    yield from found
    if parsed.unread and any(name in PUBLICATIONS for name in _named(command)):
        raise Refusal(f"{NOT_CHECKED}{parsed.unread}.")


def _named(command: str) -> Iterator[str]:
    """Публикации, которые упоминает непрочитанный текст."""
    words = command.split()
    for index in range(len(words)):
        for size in (2, 3):
            yield " ".join(words[index : index + size])


def _texts(command: str, cwd: str) -> Iterator[Tuple[str, str]]:
    """Тексты, которые опубликует команда: (что о них сказать при отказе, текст)."""
    for call in _publications(command, cwd):
        message, flags = PUBLICATIONS.get(call.name, ("", None))
        if flags is None:
            continue
        if flags is API and reads_only(call.words, call.name.split()[0]):
            continue
        for kind, value in flag_values(call.words, flags):
            yield message, _published(kind, value, call.folder)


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

    def git(*query: str) -> "subprocess.CompletedProcess[bytes]":
        return subprocess.run(
            ["git", "-C", project, *query],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )

    done = git("log", "--format=%B", "--no-merges", "HEAD", "--not", "--remotes")
    # Без единого коммита публиковать нечего.
    if (
        done.returncode
        and not git("rev-parse", "--quiet", "--verify", "HEAD").returncode
    ):
        raise Refusal(UNREAD, "public-attribution")
    return done.stdout.decode("utf-8", "replace")


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: в публикуемом тексте нет автоматической атрибуции."""
    command, cwd = event.field("command"), event.text("cwd")
    try:
        for message, text in _texts(command, cwd):
            if FORBIDDEN.search(text):
                raise Refusal(message, "public-attribution")
        sends = any(
            SENDS_COMMITS.fullmatch(call.name)
            or SENDS_COMMITS.fullmatch(" ".join([call.name, *call.words]))
            for call in _publications(command, cwd)
        )
        if sends and FORBIDDEN.search(_unpushed_messages(event.project)):
            raise Refusal(UNPUSHED, "public-attribution")
    except Refusal as refusal:
        return Finding(refusal.message, refusal.reason)
    return None
