#!/usr/bin/env python3
"""Общий разбор Bash-команд для PreToolUse-хуков (общий лексер и строгий лексер подмножества).

Модуль stdlib-only: поставляется в `.claude/hooks/` рядом с `pr_commands.py`, `direct_commits.py`,
`qa-gate-state.py` и `protect_hook_policy.py` без зависимости от пакета `harness`.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

SEPARATORS = "();<>|&\n"
SHELLS = frozenset({"bash", "dash", "ksh", "sh", "zsh"})
# Any word after one of these may be a command string it runs (`bash -c`, `eval`, `ssh host`).
EVALUATORS = SHELLS | {"eval", "runuser", "script", "ssh", "su", "watch"}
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
    }
)
INTERPRETER = re.compile(r"python[0-9.]*|perl|ruby|node|php")
# The word after one of these interpreter options is program text (`python -c`, `perl -le`).
CODE_OPTION = re.compile(r"-[A-Za-z]*[ceEpr]|--eval|--print")
KEYWORDS = frozenset(
    {"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.S)
HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(\\?)([\x27\"]?)([A-Za-z_][A-Za-z0-9_.-]*)\3")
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
# `<<` is a shift, which the scanner cannot tell from an operator.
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
class Parsed:
    """Simple commands, которые выполнит bash, и фрагменты, которые по токенам не решить.

    Фрагмент `opaque` bash исполнит, но его разбор недоступен (незакрытая кавычка, код
    интерпретатора, stdin оболочки); вызывающий код решает по нему только в сторону блокировки.
    """

    commands: list[list[str]] = field(default_factory=list)
    opaque: list[str] = field(default_factory=list)
    # The code of `python -c`/`perl -e` style options: opaque as well, but data for the QA gate.
    code: list[str] = field(default_factory=list)
    # A shell reads its commands from stdin: data piped or redirected into it may run (`… | bash`).
    stdin_shells: list[str] = field(default_factory=list)
    # Targets of the redirections that write (`> file`), without quotes.
    writes: list[str] = field(default_factory=list)


def program(word: str) -> str:
    """Имя программы из слова команды: без каталога и суффикса `.exe`."""
    name = re.split(r"[\\/]", word)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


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


def computed_analysis_text(command: str) -> str:
    """Exclude literal stdin data only when the strict shell structure proves it is inert.

    Unknown stdin interpreters, pipelines and command substitutions keep the original text:
    data in those contexts could become a command or a computed argument.
    """
    # Mask only simple variable *values* for this structural check. Command substitutions and
    # computed heredoc receivers remain opaque; actual analysis still uses the original words.
    structural = re.sub(r"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\})", "VARIABLE", command)
    steps = strict_steps(structural)
    if steps is None or re.search(r"^[^\n]*\$[^\n]*<<", command, re.MULTILINE):
        return command
    if any(link.strip() in {"|", "|&"} for link, _ in steps):
        return command
    source, scripts, expanded, broken = _split_heredocs(command.replace("\\\n", ""))
    return command if broken else "\n".join([source, *scripts, *expanded])


def _parse(text: str, out: Parsed, depth: int) -> None:
    """Добавить в `out` simple commands и непрозрачные фрагменты текста `text`."""
    if depth > MAX_DEPTH:
        out.opaque.append(text)
        return
    joined = text.replace("\\\n", "")
    source, scripts, expanded, broken = _split_heredocs(joined)
    if broken:
        # Heredoc bodies cannot be told from commands: the whole text decides, towards a block.
        out.opaque.append(joined)
    for script in scripts:
        _parse(script, out, depth + 1)
    for body in expanded:
        _, substitutions, broken = _scan(body, quoting=False)
        if broken:
            out.opaque.append(body)
        for inner in substitutions:
            _parse(inner, out, depth + 1)
    text, substitutions, broken = _scan(source, quoting=True)
    if broken:
        out.opaque.append(source)
    for inner in substitutions:
        _parse(inner, out, depth + 1)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # _scan already dropped comments: shlex would also end a word at a `#` inside it.
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        out.opaque.append(source)
        return
    words: list[str] = []
    target = ""
    for token in [*tokens, ";"]:
        if not (token and set(token) <= set(SEPARATORS)):
            if not target:
                words.append(token)
            elif ">" in target:
                out.writes.append(token)
            target = ""
            continue
        # A redirection (`>`, `2>&1`, `&>`, `<<<`) keeps the command going: its target word and
        # descriptor number are not arguments. `<(`/`>(` open a substitution parsed above.
        redirect = next((i for i, char in enumerate(token) if char in "<>"), None)
        if redirect is None or token.endswith("("):
            _add_command(words, source, out, depth)
            words = []
            continue
        head = token[:redirect]
        if head.endswith("&") and not head.endswith("&&"):
            head = head[:-1]  # `&>`, not a background `&`
        if head:
            _add_command(words, source, out, depth)
            words = []
        elif words and FD_NUMBER.fullmatch(words[-1]):
            words.pop()
        target = token[redirect:]


def _split_heredocs(text: str) -> tuple[str, list[str], list[str], bool]:
    """Текст без операторов и тел heredoc, тела-скрипты, тела с подстановками и признак сбоя."""
    kept: list[str] = []
    scripts: list[str] = []
    expanded: list[str] = []
    stack: list[str] = []
    # (strip leading tabs, delimiter, literal body, stack depth at the operator)
    pending: list[tuple[bool, str, bool, int]] = []
    broken: tuple[str, list[str], list[str], bool] = (text, [], [], True)
    index = line_start = 0
    while index < len(text):
        top = stack[-1] if stack else ""
        char = text[index]
        word_start = index == 0 or text[index - 1] in WORD_EDGE
        step = 1
        if char == "\n" and pending:
            if top not in COMMAND_CONTEXTS or {op[3] for op in pending} != {len(stack)}:
                return broken
            line = text[line_start:index]
            to_shell = bool(SHELLS & {program(word) for word in WORD_BREAK.split(line)})
            kept.append(char)
            lines = text[index + 1 :].split("\n")
            used = 0
            for strip_tabs, delimiter, literal, _ in pending:
                start = used
                while used < len(lines):
                    row = lines[used].lstrip("\t") if strip_tabs else lines[used]
                    if row == delimiter:
                        break
                    used += 1
                body = "\n".join(lines[start:used])
                if used == len(lines):
                    # bash reads an unterminated heredoc to the end of input: the rest is commands.
                    scripts.append(body)
                    return "".join(kept), scripts, expanded, False
                used += 1
                target = scripts if to_shell else None if literal else expanded
                if target is not None:
                    target.append(body)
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
        elif top and char == CLOSERS[top]:
            if top == "((" and text[index + 1 : index + 2] != ")":
                return broken
            step = 2 if top == "((" else 1
            stack.pop()
            if any(op[3] > len(stack) for op in pending):
                return broken
        elif top in ARITHMETIC_CONTEXTS and text.startswith("<<", index):
            return broken
        elif top in COMMAND_CONTEXTS and text.startswith("<<<", index):
            step = 3
        elif top in COMMAND_CONTEXTS and text.startswith("<<", index):
            match = HEREDOC.match(text, index)
            # A delimiter that runs on into quotes or `$` is not decided ("" is in WORD_EDGE).
            if match is None or text[match.end() : match.end() + 1] not in WORD_EDGE:
                return broken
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
            return broken
        else:
            if char == "\n" and top in COMMAND_CONTEXTS:
                line_start = index + 1
            context, step = _heredoc_context(text, index, top)
            if context:
                stack.append(context)
        kept.append(text[index : index + step])
        index += step
    return ("".join(kept), scripts, expanded, False) if not stack else broken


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


def _scan(text: str, quoting: bool) -> tuple[str, list[str], bool]:
    """Текст без комментариев, тела `$(…)`, `` `…` ``, `<(…)`, `>(…)` и признак незакрытой конструкции."""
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
                return "".join(kept) + text[index:], bodies, True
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
    return "".join(kept), bodies, bool(quote)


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


def _add_command(words: list[str], source: str, out: Parsed, depth: int) -> None:
    """Записать simple command и разобрать то, что она исполняет сама."""
    start = 0
    while start < len(words) and (
        words[start] in KEYWORDS or ASSIGNMENT.fullmatch(words[start])
    ):
        start += 1
    argv = words[start:]
    if not argv:
        return
    out.commands.append(argv)
    if program(argv[0]) in PRINTERS:
        return
    names = [program(word) for word in argv]
    evaluator = next((i for i, name in enumerate(names) if name in EVALUATORS), None)
    if evaluator is not None:
        # Every later word was already parsed once here, so later evaluators add nothing.
        for word in argv[evaluator + 1 :]:
            _parse(word, out, depth + 1)
    if _reads_stdin(argv, names):
        out.opaque.append(source)
        out.stdin_shells.append(source)
    interpreter = next(
        (i for i, name in enumerate(names) if INTERPRETER.fullmatch(name)), None
    )
    if interpreter is not None:
        options = argv[interpreter + 1 :]
        code = [
            text
            for option, text in zip(options, options[1:])
            if CODE_OPTION.fullmatch(option)
        ]
        out.opaque.extend(code)
        out.code.extend(code)


def _reads_stdin(argv: list[str], names: list[str]) -> bool:
    """Оболочка без `-c`, у которой нет файла-скрипта или есть `-s`, читает команды из stdin."""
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
        self.heredocs: list[tuple[str, bool, bool, int]] = []
        self.links: list[str] = []
        self.redirects: list[tuple[str, str]] = []
        self.descriptors: list[str] = []
        self.owners: list[int] = []
        self.substitutions: list[str] = []
        self.substitution_owners: list[int] = []
        self.bodies: list[tuple[int, int, int, bool]] = []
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
            self.heredocs.append(
                (word, operator == "<<-", literal, len(self.redirects) - 1)
            )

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
        for delimiter, strip_tabs, literal, redirect in self.heredocs:
            body = self.index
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
            self.bodies.append((redirect, body, start, literal))
        self.heredocs = []


def strict_commands(command: str) -> list[list[str]] | None:
    """argv simple commands строгого лексера; None — команда вне его подмножества bash."""
    try:
        return StrictLexer(command).commands()
    except OutsideSubset:
        return None


def strict_steps(command: str) -> list[tuple[str, list[str]]] | None:
    """(разделители перед командой, argv) строгого лексера; None — команда вне подмножества."""
    lexer = StrictLexer(command)
    try:
        commands = lexer.commands()
    except OutsideSubset:
        return None
    return list(zip(lexer.links, commands))


def strict_redirections(command: str) -> list[tuple[str, str]] | None:
    """(оператор, цель) каждого перенаправления строгого лексера; None — команда вне подмножества."""
    lexer = StrictLexer(command)
    try:
        lexer.commands()
    except OutsideSubset:
        return None
    return lexer.redirects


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
