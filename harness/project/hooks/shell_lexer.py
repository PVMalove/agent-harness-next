#!/usr/bin/env python3
"""Текст Bash-команды по словам: кавычки, подстановки, heredoc, `case`, массивы.

Лексер читает текст один раз и так же, как bash: подстановка `$(…)` остаётся частью своего слова, а
её команды разобраны внутри неё. Что из прочитанного выполнится, решает `shell_parser.py`.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Tuple, Union

BLANKS = " \t\r"
# Обычный текст слова и строки в двойных кавычках.
PLAIN = re.compile(r"[^\s;&|()<>'\"\\$`]+")
QUOTED_PLAIN = re.compile(r"[^\"\\$`]+")
WORD_END = " \t\r\n;&|<>()"
# Длинный знак раньше короткого: подходит первый.
REDIRECTIONS = (
    *("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", "<"),
    *(">>", ">&", ">|", ">"),
)
SEPARATORS = ("&&", "||", "|&", ";;&", ";;", ";&", ";", "&", "|")
ARM_ENDS = frozenset({";;&", ";;", ";&"})
# После этих слов начинается новая команда.
OPENERS = frozenset(
    {"!", "{", "if", "then", "else", "elif", "while", "until", "do", "coproc"}
)
CLOSERS = frozenset({"}", "fi", "done"})
# Присваивание: `NAME=…`, `NAME+=…`, `NAME[0]=…`.
ASSIGNS = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
# Присваивание массиву: `NAME=(…)`, `NAME+=(…)`.
ARRAY = re.compile(r"[A-Za-z_]\w*\+?=")
DESCRIPTOR = re.compile(r"\d+|\{[A-Za-z_]\w*\}")
PARAMETER = re.compile(r"\$(?:[A-Za-z_]\w*|[?$!#*@0-9-])")
# `${NAME}`, `${NAME[@]}` и формы, значение которых то же, если переменная не пуста: `${NAME:-x}`.
BRACED = re.compile(r"([A-Za-z_]\w*)(?:(\[[@*]\])|:?[-=?].*)?", re.S)
ANSI = re.compile(
    r"\\(?:x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)", re.S
)
ANSI_LETTERS = {
    **{"a": "\a", "b": "\b", "e": "\033", "E": "\033", "f": "\f"},
    **{"n": "\n", "r": "\r", "t": "\t", "v": "\v"},
}


class Unread(Exception):
    """Текст не дочитать: не закрыта кавычка или скобка. Такую строку не выполнит и bash."""


class Run(NamedTuple):
    """Подстановка команд: `$(…)`, `` `…` ``, `<(…)`, `>(…)` или скобки PowerShell в аргументе."""

    opener: str
    tokens: Tuple["Token", ...]


class Part(NamedTuple):
    """Часть слова: готовый текст или запись, значение которой bash вычислит при запуске."""

    text: str
    quoted: bool = False
    dynamic: bool = False
    # Переменная, значением которой станет часть; `NAME[@]` — все элементы массива.
    name: str = ""
    runs: Tuple[Run, ...] = ()


class Word(NamedTuple):
    parts: Tuple[Part, ...]
    # Как слово записано в команде.
    raw: str
    # Элементы массива: `NAME=(a b)`.
    items: Optional[Tuple["Word", ...]] = None


class Redirect:
    """Перенаправление; у heredoc вместо цели тело, которое идёт со следующей строки."""

    def __init__(self, sign: str, target: Word) -> None:
        self.sign = sign
        self.target = target
        self.body: Optional[str] = None
        self.runs: Tuple[Run, ...] = ()


class Mark(NamedTuple):
    """Разделитель команд, скобка или служебное слово: `;`, `|`, `(`, `if`, `done`."""

    sign: str


class Loop(NamedTuple):
    """Начало `for NAME in …`; слова не названы — None."""

    name: str
    items: Optional[Tuple[Word, ...]]


class Data(NamedTuple):
    """Слова, которые ничего не запускают: `[[ … ]]`, `(( … ))`, шаблоны `case`."""

    words: Tuple[Word, ...]


Token = Union[Word, Redirect, Mark, Loop, Data]


def read(text: str) -> Tuple[List[Token], str]:
    """Слова и разделители команды и то, что помешало её дочитать. Строки до ошибки bash успел бы
    выполнить, поэтому они остаются в ответе."""
    lexer = Lexer(text)
    try:
        return lexer.tokens(), ""
    except Unread as error:
        lines = [i for i, token in enumerate(lexer.top) if token == Mark("\n")]
        return lexer.top[: lines[-1] if lines else 0], str(error)


class Lexer:
    def __init__(self, text: str) -> None:
        self.text = text
        self.index = 0
        self.top: List[Token] = []
        self.pending: List[Tuple[Redirect, str, bool]] = []
        self.esac = False

    def _at(self, sign: str) -> bool:
        return self.text.startswith(sign, self.index)

    def _take(self, signs: Tuple[str, ...]) -> str:
        """Прочитать первый из знаков, с которого начинается текст; "" — ни одного."""
        for sign in signs:
            if self._at(sign):
                self.index += len(sign)
                return sign
        return ""

    def _skip(self, lines: bool = False) -> None:
        """Пропустить пробелы и перенос `\\` + конец строки, а с `lines` ещё строки и комментарии."""
        text = self.text
        while self.index < len(text):
            if text[self.index] in BLANKS or (lines and self._at("\n")):
                self.index += 1
            elif self._at("\\\n"):
                self.index += 2
            elif lines and self._at("#"):
                self._comment()
            else:
                return

    def _comment(self) -> None:
        end = self.text.find("\n", self.index)
        self.index = len(self.text) if end < 0 else end

    # --- команды ---

    def tokens(self, closing: str = "") -> List[Token]:
        """Команды до скобки `closing`, до конца ветви `case` или до конца текста."""
        out: List[Token] = [] if closing else self.top
        fresh, descriptor = True, ""  # fresh — здесь начинается команда
        while True:
            self._skip()
            if self.index >= len(self.text):
                if closing:
                    raise Unread(f"не закрыта `{closing}`")
                return out
            if self._at("#"):
                self._comment()
            elif self._at("\n"):
                self.index += 1
                self._bodies()
                out.append(Mark("\n"))
                fresh = True
            elif self._at(")"):
                self.index += 1
                if closing == ")":
                    return out
                out.append(Mark(";"))
                fresh = True
            elif self._at("("):
                fresh = self._bracket(out, fresh)
            elif not self._substitutes() and (sign := self._take(REDIRECTIONS)):
                out.append(self._redirect(descriptor + sign))
                descriptor = ""
            elif sign := self._take(SEPARATORS):
                if sign in ARM_ENDS and closing == "esac":
                    return out
                out.append(Mark(";" if sign in ARM_ENDS else sign))
                fresh = True
            else:
                word = self._word()
                if DESCRIPTOR.fullmatch(word.raw) and self.text[
                    self.index : self.index + 1
                ] in ("<", ">"):
                    descriptor = word.raw
                elif fresh and word.raw == "esac" and closing == "esac":
                    self.esac = True
                    return out
                else:
                    fresh = self._place(out, word, fresh)

    def _place(self, out: List[Token], word: Word, fresh: bool) -> bool:
        """Добавить слово; начинается ли после него новая команда."""
        if not fresh:
            out.append(word)
            return False
        if word.raw in OPENERS or word.raw in CLOSERS:
            out.append(Mark(word.raw))
            return word.raw in OPENERS
        if word.raw == "case":
            self._case(out)
            return False
        if word.raw in ("for", "select"):
            self._loop(out)
            return False
        if word.raw == "function":
            self._skip()
            self._word()
            self._skip()
            if self._at("("):
                self._bracket([], False)
            return True
        if word.raw == "[[":
            out.append(Data(self._until("]]")))
            return False
        out.append(word)
        return bool(ASSIGNS.match(word.raw))

    def _bracket(self, out: List[Token], fresh: bool) -> bool:
        """Подоболочка, `((…))`, определение функции или скобки PowerShell среди аргументов."""
        start = self.index
        if fresh and self._at("(("):
            self.index += 2
            if (runs := self._arithmetic("))")) is not None:
                raw = self.text[start : self.index]
                out.append(Data((Word((Part(raw, True, True, "", runs),), raw),)))
                return False
            self.index = start
        self.index += 1
        if fresh:
            out += [Mark("("), *self._nested(), Mark(")")]
            return False
        self._skip(lines=True)
        if self._at(")"):
            self.index += 1
            if out:
                out.pop()  # `name()`: имя функции — не команда
            return True
        run = Run("(", self._nested())
        raw = self.text[start : self.index]
        out.append(Word((Part(raw, True, True, "", (run,)),), raw))
        return False

    def _nested(self) -> Tuple[Token, ...]:
        """Команды до закрывающей скобки; heredoc, тело которого за ней, остаётся внешнему тексту."""
        outer, self.pending = self.pending, []
        found = tuple(self.tokens(")"))
        self.pending = outer + self.pending
        return found

    def _until(self, end: str) -> Tuple[Word, ...]:
        """Слова до слова `end`; знаки между ними — операторы сравнения, а не команд."""
        words: List[Word] = []
        while True:
            self._skip(lines=True)
            if self.index >= len(self.text):
                raise Unread(f"нет `{end}`")
            if self.text[self.index] in WORD_END:
                self.index += 1
                continue
            word = self._word()
            if word.raw == end:
                return tuple(words)
            words.append(word)

    def _case(self, out: List[Token]) -> None:
        """`case … in шаблон) команды ;; esac`."""
        self._skip()
        subject = self._word()
        self._skip(lines=True)
        if self._word().raw != "in":
            raise Unread("нет `in` после `case`")
        out += [Mark("case"), Data((subject,))]
        while True:
            self._skip(lines=True)
            self._take(("(",))
            patterns: List[Word] = []
            while True:
                self._skip(lines=True)
                if self.index >= len(self.text):
                    raise Unread("нет `esac`")
                if self._take((")",)):
                    break
                if self._take(("|",)):
                    continue
                word = self._word()
                if not patterns and word.raw == "esac":
                    out.append(Mark("esac"))
                    return
                patterns.append(word)
            out += [Mark(";;"), Data(tuple(patterns)), Mark(";")]
            self.esac = False
            out += self.tokens("esac")
            out.append(Mark(";"))
            if self.esac:
                self.esac = False
                out.append(Mark("esac"))
                return

    def _loop(self, out: List[Token]) -> None:
        """`for NAME in слова`, `for ((…))`."""
        self._skip()
        if self._at("("):
            out.append(Loop("", None))
            self._bracket(out, True)
            return
        name = self._word().raw
        self._skip(lines=True)
        here = self.index
        if self.index >= len(self.text) or self.text[here] in WORD_END:
            out.append(Loop(name, None))
            return
        if self._word().raw != "in":
            self.index = here
            out.append(Loop(name, None))
            return
        items: List[Word] = []
        self._skip()
        while self.index < len(self.text) and not (
            self.text[self.index] in WORD_END and not self._substitutes()
        ):
            items.append(self._word())
            self._skip()
        out.append(Loop(name, tuple(items)))

    # --- перенаправления ---

    def _redirect(self, sign: str) -> Redirect:
        self._skip()
        ends = self.index >= len(self.text) or self.text[self.index] in WORD_END
        if ends and not self._substitutes():
            raise Unread(f"нет файла после `{sign}`")
        target = self._word()
        found = Redirect(sign, target)
        if sign.endswith(("<<", "<<-")):
            literal = any(char in target.raw for char in "'\"\\")
            self.pending.append((found, sign, literal))
        return found

    def _bodies(self) -> None:
        """Тела heredoc со строки, на которой стоит лексер, в порядке их операторов."""
        pending, self.pending = self.pending, []
        for redirect, sign, literal in pending:
            delimiter = "".join(part.text for part in redirect.target.parts)
            rows: List[str] = []
            while self.index < len(self.text):
                end = self.text.find("\n", self.index)
                end = len(self.text) if end < 0 else end
                row = self.text[self.index : end]
                self.index = end + 1
                row = row.lstrip("\t") if sign.endswith("-") else row
                # Без кавычек у разделителя строка после `\` продолжает предыдущую.
                joined = not literal and rows and rows[-1].endswith("\\")
                if row == delimiter and not joined:
                    break
                rows.append(row)
            redirect.body = "\n".join(rows)
            if not literal:
                inner = Lexer(redirect.body)
                redirect.runs = tuple(
                    run for part in inner.quoted("") for run in part.runs
                )
        self.index = min(self.index, len(self.text))

    # --- слова ---

    def _substitutes(self) -> bool:
        return self._at("<(") or self._at(">(")

    def _word(self) -> Word:
        """Слово с позиции лексера."""
        text, start = self.text, self.index
        parts: List[Part] = []
        while self.index < len(text):
            char = text[self.index]
            if self._substitutes():
                opener = text[self.index : self.index + 2]
                here = self.index
                self.index += 2
                run = Run(opener, self._nested())
                parts.append(Part(text[here : self.index], True, True, "", (run,)))
            elif char == "(" and self.index > start and text[self.index - 1] in "?*+@!":
                end = _closing(text, self.index + 1)  # extglob: `!(*.py|*.md)`
                parts.append(Part(text[self.index : end]))
                self.index = end
            elif char in WORD_END:
                break
            elif char == "'":
                end = text.find("'", self.index + 1)
                if end < 0:
                    raise Unread("не закрыта кавычка")
                parts.append(Part(text[self.index + 1 : end], True))
                self.index = end + 1
            elif char == '"' or self._at('$"'):
                self.index += 1 if char == '"' else 2
                parts += self.quoted('"') or [Part("", True)]
            elif self._at("$'"):
                parts.append(Part(self._ansi(), True))
            elif char == "\\":
                following = text[self.index + 1 : self.index + 2]
                if following != "\n":
                    parts.append(Part(following, True))
                self.index += 2
            elif char in "$`":
                parts.append(self._dollar(False))
            else:
                plain = PLAIN.match(text, self.index)
                parts.append(Part(plain.group() if plain else char))
                self.index += len(parts[-1].text)
        self.index = min(self.index, len(text))
        raw = text[start : self.index]
        if self.index == start:
            raise Unread(f"не ожидался `{text[start : start + 1]}`")
        if ARRAY.fullmatch(raw) and self._at("("):
            return Word(tuple(parts), raw, self._array())
        return Word(tuple(parts), raw)

    def _array(self) -> Tuple[Word, ...]:
        self.index += 1
        items: List[Word] = []
        while True:
            self._skip(lines=True)
            if self.index >= len(self.text):
                raise Unread("не закрыт массив")
            if self._take((")",)):
                return tuple(items)
            items.append(self._word())

    def _ansi(self) -> str:
        """Строка `$'…'`: в ней работают `\\n` и `\\'`."""
        start = self.index = self.index + 2
        while self.index < len(self.text) and not self._at("'"):
            self.index += 2 if self._at("\\") else 1
        if self.index >= len(self.text):
            raise Unread("не закрыта кавычка")
        self.index += 1
        return ANSI.sub(_ansi_char, self.text[start : self.index - 1])

    def quoted(self, end: str) -> List[Part]:
        """Части текста в двойных кавычках до `end`; "" — тело heredoc до конца текста."""
        text = self.text
        parts: List[Part] = []
        while self.index < len(text):
            char = text[self.index]
            if end and char == end:
                self.index += 1
                return parts
            if char == "\\":
                following = text[self.index + 1 : self.index + 2]
                if following != "\n":
                    kept = following if following and following in '$`"\\' else None
                    parts.append(Part(char + following if kept is None else kept, True))
                self.index += 2
            elif char in "$`":
                parts.append(self._dollar(True))
            else:
                plain = QUOTED_PLAIN.match(text, self.index)
                parts.append(Part(plain.group() if plain else char, True))
                self.index += len(parts[-1].text)
        if end:
            raise Unread("не закрыта кавычка")
        return parts

    def _dollar(self, quoted: bool) -> Part:
        """Переменная или подстановка; одинокий `$` — обычный текст."""
        text, start = self.text, self.index
        runs: Tuple[Run, ...] = ()
        name = ""
        if self._at("`"):
            runs = (self._backquoted(),)
        elif self._at("$(") or self._at("$["):
            arithmetic = "))" if self._at("$((") else "]" if self._at("$[") else ""
            self.index += len(arithmetic) + 1
            found = self._arithmetic(arithmetic) if arithmetic else None
            if found is None:
                self.index = start + 2
                found = (Run("$(", self._nested()),)
            runs = found
        elif self._at("${"):
            self.index += 2
            runs = self._braces()
            if match := BRACED.fullmatch(text, start + 2, self.index - 1):
                name = match.group(1) + (match.group(2) and "[@]" or "")
        elif match := PARAMETER.match(text, start):
            self.index = match.end()
            name = match.group()[1:]
        else:
            self.index += 1
            return Part("$", True)
        return Part(text[start : self.index], quoted, True, name, runs)

    def _backquoted(self) -> Run:
        start = self.index = self.index + 1
        while self.index < len(self.text) and not self._at("`"):
            self.index += 2 if self._at("\\") else 1
        if self.index >= len(self.text):
            raise Unread("не закрыта обратная кавычка")
        self.index += 1
        body = re.sub(r"\\([\\`$])", r"\1", self.text[start : self.index - 1])
        return Run("`", tuple(Lexer(body).tokens()))

    def _inside(self, char: str) -> Tuple[Run, ...]:
        """Пропустить кавычки или подстановку внутри `${…}` и `$((…))`."""
        if char == "\\":
            self.index += 2
        elif char in "$`":
            return self._dollar(True).runs
        elif char == '"':
            self.index += 1
            return tuple(run for part in self.quoted('"') for run in part.runs)
        else:
            self.index += 1
        return ()

    def _braces(self) -> Tuple[Run, ...]:
        """Дочитать `${…}` и вернуть подстановки внутри."""
        runs: Tuple[Run, ...] = ()
        while self.index < len(self.text):
            char = self.text[self.index]
            if char == "}":
                self.index += 1
                return runs
            runs += self._inside(char)
        raise Unread("не закрыта `${`")

    def _arithmetic(self, end: str) -> Optional[Tuple[Run, ...]]:
        """Дочитать выражение до `end` и вернуть подстановки внутри; None — это не выражение."""
        runs: Tuple[Run, ...] = ()
        depth = 0
        while self.index < len(self.text):
            if not depth and self._at(end):
                self.index += len(end)
                return runs
            char = self.text[self.index]
            depth += (char == "(") - (char == ")") if end == "))" else 0
            if depth < 0:
                return None
            runs += self._inside(char)
        return None


def _closing(text: str, index: int) -> int:
    """Индекс за скобкой, которая закрывает открытую перед `index`."""
    depth = 1
    while index < len(text) and depth:
        depth += (text[index] == "(") - (text[index] == ")")
        index += 1
    if depth:
        raise Unread("не закрыта скобка")
    return index


def _ansi_char(match: "re.Match[str]") -> str:
    code = match.group()[1:]
    if code[0] in "xuU" and len(code) > 1:
        number = int(code[1:], 16)
        return chr(number) if number < 0x110000 else ""
    if code[0] in "01234567":
        return chr(int(code, 8) & 0xFF)
    if code[0] == "c" and len(code) > 1:
        return chr(ord(code[1]) & 0x1F)
    return ANSI_LETTERS.get(code, code if code in "\\'\"?" else match.group())


# Стоит последней строкой: из оборванного файла имя не импортировать, и hook откажет.
MODULE_COMPLETE = True
