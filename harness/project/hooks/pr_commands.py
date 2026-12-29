#!/usr/bin/env python3
"""Разбор Bash-команды PreToolUse-хуков: merge-блок и ветка создаваемого PR/MR.

`python pr_commands.py merge` читает payload хука из stdin и завершается с кодом 2, если команда
запускает merge PR/MR: `gh pr merge`, `glab mr merge|accept` или вызов API (`merge_blocked`). Текст
о merge в аргументах, сообщениях и heredoc командой не считается; команду, которую разбор не понял,
hook пропускает.
`qa-gate-state.py` импортирует модуль, чтобы найти ветку создаваемого PR/MR (`create_heads`),
`direct_commits.py` — чтобы найти вызовы `git commit`/`git push` (`parse`, `strict_steps`).
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.project.hooks.shell_parser import (
        ARITHMETIC_CONTEXTS as ARITHMETIC_CONTEXTS,
        ASSIGNMENT as ASSIGNMENT,
        ASSIGNMENT_WORD as ASSIGNMENT_WORD,
        CLOSERS as CLOSERS,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        GIT_VALUE_OPTIONS as GIT_VALUE_OPTIONS,
        HEREDOC as HEREDOC,
        KEYWORDS as KEYWORDS,
        MAX_DEPTH as MAX_DEPTH,
        MODULE_COMPLETE as _SHELL_PARSER_COMPLETE,
        PRINTERS as PRINTERS,
        REDIRECTIONS as REDIRECTIONS,
        RESERVED_WORDS as RESERVED_WORDS,
        SEPARATORS as SEPARATORS,
        SHELLS as SHELLS,
        STRICT_WORD_END as STRICT_WORD_END,
        WORD_BREAK as WORD_BREAK,
        WORD_EDGE as WORD_EDGE,
        OutsideSubset as OutsideSubset,
        Parsed as Parsed,
        Step as Step,
        StrictLexer as StrictLexer,
        expand_literals as expand_literals,
        git_action as git_action,
        parse as parse,
        positions as positions,
        program as program,
        runs as runs,
        strict_steps as strict_steps,
        variable_steps as variable_steps,
    )
elif __package__:
    from .shell_parser import (
        ARITHMETIC_CONTEXTS as ARITHMETIC_CONTEXTS,
        ASSIGNMENT as ASSIGNMENT,
        ASSIGNMENT_WORD as ASSIGNMENT_WORD,
        CLOSERS as CLOSERS,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        GIT_VALUE_OPTIONS as GIT_VALUE_OPTIONS,
        HEREDOC as HEREDOC,
        KEYWORDS as KEYWORDS,
        MAX_DEPTH as MAX_DEPTH,
        MODULE_COMPLETE as _SHELL_PARSER_COMPLETE,
        PRINTERS as PRINTERS,
        REDIRECTIONS as REDIRECTIONS,
        RESERVED_WORDS as RESERVED_WORDS,
        SEPARATORS as SEPARATORS,
        SHELLS as SHELLS,
        STRICT_WORD_END as STRICT_WORD_END,
        WORD_BREAK as WORD_BREAK,
        WORD_EDGE as WORD_EDGE,
        OutsideSubset as OutsideSubset,
        Parsed as Parsed,
        Step as Step,
        StrictLexer as StrictLexer,
        expand_literals as expand_literals,
        git_action as git_action,
        parse as parse,
        positions as positions,
        program as program,
        runs as runs,
        strict_steps as strict_steps,
        variable_steps as variable_steps,
    )
else:
    sys.dont_write_bytecode = True
    _HOOKS_DIR = str(Path(__file__).resolve().parent)
    if _HOOKS_DIR not in sys.path:
        sys.path.insert(0, _HOOKS_DIR)
    from shell_parser import (  # type: ignore[import-not-found]
        ARITHMETIC_CONTEXTS as ARITHMETIC_CONTEXTS,
        ASSIGNMENT as ASSIGNMENT,
        ASSIGNMENT_WORD as ASSIGNMENT_WORD,
        CLOSERS as CLOSERS,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        GIT_VALUE_OPTIONS as GIT_VALUE_OPTIONS,
        HEREDOC as HEREDOC,
        KEYWORDS as KEYWORDS,
        MAX_DEPTH as MAX_DEPTH,
        MODULE_COMPLETE as _SHELL_PARSER_COMPLETE,
        PRINTERS as PRINTERS,
        REDIRECTIONS as REDIRECTIONS,
        RESERVED_WORDS as RESERVED_WORDS,
        SEPARATORS as SEPARATORS,
        SHELLS as SHELLS,
        STRICT_WORD_END as STRICT_WORD_END,
        WORD_BREAK as WORD_BREAK,
        WORD_EDGE as WORD_EDGE,
        OutsideSubset as OutsideSubset,
        Parsed as Parsed,
        Step as Step,
        StrictLexer as StrictLexer,
        expand_literals as expand_literals,
        git_action as git_action,
        parse as parse,
        positions as positions,
        program as program,
        runs as runs,
        strict_steps as strict_steps,
        variable_steps as variable_steps,
    )

if _SHELL_PARSER_COMPLETE is not True:
    raise ImportError("shell_parser.py is truncated")

# The merge text of a payload without a string command.
MERGE_FLOOR = re.compile(r"gh\s+pr\s+merge|glab\s+mr\s+(?:merge|accept)")
# The same merge through the API: the endpoint of a PR/MR or of a branch merge, and the mutations.
API_CLIENTS = frozenset({"curl", "gh", "glab", "wget"})
API_ENDPOINT_TEXT = (
    r"(?:/(?:pulls|merge_requests)/[^/\s?]+/merge|\brepos/[^/\s]+/[^/\s]+/merges)\b"
)
API_MUTATION_TEXT = (
    r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest|mergeBranch"
    r"|mergeRequestAccept)\b"
)
API_MERGE_PATH = re.compile(rf"\S*{API_ENDPOINT_TEXT}/?(?:[?#]\S*)?")
API_MERGE_MUTATION = re.compile(API_MUTATION_TEXT)
# `…/pulls/$(gh pr view --json number)/merge`: the value is unknown, the endpoint is not.
SUBSTITUTION = re.compile(r"\$\([^()]*\)")
API_METHOD = re.compile(r"(?:-[A-Za-z]*X|--method|--request)(?:=?(?P<value>.*))")
# A request body: without an explicit method the clients then send a POST. `-f` is a field for
# `gh` and `glab`, and `--fail` for `curl`.
FIELD_BODY = r"(?:-[fF]|--(?:raw-)?field|--input).*"
CURL_BODY = r"(?:-[fgikLnNsSv0-9]*[dFT]|--(?:data|json|form|upload-file)).*"
WGET_BODY = r"--(?:post|body)-(?:data|file).*"
API_BODY = {
    "curl": re.compile(CURL_BODY),
    "gh": re.compile(FIELD_BODY),
    "glab": re.compile(FIELD_BODY),
    "wget": re.compile(WGET_BODY),
}
# Subcommands that carry text (a message, a title, a body) without running it.
TEXT_COMMANDS: frozenset[tuple[str, ...]] = frozenset(
    {("git", "commit")}
    | {
        ("gh", group, verb)
        for group in ("issue", "pr")
        for verb in ("create", "edit", "comment", "view")
    }
    | {
        ("glab", group, verb)
        for group in ("issue", "mr")
        for verb in ("create", "update", "note", "view")
    }
)
# `glab api` creates a merge request by a POST to `projects/<id>/merge_requests` (#1266): an
# explicit POST method, or a field without another method (glab then defaults to POST).
API_CREATE_TEXT = (
    r"\bglab\s+api\b(?=[^\n]*?/merge_requests(?![/\w-]))"
    r"(?![^\n]*?(?:\s-X\s*|--method[=\s]+)(?i:get|put|patch|delete|head)\b)"
    r"(?=[^\n]*?(?:\s-X\s*(?i:post)\b|--method[=\s]+(?i:post)\b"
    r"|\s(?:-[fF]|--field|--raw-field)[\s=]))"
)
API_CREATE = re.compile(API_CREATE_TEXT)
CREATE_TEXT = re.compile(
    r"\bgh\s+pr\s+(?:create|new)\b|\bglab\s+mr\s+(?:create|new)\b|" + API_CREATE_TEXT
)
# The only create text the QA gate matched before #443.
LEGACY_CREATE = re.compile(r"\bgh\s+pr\s+create\b")
# `gh pr create` and `glab mr create` shorthands that take a value; in a pflag cluster such
# a flag ends it.
GH_VALUE_SHORTS = frozenset("aBbFHlmprRtT")
GLAB_VALUE_SHORTS = frozenset("abdHilmRst")


def _reads_only(args: list[str], client: str) -> bool:
    """Только ли читает вызов API: метод `GET`/`HEAD` или ни метода, ни тела запроса."""
    methods = []
    for index, arg in enumerate(args):
        found = API_METHOD.fullmatch(arg)
        if found:
            following = args[index + 1] if index + 1 < len(args) else ""
            methods.append(found["value"] or following)
    if not methods:
        return not any(map(API_BODY[client].fullmatch, args))
    return all(method.upper() in ("GET", "HEAD") for method in methods)


def _api_merge(client: str, args: list[str]) -> bool:
    """Сливает ли вызов API PR/MR или ветку: `PUT …/pulls/5/merge`, `…/merges`, GraphQL-мутация.
    Чтение `GET …/pulls/5/merge` (слит ли PR) слиянием не считается."""
    if any(arg.rstrip("/").endswith("graphql") for arg in args) and any(
        map(API_MERGE_MUTATION.search, args)
    ):
        return True
    return any(map(API_MERGE_PATH.fullmatch, args)) and not _reads_only(args, client)


def _verbs(args: list[str]) -> list[str]:
    """Группа и действие `gh`/`glab`: опция репозитория может стоять и до них (`gh pr -R o/r …`)."""
    words = iter(args)
    found: list[str] = []
    for word in words:
        if word in ("-R", "--repo"):
            next(words, None)
        elif not word.startswith("-"):
            found.append(word)
        if len(found) == 2:
            break
    return found


def merge_blocked(command: str) -> bool:
    """Запускает ли команда merge PR/MR: `gh pr merge`, `glab mr merge|accept` или вызов API."""
    known = SUBSTITUTION.sub("X", command)
    commands = runs(command).commands
    if known != command:
        commands = commands + runs(known).commands
    for argv in commands:
        for start in positions(argv):
            name, args = program(argv[start]), argv[start + 1 :]
            if name == "gh" and _verbs(args) == ["pr", "merge"]:
                return True
            if name == "glab" and _verbs(args) in (["mr", "merge"], ["mr", "accept"]):
                return True
            if name in API_CLIENTS and _api_merge(name, args):
                return True
    return False


def _option(
    args: list[str], long: str, short: str, value_shorts: frozenset[str]
) -> str | None:
    """pflag-значение флага в `args`: `--long X`, `--long=X`, `-sX`, `-s=X`, `-fs X`.

    None — флага нет, "" — флаг без значения. Разбор останавливается на `--`; значение
    другого короткого флага (`-t -s`) флагом не считается.
    """
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            break
        if arg == long:
            return args[index] if index < len(args) else ""
        if arg.startswith(long + "="):
            return arg[len(long) + 1 :]
        if not short or not arg.startswith("-") or arg.startswith("--"):
            continue
        for position, char in enumerate(arg[1:], start=2):
            if char not in value_shorts:
                continue
            value = arg[position:]
            if char == short:
                value = value.removeprefix("=")
                return value or (args[index] if index < len(args) else "")
            if not value:
                index += 1  # this flag's value is the next argument
            break
    return None


def _create_argv(argv: list[str], start: int) -> bool:
    """Whether `argv[start:]` creates a PR/MR: `gh pr create|new`, `glab mr create|new`, or a
    `glab api` POST to `merge_requests` (#1266, #1321)."""
    name = program(argv[start])
    action = argv[start + 1 : start + 3]
    if name == "gh" and action in (["pr", "create"], ["pr", "new"]):
        return True
    if name == "glab" and action in (["mr", "create"], ["mr", "new"]):
        return True
    return (
        name == "glab"
        and action[:1] == ["api"]
        and bool(API_CREATE.search(" " + shlex.join(argv[start:])))
    )


def creates_pr(command: str) -> bool:
    """Whether `command` runs `gh pr create`, `glab mr create` or a `glab api` POST to
    `merge_requests`, also inside `bash -c` and chains (#1321). The same text as data does not
    count, and a command the parser cannot read passes."""
    return bool(CREATE_TEXT.search(command)) and any(
        _create_argv(argv, start)
        for argv in parse(command).commands
        for start in positions(argv)
    )


def create_heads(command: str) -> set[str | None]:
    """Ветки PR/MR, которые создаёт команда: None — ветка checkout, "" — ветку не определить.

    Ветка берётся из argv самой create-команды (или её алиаса `new`): у gh — `-H`/`--head`
    (без префикса `owner:`), у glab — `-s`/`--source-branch`; glab `-H`/`--head` задаёт
    репозиторий, а не ветку. Ветка глобального разбора QA gate до #443 (`_legacy_head`)
    добавляется всегда, поэтому выбор ветки не уже прежнего.
    """
    parsed = parse(command)
    heads: set[str | None] = set()
    for argv in parsed.commands:
        for start in positions(argv):
            name = program(argv[start])
            action = argv[start + 1 : start + 3]
            if name == "gh" and action in (["pr", "create"], ["pr", "new"]):
                head = _option(argv[start + 3 :], "--head", "H", GH_VALUE_SHORTS)
                heads.add(None if head is None else head.rsplit(":", 1)[-1])
            elif name == "glab" and action in (["mr", "create"], ["mr", "new"]):
                args = argv[start + 3 :]
                heads.add(_option(args, "--source-branch", "s", GLAB_VALUE_SHORTS))
            elif (
                name == "glab"
                and action[:1] == ["api"]
                and API_CREATE.search(" " + shlex.join(argv[start:]))
            ):
                heads.add(_api_source_branch(argv[start + 2 :]))
    legacy = _legacy_head(command)
    if legacy is not None:
        heads.add(legacy)
    return heads


def _api_source_branch(args: list[str]) -> str:
    """Ветка MR из полей `glab api`: значение `source_branch=`, "" — поля нет или их несколько."""
    branches = []
    for index, arg in enumerate(args):
        value = None
        if arg in ("-f", "-F", "--field", "--raw-field") and index + 1 < len(args):
            value = args[index + 1]
        elif arg.startswith(("--field=", "--raw-field=")):
            value = arg.split("=", 1)[1]
        elif arg[:2] in ("-f", "-F") and len(arg) > 2:
            value = arg[2:].removeprefix("=")
        if value is not None and value.startswith("source_branch="):
            branches.append(value.split("=", 1)[1])
    return branches[0] if len(set(branches)) == 1 else ""


def _legacy_head(command: str) -> str | None:
    """Ветка глобального разбора QA gate до #443: первый `--head`/`--head=` во всём тексте.

    Разбор идёт только при тексте `gh pr create`; None — флага нет, "" — флаг без значения
    или shlex не разобрал текст, в котором есть `--head`.
    """
    if not LEGACY_CREATE.search(command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return "" if "--head" in command else None
    for index, word in enumerate(words):
        if word == "--head":
            return words[index + 1].rsplit(":", 1)[-1] if index + 1 < len(words) else ""
        if word.startswith("--head="):
            return word[7:].rsplit(":", 1)[-1]
    return None


def merge_exit_code(raw: str) -> int:
    """Код merge-блока для payload хука: 2 — запрет, 0 — разрешение.

    Решает `tool_input.command`; payload без строковой команды проверяется по сырому тексту,
    чтобы нераспознанный ввод с merge-текстом блокировался (fail closed).
    """
    try:
        data: object = json.loads(raw)
    except ValueError:
        data = None
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 2 if MERGE_FLOOR.search(raw) else 0
    return 2 if merge_blocked(command) else 0


def main(argv: list[str]) -> int:
    """CLI для shell-хуков: `pr_commands.py merge < payload.json`.

    Разрешение — код 0 и слово `allow` в stdout: частичная копия модуля, которая завершается
    без решения, слова не печатает, и хук блокирует команду.
    """
    if argv[1:] != ["merge"]:
        print("usage: pr_commands.py merge < hook-payload.json", file=sys.stderr)
        return 2
    code = merge_exit_code(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    if not code:
        print("allow")
    return code


# Sentinel at the bottom of the module so importers fail closed on a truncated copy.
MODULE_COMPLETE = True

if __name__ == "__main__":
    sys.exit(main(sys.argv))
