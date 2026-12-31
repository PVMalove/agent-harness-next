#!/usr/bin/env python3
"""Какие файлы выберет `find`: разбор выражения и его проверка на одном файле.

Правила спрашивают не «что выберет find», а «дойдёт ли он до этого файла». Условия по имени и пути
проверяются точно, а результат остальных (`-mtime`, `-size`, `-user`) неизвестен: тогда файл считается
выбранным. `-not -path './.claude/*'` и `-prune` поэтому исключают файл, а `-mtime +7` — нет.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatchcase
from itertools import takewhile
from typing import Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# Пишут список файлов в файл, который названы следующим словом.
SAVES = frozenset({"-fprint", "-fprint0", "-fprintf", "-fls"})
PRINTS = frozenset({"-print", "-print0", "-printf", "-ls"})
ALONE = frozenset(
    "-daystart -delete -depth -empty -executable -false -follow -ignore_readdir_race -ls -mount"
    " -nogroup -noleaf -nouser -print -print0 -prune -quit -readable -true -writable -xdev -d".split()
)
BY_NAME = frozenset({"-name", "-iname"})
BY_PATH = frozenset({"-path", "-ipath", "-wholename", "-iwholename"})
BY_REGEX = frozenset({"-regex", "-iregex"})
# Может ли условие быть верным и может ли быть неверным.
Truth = Tuple[bool, bool]
MAYBE: Truth = (True, True)


class Node(NamedTuple):
    """Часть выражения: `and`, `or`, `not` или условие со своими словами."""

    kind: str
    parts: Tuple["Node", ...] = ()
    words: Tuple[str, ...] = ()


class Search:
    """Одна команда `find`: каталоги и выражение."""

    def __init__(self, args: Sequence[str]) -> None:
        words = list(args)
        while words and re.fullmatch(r"-[HLP]|-O\d", words[0]):
            words.pop(0)
        self.starts = list(takewhile(lambda w: w[:1] not in ("-", "(", "!"), words))
        self.tests = words[len(self.starts) :]
        self.starts = self.starts or ["."]
        self.actions: List[Tuple[str, ...]] = []
        self.limits: Dict[str, int] = {}
        self._rest = list(self.tests)
        self._root = self._either()

    # --- разбор ---

    def _either(self) -> Node:
        parts = [self._every()]
        while self._rest[:1] and self._rest[0] in ("-o", "-or", ","):
            self._rest.pop(0)
            parts.append(self._every())
        return Node("or", tuple(parts))

    def _every(self) -> Node:
        parts = []
        while self._rest and self._rest[0] not in ("-o", "-or", ",", ")"):
            if self._rest[0] in ("-a", "-and"):
                self._rest.pop(0)
            else:
                parts.append(self._one())
        return Node("and", tuple(parts))

    def _one(self) -> Node:
        word = self._rest.pop(0)
        if word in ("!", "-not"):
            return Node("not", (self._one(),) if self._rest else ())
        if word == "(":
            found = self._either()
            if self._rest[:1] == [")"]:
                self._rest.pop(0)
            return found
        if word in RUNS:
            own = list(takewhile(lambda w: w not in (";", "+"), self._rest))
            del self._rest[: len(own) + 1]
        else:
            count = 0 if word in ALONE else 2 if word == "-fprintf" else 1
            own, self._rest = self._rest[:count], self._rest[count:]
        if word in ("-maxdepth", "-mindepth") and own and own[0].isdigit():
            self.limits[word] = int(own[0])
        node = Node("test", (), (word, *own))
        if word in RUNS or word in SAVES or word in PRINTS or word == "-delete":
            self.actions.append(node.words)
        return node

    # --- проверка ---

    def reaches(
        self, action: Tuple[str, ...], start: str, relative: str, real: str
    ) -> bool:
        """Дойдёт ли действие до файла `relative` каталога `start`; `real` — его настоящий путь."""
        depth = 0 if relative == "." else relative.count("/") + 1
        if (
            not self.limits.get("-mindepth", 0)
            <= depth
            <= self.limits.get("-maxdepth", depth)
        ):
            return False
        steps = [] if relative == "." else relative.split("/")
        # С `-delete` обход идёт снизу вверх, и `-prune` ничего не исключает.
        if not any(
            done[0] in ("-delete", "-depth") for done in self._words(self._root)
        ):
            for size in range(len(steps)):
                folder = "/".join(steps[:size]) or "."
                up = os.path.normpath(os.path.join(real, *[".."] * (len(steps) - size)))
                if ("-prune",) in self._hits(start, folder, up)[1]:
                    return False
        return action in self._hits(start, relative, real)[0]

    def _words(self, node: Node) -> List[Tuple[str, ...]]:
        if node.kind == "test":
            return [node.words]
        return [words for part in node.parts for words in self._words(part)]

    def _hits(
        self, start: str, relative: str, real: str
    ) -> Tuple[Set[Tuple[str, ...]], Set[Tuple[str, ...]]]:
        """Действия, до которых проверка файла может дойти, и те, до которых дойдёт точно."""
        # find пишет путь через `/` и в Windows, поэтому `os.path.join` здесь не подходит.
        text = start if relative == "." else f"{start.rstrip('/')}/{relative}"
        may: Set[Tuple[str, ...]] = set()
        must: Set[Tuple[str, ...]] = set()

        def check(node: Node, sure: bool) -> Truth:
            if node.kind == "test":
                may.add(node.words)
                if sure:
                    must.add(node.words)
                return _test(node.words, text, real)
            if node.kind == "not":
                yes, no = check(node.parts[0], sure) if node.parts else MAYBE
                return no, yes
            # Проверка `and` продолжается, пока условие может быть верным, `or` — неверным.
            going, stops = True, False
            for part in node.parts:
                yes, no = check(part, sure)
                on, off = (yes, no) if node.kind == "and" else (no, yes)
                stops, going, sure = stops or off, on, sure and not off
                if not going:
                    break
            return (going, stops) if node.kind == "and" else (stops, going)

        check(self._root, True)
        return may, must


def _test(words: Tuple[str, ...], text: str, real: str) -> Truth:
    """Верно ли условие для файла; `text` — его путь в том виде, в каком его строит find."""
    name, value = words[0], "".join(words[1:2])
    known: Optional[bool] = None
    if name.startswith("-i") and name in BY_NAME | BY_PATH | BY_REGEX:
        text, value = text.lower(), value.lower()
    if name in BY_NAME:
        known = fnmatchcase(os.path.basename(text.rstrip("/")) or text, value)
    elif name in BY_PATH:
        known = fnmatchcase(text, value)
    elif name in BY_REGEX:
        try:
            # В синтаксисе find по умолчанию группа — `\\(…\\)`; остальное совпадает.
            known = bool(re.fullmatch(re.sub(r"\\([(){}|])", r"\1", value), text))
        except re.error:
            known = None
    elif name == "-type" and os.path.exists(real):
        known = ("d" if os.path.isdir(real) else "f") in value.split(",")
    elif name == "-empty" and os.path.isfile(real):
        known = not os.path.getsize(real)
    elif name in ("-true", "-delete", "-prune", "-depth", *SAVES, *PRINTS):
        known = True
    elif name in ("-maxdepth", "-mindepth", "-regextype", "-xdev", "-mount", "-follow"):
        known = True
    elif name == "-false":
        known = False
    return MAYBE if known is None else (known, not known)
