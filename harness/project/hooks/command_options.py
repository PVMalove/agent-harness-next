#!/usr/bin/env python3
"""Опции и операнды программы: одна грамматика командной строки на все правила.

Программа называет только опции, после которых стоит значение. Слитная запись (`-sSLo файл`,
`-qO файл`, `-bимя`, `--output=файл`), `--` и слова PowerShell (`-Destination`) читаются одинаково.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from typing import FrozenSet, Iterable, List, Optional, Tuple

# Параметры PowerShell: слово целиком, а не связка коротких опций.
CMDLET_WORD = re.compile(
    r"(?i)-(?:confirm|encoding|erroraction|exclude|file|filter|force|include|itemtype|literalpath"
    r"|name|nonewline|passthru|path|pattern|recurse|value|verbose|whatif)"
)


def options(text: str) -> FrozenSet[str]:
    """Перечень опций из строки таблицы. `-S?` — значение только слитное: `-Sключ`."""
    return frozenset(text.split())


class Args:
    """Слова программы: опции по порядку (имя, значение) и операнды.

    `values` — опции, значение которых — остаток слова или следующее слово."""

    def __init__(
        self, words: Iterable[str], values: FrozenSet[str] = frozenset()
    ) -> None:
        self.options: List[Tuple[str, Optional[str]]] = []
        self.operands: List[str] = []
        rest = iter(words)
        for word in rest:
            cmdlet = word.lower() if CMDLET_WORD.fullmatch(word) else word
            if word == "--":
                self.operands += rest
            elif len(word) < 2 or word[0] != "-":
                self.operands.append(word)
            elif word in values or (len(word) > 2 and word.lower() in values):
                name = word if word in values else word.lower()
                self.options.append((name, next(rest, None)))
            elif word.startswith("--"):
                name, equals, value = word.partition("=")
                self.options.append((name, value if equals else None))
            elif cmdlet != word or CMDLET_WORD.fullmatch(word):
                self.options.append((cmdlet, None))
            else:
                self._letters(word, rest, values)

    def _letters(self, word: str, rest: Iterable[str], values: FrozenSet[str]) -> None:
        """Связка коротких опций: она кончается на первой опции со значением."""
        for index, letter in enumerate(word[1:], start=2):
            option, value = f"-{letter}", word[index:]
            if option in values:
                self.options.append((option, value or next(iter(rest), None)))
                return
            if f"{option}?" in values:
                self.options.append((option, value or None))
                return
            self.options.append((option, None))

    def given(self, *names: str) -> List[str]:
        """Значения этих опций по порядку; у опции без значения — ""."""
        return [value or "" for name, value in self.options if name in names]

    def has(self, long: str, short: str = "") -> bool:
        """Задана ли опция: коротким именем, полным или сокращением, которое принимает git."""
        return any(
            name == short or (len(name) > 2 and long.startswith(name))
            for name, _ in self.options
        )

    @property
    def helps(self) -> bool:
        """Просит ли команда справку вместо работы."""
        return bool({"-h", "--help", "--help-all"} & {name for name, _ in self.options})


# Стоит последней строкой: из оборванного файла имя не импортировать, и hook откажет.
MODULE_COMPLETE = True
