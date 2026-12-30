#!/usr/bin/env python3
"""Общий разбор Bash-команд для PreToolUse-хуков (общий лексер и строгий лексер подмножества).

Модуль stdlib-only: поставляется в `.claude/hooks/` рядом с `pr_commands.py`, `direct_commits.py`
и `qa_gate_state.py` без зависимости от пакета `harness`.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field, replace
from typing import Iterable

SEPARATORS = "();<>|&\n"
SHELLS = frozenset({"bash", "dash", "ksh", "sh", "zsh"})
# Global options of `git` that take the next word as their value (`git --help`).
GIT_VALUE_OPTIONS = frozenset(
    {
        "-C",
        "-c",
        "--attr-source",
        "--config-env",
        "--git-dir",
        "--namespace",
        "--super-prefix",
        "--work-tree",
    }
)
# Options of a shell that take the next word as their value.
SHELL_VALUE_OPTIONS = frozenset({"-O", "+O", "-o", "+o", "--init-file", "--rcfile"})
# These run the text they get from a pipe: `'…' | iex`.
PIPE_EVALUATORS = frozenset({"iex", "invoke-expression"})
# Any word after one of these may be a command string it runs (`bash -c`, `eval`, `ssh host`).
EVALUATORS = (
    SHELLS
    | PIPE_EVALUATORS
    | {"cmd", "eval", "powershell", "pwsh", "runuser", "script", "ssh", "su", "watch"}
)
# Their arguments are text they print or read, never a program they start.
PRINTERS = frozenset(
    {
        "cat",
        "diff",
        "echo",
        "egrep",
        "fgrep",
        "grep",
        "head",
        "jq",
        "ls",
        "printf",
        "rg",
        "sed",
        "tail",
        "wc",
        "select-string",
        "write-host",
        "write-output",
    }
)
KEYWORDS = frozenset(
    {"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
)
# They change the directory of the commands after them.
DIR_COMMANDS = frozenset(
    {"cd", "chdir", "pushd", "push-location", "set-location", "sl"}
)
DIR_RETURNS = frozenset({"popd", "pop-location"})
# What they run works with the files of another machine.
MACHINES = {
    **dict.fromkeys(
        ("docker", "docker-compose", "kubectl", "nerdctl", "podman"), "container"
    ),
    "ssh": "server",
}
# These read a program from stdin or from a file, as a shell does.
INTERPRETER = re.compile(r"(?:python|pypy|node|ruby|perl|php|lua)[\d.]*|deno|bun|pwsh")
# With one of these options an interpreter already has its program or starts none.
HAS_PROGRAM = re.compile(r"-\w*[cemEprhV]\w*|--(?:eval|print|help|version)(?:=.*)?")
# Where the output of a command goes when it is not printed.
WORD = "word"
CODE = "code"
# A separator that keeps the pipeline going; any other one starts the next pipeline.
PIPE = re.compile(r"\)*(?:\|&?)?\(*")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.S)
# A quoted delimiter may hold any text: `<<'END OF FILE'`.
HEREDOC = re.compile(
    r"(?<!<)<<(-?)[ \t]*(\\?)([\x27\"]?)"
    r"((?<=[\x27\"])[^\x27\"\n]+|[A-Za-z_][A-Za-z0-9_.-]*)\3"
)
WORD_BREAK = re.compile(r"[\s;&|()<>]+")
# The strict lexer rejects these in command position: they open compound commands.
RESERVED_WORDS = frozenset(
    {
        "!",
        "{",
        "}",
        "[[",
        "]]",
        "case",
        "coproc",
        "do",
        "done",
        "elif",
        "else",
        "esac",
        "fi",
        "for",
        "function",
        "if",
        "in",
        "select",
        "then",
        "time",
        "until",
        "while",
    }
)
STRICT_WORD_END = " \t\n;&|<>()"
# Longest first: each tuple is matched in order.
REDIRECTIONS = ("<<<", "<<-", "<<", "<>", "<&", "<", ">>", ">&", ">|", ">", "&>>", "&>")
COMMAND_SEPARATORS = ("&&", "||", "|&", ";", "&", "|")
ASSIGNMENT_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\+?=|\[)")
FD_NUMBER = re.compile(r"[0-9]+")
# A parameter the variable-aware lexer keeps as text: `$NAME`, `${NAME}`, `${NAME:-x}`, `$?`, `$1`.
VARIABLE = re.compile(r"\$(?:[A-Za-z_]\w*|\{[^{}$`'\"\\\s]+\}|[?$!#*@0-9])")
# An escaped character or a quoted string.
QUOTED = re.compile(r"\\.|\"(?:\\.|[^\"\\])*\"|'[^']*'", re.S)
# `NAME=value` whose value bash takes as is; `expand_literals` replaces the variable with it.
LITERAL_ASSIGNMENT = re.compile(
    r"\s*([A-Za-z_]\w*)=(?:'([\w ./:@%+,=-]*)'|\"([\w ./:@%+,=-]*)\"|([\w./:@%+,=-]*))"
    r"(?=[\s;&]|$)"
)
ASSIGNMENT_END = re.compile(r"[ \t]*(?:;(?![;&])|&&|\n)")
# These variables change how bash or git runs a command, not only the text of a word.
SHELL_STATE = re.compile(r"PATH|HOME|IFS|CDPATH|ENV|BASH_ENV|PWD|OLDPWD|GIT_\w*")
MAX_DEPTH = 8

# Contexts of the heredoc scanner, named by what opened them. Commands run at the top level (""),
# in `$(…)`/`(…)` (both "$(") and in backquotes: only there `<<` is an operator and `#` starts a
# comment. In arithmetic (`((`, `$((`, `$[`, a subscript `[`, and "a(" for a group inside them)
# `<<` is a shift.
COMMAND_CONTEXTS = frozenset({"", "$(", "`"})
ARITHMETIC_CONTEXTS = frozenset({"((", "[", "a("})
CLOSERS = {
    "'": "'",
    "$'": "'",
    '"': '"',
    "${": "}",
    "$(": ")",
    "`": "`",
    "((": ")",
    "[": "]",
    "a(": ")",
}
# A word starts after one of these; a heredoc delimiter word ends at one or at the end of text.
WORD_EDGE = " \t\r\n;&|()<>"


@dataclass(frozen=True)
class Place:
    """Где выполняется команда и куда идёт её вывод."""

    # Arguments of each `cd` the shell runs before it; None — its directory is unknown.
    moves: tuple[str, ...] | None = ()
    # "" — this machine; "container" or "server" — the files there are not ours.
    machine: str = ""
    # "" — the pipeline prints it; WORD — an argument of another command; CODE — a shell runs it.
    output: str = ""


@dataclass(frozen=True)
class Simple:
    """Простая команда и её окружение."""

    argv: list[str]
    # (operator with its descriptor, target): `>`, `2>>`, `<`, `>&`; a heredoc has no target.
    redirects: list[tuple[str, str]]
    # Commands joined by `|` share the number.
    pipeline: int
    place: Place


@dataclass(frozen=True)
class Parsed:
    """Simple commands, которые выполнит bash. Текст, который не разобрать (незакрытая кавычка, код
    интерпретатора), сюда не попадает: вызывающий hook такую команду пропускает."""

    simple: list[Simple] = field(default_factory=list)
    # A shell reads its commands from stdin: data piped or redirected into it may run (`… | bash`).
    stdin_shells: list[str] = field(default_factory=list)
    # Words after `<<<`.
    here_strings: list[str] = field(default_factory=list)
    # An assignment and the command it belongs to: `GIT_DIR=x git …`; [] — the shell (`A=1; …`).
    assignments: list[tuple[str, list[str]]] = field(default_factory=list)
    # A line with a heredoc that no shell reads and the text of the heredoc: `psql <<EOF`.
    documents: list[tuple[str, str]] = field(default_factory=list)

    @property
    def commands(self) -> list[list[str]]:
        """argv каждой команды; перенаправление без программы (`> file`) сюда не входит."""
        return [found.argv for found in self.simple if found.argv]


def program(word: str) -> str:
    """Имя программы из слова команды: без каталога и расширения Windows, в нижнем регистре —
    Windows и macOS запускают `GIT` так же, как `git`."""
    name = re.split(r"[\\/]", word)[-1].lower()
    return name[:-4] if name.endswith((".exe", ".cmd", ".bat")) else name


def positions(argv: list[str]) -> range:
    """Индексы argv, с которых может стартовать программа.

    Аргументы печатающих команд — только текст. У любой другой программы каждый суффикс argv
    может оказаться запускаемой командой (`sudo`, `timeout`, `xargs`, `uv run`, `find -exec`).
    """
    return range(1) if program(argv[0]) in PRINTERS else range(len(argv))


def parse(command: str) -> Parsed:
    """Разобрать текст Bash-команды; исключения наружу не выходят."""
    parsed = Parsed()
    _parse(command, parsed, 0)
    return parsed


def runs(command: str) -> Parsed:
    """`parse` команды с подставленными буквальными переменными (`G=git; $G …`) и текста, который она
    печатает оболочке: `echo "…" | sh`, `sh <<< "…"`, `source <(echo "…")`."""
    parsed = parse(expand_literals(command))
    if parsed.stdin_shells:
        printed = [
            word
            for argv in parsed.commands
            if program(argv[0]) in ("echo", "printf", "write-output")
            for word in argv[1:]
        ]
        for text in [*parsed.here_strings, *printed]:
            _parse(text, parsed, 1)
    return parsed


def git_action(words: list[str]) -> int:
    """Индекс подкоманды в аргументах `git` после глобальных опций; `len(words)` — её нет."""
    index = 0
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in GIT_VALUE_OPTIONS else 1
    return min(index, len(words))


def _parse(text: str, out: Parsed, depth: int, place: Place = Place()) -> None:
    """Добавить в `out` simple commands текста `text`, который выполняется в `place`."""
    if depth > MAX_DEPTH:
        return
    source, scripts, documents = _split_heredocs(text)
    text, substitutions = _scan(source, quoting=True)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # _scan already dropped comments: shlex would also end a word at a `#` inside it.
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = []
    # Where a nested script stands among the `cd` of this text is unknown.
    walks = any(program(token) in DIR_COMMANDS | DIR_RETURNS for token in tokens)
    inside = replace(place, moves=None) if walks else place
    word = replace(inside, output=WORD)
    for line, body in scripts:
        machine = place.machine or _machine(map(program, WORD_BREAK.split(line)))
        _parse(body, out, depth + 1, replace(inside, machine=machine))
    for line, body, literal in documents:
        out.documents.append((line, body))
        for inner in () if literal else _scan(body, quoting=False)[1]:
            _parse(inner, out, depth + 1, word)
    for inner in substitutions:
        _parse(inner, out, depth + 1, word)
    if tokens:
        _add_commands([*tokens, ";"], source, out, depth, place)


def _add_commands(
    tokens: list[str],
    source: str,
    out: Parsed,
    depth: int,
    place: Place,
) -> None:
    """Собрать simple commands из слов и разделителей текста `source`."""
    words: list[str] = []
    redirects: list[tuple[str, str]] = []
    outer: list[Place] = []
    target = ""
    pipeline = len(out.simple)
    for token in tokens:
        if not (token and set(token) <= set(SEPARATORS)):
            if not target:
                words.append(token)
            elif target == "<<<":
                out.here_strings.append(token)
            else:
                redirects.append((target, token))
            target = ""
            continue
        # A redirection (`>`, `2>&1`, `&>`, `<<<`) keeps the command going: its target word and
        # descriptor number are not arguments. `<(`/`>(` open a substitution parsed above.
        redirect = next((i for i, char in enumerate(token) if char in "<>"), None)
        separator = token
        if redirect is not None and not token.endswith("("):
            target = token[redirect:]
            separator = token[:redirect]
            if separator.endswith("&") and not separator.endswith("&&"):
                separator = separator[:-1]  # `&>`, not a background `&`
            if not separator:
                if words and FD_NUMBER.fullmatch(words[-1]):
                    target = words.pop() + target
                continue
        _add_command(Simple(words, redirects, pipeline, place), source, out, depth)
        place = replace(place, moves=_moved(place.moves, words))
        for index, char in enumerate(separator):
            # A subshell returns to the directory it started in.
            if char == "(":
                outer.append(place)
                output = _output(words, separator[:index]) or place.output
                place = replace(place, output=output)
            elif char == ")" and outer:
                place = outer.pop()
        words, redirects = [], []
        if not PIPE.fullmatch(separator):
            pipeline = len(out.simple)


def _machine(names: Iterable[str]) -> str:
    """Машина, на которой работает то, что запускает программа из `names`; "" — эта."""
    return next((MACHINES[name] for name in names if name in MACHINES), "")


def _output(words: list[str], before: str) -> str:
    """Куда идёт вывод команды в скобках после слов `words` и символов `before`: `$(…)`, `<(…)`."""
    names = [program(word) for word in words if word not in KEYWORDS]
    first = names[0] if names else ""
    if PIPE_EVALUATORS & set(names) or "scriptblock" in first:
        return CODE  # PowerShell: `iex (iwr …)`
    if before.endswith("<"):
        runs_file = names[-1:] in (["."], ["source"]) or reads_code(words)
        return CODE if runs_file else WORD
    if before or not words or not words[-1].endswith("$"):
        return ""
    return CODE if first in ("$", "eval") else WORD


def reads_code(argv: list[str]) -> bool:
    """Выполнит ли программа то, что получит из stdin: `sudo bash -s`, `python3 -`."""
    names = [program(word) for word in argv]
    if not names or names[0] in PRINTERS:
        return False
    if _reads_stdin(argv, names):
        return True
    for word, name in zip(reversed(argv), reversed(names)):
        if INTERPRETER.fullmatch(name):
            return True
        if not word.startswith("-") or HAS_PROGRAM.fullmatch(word):
            return False
    return False


def _moved(moves: tuple[str, ...] | None, words: list[str]) -> tuple[str, ...] | None:
    """Переходы оболочки после команды `words`."""
    argv = [word for word in words if word not in KEYWORDS]
    while argv and program(argv[0]) in ("builtin", "command"):
        argv = argv[1:]
    name = program(argv[0]) if argv else ""
    if name in DIR_RETURNS:
        return None
    if name not in DIR_COMMANDS or moves is None:
        return moves
    named = [word for word in argv[1:] if word == "-" or not word.startswith("-")]
    return (*moves, named[0] if named else "~")


def _split_heredocs(
    text: str,
) -> tuple[str, list[tuple[str, str]], list[tuple[str, str, bool]]]:
    """Текст без операторов и тел heredoc и без переносов строки `\\`; (строка, тело) скриптов
    оболочки; (строка, тело, тело без подстановок) остальных heredoc. Пусто, если тела нельзя
    отличить от команд."""
    kept: list[str] = []
    scripts: list[tuple[str, str]] = []
    documents: list[tuple[str, str, bool]] = []
    stack: list[str] = []
    # (strip leading tabs, delimiter, literal body, stack depth at the operator)
    pending: list[tuple[bool, str, bool, int]] = []
    # Without a heredoc there is no body to take for commands: the whole text is commands.
    undecided: tuple[str, list[tuple[str, str]], list[tuple[str, str, bool]]] = (
        "" if HEREDOC.search(text) else text.replace("\\\n", ""),
        [],
        [],
    )
    index = line_start = 0
    while index < len(text):
        top = stack[-1] if stack else ""
        char = text[index]
        word_start = index == 0 or text[index - 1] in WORD_EDGE
        step = 1
        if char == "\n" and pending:
            if top not in COMMAND_CONTEXTS or {op[3] for op in pending} != {len(stack)}:
                return undecided
            line = text[line_start:index]
            to_shell = bool(SHELLS & {program(word) for word in WORD_BREAK.split(line)})
            kept.append(char)
            lines = text[index + 1 :].split("\n")
            used = 0
            for strip_tabs, delimiter, literal, _ in pending:
                start = used
                while used < len(lines):
                    row = lines[used].lstrip("\t") if strip_tabs else lines[used]
                    # In an unquoted body a line after `\` continues the previous one.
                    joined = (
                        not literal and used > start and lines[used - 1][-1:] == "\\"
                    )
                    if row == delimiter and not joined:
                        break
                    used += 1
                body = "\n".join(lines[start:used])
                if used == len(lines):
                    # bash reads an unterminated heredoc to the end of input: the rest is commands.
                    scripts.append((line, body))
                    return "".join(kept), scripts, documents
                used += 1
                if to_shell:
                    scripts.append((line, body))
                else:
                    documents.append((line, body, literal))
            pending = []
            index = line_start = index + 1 + sum(len(row) + 1 for row in lines[:used])
            continue
        if top in ("'", "$'"):
            if char == "'":
                stack.pop()
            elif char == "\\" and top == "$'":
                step = 2
        elif char == "\\":
            step = 2
            if text[index + 1 : index + 2] == "\n":
                index += step
                continue
        elif top and char == CLOSERS[top]:
            if top == "((" and text[index + 1 : index + 2] != ")":
                return undecided
            step = 2 if top == "((" else 1
            stack.pop()
            if any(op[3] > len(stack) for op in pending):
                return undecided
        elif top in ARITHMETIC_CONTEXTS and text.startswith("<<", index):
            step = 2
        elif top in COMMAND_CONTEXTS and text.startswith("<<<", index):
            step = 3
        elif top in COMMAND_CONTEXTS and text.startswith("<<", index):
            match = HEREDOC.match(text, index)
            # A delimiter that runs on into quotes or `$` is not decided ("" is in WORD_EDGE).
            if match is None or text[match.end() : match.end() + 1] not in WORD_EDGE:
                return undecided
            literal = bool(match.group(2) or match.group(3))
            pending.append((match.group(1) == "-", match.group(4), literal, len(stack)))
            kept.append(" ")
            index = match.end()
            continue
        elif top in COMMAND_CONTEXTS and char == "#" and word_start:
            # A comment ends at the newline, inside backquotes also at the closing backquote.
            ends = [text.find(stop, index) for stop in ("\n`" if top == "`" else "\n")]
            step = min([end for end in ends if end >= 0], default=len(text)) - index
        elif (
            top == "$("
            and word_start
            and text.startswith("case", index)
            and text[index + 4 : index + 5] in WORD_EDGE
        ):
            # A `case` pattern's `)` would end the substitution early in this scan.
            return undecided
        else:
            if char == "\n" and top in COMMAND_CONTEXTS:
                line_start = index + 1
            context, step = _heredoc_context(text, index, top)
            if context:
                stack.append(context)
        kept.append(text[index : index + step])
        index += step
    return ("".join(kept), scripts, documents) if not stack else undecided


def _heredoc_context(text: str, index: int, top: str) -> tuple[str, int]:
    """Контекст heredoc-сканера, открытый в `index` внутри `top`, и длина открывающего текста."""
    if text[index] not in "$`'\"([":
        return "", 1
    openers = [("$((", "(("), ("$(", "$("), ("${", "${"), ("$[", "["), ("`", "`")]
    if top != '"':
        openers += [("$'", "$'"), ("'", "'"), ('"', '"')]
    if top in COMMAND_CONTEXTS:
        openers += [("((", "(("), ("(", "$("), ("[", "[")]
    elif top in ARITHMETIC_CONTEXTS:
        openers += [("(", "a("), ("[", "[")]
    for opener, context in openers:
        if text.startswith(opener, index):
            return context, len(opener)
    return "", 1


def _scan(text: str, quoting: bool) -> tuple[str, list[str]]:
    """Текст без комментариев, тела `$(…)`, `` `…` ``, `<(…)`, `>(…)`."""
    kept: list[str] = []
    bodies: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        pair = text[index : index + 2]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            kept.append(pair)
            index += 2
            continue
        elif (
            char == "`"
            or pair == "$("
            or (quoting and not quote and pair in ("<(", ">("))
        ):
            start = index + (1 if char == "`" else 2)
            end = (
                _backquote_end(text, start) if char == "`" else _paren_end(text, start)
            )
            if end < 0:
                return "".join(kept) + text[index:], bodies
            bodies.append(text[start:end])
            kept.append(text[index : end + 1])
            index = end + 1
            continue
        elif not quoting:
            pass
        elif char == '"':
            quote = "" if quote else '"'
        elif quote:
            pass
        elif char == "'":
            quote = "'"
        elif char == "#" and (index == 0 or text[index - 1] in " \t\r\n;&|()<>"):
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
            continue
        kept.append(char)
        index += 1
    return "".join(kept), bodies


def _backquote_end(text: str, start: int) -> int:
    """Индекс закрывающей обратной кавычки или -1."""
    index = start
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "`":
            return index
        index += 1
    return -1


def _paren_end(text: str, start: int, heredocs: bool = False) -> int:
    """Индекс скобки, закрывающей подстановку, с учётом вложенных скобок и кавычек, или -1.

    С `heredocs` скобки и кавычки в теле heredoc не считаются: `$(cat <<'EOF' … EOF)`.
    """
    depth = 1
    quote = ""
    index = start
    pending: list[tuple[str, str]] = []
    while index < len(text):
        char = text[index]
        if pending and char == "\n" and not quote:
            for dash, delimiter in pending:
                index = _after_heredoc(text, index, bool(dash), delimiter)
                if index < 0:
                    return -1
            pending = []
            continue
        if quote == "'":
            quote = "" if char == "'" else quote
        elif heredocs and not quote and (opened := HEREDOC.match(text, index)):
            pending.append((opened.group(1), opened.group(4)))
            index = opened.end()
            continue
        elif char == "\\":
            index += 1
        elif char == '"':
            quote = "" if quote else '"'
        elif quote:
            pass
        elif char == "'":
            quote = "'"
        elif char in "()":
            depth += 1 if char == "(" else -1
            if not depth:
                return index
        index += 1
    return -1


def _after_heredoc(text: str, index: int, dash: bool, delimiter: str) -> int:
    """Индекс перевода строки после закрывающего разделителя (или конец текста); -1 — его нет.

    `index` — перевод строки перед телом heredoc.
    """
    while 0 <= index < len(text):
        end = text.find("\n", index + 1)
        line = text[index + 1 : len(text) if end < 0 else end]
        if (line.lstrip("\t") if dash else line) == delimiter:
            return len(text) if end < 0 else end
        index = end
    return -1


def _add_command(found: Simple, source: str, out: Parsed, depth: int) -> None:
    """Записать simple command и разобрать то, что она исполняет сама."""
    words, start = found.argv, 0
    while start < len(words) and (
        words[start] in KEYWORDS or ASSIGNMENT.fullmatch(words[start])
    ):
        start += 1
    argv = words[start:]
    out.assignments.extend(
        (word, argv) for word in words[:start] if ASSIGNMENT.fullmatch(word)
    )
    if argv or found.redirects:
        out.simple.append(replace(found, argv=argv))
    if not argv or program(argv[0]) in PRINTERS:
        return
    names = [program(word) for word in argv]
    first = _scripts(argv, names)
    machine = found.place.machine or _machine(names[:first])
    # Every word after the first evaluator is parsed once, so later evaluators add nothing.
    for word in argv[first:]:
        _parse(word, out, depth + 1, replace(found.place, machine=machine))
    if names[-1] in (".", "source") or _reads_stdin(argv, names):
        out.stdin_shells.append(source)


def _scripts(argv: list[str], names: list[str]) -> int:
    """Индекс первого слова, которое команда может исполнить как скрипт; `len(argv)` — таких нет.

    Аргументы файла-скрипта (`bash run.sh -m 'текст'`) оболочка не исполняет.
    """
    for index, name in enumerate(names):
        if name not in EVALUATORS:
            continue
        if name not in SHELLS:
            return index + 1
        option = index + 1
        while option < len(argv) and argv[option][:1] in ("-", "+"):
            word = argv[option]
            if word[:2] != "--" and "c" in word:
                return option + 1
            option += 2 if word in SHELL_VALUE_OPTIONS else 1
    return len(argv)


def _reads_stdin(argv: list[str], names: list[str]) -> bool:
    """Оболочка без `-c`, у которой нет файла-скрипта или есть `-s`, читает команды из stdin."""
    if names[-1] in PIPE_EVALUATORS:
        return True
    flags_only, has_c, has_s = True, False, False
    for word, name in zip(reversed(argv), reversed(names)):
        if name in SHELLS and not has_c and (flags_only or has_s):
            return True
        if not word.startswith("-"):
            flags_only = False
        elif not word.startswith("--"):
            has_c = has_c or "c" in word[1:]
            has_s = has_s or word == "-s"
    return False


@dataclass(frozen=True)
class Step:
    """Simple command верхнего уровня: разделители перед ней, argv и её перенаправления.

    argv пуст, если программы нет, а перенаправление или подстановка есть: `> file`, `x=$(cmd)`.
    """

    link: str
    argv: list[str]
    # (operator, target, descriptor number or "")
    redirects: list[tuple[str, str, str]]
    # The commands of each `$(…)`; the word itself keeps the substitution as text.
    substitutions: list[str]


class OutsideSubset(Exception):
    """Команда выходит за подмножество bash, которое разбирает строгий лексер."""


class StrictLexer:
    """Строгий лексер небольшого подмножества bash: argv simple commands без тел heredoc.

    С `variables` переменная (`$NAME`) и подстановка `$(…)` остаются в слове текстом, а комментарий,
    `time` и присваивание перед программой (`NAME=value cmd`) пропускаются.
    """

    def __init__(self, text: str, variables: bool = False) -> None:
        self.text = text
        self.variables = variables
        self.index = 0
        self.heredocs: list[tuple[str, bool, bool]] = []
        self.links: list[str] = []
        self.redirects: list[tuple[str, str]] = []
        self.descriptors: list[str] = []
        self.owners: list[int] = []
        self.substitutions: list[str] = []
        self.substitution_owners: list[int] = []
        self._descriptor = ""

    def commands(self) -> list[list[str]]:
        """argv каждой simple command текста по порядку."""
        text = self.text
        commands: list[list[str]] = []
        argv: list[str] = []
        link = ""
        while True:
            self._skip_blanks()
            if self.index >= len(text):
                break
            separator = ""
            if text[self.index] in "()":
                raise OutsideSubset
            if self.variables and text[self.index] == "#":
                end = text.find("\n", self.index)
                self.index = len(text) if end < 0 else end
                continue
            if text[self.index] == "\n":
                self.index += 1
                self._read_bodies()
                separator = "\n"
            elif (operator := self._operator(REDIRECTIONS)) is not None:
                self._redirection(operator)
            elif (operator := self._operator(COMMAND_SEPARATORS)) is not None:
                if operator == ";" and text.startswith((";", "&"), self.index):
                    raise OutsideSubset  # `;;`, `;&`: case terminators
                separator = operator
            else:
                self._add_word(argv)
            if not separator:
                continue
            if self._finish(commands, argv, link):
                argv, link = [], ""
            link += separator
        if self.heredocs:
            raise OutsideSubset
        self._finish(commands, argv, link)
        return commands

    def _finish(self, commands: list[list[str]], argv: list[str], link: str) -> bool:
        """Добавить команду и отдать ей прочитанное с прошлой границы; False — команды нет."""
        redirects = len(self.redirects) - len(self.owners)
        bodies = len(self.substitutions) - len(self.substitution_owners)
        found = bool(argv or (self.variables and (redirects or bodies)))
        owner = len(commands) if found else -1
        self.owners.extend([owner] * redirects)
        self.substitution_owners.extend([owner] * bodies)
        if found:
            commands.append(argv)
            self.links.append(link)
        return found

    def _skip_blanks(self) -> None:
        """Пропустить пробелы, табуляции и переносы `\\` + перевод строки."""
        while True:
            if self.index < len(self.text) and self.text[self.index] in " \t":
                self.index += 1
            elif self.text.startswith("\\\n", self.index):
                self.index += 2
            else:
                return

    def _operator(self, operators: tuple[str, ...]) -> str | None:
        """Прочитать первый из `operators`, с которого начинается текст в позиции."""
        for operator in operators:
            if self.text.startswith(operator, self.index):
                self.index += len(operator)
                return operator
        return None

    def _add_word(self, argv: list[str]) -> None:
        """Прочитать слово simple command в `argv`; номер дескриптора перед `<`/`>` пропустить."""
        start = self.index
        word = self._word()
        raw = self.text[start : self.index]
        if FD_NUMBER.fullmatch(raw) and self.text.startswith(("<", ">"), self.index):
            self._descriptor = raw
            return
        if not argv and self.variables:
            timed = raw == "time" and not re.match(r"[ \t]+-", self.text[self.index :])
            if timed or ASSIGNMENT.fullmatch(raw):
                return
        if not argv and (word in RESERVED_WORDS or ASSIGNMENT_WORD.match(raw)):
            raise OutsideSubset
        argv.append(word)

    def _redirection(self, operator: str) -> None:
        """Прочитать цель перенаправления; для heredoc запомнить разделитель."""
        self._skip_blanks()
        if self.index >= len(self.text) or self.text[self.index] in STRICT_WORD_END:
            raise OutsideSubset  # no target word, as in `<(…)` and `>(…)`
        start = self.index
        word = self._word()
        self.redirects.append((operator, word))
        self.descriptors.append(self._descriptor)
        self._descriptor = ""
        if operator in ("<<", "<<-"):
            literal = any(char in self.text[start : self.index] for char in "'\"\\")
            self.heredocs.append((word, operator == "<<-", literal))

    def _word(self) -> str:
        """Прочитать слово с позиции и вернуть его значение без кавычек."""
        text = self.text
        if text[self.index] == "#":
            raise OutsideSubset  # a comment
        chars: list[str] = []
        while self.index < len(text) and text[self.index] not in STRICT_WORD_END:
            char = text[self.index]
            if char == "'":
                end = text.find("'", self.index + 1)
                if end < 0 or "`" in text[self.index : end]:
                    raise OutsideSubset
                chars.append(text[self.index + 1 : end])
                self.index = end + 1
            elif char == '"':
                self.index += 1
                chars.append(self._double_quoted())
            elif char == "\\":
                escaped = text[self.index + 1 : self.index + 2]
                if not escaped or escaped in "$`":
                    raise OutsideSubset
                chars.append("" if escaped == "\n" else escaped)
                self.index += 2
            elif char in "$`":
                chars.append(self._variable())
            else:
                chars.append(char)
                self.index += 1
        return "".join(chars)

    def _variable(self) -> str:
        """Прочитать `$NAME` или `$(…)` как текст; `` `…` `` и строгий режим — вне подмножества."""
        if self.variables and self.text.startswith("$(", self.index):
            start = self.index
            end = _paren_end(self.text, start + 2, heredocs=True)
            if end < 0:
                raise OutsideSubset
            self.substitutions.append(self.text[start + 2 : end])
            self.index = end + 1
            return self.text[start : self.index]
        match = VARIABLE.match(self.text, self.index) if self.variables else None
        if match is None:
            raise OutsideSubset
        self.index = match.end()
        return match.group()

    def _double_quoted(self) -> str:
        """Прочитать текст в двойных кавычках после открывающей кавычки."""
        text = self.text
        chars: list[str] = []
        while self.index < len(text):
            char = text[self.index]
            if char == '"':
                self.index += 1
                return "".join(chars)
            if char in "$`":
                chars.append(self._variable())
                continue
            escaped = text[self.index + 1 : self.index + 2] if char == "\\" else ""
            if escaped == "\n":
                self.index += 2
            elif escaped in ('"', "\\", "`"):
                chars.append(escaped)
                self.index += 2
            else:
                chars.append(char)
                self.index += 1
        raise OutsideSubset  # an unterminated quote

    def _read_bodies(self) -> None:
        """Прочитать тела ожидающих heredoc в порядке операторов со строки после перевода."""
        text = self.text
        for delimiter, strip_tabs, literal in self.heredocs:
            while True:
                if self.index >= len(text):
                    raise OutsideSubset  # no delimiter line
                start = self.index
                end = text.find("\n", start)
                end = len(text) if end < 0 else end
                line = text[start:end]
                self.index = end + 1
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                runs = ("$(", "`") if self.variables else ("$", "`", "\\")
                if not literal and any(text in line for text in runs):
                    raise OutsideSubset
        self.heredocs = []


def strict_steps(command: str) -> list[tuple[str, list[str]]] | None:
    """(разделители перед командой, argv) строгого лексера; None — команда вне подмножества."""
    lexer = StrictLexer(command)
    try:
        commands = lexer.commands()
    except OutsideSubset:
        return None
    return list(zip(lexer.links, commands))


def variable_steps(command: str) -> list[Step] | None:
    """Шаги команды, в словах которой переменные оставлены текстом; None — вне подмножества."""
    lexer = StrictLexer(command, variables=True)
    try:
        commands = lexer.commands()
    except OutsideSubset:
        return None
    redirects: list[list[tuple[str, str, str]]] = [[] for _ in commands]
    for owner, (operator, target), descriptor in zip(
        lexer.owners, lexer.redirects, lexer.descriptors
    ):
        if owner >= 0:
            redirects[owner].append((operator, target, descriptor))
    bodies: list[list[str]] = [[] for _ in commands]
    for owner, body in zip(lexer.substitution_owners, lexer.substitutions):
        bodies[owner].append(body)
    return [Step(*step) for step in zip(lexer.links, commands, redirects, bodies)]


def expand_literals(command: str) -> str:
    """Подставить буквальные присваивания, с которых начинается команда (`D=/x; git -C $D …`).

    Такие присваивания выполняются всегда, поэтому значение известно заранее. Если имя
    переменной встречается ещё где-то, кроме `$NAME`/`${NAME}` вне одинарных кавычек, её могли
    изменить (`read`, `for`, `unset`, второе присваивание) — тогда команда остаётся прежней.
    Значения начальных присваиваний не в счёт: `D=D:/repo` переменную не меняет.
    """
    values: dict[str, str] = {}
    pending: dict[str, str] = {}
    index = body = 0
    while match := LITERAL_ASSIGNMENT.match(command, index):
        if match.group(1) in {**values, **pending}:
            return command
        pending[match.group(1)] = next(
            (text for text in match.groups()[1:] if text is not None), ""
        )
        index = match.end()
        if end := ASSIGNMENT_END.match(command, index):
            index = body = end.end()
            values.update(pending)
            pending = {}
    text = command[body:]
    for name, value in values.items():
        reference = _reference(name)
        named = re.findall(rf"(?<!\w){name}(?!\w)", text)
        if (
            SHELL_STATE.fullmatch(name)
            or len(named) != len(reference.findall(text))
            or _literal_reference(reference, text)
        ):
            return command
    for name, value in values.items():
        text = _reference(name).sub(value, text)
    return text


def _literal_reference(reference: re.Pattern[str], text: str) -> bool:
    """Есть ли обращение, которое bash оставит текстом: `\\$NAME` или в одинарных кавычках."""
    if re.search(rf"\\{reference.pattern}", text):
        return True
    quoted = re.compile(rf"'[^']*{reference.pattern}")
    if "<<" in text:
        # An apostrophe of a heredoc body is not a quote: the pairs of quotes are unknown.
        return bool(quoted.search(text))
    return any(
        reference.search(token)
        if token[0] == "'"
        # `"$(awk '{print $NAME}')"`: single quotes work inside a substitution.
        else token[0] == '"'
        and ("$(" in token or "`" in token)
        and quoted.search(token)
        for token in QUOTED.findall(text)
    )


def _reference(name: str) -> re.Pattern[str]:
    """Обращение к переменной: `$NAME` или `${NAME}`."""
    return re.compile(rf"\$(?:{name}(?!\w)|\{{{name}\}})")


# Sentinel at the bottom of the module so importers fail closed on a truncated copy.
MODULE_COMPLETE = True
