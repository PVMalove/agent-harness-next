"""Standalone stdlib C# lexer, structural diff-guard, and ADR 0054 mutant discovery.

Used by ``isolated_runner_test_diff.py`` (loaded by path from ``test-author-guard.py`` and by the
test-author launchers) and by ``isolated_runner_mutant.py``. Standard library only, with no import
of any other ``harness`` module.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

FUNCTION_REMOVED = "test_function_removed"
ASSERTION_REMOVED = "assertion_removed"
CASE_REMOVED = "parameter_case_removed"
UNPARSABLE = "test_file_unparsable"

_MODIFIERS = frozenset(
    {
        "public",
        "private",
        "protected",
        "internal",
        "static",
        "readonly",
        "volatile",
        "virtual",
        "override",
        "abstract",
        "sealed",
        "new",
        "async",
        "unsafe",
        "extern",
        "partial",
        "required",
        "fixed",
        "file",
        "ref",
        "scoped",
    }
)
_TYPE_KEYWORDS = frozenset({"class", "struct", "record", "interface", "enum"})
_PRIMITIVE_TYPES = frozenset(
    {
        "bool",
        "byte",
        "sbyte",
        "char",
        "decimal",
        "double",
        "float",
        "int",
        "uint",
        "long",
        "ulong",
        "short",
        "ushort",
        "object",
        "string",
        "void",
        "dynamic",
        "nint",
        "nuint",
        "var",
    }
)
_TYPE_ARG_KEYWORDS = _PRIMITIVE_TYPES | frozenset({"in", "out", "ref", "readonly"})
_TEST_METHOD_ATTRS = frozenset(
    {
        "Fact",
        "Theory",
        "SkippableFact",
        "SkippableTheory",
        "StaFact",
        "StaTheory",
        "Test",
        "TestCase",
        "TestCaseSource",
        "Combinatorial",
        "Pairwise",
        "Sequential",
        "TestMethod",
        "DataTestMethod",
    }
)
_TEST_TYPE_ATTRS = frozenset({"TestFixture", "TestClass"})
_CASE_ATTRS = frozenset({"InlineData", "TestCase", "DataRow"})
_SOURCE_ATTRS = frozenset({"MemberData", "TestCaseSource", "DynamicData", "ClassData"})
_PARAM_CASE_ATTRS = frozenset({"Values"})
_PARAM_RANGE_ATTRS = frozenset({"Range"})
_ASSERT_CLASSES = frozenset(
    {
        "Assert",
        "ClassicAssert",
        "StringAssert",
        "CollectionAssert",
        "FileAssert",
        "DirectoryAssert",
    }
)
_DIAGNOSTIC_ASSERT_CLASSES = frozenset({"Debug", "Trace", "Contract"})
_FLUENT_CONNECTORS = frozenset({"And", "Which", "Subject"})
_SHOULDLY_PREFIXES = (
    "ShouldBe",
    "ShouldNotBe",
    "ShouldThrow",
    "ShouldNotThrow",
    "ShouldContain",
    "ShouldNotContain",
    "ShouldSatisfyAllConditions",
    "ShouldStartWith",
    "ShouldEndWith",
    "ShouldMatch",
    "ShouldAllBe",
    "ShouldHaveSingleItem",
)
_MOCK_VERIFY_METHODS = frozenset(
    {
        "Verify",
        "VerifyAll",
        "VerifyGet",
        "VerifySet",
        "VerifyNoOtherCalls",
        "VerifyAdd",
        "VerifyRemove",
        "Received",
        "ReceivedWithAnyArgs",
        "DidNotReceive",
        "DidNotReceiveWithAnyArgs",
    }
)
_TRIVIAL_TRUE = frozenset({"True", "IsTrue"})
_TRIVIAL_FALSE = frozenset({"False", "IsFalse"})

_TRIPLE_OPS = (">>=", "<<=", ">>>", "??=")
_DOUBLE_OPS = (
    "=>",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "??",
    "?.",
    "?[",
    "++",
    "--",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "<<",
    ">>",
    "::",
    "..",
    "->",
)
_SINGLE_PUNCT = frozenset("{}()[].,;:?!+-*/%&|^~=<>" )
_OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
_CLOSE_TO_OPEN = {")": "(", "]": "[", "}": "{"}
_CONTROL_HEADER_KW = frozenset({"if", "for", "foreach", "while", "lock", "fixed"})
_STATEMENT_EXPR_KEYWORDS = frozenset(
    {"return", "throw", "yield", "await", "new", "var", "const"}
)
_COMPARE_MUTATIONS = {
    "<": ("lt-to-lte", "<="),
    "<=": ("lte-to-lt", "<"),
    ">": ("gt-to-gte", ">="),
    ">=": ("gte-to-gt", ">"),
}
_BOOL_MUTATIONS = {
    "&&": ("and-to-or", "||"),
    "||": ("or-to-and", "&&"),
}
_EXPRESSION_BEFORE_BRACE = frozenset(
    {
        "=",
        "=>",
        ",",
        "(",
        "[",
        "?",
        ":",
        "??",
        "return",
        "yield",
        "throw",
        "new",
        "switch",
        "with",
        "in",
    }
)


class CSharpParseError(ValueError):
    """Raised when C# source cannot be lexed or structurally parsed."""


@dataclass(frozen=True)
class _Token:
    kind: str  # IDENT, NUMBER, STRING, CHAR, PUNCT
    text: str
    start: int  # char index in source
    end: int
    line: int  # 1-based
    col: int  # 0-based UTF-8 byte offset on line


class _Unit(NamedTuple):
    is_test: bool
    checks: int
    cases: Counter[str]
    qual_name: str
    param_sig: str


@dataclass(frozen=True)
class _Attribute:
    name: str  # normalized (no namespace, no trailing Attribute)
    target: str | None
    args: tuple[_Token, ...]
    start_idx: int
    end_idx: int


@dataclass(frozen=True)
class CSharpMutant:
    """One deterministic C# mutant candidate compatible with ADR 0054 fingerprints."""

    path: str
    symbol: str
    line: int
    col: int
    end_line: int
    end_col: int
    category: str
    operator_id: str
    replacement: str
    normalized_diff: str

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            [self.path, self.symbol, self.category, self.operator_id, self.normalized_diff],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @property
    def stable_key(self) -> tuple[str, str, int, int, str]:
        return (self.category, self.path, self.line, self.col, self.operator_id)


def _byte_offsets(source: bytes) -> list[int]:
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def _line_char_starts(text: str) -> list[int]:
    starts = [0]
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch == "\r":
            if idx + 1 < length and text[idx + 1] == "\n":
                idx += 2
            else:
                idx += 1
            starts.append(idx)
        elif ch == "\n":
            idx += 1
            starts.append(idx)
        else:
            idx += 1
    return starts


def _pos_for(text: str, line_starts: list[int], pos: int, line_idx: int, bom_bytes: int) -> tuple[int, int]:
    line_start = line_starts[line_idx]
    col = len(text[line_start:pos].encode("utf-8"))
    if line_idx == 0:
        col += bom_bytes
    return line_idx + 1, col


def _advance_line_info(text: str, start: int, end: int, line: int, line_start: int) -> tuple[int, int]:
    idx = start
    while idx < end:
        ch = text[idx]
        if ch == "\r":
            if idx + 1 < end and text[idx + 1] == "\n":
                idx += 2
            else:
                idx += 1
            line += 1
            line_start = idx
        elif ch == "\n":
            idx += 1
            line += 1
            line_start = idx
        else:
            idx += 1
    return line, line_start


class _Lexer:
    def __init__(self, text: str, bom_bytes: int = 0) -> None:
        self.text = text
        self.length = len(text)
        self.bom_bytes = bom_bytes
        self.pos = 0
        self.line = 1
        self.line_start = 0
        self.at_line_start = True

    def _col(self, pos: int, line: int, line_start: int) -> int:
        col = len(self.text[line_start:pos].encode("utf-8"))
        return col + self.bom_bytes if line == 1 else col

    def _peek(self, offset: int = 0) -> str:
        idx = self.pos + offset
        return self.text[idx] if idx < self.length else ""

    def _advance(self) -> str:
        ch = self.text[self.pos]
        self.pos += 1
        if ch == "\r":
            if self.pos < self.length and self.text[self.pos] == "\n":
                self.pos += 1
            self.line += 1
            self.line_start = self.pos
            self.at_line_start = True
        elif ch == "\n":
            self.line += 1
            self.line_start = self.pos
            self.at_line_start = True
        elif ch not in (" ", "\t", "\f", "\v"):
            self.at_line_start = False
        return ch

    def _skip_whitespace_and_comments(self) -> None:
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch == "\x00":
                raise CSharpParseError("NUL byte in C# source")
            if ch in (" ", "\t", "\f", "\v", "\r", "\n"):
                self._advance()
                continue
            if ch == "#" and self.at_line_start:
                while self.pos < self.length and self.text[self.pos] not in ("\r", "\n"):
                    if self.text[self.pos] == "\x00":
                        raise CSharpParseError("NUL byte in preprocessor directive")
                    self.pos += 1
                continue
            if ch == "/" and self._peek(1) == "/":
                self.pos += 2
                while self.pos < self.length and self.text[self.pos] not in ("\r", "\n"):
                    if self.text[self.pos] == "\x00":
                        raise CSharpParseError("NUL byte in line comment")
                    self.pos += 1
                continue
            if ch == "/" and self._peek(1) == "*":
                self.pos += 2
                self.at_line_start = False
                while self.pos < self.length:
                    c = self.text[self.pos]
                    if c == "\x00":
                        raise CSharpParseError("NUL byte in block comment")
                    if c == "*" and self._peek(1) == "/":
                        self.pos += 2
                        break
                    self._advance()
                else:
                    raise CSharpParseError("unterminated block comment")
                continue
            break

    def _scan_raw_string(self, dollar_count: int) -> str:
        quote_count = 0
        while self._peek(quote_count) == '"':
            quote_count += 1
        self.pos += quote_count
        self.at_line_start = False
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch == "\x00":
                raise CSharpParseError("NUL byte in raw string literal")
            if ch == '"':
                run = 0
                while self._peek(run) == '"':
                    run += 1
                if run >= quote_count:
                    self.pos += run
                    return self.text[0:0]
                self.pos += run
                continue
            self._advance()
        raise CSharpParseError("unterminated raw string literal")

    def _scan_interpolation_hole(self) -> None:
        depth = 1
        while self.pos < self.length and depth > 0:
            ch = self.text[self.pos]
            if ch == "\x00":
                raise CSharpParseError("NUL byte in interpolation")
            if ch == "{":
                depth += 1
                self.pos += 1
            elif ch == "}":
                depth -= 1
                self.pos += 1
            elif ch == '"':
                self._scan_string(verbatim=False, interpolated=False)
            elif ch == "@" and self._peek(1) == '"':
                self.pos += 1
                self._scan_string(verbatim=True, interpolated=False)
            elif ch == "$" and self._peek(1) == '"':
                self.pos += 1
                self._scan_string(verbatim=False, interpolated=True)
            elif ch == "$" and self._peek(1) == "@" and self._peek(2) == '"':
                self.pos += 2
                self._scan_string(verbatim=True, interpolated=True)
            elif ch == "@" and self._peek(1) == "$" and self._peek(2) == '"':
                self.pos += 2
                self._scan_string(verbatim=True, interpolated=True)
            elif ch == "'":
                self._scan_char()
            elif ch == "/" and self._peek(1) == "/":
                self.pos += 2
                while self.pos < self.length and self.text[self.pos] not in ("\r", "\n"):
                    self.pos += 1
            elif ch == "/" and self._peek(1) == "*":
                self.pos += 2
                while self.pos < self.length:
                    if self.text[self.pos] == "*" and self._peek(1) == "/":
                        self.pos += 2
                        break
                    self._advance()
                else:
                    raise CSharpParseError("unterminated block comment in interpolation")
            else:
                self._advance()
        if depth != 0:
            raise CSharpParseError("unterminated interpolation hole")

    def _scan_string(self, *, verbatim: bool, interpolated: bool) -> None:
        # Assumes self.pos points at opening '"'
        self.pos += 1
        self.at_line_start = False
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch == "\x00":
                raise CSharpParseError("NUL byte in string literal")
            if ch == '"':
                if verbatim and self._peek(1) == '"':
                    self.pos += 2
                    continue
                self.pos += 1
                return
            if not verbatim and ch in ("\r", "\n"):
                raise CSharpParseError("unterminated string literal")
            if not verbatim and ch == "\\":
                if self.pos + 1 >= self.length or self.text[self.pos + 1] in ("\r", "\n"):
                    raise CSharpParseError("unterminated escape in string literal")
                self.pos += 2
                continue
            if interpolated and ch == "{":
                if self._peek(1) == "{":
                    self.pos += 2
                    continue
                self.pos += 1
                self._scan_interpolation_hole()
                continue
            if interpolated and ch == "}" and self._peek(1) == "}":
                self.pos += 2
                continue
            self._advance()
        raise CSharpParseError(
            "unterminated verbatim string literal" if verbatim else "unterminated string literal"
        )

    def _scan_char(self) -> None:
        # Assumes self.pos points at opening "'"
        self.pos += 1
        self.at_line_start = False
        if self.pos >= self.length:
            raise CSharpParseError("unterminated char literal")
        if self.text[self.pos] == "'":
            raise CSharpParseError("empty char literal")
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch == "\x00":
                raise CSharpParseError("NUL byte in char literal")
            if ch in ("\r", "\n"):
                raise CSharpParseError("unterminated char literal")
            if ch == "\\":
                if self.pos + 1 >= self.length or self.text[self.pos + 1] in ("\r", "\n"):
                    raise CSharpParseError("unterminated escape in char literal")
                self.pos += 2
                continue
            if ch == "'":
                self.pos += 1
                return
            self.pos += 1
        raise CSharpParseError("unterminated char literal")

    def _scan_number(self) -> None:
        self.at_line_start = False
        if self.text[self.pos] == "0" and self._peek(1) in ("x", "X"):
            self.pos += 2
            digits = 0
            while self.pos < self.length and (
                self.text[self.pos] in "0123456789abcdefABCDEF_"
            ):
                if self.text[self.pos] != "_":
                    digits += 1
                self.pos += 1
            if digits == 0:
                raise CSharpParseError("invalid hex literal")
        elif self.text[self.pos] == "0" and self._peek(1) in ("b", "B"):
            self.pos += 2
            digits = 0
            while self.pos < self.length and self.text[self.pos] in "01_":
                if self.text[self.pos] != "_":
                    digits += 1
                self.pos += 1
            if digits == 0:
                raise CSharpParseError("invalid binary literal")
        else:
            while self.pos < self.length and (
                self.text[self.pos].isdigit() or self.text[self.pos] == "_"
            ):
                self.pos += 1
            if (
                self.pos < self.length
                and self.text[self.pos] == "."
                and self._peek(1).isdigit()
            ):
                self.pos += 1
                while self.pos < self.length and (
                    self.text[self.pos].isdigit() or self.text[self.pos] == "_"
                ):
                    self.pos += 1
            if self.pos < self.length and self.text[self.pos] in ("e", "E"):
                if self._peek(1).isdigit() or (
                    self._peek(1) in ("+", "-") and self._peek(2).isdigit()
                ):
                    self.pos += 1
                    if self.text[self.pos] in ("+", "-"):
                        self.pos += 1
                    while self.pos < self.length and (
                        self.text[self.pos].isdigit() or self.text[self.pos] == "_"
                    ):
                        self.pos += 1
        while self.pos < self.length and self.text[self.pos] in "uUlLfFdDmM":
            self.pos += 1

    def tokenize(self) -> list[_Token]:
        tokens: list[_Token] = []
        while True:
            self._skip_whitespace_and_comments()
            if self.pos >= self.length:
                break
            start = self.pos
            line = self.line
            line_start = self.line_start
            ch = self.text[start]

            # Raw / interpolated / verbatim strings
            if ch == "$":
                dollar_count = 0
                while self._peek(dollar_count) == "$":
                    dollar_count += 1
                nxt = self._peek(dollar_count)
                if nxt == '"':
                    self.pos += dollar_count
                    if self._peek(0) == '"' and self._peek(1) == '"' and self._peek(2) == '"':
                        self._scan_raw_string(dollar_count)
                    else:
                        self._scan_string(verbatim=False, interpolated=True)
                    kind = "STRING"
                elif dollar_count == 1 and nxt == "@" and self._peek(2) == '"':
                    self.pos += 2
                    self._scan_string(verbatim=True, interpolated=True)
                    kind = "STRING"
                else:
                    raise CSharpParseError(f"unexpected character {ch!r} at line {line}")
            elif ch == "@":
                nxt = self._peek(1)
                if nxt == '"':
                    self.pos += 1
                    self._scan_string(verbatim=True, interpolated=False)
                    kind = "STRING"
                elif nxt == "$" and self._peek(2) == '"':
                    self.pos += 2
                    self._scan_string(verbatim=True, interpolated=True)
                    kind = "STRING"
                elif nxt == "_" or nxt.isalpha():
                    self.pos += 2
                    self.at_line_start = False
                    while self.pos < self.length and (
                        self.text[self.pos] == "_" or self.text[self.pos].isalnum()
                    ):
                        self.pos += 1
                    kind = "IDENT"
                else:
                    raise CSharpParseError(f"unexpected character {ch!r} at line {line}")
            elif ch == '"':
                if self._peek(1) == '"' and self._peek(2) == '"':
                    self._scan_raw_string(0)
                else:
                    self._scan_string(verbatim=False, interpolated=False)
                kind = "STRING"
            elif ch == "'":
                self._scan_char()
                kind = "CHAR"
            elif ch.isdigit() or (ch == "." and self._peek(1).isdigit()):
                self._scan_number()
                kind = "NUMBER"
            elif ch == "_" or ch.isalpha():
                self.pos += 1
                self.at_line_start = False
                while self.pos < self.length and (
                    self.text[self.pos] == "_" or self.text[self.pos].isalnum()
                ):
                    self.pos += 1
                kind = "IDENT"
            else:
                matched = ""
                for op in _TRIPLE_OPS:
                    if self.text.startswith(op, start):
                        matched = op
                        break
                if not matched:
                    for op in _DOUBLE_OPS:
                        if self.text.startswith(op, start):
                            matched = op
                            break
                if not matched and ch in _SINGLE_PUNCT:
                    matched = ch
                if not matched:
                    raise CSharpParseError(f"unexpected character {ch!r} at line {line}")
                self.pos += len(matched)
                self.at_line_start = False
                kind = "PUNCT"

            col = self._col(start, line, line_start)
            tokens.append(_Token(kind, self.text[start : self.pos], start, self.pos, line, col))
        return tokens


def _check_delimiter_balance(tokens: list[_Token]) -> dict[int, int]:
    """Validate (), [], {} balance and return a map from open index to close index."""
    stack: list[tuple[str, int]] = []
    pairs: dict[int, int] = {}
    for idx, tok in enumerate(tokens):
        if tok.kind != "PUNCT":
            continue
        if tok.text in _OPEN_TO_CLOSE:
            stack.append((tok.text, idx))
        elif tok.text == "?[":
            stack.append(("[", idx))
        elif tok.text in _CLOSE_TO_OPEN:
            if not stack or stack[-1][0] != _CLOSE_TO_OPEN[tok.text]:
                raise CSharpParseError(
                    f"unmatched closing delimiter {tok.text!r} at line {tok.line}"
                )
            _, open_idx = stack.pop()
            pairs[open_idx] = idx
            pairs[idx] = open_idx
    if stack:
        delim, open_idx = stack[-1]
        raise CSharpParseError(
            f"unclosed delimiter {delim!r} at line {tokens[open_idx].line}"
        )
    return pairs


def _normalize_attr_name(tokens: list[_Token]) -> str:
    name = tokens[-1].text
    if name.startswith("@"):
        name = name[1:]
    if name.endswith("Attribute") and len(name) > len("Attribute"):
        name = name[: -len("Attribute")]
    return name


def _canonical_tokens(tokens: list[_Token]) -> str:
    return "".join(tok.text for tok in tokens)


def _split_top_level(tokens: list[_Token], sep: str = ",") -> list[list[_Token]]:
    parts: list[list[_Token]] = []
    current: list[_Token] = []
    depth = 0
    angle_depth = 0
    for idx, tok in enumerate(tokens):
        if tok.kind == "PUNCT":
            if tok.text in ("(", "[", "{", "?["):
                depth += 1
            elif tok.text in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and tok.text == "<":
                angle_depth += 1
            elif depth == 0 and angle_depth > 0 and tok.text == ">":
                angle_depth -= 1
            elif depth == 0 and angle_depth > 0 and tok.text == ">>":
                angle_depth = max(0, angle_depth - 2)
            elif depth == 0 and angle_depth == 0 and tok.text == sep:
                parts.append(current)
                current = []
                continue
        current.append(tok)
    if current or parts:
        parts.append(current)
    return parts


class _Parser:
    def __init__(self, text: str, tokens: list[_Token], pairs: dict[int, int]) -> None:
        self.text = text
        self.tokens = tokens
        self.pairs = pairs
        self.n = len(tokens)
        self.units: dict[str, _Unit] = {}
        self.generic_angles: set[int] = set()
        self.mutants: list[CSharpMutant] = []
        self._mutant_path = ""
        self._discover_mutants = False
        # Type -> member name -> list of literal case strings
        self._source_cases: dict[str, dict[str, list[str]]] = {}
        # Pending test methods whose MemberData/TestCaseSource/DynamicData need expansion
        self._pending_sources: list[tuple[str, str, list[tuple[str, str]]]] = []

    def _tok(self, idx: int) -> _Token | None:
        return self.tokens[idx] if 0 <= idx < self.n else None

    def _is_punct(self, idx: int, text: str) -> bool:
        return 0 <= idx < self.n and self.tokens[idx].kind == "PUNCT" and self.tokens[idx].text == text

    def _is_ident(self, idx: int, text: str | None = None) -> bool:
        if not (0 <= idx < self.n and self.tokens[idx].kind == "IDENT"):
            return False
        return text is None or self.tokens[idx].text == text

    def _parse_attribute_block(self, start: int) -> tuple[list[_Attribute], int]:
        """Parse `[Attr1(...), Attr2]` starting at `[`."""
        close = self.pairs[start]
        if close == start + 1:
            raise CSharpParseError(
                f"empty attribute list at line {self.tokens[start].line}"
            )
        inner = self.tokens[start + 1 : close]
        target: str | None = None
        offset = 0
        if len(inner) >= 2 and inner[0].kind == "IDENT" and inner[1].kind == "PUNCT" and inner[1].text == ":":
            target = inner[0].text
            offset = 2
            if offset >= len(inner):
                raise CSharpParseError(
                    f"missing attribute after target at line {self.tokens[start].line}"
                )
        attrs: list[_Attribute] = []
        idx = start + 1 + offset
        expect_attr = True
        while idx < close:
            if not expect_attr:
                if self._is_punct(idx, ","):
                    idx += 1
                    expect_attr = True
                    continue
                raise CSharpParseError(
                    f"expected ',' in attribute list at line {self.tokens[idx].line}"
                )
            if not self._is_ident(idx):
                raise CSharpParseError(
                    f"expected attribute name at line {self.tokens[idx].line}"
                )
            name_toks = [self.tokens[idx]]
            attr_start = idx
            idx += 1
            while idx < close and self._is_punct(idx, "."):
                idx += 1
                if idx >= close or not self._is_ident(idx):
                    raise CSharpParseError(
                        f"expected identifier after '.' in attribute at line {self.tokens[attr_start].line}"
                    )
                name_toks.append(self.tokens[idx])
                idx += 1
            # Optional generic args on attribute (C# 11 generic attributes)
            if idx < close and self._is_punct(idx, "<"):
                gen_end = self._skip_generic_angle(idx, close)
                if gen_end is None:
                    raise CSharpParseError(
                        f"invalid generic attribute at line {self.tokens[idx].line}"
                    )
                idx = gen_end
            args: tuple[_Token, ...] = ()
            if idx < close and self._is_punct(idx, "("):
                arg_close = self.pairs[idx]
                arg_tokens = self.tokens[idx + 1 : arg_close]
                if arg_tokens:
                    self._validate_arg_commas(arg_tokens, self.tokens[idx].line)
                args = tuple(arg_tokens)
                idx = arg_close + 1
            attrs.append(
                _Attribute(_normalize_attr_name(name_toks), target, args, attr_start, idx)
            )
            expect_attr = False
        if expect_attr:
            raise CSharpParseError(
                f"trailing comma in attribute list at line {self.tokens[close].line}"
            )
        return attrs, close + 1

    def _validate_arg_commas(self, arg_tokens: list[_Token], line: int) -> None:
        depth = 0
        prev_was_comma = True  # rejects leading comma
        for tok in arg_tokens:
            if tok.kind == "PUNCT":
                if tok.text in ("(", "[", "{", "?["):
                    depth += 1
                    prev_was_comma = False
                elif tok.text in (")", "]", "}"):
                    depth -= 1
                    prev_was_comma = False
                elif depth == 0 and tok.text == ",":
                    if prev_was_comma:
                        raise CSharpParseError(f"empty argument in list at line {line}")
                    prev_was_comma = True
                    continue
                else:
                    prev_was_comma = False
            else:
                prev_was_comma = False
        if prev_was_comma:
            raise CSharpParseError(f"trailing comma in argument list at line {line}")

    def _skip_generic_angle(self, start: int, limit: int) -> int | None:
        """If `<` at `start` opens a valid generic list before `limit`, mark angles and return end."""
        if not self._is_punct(start, "<"):
            return None
        depth = 1
        idx = start + 1
        angles = [start]
        while idx < limit and depth > 0:
            tok = self.tokens[idx]
            if tok.kind == "PUNCT":
                if tok.text == "<":
                    depth += 1
                    angles.append(idx)
                elif tok.text == ">":
                    depth -= 1
                    angles.append(idx)
                elif tok.text == ">>":
                    depth -= 2
                    angles.append(idx)
                    if depth < 0:
                        return None
                elif tok.text in ("(", "["):
                    idx = self.pairs[idx]
                elif tok.text in (".", ",", "?", "::", "]", ")"):
                    pass
                else:
                    return None
            elif tok.kind == "IDENT":
                if tok.text in _TYPE_ARG_KEYWORDS:
                    pass
            else:
                return None
            idx += 1
        if depth != 0:
            return None
        self.generic_angles.update(angles)
        return idx

    def _try_skip_expr_generic(self, start: int, limit: int) -> int | None:
        """Conservative generic angle detector inside expressions/headers."""
        if not self._is_punct(start, "<") or start == 0:
            return None
        prev = self.tokens[start - 1]
        if prev.kind != "IDENT" and not (prev.kind == "PUNCT" and prev.text == ">"):
            return None
        if prev.kind == "IDENT" and prev.text in (
            "return",
            "if",
            "while",
            "for",
            "case",
            "yield",
            "throw",
            "await",
            "var",
            "in",
            "is",
            "as",
            "else",
            "lock",
        ):
            return None
        saved = len(self.generic_angles)
        candidate: list[int] = [start]
        depth = 1
        idx = start + 1
        while idx < limit and depth > 0:
            tok = self.tokens[idx]
            if tok.kind == "PUNCT":
                if tok.text == "<":
                    depth += 1
                    candidate.append(idx)
                elif tok.text == ">":
                    depth -= 1
                    candidate.append(idx)
                elif tok.text == ">>":
                    if depth < 2:
                        return None
                    depth -= 2
                    candidate.append(idx)
                elif tok.text in ("(", "["):
                    idx = self.pairs[idx]
                elif tok.text in (".", ",", "?", "::"):
                    pass
                else:
                    return None
            elif tok.kind == "IDENT":
                pass
            else:
                return None
            idx += 1
        if depth != 0:
            return None
        nxt = self._tok(idx)
        if nxt is None:
            return None
        if nxt.kind == "PUNCT" and nxt.text in ("(", ")", "[", "]", ",", ";", ":", ".", "?", "{", "}", "==", "!=", ">", ">=", ">>", "&&", "||", "="):
            self.generic_angles.update(candidate)
            return idx
        if nxt.kind == "IDENT" and nxt.text in ("is", "as", "where"):
            self.generic_angles.update(candidate)
            return idx
        if nxt.kind == "IDENT" and prev.kind == "IDENT" and (
            nxt.text not in ("true", "false", "null")
        ):
            # Type declaration like `List<int> items` — only if tokens between <> didn't hold spaces around ops
            self.generic_angles.update(candidate)
            return idx
        assert len(self.generic_angles) >= saved
        return None

    def _scan_generics_in_range(self, start: int, end: int) -> None:
        idx = start
        while idx < end:
            if self._is_punct(idx, "<"):
                after = self._try_skip_expr_generic(idx, end)
                if after is not None:
                    idx += 1
                    continue
            idx += 1

    def _parse_top_level(self) -> None:
        self._parse_scope(0, self.n, namespace="")
        # Expand MemberData / TestCaseSource / DynamicData after all types/members are collected.
        for unit_key, owner_type, refs in self._pending_sources:
            unit = self.units.get(unit_key)
            if unit is None:
                continue
            type_sources = self._source_cases.get(owner_type, {})
            extra = Counter(unit.cases)
            for attr_name, source_name in refs:
                for case in type_sources.get(source_name, ()):
                    extra[f"{attr_name}:item:{case}"] += 1
            self.units[unit_key] = _Unit(
                unit.is_test, unit.checks, extra, unit.qual_name, unit.param_sig
            )

    def _parse_scope(self, start: int, end: int, namespace: str) -> None:
        idx = start
        while idx < end:
            if self._is_punct(idx, ";"):
                idx += 1
                continue
            # global using / using directives
            if (
                self._is_ident(idx, "global") and self._is_ident(idx + 1, "using")
            ) or (
                self._is_ident(idx, "using")
                and not self._is_punct(idx + 1, "(")
                and not self._is_ident(idx + 1, "var")
                and not self._is_ident(idx + 1, "await")
            ):
                idx = self._skip_to_semicolon(idx, end)
                continue
            if self._is_ident(idx, "extern") and self._is_ident(idx + 1, "alias"):
                idx = self._skip_to_semicolon(idx, end)
                continue
            if self._is_ident(idx, "namespace"):
                idx, ns_name, is_file_scoped, body_start, body_end = self._parse_namespace(idx, end)
                full_ns = f"{namespace}.{ns_name}" if namespace and ns_name else (ns_name or namespace)
                if is_file_scoped:
                    self._parse_scope(body_start, end, namespace=full_ns)
                    return
                self._parse_scope(body_start, body_end, namespace=full_ns)
                continue

            attrs: list[_Attribute] = []
            while idx < end and self._is_punct(idx, "["):
                block_attrs, idx = self._parse_attribute_block(idx)
                attrs.extend(block_attrs)

            if attrs and all(a.target in ("assembly", "module") for a in attrs):
                continue

            if attrs and idx >= end:
                raise CSharpParseError(
                    f"dangling attribute at line {self.tokens[attrs[-1].start_idx].line}"
                )

            mod_start = idx
            while idx < end and self.tokens[idx].kind == "IDENT" and self.tokens[idx].text in _MODIFIERS:
                idx += 1

            if idx >= end:
                if attrs or idx > mod_start:
                    raise CSharpParseError(
                        f"dangling declaration modifiers at line {self.tokens[mod_start].line}"
                    )
                break

            if self._is_ident(idx) and self.tokens[idx].text in _TYPE_KEYWORDS:
                idx = self._parse_type_decl(idx, end, namespace, attrs)
                continue

            if self._is_ident(idx, "delegate"):
                idx = self._parse_delegate(idx, end)
                continue

            if attrs:
                raise CSharpParseError(
                    f"dangling or misplaced attribute at line {self.tokens[attrs[-1].start_idx].line}"
                )

            # Top-level statements (C# 9+) — validate statement termination.
            if namespace == "" and not self._is_punct(mod_start, "}"):
                idx = self._validate_statement(mod_start, end, symbol="<top-level>")
                continue

            raise CSharpParseError(
                f"unexpected token {self.tokens[idx].text!r} at line {self.tokens[idx].line}"
            )

    def _skip_to_semicolon(self, start: int, end: int) -> int:
        idx = start
        while idx < end:
            if self._is_punct(idx, ";"):
                return idx + 1
            if self._is_punct(idx, "{") or self._is_punct(idx, "(") or self._is_punct(idx, "["):
                idx = self.pairs[idx] + 1
                continue
            idx += 1
        raise CSharpParseError(
            f"missing ';' starting at line {self.tokens[start].line}"
        )

    def _parse_namespace(
        self, start: int, end: int
    ) -> tuple[int, str, bool, int, int]:
        idx = start + 1
        if idx >= end or not self._is_ident(idx):
            raise CSharpParseError(
                f"missing namespace name at line {self.tokens[start].line}"
            )
        parts = [self.tokens[idx].text]
        idx += 1
        while idx < end and self._is_punct(idx, "."):
            idx += 1
            if idx >= end or not self._is_ident(idx):
                raise CSharpParseError(
                    f"invalid namespace name at line {self.tokens[start].line}"
                )
            parts.append(self.tokens[idx].text)
            idx += 1
        ns_name = ".".join(parts)
        if idx < end and self._is_punct(idx, ";"):
            return idx + 1, ns_name, True, idx + 1, end
        if idx < end and self._is_punct(idx, "{"):
            close = self.pairs[idx]
            return close + 1, ns_name, False, idx + 1, close
        raise CSharpParseError(
            f"expected '{{' or ';' after namespace at line {self.tokens[start].line}"
        )

    def _parse_delegate(self, start: int, end: int) -> int:
        # delegate <ret> <name> [<T>] (<params>) [where ...];
        idx = self._skip_to_semicolon(start + 1, end)
        return idx

    def _parse_type_decl(
        self, kw_idx: int, end: int, namespace: str, attrs: list[_Attribute]
    ) -> int:
        kw = self.tokens[kw_idx].text
        idx = kw_idx + 1
        if kw == "record" and idx < end and (self._is_ident(idx, "class") or self._is_ident(idx, "struct")):
            idx += 1
        if idx >= end or not self._is_ident(idx):
            raise CSharpParseError(
                f"missing {kw} name at line {self.tokens[kw_idx].line}"
            )
        type_name = self.tokens[idx].text
        idx += 1
        if idx < end and self._is_punct(idx, "<"):
            gen_end = self._skip_generic_angle(idx, end)
            if gen_end is None:
                raise CSharpParseError(
                    f"invalid generic parameter list at line {self.tokens[idx].line}"
                )
            idx = gen_end
        # Primary constructor parameters (record / C# 12 class/struct)
        if idx < end and self._is_punct(idx, "("):
            idx = self.pairs[idx] + 1
        # Base list / where constraints up to '{' or ';'
        while idx < end and not self._is_punct(idx, "{") and not self._is_punct(idx, ";"):
            if self._is_punct(idx, "<"):
                gen_end = self._skip_generic_angle(idx, end)
                if gen_end is not None:
                    idx = gen_end
                    continue
            if self._is_punct(idx, "(") or self._is_punct(idx, "["):
                idx = self.pairs[idx] + 1
                continue
            idx += 1
        if idx >= end:
            raise CSharpParseError(
                f"missing body or ';' for {kw} {type_name} at line {self.tokens[kw_idx].line}"
            )
        qual_name = f"{namespace}.{type_name}" if namespace else type_name
        has_test_attr = any(a.name in _TEST_TYPE_ATTRS for a in attrs)
        if self._is_punct(idx, ";"):
            if kw == "enum":
                raise CSharpParseError(
                    f"enum {type_name} requires a body at line {self.tokens[kw_idx].line}"
                )
            self._record_unit(qual_name, has_test_attr, 0, Counter(), "")
            return idx + 1
        close = self.pairs[idx]
        if kw == "enum":
            self._record_unit(qual_name, False, 0, Counter(), "")
            return close + 1
        has_test_method = self._parse_type_body(idx + 1, close, qual_name)
        type_checks = sum(1 for a in attrs if a.name == "ExpectedException")
        self._record_unit(qual_name, has_test_attr or has_test_method, type_checks, Counter(), "")
        return close + 1

    def _parse_type_body(self, start: int, end: int, owner_qual: str) -> bool:
        has_test_method = False
        idx = start
        self._source_cases.setdefault(owner_qual, {})
        while idx < end:
            if self._is_punct(idx, ";"):
                idx += 1
                continue
            attrs: list[_Attribute] = []
            while idx < end and self._is_punct(idx, "["):
                block_attrs, idx = self._parse_attribute_block(idx)
                attrs.extend(block_attrs)

            if idx >= end:
                if attrs:
                    raise CSharpParseError(
                        f"dangling attribute in type {owner_qual} at line {self.tokens[attrs[-1].start_idx].line}"
                    )
                break

            mod_start = idx
            while idx < end and self.tokens[idx].kind == "IDENT" and self.tokens[idx].text in _MODIFIERS:
                idx += 1
            if idx >= end:
                raise CSharpParseError(
                    f"dangling modifiers in type {owner_qual} at line {self.tokens[mod_start].line}"
                )

            if self._is_ident(idx) and self.tokens[idx].text in _TYPE_KEYWORDS:
                idx = self._parse_type_decl(idx, end, owner_qual, attrs)
                continue

            if self._is_ident(idx, "delegate"):
                idx = self._parse_delegate(idx, end)
                continue

            member_is_test, idx = self._parse_member(idx, end, owner_qual, attrs)
            if member_is_test:
                has_test_method = True
        return has_test_method

    def _parse_member(
        self, start: int, end: int, owner_qual: str, attrs: list[_Attribute]
    ) -> tuple[bool, int]:
        """Parse a method, constructor, property, indexer, event, operator, or field."""
        idx = start
        paren_idx: int | None = None
        member_name: str | None = None
        body_kind: str | None = None
        where_or_init = False

        # Scan member header up to top-level ';', '{', or '=>'.
        while idx < end:
            tok = self.tokens[idx]
            if tok.kind == "PUNCT":
                if tok.text == "<":
                    gen_end = self._skip_generic_angle(idx, end)
                    if gen_end is not None:
                        idx = gen_end
                        continue
                if tok.text == "(":
                    if paren_idx is None and not where_or_init:
                        paren_idx = idx
                        # Name immediately precedes '(' (or precedes '<T>(')
                        name_idx = idx - 1
                        if name_idx >= start and self._is_punct(name_idx, ">"):
                            # walk back past generic args
                            gdepth = 0
                            while name_idx >= start:
                                if self._is_punct(name_idx, ">"):
                                    gdepth += 1
                                elif self._is_punct(name_idx, ">>"):
                                    gdepth += 2
                                elif self._is_punct(name_idx, "<"):
                                    gdepth -= 1
                                    if gdepth == 0:
                                        name_idx -= 1
                                        break
                                name_idx -= 1
                        if name_idx >= start and self._is_ident(name_idx):
                            member_name = self.tokens[name_idx].text
                    idx = self.pairs[idx] + 1
                    continue
                if tok.text == "[":
                    idx = self.pairs[idx] + 1
                    continue
                if tok.text == ";":
                    body_kind = ";"
                    break
                if tok.text == "{":
                    body_kind = "{"
                    break
                if tok.text == "=>":
                    body_kind = "=>"
                    break
                if tok.text == "=":
                    where_or_init = True
                    # Field initializer — remember field name before '='
                    if member_name is None and idx > start and self._is_ident(idx - 1):
                        member_name = self.tokens[idx - 1].text
            elif tok.kind == "IDENT" and tok.text == "where":
                where_or_init = True
            idx += 1

        if body_kind is None:
            raise CSharpParseError(
                f"incomplete member declaration in {owner_qual} at line {self.tokens[start].line}"
            )

        # If it is a property/field (no param list), capture name if missing and inspect for data source
        if paren_idx is None or where_or_init and body_kind == ";" and "=" in [t.text for t in self.tokens[start:idx] if t.kind == "PUNCT"]:
            if attrs and idx == start:
                raise CSharpParseError(
                    f"dangling attribute before {self.tokens[idx].text!r} at line {self.tokens[idx].line}"
                )
            if member_name is None:
                # For property `public static IEnumerable<object[]> Cases => ...`
                for scan in range(idx - 1, start - 1, -1):
                    if self._is_ident(scan):
                        member_name = self.tokens[scan].text
                        break
            if body_kind == ";":
                if member_name:
                    eq_idx = self._find_top_level(start, idx, "=")
                    if eq_idx is not None:
                        self._extract_source_cases(owner_qual, member_name, eq_idx + 1, idx)
                        self._scan_generics_in_range(eq_idx + 1, idx)
                return False, idx + 1
            if body_kind == "=>":
                expr_start = idx + 1
                semi = self._skip_to_semicolon(expr_start, end)
                if member_name:
                    self._extract_source_cases(owner_qual, member_name, expr_start, semi - 1)
                self._scan_generics_in_range(expr_start, semi - 1)
                return False, semi
            # Property / event block `{ get; set; }` or `{ get { ... } }`
            close = self.pairs[idx]
            if member_name:
                self._extract_source_cases(owner_qual, member_name, idx + 1, close)
            self._validate_property_body(idx + 1, close, f"{owner_qual}.{member_name or '<prop>'}")
            return False, close + 1

        # Method / constructor / operator
        if member_name is None:
            member_name = "<member>"
        qual_name = f"{owner_qual}.{member_name}"
        paren_close = self.pairs[paren_idx]
        param_sig, param_cases = self._parse_parameters(paren_idx + 1, paren_close)
        unit_key = f"{qual_name}({param_sig})"
        is_test = any(a.name in _TEST_METHOD_ATTRS for a in attrs)

        cases = Counter(param_cases)
        source_refs: list[tuple[str, str]] = []
        attr_checks = 0
        for attr in attrs:
            if attr.name == "ExpectedException":
                attr_checks += 1
            if attr.name in _CASE_ATTRS:
                cases[f"{attr.name}:{_canonical_tokens(list(attr.args))}"] += 1
            elif attr.name in _SOURCE_ATTRS:
                cases[f"{attr.name}:{_canonical_tokens(list(attr.args))}"] += 1
                ref_name = self._extract_source_name(attr.args)
                if ref_name:
                    source_refs.append((attr.name, ref_name))

        body_tokens: list[_Token] = []
        body_start = idx
        body_end = idx
        if body_kind == ";":
            next_idx = idx + 1
        elif body_kind == "=>":
            expr_start = idx + 1
            next_idx = self._skip_to_semicolon(expr_start, end)
            body_start, body_end = expr_start, next_idx - 1
            body_tokens = self.tokens[body_start:body_end]
            self._scan_generics_in_range(body_start, body_end)
            if self._discover_mutants:
                self._collect_expr_body_mutants(qual_name, body_start, body_end)
            self._extract_source_cases(owner_qual, member_name, body_start, body_end)
        else:
            close = self.pairs[idx]
            body_start, body_end = idx + 1, close
            body_tokens = self.tokens[body_start:body_end]
            self._validate_block(body_start, body_end, symbol=qual_name)
            self._extract_source_cases(owner_qual, member_name, body_start, body_end)
            next_idx = close + 1

        checks = attr_checks + self._count_checks(body_tokens)
        self._record_unit(unit_key, is_test, checks, cases, param_sig, qual_name=qual_name)
        if source_refs:
            self._pending_sources.append((unit_key, owner_qual, source_refs))
        return is_test, next_idx

    def _find_top_level(self, start: int, end: int, punct: str) -> int | None:
        idx = start
        while idx < end:
            if self._is_punct(idx, punct):
                return idx
            if self._is_punct(idx, "(") or self._is_punct(idx, "[") or self._is_punct(idx, "{"):
                idx = self.pairs[idx] + 1
                continue
            idx += 1
        return None

    def _extract_source_name(self, args: tuple[_Token, ...]) -> str | None:
        if not args:
            return None
        if len(args) >= 4 and args[0].kind == "IDENT" and args[0].text == "nameof" and args[1].text == "(":
            # nameof(Source) or nameof(Type.Source)
            for idx in range(len(args) - 2, 1, -1):
                if args[idx].kind == "IDENT":
                    return args[idx].text
        if args[0].kind == "STRING" and args[0].text.startswith('"') and args[0].text.endswith('"'):
            inner = args[0].text[1:-1]
            if inner.isidentifier():
                return inner
        return None

    def _extract_source_cases(
        self, owner_qual: str, member_name: str, start: int, end: int
    ) -> None:
        """Collect literal test cases from array initializers, yield return, and .Add(...)."""
        found: list[str] = []
        idx = start
        while idx < end:
            tok = self.tokens[idx]
            # yield return <expr>;
            if (
                tok.kind == "IDENT"
                and tok.text == "yield"
                and self._is_ident(idx + 1, "return")
            ):
                expr_start = idx + 2
                expr_end = expr_start
                while expr_end < end and not self._is_punct(expr_end, ";"):
                    if self._is_punct(expr_end, "(") or self._is_punct(expr_end, "[") or self._is_punct(expr_end, "{"):
                        expr_end = self.pairs[expr_end] + 1
                    else:
                        expr_end += 1
                if expr_end > expr_start:
                    found.append(_canonical_tokens(self.tokens[expr_start:expr_end]))
                idx = expr_end + 1
                continue
            # .Add(<expr>)
            if (
                self._is_punct(idx, ".")
                and self._is_ident(idx + 1, "Add")
                and self._is_punct(idx + 2, "(")
            ):
                arg_close = self.pairs[idx + 2]
                if arg_close > idx + 3:
                    found.append(_canonical_tokens(self.tokens[idx + 3 : arg_close]))
                idx = arg_close + 1
                continue
            # new[] { ... }, new object[] { ... }, new TheoryData<...> { ... }
            if tok.kind == "IDENT" and tok.text == "new":
                scan = idx + 1
                while scan < end and not self._is_punct(scan, "{") and not self._is_punct(scan, ";") and not self._is_punct(scan, ","):
                    if self._is_punct(scan, "(") or self._is_punct(scan, "["):
                        scan = self.pairs[scan] + 1
                    else:
                        scan += 1
                if scan < end and self._is_punct(scan, "{"):
                    brace_close = self.pairs[scan]
                    inner = self.tokens[scan + 1 : brace_close]
                    for part in _split_top_level(inner):
                        if part:
                            found.append(_canonical_tokens(part))
                    idx = brace_close + 1
                    continue
            idx += 1
        if found:
            self._source_cases.setdefault(owner_qual, {}).setdefault(member_name, []).extend(found)

    def _parse_parameters(self, start: int, end: int) -> tuple[str, Counter[str]]:
        cases: Counter[str] = Counter()
        sig_parts: list[str] = []
        if start >= end:
            return "", cases
        param_idx = 0
        idx = start
        while idx < end:
            p_attrs: list[_Attribute] = []
            while idx < end and self._is_punct(idx, "["):
                block, idx = self._parse_attribute_block(idx)
                p_attrs.extend(block)
            for attr in p_attrs:
                if attr.name in _PARAM_CASE_ATTRS and attr.args:
                    for part in _split_top_level(list(attr.args)):
                        if part:
                            cases[f"Values:{param_idx}:{_canonical_tokens(part)}"] += 1
                elif attr.name in _PARAM_RANGE_ATTRS:
                    cases[f"Range:{param_idx}:{_canonical_tokens(list(attr.args))}"] += 1
            part_tokens: list[_Token] = []
            while idx < end:
                if self._is_punct(idx, ","):
                    idx += 1
                    break
                if self._is_punct(idx, "(") or self._is_punct(idx, "[") or self._is_punct(idx, "{"):
                    close = self.pairs[idx]
                    part_tokens.extend(self.tokens[idx : close + 1])
                    idx = close + 1
                    continue
                if self._is_punct(idx, "<"):
                    gen_end = self._skip_generic_angle(idx, end)
                    if gen_end is not None:
                        part_tokens.extend(self.tokens[idx:gen_end])
                        idx = gen_end
                        continue
                part_tokens.append(self.tokens[idx])
                idx += 1
            # Drop default value (= ...) and trailing param name to normalize type signature
            eq_pos = None
            depth = 0
            for j, t in enumerate(part_tokens):
                if t.kind == "PUNCT":
                    if t.text in ("(", "[", "{", "<"):
                        depth += 1
                    elif t.text in (")", "]", "}", ">"):
                        depth = max(0, depth - 1)
                    elif t.text == "=" and depth == 0:
                        eq_pos = j
                        break
            if eq_pos is not None:
                part_tokens = part_tokens[:eq_pos]
            if len(part_tokens) >= 2 and part_tokens[-1].kind == "IDENT":
                part_tokens = part_tokens[:-1]
            sig_parts.append(_canonical_tokens(part_tokens))
            param_idx += 1
        return ",".join(sig_parts), cases

    def _validate_property_body(self, start: int, end: int, symbol: str) -> None:
        idx = start
        while idx < end:
            if self._is_punct(idx, ";"):
                idx += 1
                continue
            if self._is_punct(idx, "{"):
                close = self.pairs[idx]
                self._validate_block(idx + 1, close, symbol=symbol)
                idx = close + 1
                continue
            if self._is_punct(idx, "=>"):
                idx = self._skip_to_semicolon(idx + 1, end)
                continue
            idx += 1

    def _validate_block(self, start: int, end: int, symbol: str) -> None:
        idx = start
        while idx < end:
            idx = self._validate_statement(idx, end, symbol=symbol)

    def _validate_statement(self, start: int, end: int, symbol: str) -> int:
        idx = start
        if idx >= end:
            return end
        # Empty statement
        if self._is_punct(idx, ";"):
            return idx + 1
        # Nested block
        if self._is_punct(idx, "{"):
            close = self.pairs[idx]
            self._validate_block(idx + 1, close, symbol=symbol)
            return close + 1
        # Attributes on local statement/function
        if self._is_punct(idx, "["):
            # Could be local function attribute OR collection expression/indexer?
            # Only parse as attribute if followed by a declaration or inside valid attribute syntax.
            close = self.pairs[idx]
            if close == idx + 1:
                raise CSharpParseError(
                    f"empty attribute list at line {self.tokens[idx].line}"
                )
            _, after = self._parse_attribute_block(idx)
            if after < end and (self._is_ident(after) or self._is_punct(after, "[")):
                return self._validate_statement(after, end, symbol=symbol)
            raise CSharpParseError(
                f"dangling attribute in block at line {self.tokens[idx].line}"
            )
        # Control statements with header (...)
        tok = self.tokens[idx]
        if tok.kind == "IDENT" and tok.text in _CONTROL_HEADER_KW:
            if idx + 1 >= end or not self._is_punct(idx + 1, "("):
                raise CSharpParseError(
                    f"expected '(' after '{tok.text}' at line {tok.line}"
                )
            p_close = self.pairs[idx + 1]
            self._scan_generics_in_range(idx + 2, p_close)
            if self._discover_mutants and tok.text in ("if", "while"):
                self._add_negate_condition_mutant(symbol, idx + 2, p_close)
                self._collect_range_mutants(symbol, idx + 2, p_close)
            return self._validate_statement(p_close + 1, end, symbol=symbol)
        if tok.kind == "IDENT" and tok.text in ("else", "finally"):
            return self._validate_statement(idx + 1, end, symbol=symbol)
        if tok.kind == "IDENT" and tok.text in ("try", "checked", "unchecked", "unsafe"):
            if idx + 1 < end and self._is_punct(idx + 1, "{"):
                close = self.pairs[idx + 1]
                self._validate_block(idx + 2, close, symbol=symbol)
                return close + 1
        if tok.kind == "IDENT" and tok.text == "catch":
            scan = idx + 1
            if scan < end and self._is_punct(scan, "("):
                scan = self.pairs[scan] + 1
            if scan < end and self._is_ident(scan, "when"):
                scan += 1
                if scan < end and self._is_punct(scan, "("):
                    scan = self.pairs[scan] + 1
            if scan < end and self._is_punct(scan, "{"):
                close = self.pairs[scan]
                self._validate_block(scan + 1, close, symbol=symbol)
                return close + 1
            raise CSharpParseError(f"expected '{{' after catch at line {tok.line}")
        if tok.kind == "IDENT" and tok.text == "switch":
            if idx + 1 < end and self._is_punct(idx + 1, "("):
                p_close = self.pairs[idx + 1]
                scan = p_close + 1
                if scan < end and self._is_punct(scan, "{"):
                    b_close = self.pairs[scan]
                    self._scan_generics_in_range(idx + 2, p_close)
                    self._validate_switch_body(scan + 1, b_close, symbol=symbol)
                    return b_close + 1
        if tok.kind == "IDENT" and tok.text == "do":
            after_body = self._validate_statement(idx + 1, end, symbol=symbol)
            if after_body < end and self._is_ident(after_body, "while"):
                if after_body + 1 < end and self._is_punct(after_body + 1, "("):
                    p_close = self.pairs[after_body + 1]
                    if p_close + 1 < end and self._is_punct(p_close + 1, ";"):
                        return p_close + 2
            raise CSharpParseError(f"invalid do-while statement at line {tok.line}")
        if tok.kind == "IDENT" and tok.text == "using":
            if idx + 1 < end and self._is_punct(idx + 1, "("):
                p_close = self.pairs[idx + 1]
                self._scan_generics_in_range(idx + 2, p_close)
                return self._validate_statement(p_close + 1, end, symbol=symbol)
        # case <expr>: or default:
        if tok.kind == "IDENT" and tok.text == "default" and self._is_punct(idx + 1, ":"):
            return idx + 2
        if tok.kind == "IDENT" and tok.text == "case":
            scan = idx + 1
            while scan < end and not self._is_punct(scan, ":"):
                if self._is_punct(scan, "(") or self._is_punct(scan, "[") or self._is_punct(scan, "{"):
                    scan = self.pairs[scan] + 1
                else:
                    scan += 1
            if scan >= end:
                raise CSharpParseError(f"missing ':' in case label at line {tok.line}")
            return scan + 1
        # Label `ident:`
        if tok.kind == "IDENT" and self._is_punct(idx + 1, ":"):
            return idx + 2

        # Expression / declaration / local-function statement.
        stmt_start = idx
        prev_tok: _Token | None = None
        prev_was_call_close = False
        seen_paren_after_name = False
        while idx < end:
            t = self.tokens[idx]
            if (
                prev_was_call_close
                and t.kind in ("IDENT", "NUMBER", "STRING", "CHAR")
                and not (
                    t.kind == "IDENT"
                    and t.text
                    in {
                        "as",
                        "is",
                        "in",
                        "where",
                        "when",
                        "switch",
                        "with",
                        "and",
                        "or",
                        "not",
                        "else",
                        "while",
                        "catch",
                        "finally",
                        "from",
                        "select",
                        "equals",
                        "by",
                        "on",
                        "into",
                        "orderby",
                        "ascending",
                        "descending",
                        "group",
                        "join",
                        "let",
                    }
                )
            ):
                raise CSharpParseError(
                    f"missing ';' before {t.text!r} at line {t.line}"
                )
            if t.kind == "PUNCT":
                if t.text == ";":
                    self._scan_generics_in_range(stmt_start, idx)
                    if self._discover_mutants:
                        self._collect_statement_mutants(symbol, stmt_start, idx)
                    return idx + 1
                if t.text == "(":
                    is_call = prev_tok is not None and (
                        (
                            prev_tok.kind == "IDENT"
                            and prev_tok.text not in _STATEMENT_EXPR_KEYWORDS
                        )
                        or (prev_tok.kind == "PUNCT" and prev_tok.text in (">", "]", ")"))
                    )
                    if prev_tok is not None and prev_tok.kind == "IDENT" and prev_tok.text not in _STATEMENT_EXPR_KEYWORDS:
                        seen_paren_after_name = True
                    p_close = self.pairs[idx]
                    self._scan_generics_in_range(idx + 1, p_close)
                    prev_tok = self.tokens[p_close]
                    prev_was_call_close = is_call
                    idx = p_close + 1
                    continue
                if t.text in ("[", "?["):
                    b_close = self.pairs[idx]
                    self._scan_generics_in_range(idx + 1, b_close)
                    prev_tok = self.tokens[b_close]
                    prev_was_call_close = False
                    idx = b_close + 1
                    continue
                if t.text == "{":
                    b_close = self.pairs[idx]
                    # Object/collection initializer, switch expression, or lambda body => continue until ';'
                    if prev_tok is not None and prev_tok.text in _EXPRESSION_BEFORE_BRACE:
                        self._validate_embedded_brace(idx + 1, b_close, prev_tok.text, symbol)
                        prev_tok = self.tokens[b_close]
                        prev_was_call_close = False
                        idx = b_close + 1
                        continue
                    # Local function `T Helper(...) { ... }`
                    if seen_paren_after_name and prev_tok is not None and prev_tok.text == ")":
                        self._validate_block(idx + 1, b_close, symbol=symbol)
                        return b_close + 1
                    # `new Foo { ... }` / `new Foo() { ... }` / `x with { ... }`
                    if self._is_initializer_start(stmt_start, idx):
                        prev_tok = self.tokens[b_close]
                        prev_was_call_close = False
                        idx = b_close + 1
                        continue
                    self._validate_block(idx + 1, b_close, symbol=symbol)
                    return b_close + 1
                prev_tok = t
                prev_was_call_close = False
                idx += 1
            else:
                prev_tok = t
                prev_was_call_close = False
                idx += 1
        raise CSharpParseError(
            f"missing ';' at line {self.tokens[stmt_start].line}"
        )

    def _is_initializer_start(self, stmt_start: int, brace_idx: int) -> bool:
        for scan in range(brace_idx - 1, stmt_start - 1, -1):
            t = self.tokens[scan]
            if t.kind == "PUNCT" and t.text in (";", "="):
                return True
            if t.kind == "IDENT" and t.text in ("new", "return", "yield", "throw", "with", "switch"):
                return True
        return False

    def _validate_embedded_brace(
        self, start: int, end: int, trigger: str, symbol: str
    ) -> None:
        if trigger == "=>":
            self._validate_block(start, end, symbol=symbol)
        else:
            self._scan_generics_in_range(start, end)
            if self._discover_mutants:
                self._collect_range_mutants(symbol, start, end)

    def _validate_switch_body(self, start: int, end: int, symbol: str) -> None:
        idx = start
        while idx < end:
            idx = self._validate_statement(idx, end, symbol=symbol)

    def _record_unit(
        self,
        unit_key: str,
        is_test: bool,
        checks: int,
        cases: Counter[str],
        param_sig: str,
        *,
        qual_name: str | None = None,
    ) -> None:
        self.units[unit_key] = _Unit(
            is_test=is_test,
            checks=checks,
            cases=cases,
            qual_name=qual_name if qual_name is not None else unit_key,
            param_sig=param_sig,
        )

    def _count_checks(self, tokens: list[_Token]) -> int:
        count = 0
        idx = 0
        length = len(tokens)
        while idx < length:
            tok = tokens[idx]
            # FluentAssertions: `.Should()...`
            if (
                tok.kind == "PUNCT"
                and tok.text == "."
                and idx + 2 < length
                and tokens[idx + 1].kind == "IDENT"
                and tokens[idx + 1].text == "Should"
                and tokens[idx + 2].kind == "PUNCT"
                and tokens[idx + 2].text == "("
            ):
                p_close = self._find_match_in(tokens, idx + 2)
                if p_close is not None:
                    chain_checks, idx = self._count_fluent_chain(tokens, p_close + 1)
                    count += chain_checks
                    continue
            # Member access call: `Assert.Equal(...)`, `Debug.Assert(...)`, `mock.Verify(...)`, `x.ShouldBe(...)`
            if (
                tok.kind == "IDENT"
                and idx + 3 < length
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].text == "."
                and tokens[idx + 2].kind == "IDENT"
            ):
                owner = tok.text
                member = tokens[idx + 2].text
                after_member = idx + 3
                if tokens[after_member].kind == "PUNCT" and tokens[after_member].text == "<":
                    after_member = self._skip_angle_in(tokens, after_member)
                is_call = (
                    after_member < length
                    and tokens[after_member].kind == "PUNCT"
                    and tokens[after_member].text == "("
                )
                if is_call:
                    if owner in _ASSERT_CLASSES:
                        arg_close = self._find_match_in(tokens, after_member)
                        args = tokens[after_member + 1 : arg_close] if arg_close else []
                        if not _is_trivial_assert(member, args):
                            count += 1
                        idx = after_member + 1
                        continue
                    if owner in _DIAGNOSTIC_ASSERT_CLASSES and member == "Assert":
                        arg_close = self._find_match_in(tokens, after_member)
                        args = tokens[after_member + 1 : arg_close] if arg_close else []
                        if not _is_trivial_assert("IsTrue", args):
                            count += 1
                        idx = after_member + 1
                        continue
                    if owner == "Should" and (
                        member.startswith("Throw")
                        or member.startswith("NotThrow")
                        or member == "CompleteIn"
                    ):
                        count += 1
                        idx = after_member + 1
                        continue
                    if member.startswith(_SHOULDLY_PREFIXES) or member in _MOCK_VERIFY_METHODS:
                        count += 1
                        idx = after_member + 1
                        continue
            # Direct helper call `AssertSomething(...)` (including `this.AssertSomething(...)`)
            if tok.kind == "IDENT" and tok.text.startswith("Assert") and tok.text not in _ASSERT_CLASSES:
                after_name = idx + 1
                if after_name < length and tokens[after_name].kind == "PUNCT" and tokens[after_name].text == "<":
                    after_name = self._skip_angle_in(tokens, after_name)
                if (
                    after_name < length
                    and tokens[after_name].kind == "PUNCT"
                    and tokens[after_name].text == "("
                ):
                    count += 1
            idx += 1
        return count

    def _find_match_in(self, tokens: list[_Token], open_idx: int) -> int | None:
        opener = tokens[open_idx].text
        closer = _OPEN_TO_CLOSE.get(opener)
        if closer is None:
            return None
        depth = 1
        idx = open_idx + 1
        while idx < len(tokens):
            t = tokens[idx]
            if t.kind == "PUNCT":
                if t.text == opener:
                    depth += 1
                elif t.text == closer:
                    depth -= 1
                    if depth == 0:
                        return idx
            idx += 1
        return None

    def _skip_angle_in(self, tokens: list[_Token], start: int) -> int:
        depth = 1
        idx = start + 1
        while idx < len(tokens) and depth > 0:
            t = tokens[idx]
            if t.kind == "PUNCT":
                if t.text == "<":
                    depth += 1
                elif t.text == ">":
                    depth -= 1
                elif t.text == ">>":
                    depth -= 2
            idx += 1
        return idx

    def _count_fluent_chain(self, tokens: list[_Token], start: int) -> tuple[int, int]:
        count = 0
        idx = start
        length = len(tokens)
        while idx < length and tokens[idx].kind == "PUNCT" and tokens[idx].text == ".":
            if idx + 1 >= length or tokens[idx + 1].kind != "IDENT":
                break
            member = tokens[idx + 1].text
            idx += 2
            if member == "Should" and idx < length and tokens[idx].kind == "PUNCT" and tokens[idx].text == "(":
                p_close = self._find_match_in(tokens, idx)
                if p_close is None:
                    break
                idx = p_close + 1
                continue
            if member in _FLUENT_CONNECTORS:
                continue
            if idx < length and tokens[idx].kind == "PUNCT" and tokens[idx].text == "<":
                idx = self._skip_angle_in(tokens, idx)
            if idx < length and tokens[idx].kind == "PUNCT" and tokens[idx].text == "(":
                p_close = self._find_match_in(tokens, idx)
                if p_close is None:
                    break
                count += 1
                idx = p_close + 1
                continue
            # Property step in chain (e.g. `.Message` or `.Value`) — stop only if non-dot follows
        return count, idx

    # --- Mutant discovery ---------------------------------------------------------------------

    def _add_mutant(
        self,
        symbol: str,
        start_tok: _Token,
        end_tok: _Token,
        category: str,
        operator_id: str,
        replacement: str,
        normalized_original: str,
        normalized_replacement: str,
    ) -> None:
        self.mutants.append(
            CSharpMutant(
                path=self._mutant_path,
                symbol=symbol,
                line=start_tok.line,
                col=start_tok.col,
                end_line=end_tok.line,
                end_col=end_tok.col + len(end_tok.text.encode("utf-8")),
                category=category,
                operator_id=operator_id,
                replacement=replacement,
                normalized_diff=f"{normalized_original}\n=>\n{normalized_replacement}",
            )
        )

    def _add_negate_condition_mutant(self, symbol: str, start: int, end: int) -> None:
        if start >= end:
            return
        first, last = self.tokens[start], self.tokens[end - 1]
        original = self.text[first.start : last.end]
        replacement = f"!({original})"
        self._add_mutant(
            symbol,
            first,
            last,
            "boolean-guard",
            "negate-condition",
            replacement,
            original,
            replacement,
        )

    def _collect_expr_body_mutants(self, symbol: str, start: int, end: int) -> None:
        # `=> true;` / `=> false;`
        if end - start == 1 and self.tokens[start].kind == "IDENT" and self.tokens[start].text in ("true", "false"):
            tok = self.tokens[start]
            repl = "false" if tok.text == "true" else "true"
            op = "true-to-false" if tok.text == "true" else "false-to-true"
            self._add_mutant(symbol, tok, tok, "return-value", op, repl, tok.text, repl)
            return
        self._collect_range_mutants(symbol, start, end)

    def _collect_statement_mutants(self, symbol: str, start: int, end: int) -> None:
        if start >= end:
            return
        first = self.tokens[start]
        # Statement-level `throw ...;` -> `;` (skip trailing semicolon)
        if first.kind == "IDENT" and first.text == "throw":
            last = self.tokens[end - 1]
            orig = self.text[first.start : last.end]
            self._add_mutant(symbol, first, last, "error-handling", "throw-to-noop", "", orig, "")
            return
        # `return true;` / `return false;`
        if (
            first.kind == "IDENT"
            and first.text == "return"
            and end - start == 2
            and self.tokens[start + 1].kind == "IDENT"
            and self.tokens[start + 1].text in ("true", "false")
        ):
            tok = self.tokens[start + 1]
            repl = "false" if tok.text == "true" else "true"
            op = "true-to-false" if tok.text == "true" else "false-to-true"
            self._add_mutant(symbol, tok, tok, "return-value", op, repl, tok.text, repl)
            return
        self._collect_range_mutants(symbol, start, end)

    def _collect_range_mutants(self, symbol: str, start: int, end: int) -> None:
        for idx in range(start, end):
            tok = self.tokens[idx]
            if tok.kind != "PUNCT":
                continue
            if tok.text in _COMPARE_MUTATIONS and idx not in self.generic_angles:
                op, repl = _COMPARE_MUTATIONS[tok.text]
                self._add_mutant(
                    symbol, tok, tok, "comparison-boundary", op, repl, tok.text, repl
                )
            elif tok.text in _BOOL_MUTATIONS:
                op, repl = _BOOL_MUTATIONS[tok.text]
                self._add_mutant(
                    symbol, tok, tok, "boolean-guard", op, repl, tok.text, repl
                )


def _is_trivial_assert(method: str, args: list[_Token]) -> bool:
    if method == "Pass":
        return True
    if not args:
        return False
    first_arg = _split_top_level(args)[0]
    if len(first_arg) != 1 or first_arg[0].kind != "IDENT":
        return False
    if method in _TRIVIAL_TRUE and first_arg[0].text == "true":
        return True
    if method in _TRIVIAL_FALSE and first_arg[0].text == "false":
        return True
    return False


def _parse_source(
    source: str, *, bom_bytes: int = 0, discover_path: str | None = None
) -> _Parser:
    lexer = _Lexer(source, bom_bytes=bom_bytes)
    tokens = lexer.tokenize()
    pairs = _check_delimiter_balance(tokens)
    parser = _Parser(source, tokens, pairs)
    if discover_path is not None:
        parser._discover_mutants = True
        parser._mutant_path = discover_path
    parser._parse_top_level()
    return parser


def parse_csharp(source: str) -> None:
    """Validate C# syntax structurally; raise ``CSharpParseError`` on failure."""
    _parse_source(source)


def _match_units(
    old: dict[str, _Unit], new: dict[str, _Unit]
) -> tuple[bool, list[tuple[_Unit, _Unit]]]:
    """Match old units to new units, handling method overloads cleanly."""
    missing = _Unit(False, 0, Counter(), "", "")
    old_by_qual: dict[str, list[str]] = {}
    new_by_qual: dict[str, list[str]] = {}
    for key, unit in old.items():
        old_by_qual.setdefault(unit.qual_name, []).append(key)
    for key, unit in new.items():
        new_by_qual.setdefault(unit.qual_name, []).append(key)

    pairs: list[tuple[_Unit, _Unit]] = []
    removed_test = False
    for qual, old_keys in old_by_qual.items():
        new_keys = set(new_by_qual.get(qual, ()))
        unmatched_old: list[str] = []
        matched_new: set[str] = set()
        for key in old_keys:
            if key in new_keys:
                pairs.append((old[key], new[key]))
                matched_new.add(key)
            else:
                unmatched_old.append(key)
        remaining_new = [key for key in new_keys if key not in matched_new]
        if len(unmatched_old) == 1 and len(remaining_new) == 1:
            # Single renamed signature of the same method (e.g., adding a Theory parameter).
            pairs.append((old[unmatched_old[0]], new[remaining_new[0]]))
        else:
            for key in unmatched_old:
                if old[key].is_test:
                    removed_test = True
                pairs.append((old[key], missing))
    return removed_test, pairs


def csharp_weakening(before: str, after: str | None) -> str | None:
    """Return the reason why ``after`` weakens the C# test file ``before``, or ``None``."""
    try:
        old_parser = _parse_source(before)
        new_parser = _parse_source(after or "")
    except (CSharpParseError, RecursionError, MemoryError):
        return UNPARSABLE
    removed_test, pairs = _match_units(old_parser.units, new_parser.units)
    if removed_test or any(
        old_unit.is_test and not new_unit.is_test for old_unit, new_unit in pairs
    ):
        return FUNCTION_REMOVED
    if any(old_unit.checks > new_unit.checks for old_unit, new_unit in pairs):
        return ASSERTION_REMOVED
    if any(old_unit.cases - new_unit.cases for old_unit, new_unit in pairs):
        return CASE_REMOVED
    return None


def discover_csharp_mutants(repo: Path, path: str) -> list[CSharpMutant]:
    """Discover deterministic C# mutants in ``repo / path``."""
    raw = (repo / path).read_bytes()
    bom_bytes = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
    text = raw[bom_bytes:].decode("utf-8")
    parser = _parse_source(text, bom_bytes=bom_bytes, discover_path=path)
    return parser.mutants


def apply_csharp_mutant(source: bytes, mutant: CSharpMutant) -> bytes:
    """Apply ``mutant`` to ``source`` using exact UTF-8 byte offsets."""
    starts = _byte_offsets(source)
    start = starts[mutant.line - 1] + mutant.col
    end = starts[mutant.end_line - 1] + mutant.end_col
    return source[:start] + mutant.replacement.encode("utf-8") + source[end:]
