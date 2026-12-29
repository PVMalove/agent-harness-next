#!/usr/bin/env python3
"""Разбор Bash-команды PreToolUse-хуков: merge-блок и ветка создаваемого PR/MR.

`python pr_commands.py merge` читает payload хука из stdin и завершается с кодом 2, если в
`tool_input.command` есть merge PR/MR (`gh pr merge`, `glab mr merge|accept`) и команда не
состоит целиком из инертных simple commands строгого лексера, а merge-текст стоит не только в
данных heredoc, которые `cat` или `tee` пишет в файл (fail closed, `merge_blocked`).
`qa-gate-state.py` импортирует модуль, чтобы найти ветку создаваемого PR/MR (`create_heads`),
`direct_commits.py` — чтобы найти вызовы `git commit`/`git push` (`parse`, `strict_steps`).
"""

from __future__ import annotations

import fnmatch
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
        CODE_OPTION as CODE_OPTION,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        HEREDOC as HEREDOC,
        INTERPRETER as INTERPRETER,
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
        computed_analysis_text as computed_analysis_text,
        expand_literals as expand_literals,
        parse as parse,
        positions as positions,
        program as program,
        strict_commands as strict_commands,
        strict_redirections as strict_redirections,
        strict_steps as strict_steps,
        variable_steps as variable_steps,
    )
elif __package__:
    from .shell_parser import (
        ARITHMETIC_CONTEXTS as ARITHMETIC_CONTEXTS,
        ASSIGNMENT as ASSIGNMENT,
        ASSIGNMENT_WORD as ASSIGNMENT_WORD,
        CLOSERS as CLOSERS,
        CODE_OPTION as CODE_OPTION,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        HEREDOC as HEREDOC,
        INTERPRETER as INTERPRETER,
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
        computed_analysis_text as computed_analysis_text,
        expand_literals as expand_literals,
        parse as parse,
        positions as positions,
        program as program,
        strict_commands as strict_commands,
        strict_redirections as strict_redirections,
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
        CODE_OPTION as CODE_OPTION,
        COMMAND_CONTEXTS as COMMAND_CONTEXTS,
        COMMAND_SEPARATORS as COMMAND_SEPARATORS,
        EVALUATORS as EVALUATORS,
        FD_NUMBER as FD_NUMBER,
        HEREDOC as HEREDOC,
        INTERPRETER as INTERPRETER,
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
        computed_analysis_text as computed_analysis_text,
        expand_literals as expand_literals,
        parse as parse,
        positions as positions,
        program as program,
        strict_commands as strict_commands,
        strict_redirections as strict_redirections,
        strict_steps as strict_steps,
        variable_steps as variable_steps,
    )

if _SHELL_PARSER_COMPLETE is not True:
    raise ImportError("shell_parser.py is truncated")

# No word boundaries: a strict superset of the substring the hook matched before #443.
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
API_CLIENT_TEXT = re.compile(r"\b(?:curl|gh|glab|wget)\b")
API_MERGE_TARGET = re.compile(f"{API_ENDPOINT_TEXT}|{API_MUTATION_TEXT}")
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
    # The client of an unparsed text is unknown.
    "": re.compile(f"{FIELD_BODY}|{CURL_BODY}|{WGET_BODY}"),
}
# The hook's check before #443, on the raw payload: whatever it blocked stays blocked.
LEGACY_MERGE = re.compile(r'"command"\s*:\s*"[^"]*gh pr merge')
# Exempt from the merge floor: programs that only print, count or search their text...
INERT_PROGRAMS = frozenset(
    {
        ":",
        "cat",
        "echo",
        "egrep",
        "fgrep",
        "grep",
        "head",
        "printf",
        "tail",
        "true",
        "wc",
    }
)
# ...and subcommands that carry text (a message, a title, a body) without running it.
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
# Heredoc data (`_merge_outside_data`): programs that copy a heredoc into a file, the operators
# that send their stdout to one, and the redirections an inert reader may have.
DATA_WRITERS = frozenset({"cat", "tee"})
FILE_OUTPUTS = frozenset({">", ">>", ">|"})
READ_REDIRECTIONS = frozenset({"<", "<<", "<<-", "<<<"})
# The last part of /dev/stdin and the like: a written path that ends so may be a descriptor.
STREAM_NAMES = frozenset({"stdin", "stdout", "stderr"})
# Splits a word into the tokens that may name a written file or a program: at every character
# that ends a shell word (blanks, `;&|<>()`, a backquote) or that quote removal drops (quotes,
# `$'`, `$"`, `\`), and at `=` and `,`.
PATTERN_SPLIT = re.compile(r"(?:\$?['\"]|[\s();&|<>=,\\`])+")
# An extglob operator: before the split it becomes `*(`, a pattern that names any name.
EXTGLOB = re.compile(r"[?*+@!]\(")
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
# A create fragment that tokens cannot decide may name its branch with one of these flags.
HEAD_OPTION_TEXT = re.compile(
    r"--head|--source-branch|source_branch|(?<![^\s'\"])-[A-Za-z]*[sH]"
)
# `gh pr create` and `glab mr create` shorthands that take a value; in a pflag cluster such
# a flag ends it.
GH_VALUE_SHORTS = frozenset("aBbFHlmprRtT")
GLAB_VALUE_SHORTS = frozenset("abdHilmRst")


def _inert(argv: list[str]) -> bool:
    """Инертна ли simple command: программа allowlist по точному имени или текстовая подкоманда."""
    return (
        argv[0] in INERT_PROGRAMS
        or tuple(argv[:2]) in TEXT_COMMANDS
        or tuple(argv[:3]) in TEXT_COMMANDS
    )


def fully_inert(command: str) -> bool:
    """Строгий лексер принял команду, и каждая её simple command — инертная из allowlist."""
    commands = strict_commands(command)
    return commands is not None and all(_inert(argv) for argv in commands)


def _merge_floor(command: str) -> bool:
    """Есть ли merge-текст в команде или в ней же без переносов `\\` + перевод строки."""
    return bool(
        MERGE_FLOOR.search(command) or MERGE_FLOOR.search(command.replace("\\\n", ""))
    )


def _shlex_words(command: str) -> list[str]:
    """Слова команды по shlex, прочитанные до первой ошибки разбора."""
    lexer = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    words: list[str] = []
    try:
        for word in lexer:
            words.append(word)
    except ValueError:
        pass  # an unterminated quote: the words before it still decide
    return words


def _names_merge(words: list[str]) -> bool:
    """Образуют ли слова merge: gh,pr,merge, glab,mr,merge|accept или merge-текст в одном слове."""
    for index, word in enumerate(words):
        name, action = program(word), words[index + 1 : index + 3]
        if (
            MERGE_FLOOR.search(word)
            or (name == "gh" and action == ["pr", "merge"])
            or (name == "glab" and action in (["mr", "merge"], ["mr", "accept"]))
        ):
            return True
    return False


def _piped(link: str) -> bool:
    """Есть ли в разделителях между командами конвейер `|` или `|&`."""
    return "|" in link.replace("||", "")


def _data_path(path: str) -> bool:
    """Пишет ли вывод в обычный файл: `/dev/null` или путь без шаблона, устройства и дескриптора.

    Не обычный файл — пустое имя после последнего `/`, шаблон (`*`, `?`, `[`, `{`), путь в
    `/dev/` или `/proc/` и имя, которое после `cd` может оказаться дескриптором: цифры или
    `stdin`, `stdout`, `stderr`. Устройства и потоки сравниваются без учёта регистра: на
    файловой системе без учёта регистра (Windows, macOS) `/DEV/tty` — это `/dev/tty`.
    """
    if path == "/dev/null":
        return True
    folded = path.casefold()
    name = folded.rsplit("/", 1)[-1]
    return not (
        not name
        or name.isdigit()
        or name in STREAM_NAMES
        or any(char in path for char in "*?[{\0")
        or folded.startswith(("/dev/", "/proc/"))
    )


def _written_files(
    argv: list[str], redirects: list[tuple[str, str, str]], piped: bool
) -> list[str] | None:
    """Файлы, в которые simple command пишет свой heredoc как данные; None — она не писатель.

    Писатель — ровно `cat` или `tee` вне конвейера, без слов с `{` (так bash пишет `{fd}>`).
    Его перенаправления (оператор, цель, номер дескриптора) — heredoc без номера и вывод в файл
    (`>`, `>>`, `>|`) без номера или с номером 1; хотя бы один вывод есть. Файлы — цели вывода,
    а у `tee` ещё её операнды (после `--` — все слова); каждый файл — `_data_path`. `/dev/null`
    в ответ не входит.
    """
    if argv[0] not in DATA_WRITERS or piped or any("{" in word for word in argv):
        return None
    files: list[str] = []
    for operator, target, descriptor in redirects:
        if operator in ("<<", "<<-") and not descriptor:
            continue
        if operator not in FILE_OUTPUTS or descriptor not in ("", "1"):
            return None
        files.append(target)
    if not files:
        return None
    if argv[0] == "tee":
        options = True
        for word in argv[1:]:
            if options and word == "--":
                options = False
            elif not options or word == "-" or not word.startswith("-"):
                files.append(word)
    if not all(_data_path(path) for path in files):
        return None
    return [path for path in files if path != "/dev/null"]


def _named_elsewhere(owners: set[int], owner: int) -> bool:
    """Есть ли среди `owners` часть команды не от `owner`."""
    return len(owners) > (owner in owners)


def _data_candidates(command: str, lexer: StrictLexer) -> list[tuple[int, int, int]]:
    """(владелец, начало, конец) тел с merge-текстом, которые могут быть данными.

    Такое тело — у heredoc `<<`/`<<-` с разделителем в кавычках, без номера дескриптора и у
    simple command с argv.
    """
    return [
        (lexer.owners[redirect], start, end)
        for redirect, start, end, literal in lexer.bodies
        if literal
        and not lexer.descriptors[redirect]
        and lexer.owners[redirect] >= 0
        and _merge_floor(command[start:end])
    ]


def _owned_redirects(
    lexer: StrictLexer, count: int
) -> list[list[tuple[str, str, str]]]:
    """Перенаправления (оператор, цель, номер дескриптора) каждой из `count` simple commands."""
    owned: list[list[tuple[str, str, str]]] = [[] for _ in range(count)]
    for (operator, target), descriptor, owner in zip(
        lexer.redirects, lexer.descriptors, lexer.owners
    ):
        if owner >= 0:
            owned[owner].append((operator, target, descriptor))
    return owned


def _inert_reader(
    argv: list[str], redirects: list[tuple[str, str, str]], piped: bool
) -> bool:
    """Инертный читатель вне конвейера: он печатает, считает или публикует то, что называет.

    Его перенаправления — только чтение или `/dev/null`.
    """
    return (
        _inert(argv)
        and not piped
        and all(
            operator in READ_REDIRECTIONS or target == "/dev/null"
            for operator, target, _ in redirects
        )
    )


def _naming_parts(
    command: str,
    lexer: StrictLexer,
    commands: list[list[str]],
    owned: list[list[tuple[str, str, str]]],
    piped: list[bool],
) -> list[tuple[int, str, bool]]:
    """(владелец, текст, слово ли это программы) частей команды, которые могут что-то назвать.

    Части — цели перенаправлений без simple command (владелец -1), слова и цели
    перенаправлений каждой simple command, кроме инертных читателей (`_inert_reader`), и тела
    всех heredoc.
    """
    parts = [
        (owner, target, False)
        for (_, target), owner in zip(lexer.redirects, lexer.owners)
        if owner < 0
    ]
    for index, argv in enumerate(commands):
        if _inert_reader(argv, owned[index], piped[index]):
            continue
        parts += [(index, word, position == 0) for position, word in enumerate(argv)]
        parts += [(index, target, False) for _, target, _ in owned[index]]
    parts += [
        (lexer.owners[redirect], command[start:end], False)
        for redirect, start, end, _ in lexer.bodies
    ]
    return parts


def _glob_regexes(pattern: str) -> set[re.Pattern[str]]:
    """Регулярные выражения для надмножества имён, которые может назвать токен `pattern`.

    Токен без `*`, `?`, `[` совпадает с именем целиком. Шаблон — с любой подстрокой имени:
    `*` — любая строка, `?` — любой символ, а всё от первой `[` — ровно один любой символ. В
    записанном имени `[` нет (`_data_path`), поэтому шаблон называет его только скобочным
    выражением, а оно совпадает ровно с одним символом и может продолжаться за границей токена
    (`m.[s=]h` делится на `m.[s` и `]h`). Синтаксис внутри скобок (`!`, `^`, диапазоны,
    `[:lower:]`, `[=s=]`, `[.s.]`) не разбирается. Регистр не различается; второе выражение
    строится по `casefold` шаблона.
    """
    head, bracket, _ = pattern.partition("[")
    if bracket or "*" in head or "?" in head:
        head = "*" + head + ("?" if bracket else "") + "*"
    return {
        re.compile(fnmatch.translate(text), re.IGNORECASE)
        for text in (head, head.casefold())
    }


class _Mentions:
    """Что называют части команды (`_naming_parts`), по их владельцам.

    Файл называет подстрока его имени или шаблон с `*`, `?`, `[` (`_glob_regexes`); extglob
    `?(`, `+(`, `@(`, `!(` читается как `*(`; любое слово с `{` называет всё; программу
    писателя и `exec` называет отдельное слово. Имена файлов и шаблоны сравниваются без учёта
    регистра: на файловой системе без учёта регистра (Windows, macOS) `M.SH` и `m.sh` — один
    файл. Шаблон сравнивается и с исходным именем, и с его `casefold`: `casefold` меняет длину
    (`ß` → `ss`), а `?` совпадает с одним символом.

    Шаблоны — надмножество раскрытия путей bash при любом разбиении слова. Пусть bash раскрывает
    слово в путь с записанным именем. В имени нет `*`, `?`, `[` (`_data_path`), поэтому первый
    элемент шаблона в последнем компоненте слова стоит вне кавычек и без `\\`. PATTERN_SPLIT
    режет по каждому символу, которым кончается слово или который снимает удаление кавычек,
    поэтому токен с этим элементом лежит в последнем компоненте, а до элемента в нём только
    обычные символы, совпавшие с символами имени подряд. Дальше до первой `[` идут обычные
    символы, `*` и `?`, а `[` совпадает с одним символом, поэтому шаблон токена
    (`_glob_regexes`) совпадает с подстрокой имени, какие бы символы рядом ни отрезало
    разбиение.
    """

    def __init__(self, parts: list[tuple[int, str, bool]]) -> None:
        self.texts: dict[int, list[str]] = {}
        self.braces: set[int] = set()
        self.patterns: list[tuple[int, set[re.Pattern[str]]]] = []
        self.words: dict[str, set[int]] = {}
        for owner, text, program_word in parts:
            self.texts.setdefault(owner, []).append(text.casefold())
            for token in PATTERN_SPLIT.split(EXTGLOB.sub("*(", text)):
                last = token.rsplit("/", 1)[-1]
                if "{" in token:
                    self.braces.add(owner)
                elif any(char in token for char in "*?["):
                    self.patterns.append((owner, _glob_regexes(last)))
                if last == "exec" or (last in DATA_WRITERS and not program_word):
                    self.words.setdefault(last, set()).add(owner)
        # A name holds no "\0", so it occurs in the joined parts as often as in the parts together.
        self.total = "\0".join(text.casefold() for _, text, _ in parts)

    def name_writer(self, owner: int, program: str, files: list[str]) -> bool:
        """Называет ли часть не от `owner` записанные им `files`, его `program` или `exec`."""
        bases = [path.rsplit("/", 1)[-1] for path in files]
        names = [base.casefold() for base in bases]
        spellings = {*bases, *names}
        own = "\0".join(self.texts.get(owner, []))
        return (
            _named_elsewhere(self.braces, owner)
            or any(
                _named_elsewhere(self.words.get(word, set()), owner)
                for word in ("exec", program)
            )
            or any(self.total.count(name) > own.count(name) for name in names)
            or any(
                regex.match(name)
                for other, regexes in self.patterns
                if other != owner
                for regex in regexes
                for name in spellings
            )
        )


def _outside_data(
    command: str, candidates: list[tuple[int, int, int]], data: set[int]
) -> str:
    """Текст команды без тел из `candidates`, владелец которых в `data`."""
    rest: list[str] = []
    position = 0
    for owner, start, end in candidates:
        if owner in data:
            rest.append(command[position:start])
            position = end
    rest.append(command[position:])
    return "".join(rest)


def _merge_outside_data(command: str) -> bool:
    """Стоит ли merge-текст команды вне данных heredoc: True — запрет (fail closed).

    Данные — тело-кандидат (`_data_candidates`), которое владелец пишет в файл
    (`_written_files`), если другая часть команды (`_naming_parts`) не называет ни записанный
    файл, ни программу писателя, ни `exec` (`_Mentions`). Команда разрешается, только если
    строгий лексер её принял, вне тел-данных merge-текста нет и слова строгого лексера merge
    не образуют.
    """
    lexer = StrictLexer(command)
    try:
        commands = lexer.commands()
    except OutsideSubset:
        return True
    candidates = _data_candidates(command, lexer)
    if not candidates:
        return True
    links = [*lexer.links, ""]
    piped = [_piped(links[i]) or _piped(links[i + 1]) for i in range(len(commands))]
    owned = _owned_redirects(lexer, len(commands))
    mentions = _Mentions(_naming_parts(command, lexer, commands, owned, piped))
    data: set[int] = set()
    for owner in {owner for owner, _, _ in candidates}:
        files = _written_files(commands[owner], owned[owner], piped[owner])
        if files is not None and not mentions.name_writer(
            owner, commands[owner][0], files
        ):
            data.add(owner)
    return _merge_floor(_outside_data(command, candidates, data)) or any(
        _names_merge(argv) for argv in commands
    )


def _reads_only(args: list[str], client: str = "") -> bool:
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


def _names_api_merge(text: str) -> bool:
    """Есть ли в тексте клиент API и адрес или мутация слияния, в том числе на разных строках."""
    return bool(API_CLIENT_TEXT.search(text)) and any(
        map(API_MERGE_TARGET.search, (text, SUBSTITUTION.sub("X", text)))
    )


def _api_merge(command: str) -> bool:
    """Сливает ли команда PR/MR или ветку вызовом API: `PUT …/pulls/5/merge`, `…/merges`,
    GraphQL-мутация. Чтение `GET …/pulls/5/merge` (слит ли PR) слиянием не считается."""
    if not _names_api_merge(command.replace("\\\n", " ")):
        return False
    parsed = parse(command)
    known = SUBSTITUTION.sub("X", command)
    commands = parsed.commands + (parse(known).commands if known != command else [])
    for argv in commands:
        for start in positions(argv):
            args = argv[start + 1 :]
            client = program(argv[start])
            if client not in API_CLIENTS:
                continue
            if any(arg.rstrip("/").endswith("graphql") for arg in args) and any(
                map(API_MERGE_MUTATION.search, args)
            ):
                return True
            if any(map(API_MERGE_PATH.fullmatch, args)) and not _reads_only(
                args, client
            ):
                return True
    unread = [text for text in parsed.opaque if text not in parsed.code]
    if parsed.stdin_shells:
        unread.append(command)
    return any(
        _names_api_merge(text) and not _reads_only(text.split()) for text in unread
    )


def merge_blocked(command: str) -> bool:
    """Запретить ли команду: слияние через API (`_api_merge`), merge-текст вне полностью
    инертной команды и вне данных heredoc (`_merge_outside_data`) или merge по словам.

    Слова берутся у строгого лексера, а если он команду не принял — у shlex; так ловится
    merge, разбитый кавычками, которого нет в тексте команды.
    """
    if _api_merge(command):
        return True
    if _merge_floor(command):
        return not fully_inert(command) and _merge_outside_data(command)
    commands = strict_commands(command)
    groups = [_shlex_words(command)] if commands is None else commands
    return any(_names_merge(words) for words in groups)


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
    """Whether bash would create a PR/MR running `command`, decided on the parsed command (#1321).

    Only a simple command that runs `gh pr create`, `glab mr create` or a `glab api` POST to
    `merge_requests` counts, also inside `bash -c` and chains. The same text as an argument of
    `grep`/`rg`/`echo`, in a heredoc body handed to a program as data or in the code of
    `python -c` is data, but only when the strict lexer reads the whole command: text it cannot
    read (comments, `$`, backquotes, groups, unclosed quotes) or a shell reading its commands from
    stdin still counts as a create, as before the parse. The gate fails closed.
    """
    if not CREATE_TEXT.search(command):
        return False
    # A `\` before a newline is a continuation for the lexers but plain text in a comment or a
    # quoted heredoc body, so neither can prove where the data ends: decide as before the parse.
    if "\\\n" in command or strict_commands(command) is None:
        return True
    parsed = parse(command)
    if any(
        _create_argv(argv, start)
        for argv in parsed.commands
        for start in positions(argv)
    ):
        return True
    # Text a shell may read from stdin can run, whatever program printed it: decide on all of it.
    if parsed.stdin_shells and CREATE_TEXT.search(command):
        return True
    return any(
        CREATE_TEXT.search(fragment)
        for fragment in parsed.opaque
        if fragment not in parsed.code
    )


def create_heads(command: str) -> set[str | None]:
    """Ветки PR/MR, которые создаёт команда: None — ветка checkout, "" — ветку не определить.

    Ветка берётся из argv самой create-команды (или её алиаса `new`): у gh — `-H`/`--head`
    (без префикса `owner:`), у glab — `-s`/`--source-branch`; glab `-H`/`--head` задаёт
    репозиторий, а не ветку. Create-текст в непрозрачном фрагменте даёт "", если во фрагменте
    есть флаг ветки, иначе None. Ветка глобального разбора QA gate до #443 (`_legacy_head`)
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
    heads.update(
        "" if HEAD_OPTION_TEXT.search(fragment) else None
        for fragment in parsed.opaque
        if CREATE_TEXT.search(fragment)
    )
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
    чтобы нераспознанный ввод с merge-текстом блокировался (fail closed). Payload, который
    блокировала проверка до #443, блокируется, даже если в команде merge-текста нет.
    """
    try:
        data: object = json.loads(raw)
    except ValueError:
        data = None
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 2 if MERGE_FLOOR.search(raw) else 0
    if LEGACY_MERGE.search(raw) and not _merge_floor(command):
        return 2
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
