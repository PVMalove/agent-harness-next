#!/usr/bin/env python3
"""Что останется от строк после программы, которая печатает текст: `grep`, `cut`, `sed`, `awk`.

Так правило о секретах отличает `grep PORT .env` и `cut -d= -f1 .env`, которые секретов не покажут, от
`cat .env`. Понятны только простые выражения; остальные считаются пропускающими всё.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks.shell_parser import program
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    from shell_parser import program

SILENT = re.compile(
    r"-[a-zA-Z]*[qclL][a-zA-Z]*|--(?:quiet|silent|count|files-with(?:out)?-match(?:es)?)"
)
SUBSTITUTION = re.compile(
    r"s([/|#,:@!])((?:\\.|(?!\1).)*)\1((?:\\.|(?!\1).)*)\1([gpIi]*)"
)
AWK_FIELD = re.compile(r"\s*\{\s*print\s+\$(\d+)\s*;?\s*\}\s*")
JQ_NAMES = re.compile(r"(?:[^|]*\|)?\s*(?:keys(?:_unsorted)?(?:\[\])?|length)\s*")

# Строка на входе -> строка на выходе; None — программа её не печатает.
Filter = Callable[[str], Optional[str]]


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


def _short(args: List[str]) -> str:
    """Буквы коротких опций."""
    return "".join(word[1:] for word in args if re.fullmatch(r"-[A-Za-z]+", word))


def _value(args: List[str], *options: str) -> str:
    """Значение опции: `-d=`, `-d =`, `--delimiter==`; "" — её нет."""
    for index, word in enumerate(args):
        for option in options:
            if word == option:
                return "".join(args[index + 1 : index + 2])
            if word.startswith(option):
                return word[len(option) :].lstrip("=") or "="
    return ""


def _grep(name: str, args: List[str]) -> Filter:
    if any(SILENT.fullmatch(word) for word in args):
        return _nothing
    flags = _short(args)
    operands = [word for word in args if not word.startswith("-")]
    pattern = _value(args, "-e", "--regexp") or "".join(operands[:1])
    if name == "fgrep" or "F" in flags:
        pattern = re.escape(pattern)
    extended = name not in ("grep", "zgrep") or bool(set("EPF") & set(flags))
    expression = _expression(pattern, extended, "i" in flags)

    def keep(line: str) -> Optional[str]:
        if bool(expression.search(line)) == ("v" in flags):
            return None
        if "o" not in flags:
            return line
        return " ".join(match.group() for match in expression.finditer(line))

    return keep


def _cut(name: str, args: List[str]) -> Filter:
    delimiter = _value(args, "-d", "--delimiter")
    if _value(args, "-f", "--fields") != "1" or not delimiter:
        return _same
    return lambda line: line.split(delimiter)[0]


def _sed(name: str, args: List[str]) -> Filter:
    script = _value(args, "-e", "--expression") or next(
        (word for word in args if not word.startswith("-")), ""
    )
    found = SUBSTITUTION.fullmatch(script.strip())
    if found is None:
        return _same
    extended = bool(set("Er") & set(_short(args)))
    expression = _expression(found.group(2), extended, "i" in found.group(4).lower())
    replacement = found.group(3).replace("&", r"\g<0>")
    return lambda line: expression.sub(replacement, line)


def _awk(name: str, args: List[str]) -> Filter:
    script = next((word for word in args if "{" in word), "")
    found = AWK_FIELD.fullmatch(script)
    if found is None:
        return _same
    number, separator = int(found.group(1)), _value(args, "-F", "--field-separator")
    return lambda line: "".join(line.split(separator or None)[number - 1 : number])


def _jq(name: str, args: List[str]) -> Filter:
    return _nothing if any(map(JQ_NAMES.fullmatch, args)) else _same


FILTERS: Dict[str, Callable[[str, List[str]], Filter]] = {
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


def through(argv: List[str]) -> Filter:
    """Что программа делает со строкой: печатает, меняет или только использует."""
    name = program(argv[0]) if argv else ""
    if name not in FILTERS:
        return _same if name in WHOLE else _nothing
    try:
        return FILTERS[name](name, argv[1:])
    except (re.error, IndexError):
        return _same
