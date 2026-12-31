#!/usr/bin/env python3
"""Пути, которые называет команда оболочки: каталог после `cd`, `~`, переменные окружения.

Путь, который оболочка вычислит при запуске (`$(…)`, переменная без известного значения), неизвестен:
правила его не угадывают. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Tuple

if TYPE_CHECKING:
    from harness.project.hooks import checkouts
elif __package__:
    from . import checkouts
else:
    import checkouts  # sibling in the installed hooks directory (sys.path[0])

WINDOWS = os.name == "nt"
REFERENCE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
# Подстановки, вывод которых известен заранее: каталог команды и корень её checkout.
HERE = re.compile(r"\$\(\s*pwd(?:\s+-[LP])?\s*\)|`pwd`")
ROOT = re.compile(
    r"\$\(\s*git\s+rev-parse\s+--show-toplevel(?:\s+2>\s*/dev/null)?\s*\)"
    r"|`git rev-parse --show-toplevel`"
)
# Диск в Git Bash: `/d/work`. Дальше в пути каталог из одной буквы — просто каталог.
DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")


class Unknown(Exception):
    """Значение слова станет известно только при запуске."""


def _checkout(folder: str) -> str:
    """Корень checkout, в котором лежит каталог."""
    found = checkouts.containing(Path(os.path.abspath(folder)))
    if found is None:
        raise Unknown
    return str(found)


class Paths:
    """Пути команды `command`, которую запустили в каталоге `cwd`."""

    def __init__(self, command: str, cwd: str) -> None:
        self.command = command
        self.cwd = cwd

    def sets(self, name: str) -> bool:
        """Меняет ли переменную сама команда: `NAME=…`, `read NAME`, `for NAME in …`."""
        return bool(re.search(rf"(?<![\w$])(?<!\$\{{){name}\b", self.command))

    def _expand(self, word: str, folder: Optional[str]) -> str:
        def value(match: "re.Match[str]") -> str:
            name = match.group(1) or match.group(2)
            if name == "PWD" and folder is not None:
                return folder
            if name not in os.environ or self.sets(name):
                raise Unknown
            return os.environ[name]

        if folder is not None:
            word = HERE.sub(lambda _: folder, word)
            if ROOT.search(word):
                word = ROOT.sub(lambda _: _checkout(folder), word)
        text = REFERENCE.sub(value, word)
        if "$" in text or "`" in text or not text:
            raise Unknown
        return os.path.expanduser(text)

    def path(self, word: str, folder: Optional[str]) -> str:
        """Абсолютный путь слова команды, которая работает в каталоге `folder`."""
        text = self._expand(word, folder)
        if WINDOWS:
            text = DRIVE.sub(r"\1:", text)
        if os.path.isabs(text) or (WINDOWS and text[:1] in ("/", "\\")):
            return text
        if folder is None:
            raise Unknown
        return os.path.join(folder, text)

    def folder(self, moves: Optional[Tuple[str, ...]]) -> Optional[str]:
        """Каталог команды после переходов `moves`; None — неизвестен."""
        if moves is None or "-" in moves:
            return None
        found = self.cwd
        try:
            for word in moves:
                found = self.path(word, found)
        except Unknown:
            return None
        return found
