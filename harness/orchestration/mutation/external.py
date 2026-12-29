"""Adapters of external Python mutation tools: the tool only lists mutants, the harness runs them.

The project interpreter runs `external_driver.py` with the tool it has installed. Baseline, coverage,
timeouts and test runs stay those of `python-ast`, so every Python tool has the same outcomes
(ADR 0054, section 2). Nothing is downloaded: a missing tool is a `MutationToolError`.
"""

from __future__ import annotations

import ast
import bisect
import io
import json
import re
import subprocess
import tempfile
import tokenize
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from .model import AdapterIdentity, MutantCandidate, MutationToolError
from .python_ast import MODULE_SYMBOL, PythonAstAdapter, _child_env, _tail
from .registry import AdapterRuntime

_BOM = "﻿"
_DRIVER = Path(__file__).with_name("external_driver.py")
_DRIVER_SECONDS = 300
_VERSIONS_SECONDS = 60
_VERSIONS = """\
import importlib.metadata, json, platform, sys
try:
    found = importlib.metadata.version(sys.argv[1])
except importlib.metadata.PackageNotFoundError:
    found = None
print(json.dumps([found, platform.python_version()]))
"""
_LAYOUT_TOKENS = frozenset(
    {tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT}
)


@dataclass(frozen=True)
class ExternalTool:
    """A tool by its distribution name, the versions `[minimum, below)` whose API the driver knows,
    and its operators with their categories; the other operators fit no category of ADR 0054."""

    name: str
    minimum: tuple[int, ...]
    below: tuple[int, ...]
    operators: Mapping[str, str]
    # Operators that change a returned value only inside a `return` statement.
    return_only: frozenset[str] = field(default=frozenset())

    @property
    def supported(self) -> str:
        """The supported versions as a requirement, such as `cosmic-ray>=8.8,<9`."""
        minimum, below = (".".join(map(str, item)) for item in (self.minimum, self.below))
        return f"{self.name}>={minimum},<{below}"


_COSMIC_RAY_RETURNS = ("core/NumberReplacer", "core/ReplaceFalseWithTrue", "core/ReplaceTrueWithFalse")
COSMIC_RAY = ExternalTool(
    "cosmic-ray",
    # Earlier versions fail on `except (OSError, module.Error)`.
    (8, 8),
    (9,),
    {
        **dict.fromkeys(
            (
                "core/ReplaceComparisonOperator_GtE_Gt",
                "core/ReplaceComparisonOperator_Gt_GtE",
                "core/ReplaceComparisonOperator_LtE_Lt",
                "core/ReplaceComparisonOperator_Lt_LtE",
            ),
            "comparison-boundary",
        ),
        **dict.fromkeys(
            (
                "core/AddNot",
                "core/ReplaceAndWithOr",
                "core/ReplaceOrWithAnd",
                "core/ReplaceUnaryOperator_Delete_Not",
            ),
            "boolean-guard",
        ),
        **dict.fromkeys(_COSMIC_RAY_RETURNS, "return-value"),
        "core/ExceptionReplacer": "error-handling",
    },
    frozenset(_COSMIC_RAY_RETURNS),
)
_MUTMUT_RETURNS = ("False-to-True", "Float", "Integer", "True-to-False")
# The driver names these operators after the syntax nodes they change: mutmut numbers its mutants.
MUTMUT = ExternalTool(
    "mutmut",
    # Earlier versions have no `IfExp` mutants.
    (3, 8),
    (4,),
    {
        **dict.fromkeys(
            (
                "GreaterThan-to-GreaterThanEqual",
                "GreaterThanEqual-to-GreaterThan",
                "LessThan-to-LessThanEqual",
                "LessThanEqual-to-LessThan",
            ),
            "comparison-boundary",
        ),
        **dict.fromkeys(("And-to-Or", "IfExp", "Not-removed", "Or-to-And"), "boolean-guard"),
        **dict.fromkeys(_MUTMUT_RETURNS, "return-value"),
    },
    frozenset(_MUTMUT_RETURNS),
)


class _Source:
    """One module: it turns an edit of a tool into a candidate over a whole expression."""

    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.text = text.removeprefix(_BOM)
        # `apply_mutant` counts the bytes of the file, and `ast` those of the text without the BOM.
        self._bom_bytes = len(text.encode("utf-8")) - len(self.text.encode("utf-8"))
        self._lines = [0, *(item.end() for item in re.finditer(r"\r\n|\r|\n", self.text))]
        self._statements = list(self._walk(ast.parse(self.text), ""))
        # An empty token (the end of the file, the middle of an f-string) bounds no expression.
        tokens = [
            item
            for item in tokenize.generate_tokens(io.StringIO(self.text, newline="").readline)
            if item.string and item.type not in _LAYOUT_TOKENS
        ]
        self._tokens = [item.string for item in tokens]
        self._starts = [self._lines[item.start[0] - 1] + item.start[1] for item in tokens]
        self._ends = [self._lines[item.end[0] - 1] + item.end[1] for item in tokens]

    def _offset(self, line: int, column: int) -> int:
        """The character offset of an `ast` position, whose column counts UTF-8 bytes."""
        start = self._lines[line - 1]
        # A character takes at least one byte, so the prefix never needs more characters.
        prefix = self.text[start : start + column].encode("utf-8")[:column]
        return start + len(prefix.decode("utf-8"))

    def _span(self, node: ast.stmt | ast.expr) -> tuple[int, int]:
        first: ast.stmt | ast.expr = node
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            first = (*node.decorator_list, node)[0]
        return (
            self._offset(first.lineno, first.col_offset),
            self._offset(cast(int, node.end_lineno), cast(int, node.end_col_offset)),
        )

    def _walk(self, parent: ast.AST, scope: str) -> Iterator[tuple[int, int, ast.stmt, str]]:
        """Every statement with its range and the qualified name of its symbol."""
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.expr):
                continue
            inner = scope
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = f"{scope}.{child.name}" if scope else child.name
            if isinstance(child, ast.stmt):
                yield *self._span(child), child, inner or MODULE_SYMBOL
            yield from self._walk(child, inner)

    def _grouped(self, node: ast.expr) -> tuple[int, int]:
        """The range of an expression with the parentheses around it, which `ast` leaves out."""
        start, end = self._span(node)
        first, last = bisect.bisect_left(self._starts, start), bisect.bisect_left(self._ends, end)
        while (
            first > 0
            and last + 1 < len(self._tokens)
            and (self._tokens[first - 1], self._tokens[last + 1]) == ("(", ")")
        ):
            first, last = first - 1, last + 1
            start, end = self._starts[first], self._ends[last]
        return start, end

    def _expression(self, statement: ast.stmt, start: int, end: int) -> tuple[int, int]:
        """The outermost expression of the statement around an edit, or the lines of the edit."""
        nodes: list[ast.AST] = [statement]
        while nodes:
            for child in ast.iter_child_nodes(nodes.pop()):
                if isinstance(child, ast.expr):
                    first, last = self._grouped(child)
                    if first <= start and end <= last:
                        return first, last
                elif not isinstance(child, ast.stmt):
                    nodes.append(child)
        first = self._lines[self._position(start)[0] - 1]
        line_end = re.compile(r"[\r\n]|$").search(self.text, end)
        return first, line_end.start() if line_end else len(self.text)

    def _position(self, offset: int) -> tuple[int, int]:
        """The 1-based line of a character offset and its column in bytes of the file."""
        line = bisect.bisect_right(self._lines, offset)
        column = len(self.text[self._lines[line - 1] : offset].encode("utf-8"))
        return line, column + (self._bom_bytes if line == 1 else 0)

    def candidate(
        self, tool: ExternalTool, operator_id: str, start: int, end: int, replacement: str
    ) -> MutantCandidate | None:
        """The candidate of one edit, or `None` when its operator needs a `return` around it."""
        around = [item for item in self._statements if item[0] <= start and end <= item[1]]
        if not around:
            raise ValueError(f"{operator_id} changes {self.path} outside every statement")
        _, _, statement, symbol = min(around, key=lambda item: item[1] - item[0])
        if operator_id in tool.return_only and not isinstance(statement, ast.Return):
            return None
        first, last = self._expression(statement, start, end)
        mutated = self.text[first:start] + replacement + self.text[end:last]
        (line, column), (end_line, end_column) = self._position(first), self._position(last)
        return MutantCandidate(
            path=self.path,
            symbol=symbol,
            line=line,
            col=column,
            end_line=end_line,
            end_col=end_column,
            category=tool.operators[operator_id],
            operator_id=operator_id,
            replacement=mutated,
            normalized_diff=f"{self.text[first:last]}\n=>\n{mutated}",
        )


class ExternalPythonAdapter(PythonAstAdapter):
    """`python-ast` whose mutants come from an external tool of the project environment."""

    def __init__(self, tool: ExternalTool, runtime: AdapterRuntime | None = None) -> None:
        super().__init__(runtime)
        self._tool = tool
        self.name = tool.name

    def operator_ids(self) -> tuple[str, ...]:
        """The operators of the tool that belong to a category."""
        return tuple(sorted(self._tool.operators))

    @contextmanager
    def _workdir(self) -> Iterator[Path]:
        """A new empty directory: the first import path of `python -c` must hold no module."""
        parent = None if self._runtime is None else self._runtime.scratch
        if parent is not None:
            parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="harness-mutation-", dir=parent) as name:
            yield Path(name)

    def identity(self) -> AdapterIdentity:
        """The installed version of the tool and the Python that runs it.

        Raises:
            MutationToolError: The tool is missing or its version is outside the supported range.
        """
        with self._workdir() as work:
            try:
                run = self._run(
                    ["-c", _VERSIONS, self._tool.name], work, _child_env(work), _VERSIONS_SECONDS
                )
            except subprocess.TimeoutExpired as exc:
                raise self._unusable(str(exc)) from exc
        if run.returncode != 0:
            raise self._unusable(_tail(run))
        try:
            # The start-up code of the project environment may print before the answer.
            found, python = cast(
                tuple[str | None, str], json.loads(run.stdout.splitlines()[-1])
            )
        except (IndexError, TypeError, ValueError) as exc:
            raise self._unusable(f"unreadable version answer: {exc!r}") from exc
        remedy = (
            f"install '{self._tool.supported}' in the environment of the project; the phase itself "
            "downloads nothing"
        )
        if found is None:
            raise MutationToolError(
                f"{self._tool.name} is not installed in the project interpreter", remedy=remedy
            )
        numbers = tuple(int(part) for part in re.findall(r"\d+", found.partition("+")[0])[:3])
        if not self._tool.minimum <= numbers < self._tool.below:
            raise MutationToolError(
                f"{self._tool.name} {found} is not supported: the adapter needs "
                f"{self._tool.supported}",
                remedy=remedy,
            )
        return AdapterIdentity(self._tool.name, found, "python", python)

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        """The candidates of each file; a file that does not parse yields none.

        Raises:
            MutationToolError: The tool failed, or a file is not UTF-8. A lost mutant would raise
                the score, so nothing is skipped in silence.
        """
        sources: dict[str, _Source] = {}
        for path in files:
            try:
                content = (workspace / path).read_bytes()
                ast.parse(content, filename=path)
            except (OSError, SyntaxError, ValueError):
                continue
            try:
                sources[path] = _Source(path, content.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise MutationToolError(
                    f"{path} is not a UTF-8 file, and {self._tool.name} mutants need one",
                    remedy="convert the file to UTF-8 or add it to "
                    "quality_metrics.mutation.exclude_paths",
                ) from exc
        if not sources:
            return []
        try:
            edits = self._edits({path: source.text for path, source in sources.items()})
            found = [
                sources[path].candidate(self._tool, *edit) for path in sources for edit in edits[path]
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise self._broken(f"unreadable answer: {exc!r}") from exc
        return [item for item in found if item is not None]

    def _broken(self, detail: str) -> MutationToolError:
        return MutationToolError(
            f"{self._tool.name} did not list its mutants: {detail}",
            remedy=f"check that {self._tool.name} works in the project environment, or select "
            "python-ast in quality_metrics.mutation.tools.python",
        )

    def _edits(self, files: Mapping[str, str]) -> dict[str, list[tuple[str, int, int, str]]]:
        """The answer of the driver to one request over all files."""
        with self._workdir() as work:
            request, answer = work / "request.json", work / "answer.json"
            request.write_text(
                json.dumps(
                    {
                        "tool": self._tool.name,
                        "operators": self.operator_ids(),
                        "files": files,
                    }
                ),
                encoding="utf-8",
            )
            code = _DRIVER.read_text(encoding="utf-8")
            try:
                run = self._run(
                    ["-c", code, str(request), str(answer)], work, _child_env(work), _DRIVER_SECONDS
                )
            except subprocess.TimeoutExpired as exc:
                raise self._broken(f"no answer within {_DRIVER_SECONDS} s") from exc
            if run.returncode != 0:
                raise self._broken(_tail(run))
            if not answer.is_file():
                raise self._broken("it wrote no answer")
            return cast(
                dict[str, list[tuple[str, int, int, str]]],
                json.loads(answer.read_text(encoding="utf-8")),
            )
