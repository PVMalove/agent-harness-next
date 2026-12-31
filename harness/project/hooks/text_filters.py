#!/usr/bin/env python3
"""Что останется от строк после программы, которая печатает текст: `grep`, `cut`, `sed`, `awk`.

Так правило о секретах отличает `grep PORT .env` и `cut -d= -f1 .env`, которые секретов не покажут, от
`cat .env`. Фильтр строится, только если понятны все опции и всё выражение. Иначе считается худшее:
при показе программа печатает каждую строку, а при правке файла на месте теряет её.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Callable, Dict, Iterator, List, NamedTuple, Optional

if TYPE_CHECKING:
    from harness.project.hooks.command_options import Args, options
    from harness.project.hooks.shell_parser import program
else:
    from command_options import (
        Args,
        options,
    )  # sibling in the installed hooks directory
    from shell_parser import program

# Строка на входе -> строка на выходе; None — программа её не печатает.
Filter = Callable[[str], Optional[str]]


class Unclear(Exception):
    """Опцию или выражение программы этот модуль не понимает."""


def _same(line: str) -> Optional[str]:
    return line


def _nothing(line: str) -> Optional[str]:
    return None


def _expression(text: str, extended: bool, ignore_case: bool) -> "re.Pattern[str]":
    """Выражение grep или sed; в базовом синтаксисе `+?|(){}` работают после `\\`."""
    if not extended:
        text = re.sub(
            r"\\?[+?|(){}]",
            lambda m: m.group()[1:] if m.group()[0] == "\\" else "\\" + m.group(),
            text,
        )
    text = text.replace("[[:space:]]", r"\s").replace("[:alnum:]", "A-Za-z0-9")
    return re.compile(text, re.I if ignore_case else 0)


def _read(args: List[str], values: str, known: str) -> Args:
    """Слова программы, у которой нет незнакомых опций."""
    found = Args(args, options(values))
    allowed = {name.rstrip("?") for name in options(f"{values} {known}")}
    if any(name not in allowed for name, _ in found.options):
        raise Unclear
    return found


NEAR = ("-A", "-B", "-C", "--after-context", "--before-context", "--context")
SEARCH_VALUES = "-e -m --regexp --max-count --color " + " ".join(NEAR)
SEARCH_KNOWN = (
    "-a -c -F -h -H -i -I -l -L -n -o -P -q -s -u -v -w -x --count --files-with-matches"
    " --files-without-match --fixed-strings --ignore-case --invert-match --line-buffered"
    " --line-number --line-regexp --no-filename --no-messages --null --only-matching --quiet --text"
    " --with-filename --word-regexp"
)
GREP_VALUES = SEARCH_VALUES + " --include --exclude --exclude-dir -d --directories"
GREP_KNOWN = SEARCH_KNOWN + (
    " -b -E -G -r -R -T -Z --basic-regexp --byte-offset --dereference-recursive --extended-regexp"
    " --initial-tab --perl-regexp --recursive --silent"
)
RG_VALUES = SEARCH_VALUES + (
    " -g --glob --iglob -t --type -T --type-not -d --max-depth -j --threads -M --max-columns --sort"
    " --sortr"
)
RG_KNOWN = SEARCH_KNOWN + (
    " -. -b -N -p -S --byte-offset --column --heading --hidden --no-heading --no-ignore"
    " --no-line-number --pretty --smart-case --trim --unrestricted --vimgrep"
)
SILENT = options(
    "-c -l -L -q --count --files-with-matches --files-without-match --quiet --silent"
)


def _grep(name: str, args: List[str], loses: bool) -> Filter:
    found = _searches(name, args)
    if any(option in SILENT for option, _ in found.options):
        return _nothing
    # Рядом с найденной строкой может стоять любая.
    return _same if found.given(*NEAR) else _matching(name, found)


def _searches(name: str, args: List[str]) -> Args:
    own = name in ("ack", "ag", "rg")
    return _read(
        args, RG_VALUES if own else GREP_VALUES, RG_KNOWN if own else GREP_KNOWN
    )


def finds(argv: List[str], text: str) -> bool:
    """Найдёт ли `grep` или `rg` в тексте хоть одну строку; непонятный вызов находит."""
    name = program(argv[0])
    try:
        keep = _matching(name, _searches(name, argv[1:]))
    except (Unclear, re.error, IndexError):
        return True
    return any(keep(line) is not None for line in text.splitlines())


def _matching(name: str, found: Args) -> Filter:
    """Строки, которые подходят под выражение, без соседних."""
    patterns = found.given("-e", "--regexp") or found.operands[:1]
    if name == "fgrep" or found.has("--fixed-strings", "-F"):
        patterns = list(map(re.escape, patterns))
    extended = (
        name not in ("grep", "zgrep")
        or found.has("--extended-regexp", "-E")
        or found.has("--perl-regexp", "-P")
        or found.has("--fixed-strings", "-F")
    )
    text = "|".join(
        _expression(pattern, extended, False).pattern for pattern in patterns
    )
    if found.has("--word-regexp", "-w"):
        text = rf"\b(?:{text})\b"
    if found.has("--line-regexp", "-x"):
        text = rf"^(?:{text})$"
    ignore = found.has("--ignore-case", "-i") or found.has("--smart-case", "-S")
    expression = re.compile(text, re.I if ignore else 0)
    inverted = found.has("--invert-match", "-v")
    only = found.has("--only-matching", "-o")

    def keep(line: str) -> Optional[str]:
        if bool(expression.search(line)) == inverted:
            return None
        if not only:
            return line
        return " ".join(match.group() for match in expression.finditer(line))

    return keep


def _cut(name: str, args: List[str], loses: bool) -> Filter:
    found = _read(args, "-d -f --delimiter --fields", "-s --only-delimited")
    fields, delimiter = found.given("-f", "--fields"), found.given("-d", "--delimiter")
    if fields != ["1"] or not delimiter or not delimiter[0]:
        raise Unclear
    return lambda line: line.split(delimiter[0])[0]


# --- sed ---


class Command(NamedTuple):
    """Одна команда sed: к каким строкам она относится и что с ними делает."""

    # None — ко всем; у номера строки неизвестно, на какую он попадёт (`unsure`).
    where: Optional["re.Pattern[str]"]
    unsure: bool
    does: str
    change: Filter


ADDRESS = re.compile(r"\s*(?:/((?:\\.|[^/])*)/(I?)|(\d+|\$)(?:,(?:\d+|\$|\+\d+))?)?\s*")
SUBSTITUTION = re.compile(
    r"s([/|#,:@!%_])((?:\\.|(?!\1).)*)\1((?:\\.|(?!\1).)*)\1([gpIi\d]*)"
)
ADDS_TEXT = re.compile(r"[ai](?:\\\s*|\s*)[^\n]*")
SEPARATOR = re.compile(r"\s*(?:[;\n]\s*|$)")


def _replacement(text: str) -> str:
    """Замена sed в записи Python; `\\U` и `\\L` меняют регистр, их Python не знает."""
    if re.search(r"\\[A-Za-z]", re.sub(r"\\[nt\\]", "", text)):
        raise Unclear
    text = re.sub(r"\\(.)|&", lambda m: m.group() if m.group(1) else r"\g<0>", text)
    return text.replace(r"\&", "&").replace(r"\/", "/")


def _commands(script: str, extended: bool) -> Iterator[Command]:
    index = 0
    while index < len(script.rstrip()):
        address = ADDRESS.match(script, index)
        assert address is not None
        index = address.end()
        where = None
        if address.group(1) is not None:
            where = _expression(address.group(1), extended, bool(address.group(2)))
        unsure = address.group(3) is not None
        if found := SUBSTITUTION.match(script, index):
            _, old, new, flags = found.groups()
            expression = _expression(old, extended, "i" in flags.lower())
            into = _replacement(new)
            yield Command(
                where, unsure, "p" if "p" in flags else "s", _changer(expression, into)
            )
        elif script[index] in "dp":
            does = script[index]
            yield Command(where, unsure, does, _nothing if does == "d" else _same)
            found = re.compile(".").match(script, index)
        elif found := ADDS_TEXT.match(script, index):
            yield Command(where, unsure, "s", _same)
        else:
            raise Unclear
        assert found is not None
        end = SEPARATOR.match(script, found.end())
        if end is None:
            raise Unclear
        index = end.end()


def _changer(expression: "re.Pattern[str]", into: str) -> Filter:
    expression.sub(into, "")  # неверная замена видна сразу
    return lambda line: expression.sub(into, line)


def _sed(name: str, args: List[str], loses: bool) -> Filter:
    found = _read(
        args,
        "-e --expression -i?",
        "-E -n -r -s -u -z --regexp-extended --quiet --silent --in-place --posix",
    )
    scripts = found.given("-e", "--expression") or found.operands[:1]
    extended = found.has("--regexp-extended", "-E") or found.has("", "-r")
    commands = [c for script in scripts for c in _commands(script, extended)]
    quiet = found.has("--quiet", "-n") or found.has("--silent")

    def run(line: str) -> Optional[str]:
        printed: List[str] = []
        now: Optional[str] = line
        for command in commands:
            if now is None or (command.where and not command.where.search(now)):
                continue
            if command.unsure:
                # Номер строки неизвестен: при показе печатается всё, при правке пропадает всё.
                if command.does != "p" and not loses:
                    continue
            now = command.change(now)
            if command.does == "p" and now is not None:
                printed.append(now)
        printed += [] if quiet or now is None else [now]
        return "\n".join(printed) if printed else None

    return run


AWK = re.compile(
    r"\s*(?:/((?:\\.|[^/])*)/)?\s*(?:\{\s*print(?:\s+(\$\d+(?:\s*,\s*\$\d+)*))?\s*;?\s*\})?\s*"
)


def _awk(name: str, args: List[str], loses: bool) -> Filter:
    found = _read(args, "-F --field-separator", "")
    script = AWK.fullmatch("".join(found.operands[:1]))
    if script is None:
        raise Unclear
    where = _expression(script.group(1) or "", True, False)
    numbers = [int(n) for n in re.findall(r"\d+", script.group(2) or "$0")]
    separator = "".join(found.given("-F", "--field-separator")) or None

    def run(line: str) -> Optional[str]:
        if not where.search(line):
            return None
        fields = [line, *line.split(separator)]
        return " ".join(fields[number] for number in numbers if number < len(fields))

    return run


JQ_NAMES = re.compile(r"(?:[^|]*\|)?\s*(?:keys(?:_unsorted)?(?:\[\])?|length)\s*")


def _jq(name: str, args: List[str], loses: bool) -> Filter:
    if any(map(JQ_NAMES.fullmatch, args)):
        return _nothing
    raise Unclear


FILTERS: Dict[str, Callable[[str, List[str], bool], Filter]] = {
    **dict.fromkeys(("grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack"), _grep),
    **dict.fromkeys(("sed", "gsed"), _sed),
    **dict.fromkeys(("awk", "gawk", "mawk", "nawk"), _awk),
    **dict.fromkeys(("jq", "yq"), _jq),
    "cut": _cut,
}
# Печатают всё, что прочитали, пусть и в другом виде.
WHOLE = frozenset(
    "base32 base64 bat batcat bzip2 cat column diff echo fmt fold gc get-content gzip hd head hexdump"
    " less more nl od paste perl printf rev ruby select-string sls sort strings tac tail tar tee tr"
    " type uniq write-host write-output xargs xxd xz zstd".split()
)


def through(argv: List[str], loses: bool = False) -> Filter:
    """Что программа делает со строкой: печатает, меняет или только использует.

    С `loses` вопрос другой: что останется от строки в файле, который программа правит на месте."""
    name = program(argv[0]) if argv else ""
    if name not in FILTERS:
        return _same if name in WHOLE else _nothing
    try:
        return FILTERS[name](name, argv[1:], loses)
    except (Unclear, re.error, IndexError):
        return _nothing if loses else _same
