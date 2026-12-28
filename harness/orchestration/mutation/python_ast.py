"""The built-in `python-ast` adapter: stdlib `ast` operators, `pytest` and `coverage.py` contexts.

The harness process never imports `coverage` or `pytest`: they run as subprocesses of the project
interpreter (`sys.executable` by default), so the harness keeps no runtime dependency (ADR 0054).
Each run copies the workspace into a temporary clean room; the candidate worktree never changes.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import cast

from .model import (
    AdapterIdentity,
    MutantCandidate,
    MutantResult,
    MutationBaselineError,
)
from .registry import ExecutionLimits, ExecutionResult

TOOL = "python-ast"
# Raise the version whenever the operator set changes: it enters the comparison fingerprint.
TOOL_VERSION = "1.0.0"
MODULE_SYMBOL = "<module>"
OPERATOR_IDS = (
    "and-to-or",
    "false-to-true",
    "gt-to-gte",
    "gte-to-gt",
    "handler-to-reraise",
    "lt-to-lte",
    "lte-to-lt",
    "negate-condition",
    "or-to-and",
    "raise-to-pass",
    "true-to-false",
    "value-to-none",
)
_COMPARE: dict[type[ast.cmpop], tuple[str, ast.cmpop]] = {
    ast.Lt: ("lt-to-lte", ast.LtE()),
    ast.LtE: ("lte-to-lt", ast.Lt()),
    ast.Gt: ("gt-to-gte", ast.GtE()),
    ast.GtE: ("gte-to-gt", ast.Gt()),
}
_COPY_IGNORED = ("__pycache__", ".pytest_cache", ".coverage*")
_ENV_DROPPED_PREFIXES = ("COVERAGE_", "COV_CORE_", "PYTEST_XDIST_")
_ENV_DROPPED = ("PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST")
# The test phases `pytest-cov` appends to a context after the last `|`.
_CONTEXT_PHASES = frozenset({"run", "setup", "teardown"})
# The tail of a failed baseline kept in the error message.
_BASELINE_TAIL = 2000


def _byte_offsets(source: bytes) -> list[int]:
    """The byte offset of each line start; `ast` positions are 1-based lines and UTF-8 columns."""
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def apply_mutant(source: bytes, mutant: MutantCandidate) -> bytes:
    """The source with the mutant's range replaced; every other byte stays as it was."""
    starts = _byte_offsets(source)
    start = starts[mutant.line - 1] + mutant.col
    end = starts[mutant.end_line - 1] + mutant.end_col
    return source[:start] + mutant.replacement.encode("utf-8") + source[end:]


class _Finder(ast.NodeVisitor):
    """Collect the candidates of one module, tracking the innermost enclosing symbol."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: list[MutantCandidate] = []

    @property
    def symbol(self) -> str:
        return ".".join(self.scope) or MODULE_SYMBOL

    def _add(
        self,
        node: ast.AST,
        end: ast.AST,
        category: str,
        operator_id: str,
        replacement: str,
        original: str,
        normalized: str,
    ) -> None:
        self.found.append(
            MutantCandidate(
                path=self.path,
                symbol=self.symbol,
                line=cast(int, getattr(node, "lineno")),
                col=cast(int, getattr(node, "col_offset")),
                end_line=cast(int, getattr(end, "end_lineno")),
                end_col=cast(int, getattr(end, "end_col_offset")),
                category=category,
                operator_id=operator_id,
                replacement=replacement,
                normalized_diff=f"{original}\n=>\n{normalized}",
            )
        )

    def _expression(
        self, node: ast.expr, category: str, operator_id: str, replacement: str
    ) -> None:
        self._add(
            node, node, category, operator_id, replacement, ast.unparse(node), replacement
        )

    def _scoped(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _scoped
    visit_AsyncFunctionDef = _scoped
    visit_ClassDef = _scoped

    def visit_Compare(self, node: ast.Compare) -> None:
        chained = len(node.ops) > 1
        for index, op in enumerate(node.ops):
            swap = _COMPARE.get(type(op))
            if swap is None:
                continue
            operator_id, replacement_op = swap
            ops = list(node.ops)
            ops[index] = replacement_op
            mutated = ast.Compare(left=node.left, ops=ops, comparators=node.comparators)
            self._expression(
                node,
                "comparison-boundary",
                f"{operator_id}@{index}" if chained else operator_id,
                ast.unparse(mutated),
            )
        self.generic_visit(node)

    def _negate(self, test: ast.expr) -> None:
        self._expression(
            test, "boolean-guard", "negate-condition", f"not ({ast.unparse(test)})"
        )

    def visit_If(self, node: ast.If) -> None:
        self._negate(node.test)
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self._negate(node.test)
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self._negate(node.test)
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self._negate(node.test)
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        if isinstance(node.op, ast.And):
            operator_id, op = "and-to-or", cast(ast.boolop, ast.Or())
        else:
            operator_id, op = "or-to-and", ast.And()
        mutated = ast.BoolOp(op=op, values=node.values)
        self._expression(node, "boolean-guard", operator_id, f"({ast.unparse(mutated)})")
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        value = node.value
        if isinstance(value, ast.Constant) and value.value is True:
            self._expression(value, "return-value", "true-to-false", "False")
        elif isinstance(value, ast.Constant) and value.value is False:
            self._expression(value, "return-value", "false-to-true", "True")
        elif value is not None and not (
            isinstance(value, ast.Constant) and value.value is None
        ):
            self._expression(value, "return-value", "value-to-none", "None")
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self._add(node, node, "error-handling", "raise-to-pass", "pass", ast.unparse(node), "pass")
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        first, last = node.body[0], node.body[-1]
        if len(node.body) == 1 and isinstance(first, ast.Raise) and first.exc is None:
            # A handler that already re-raises would yield a mutant equal to the original.
            self.generic_visit(node)
            return
        # Blank lines keep every later line number, so coverage still maps to the source.
        padding = "\n" * (cast(int, last.end_lineno) - first.lineno)
        self._add(
            first,
            last,
            "error-handling",
            "handler-to-reraise",
            "raise" + padding,
            "\n".join(ast.unparse(statement) for statement in node.body),
            "raise",
        )
        self.generic_visit(node)


def _symbols(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    """Every `def`/`async def`/`class` with its qualified name."""
    stack: list[tuple[str, ast.AST]] = [("", tree)]
    while stack:
        prefix, parent = stack.pop()
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                name = f"{prefix}.{child.name}" if prefix else child.name
                yield name, child
                stack.append((name, child))
            else:
                stack.append((prefix, child))


def _child_env(pycache: Path) -> dict[str, str]:
    """A copy of the environment without coverage or pytest state of a parent run."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in _ENV_DROPPED and not key.startswith(_ENV_DROPPED_PREFIXES)
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPYCACHEPREFIX"] = str(pycache)
    return env


def _contexts(coverage_json: Path, root: Path) -> dict[str, dict[str, list[str]]]:
    """Covering test contexts by POSIX path and line from `coverage json --show-contexts`."""
    data = cast(Mapping[str, object], json.loads(coverage_json.read_text(encoding="utf-8")))
    files = cast(Mapping[str, Mapping[str, object]], data.get("files", {}))
    resolved_root = root.resolve()
    contexts: dict[str, dict[str, list[str]]] = {}
    for name, entry in files.items():
        path = Path(name)
        if path.is_absolute():
            try:
                path = path.resolve().relative_to(resolved_root)
            except ValueError:
                continue
        lines = cast(Mapping[str, list[str]], entry.get("contexts", {}))
        contexts[PurePosixPath(path.as_posix()).as_posix()] = {
            line: list(names) for line, names in lines.items()
        }
    return contexts


def _strip_phase(context: str) -> str:
    """The node id of a `pytest-cov` context without its `|run`/`|setup`/`|teardown` suffix."""
    node_id, separator, phase = context.rpartition("|")
    return node_id if separator and phase in _CONTEXT_PHASES else context


def _covering_tests(
    contexts: Mapping[str, Mapping[str, list[str]]], mutant: MutantCandidate
) -> tuple[str, ...]:
    """Sorted test node ids whose context covers a line of the mutant; import-time lines are skipped."""
    lines = contexts.get(mutant.path, {})
    tests = {
        _strip_phase(context)
        for line in range(mutant.line, mutant.end_line + 1)
        for context in lines.get(str(line), [])
        if context
    }
    return tuple(sorted(test for test in tests if test))


class PythonAstAdapter:
    """The built-in Python adapter over stdlib `ast`, `pytest` and `pytest-cov` test contexts."""

    name: str = TOOL
    suffixes: tuple[str, ...] = (".py",)

    def __init__(self, python: str | None = None) -> None:
        self._python = python or sys.executable

    def identity(self) -> AdapterIdentity:
        """`python-ast` with its version and the Python runtime."""
        return AdapterIdentity(TOOL, TOOL_VERSION, "python", platform.python_version())

    def operator_ids(self) -> tuple[str, ...]:
        """Every operator of this tool version."""
        return OPERATOR_IDS

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        """The candidates of each file; a file that does not parse yields none."""
        found: list[MutantCandidate] = []
        for path in files:
            try:
                tree = ast.parse((workspace / path).read_bytes(), filename=path)
            except (OSError, SyntaxError, ValueError):
                continue
            finder = _Finder(path)
            finder.visit(tree)
            found.extend(finder.found)
        return found

    def symbol_body_sha256(self, workspace: Path, path: str, symbol: str) -> str | None:
        """The sha256 of the symbol's source segment; the whole file for `<module>`."""
        try:
            source = (workspace / path).read_bytes()
        except OSError:
            return None
        if symbol == MODULE_SYMBOL:
            return hashlib.sha256(source).hexdigest()
        try:
            text = source.decode("utf-8")
            tree = ast.parse(text, filename=path)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            return None
        # Same-named definitions (a property getter and its setter) share one hash in source order,
        # so an edit of any of them invalidates a waiver.
        nodes = sorted(
            (cast(ast.stmt, node) for name, node in _symbols(tree) if name == symbol),
            key=lambda node: (node.lineno, node.col_offset),
        )
        segments = [ast.get_source_segment(text, node) for node in nodes]
        if not segments or any(segment is None for segment in segments):
            return None
        return hashlib.sha256(
            "\0".join(cast(list[str], segments)).encode("utf-8")
        ).hexdigest()

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        """Run the baseline with coverage contexts, then each covered mutant on its tests."""
        clean = Path(tempfile.mkdtemp(prefix="harness-mutation-"))
        try:
            root = clean / "work"
            shutil.copytree(
                workspace,
                root,
                ignore=shutil.ignore_patterns(".git", *_COPY_IGNORED),
                ignore_dangling_symlinks=True,
            )
            return self._execute(clean, root, mutants, limits, tests)
        finally:
            shutil.rmtree(clean, ignore_errors=True)

    def _run(
        self, argv: list[str], root: Path, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [self._python, *argv],
            cwd=root,
            env=dict(env),
            capture_output=True,
            timeout=timeout,
            check=False,
        )

    def _baseline(
        self, clean: Path, root: Path, env: Mapping[str, str], limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> tuple[float, dict[str, dict[str, list[str]]]]:
        started = time.monotonic()
        argv = [
            "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(root),
            "--cov=.", "--cov-context=test", "--cov-report=", *tests,
        ]
        try:
            baseline = self._run(argv, root, env, limits.stage_timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            raise MutationBaselineError(
                "the unmutated test run exceeded the stage timeout",
                remedy="raise stage_timeout_seconds or narrow the tests of the mutation run",
            ) from exc
        if baseline.returncode != 0:
            tail = (baseline.stdout + baseline.stderr).decode("utf-8", "replace")
            raise MutationBaselineError(
                f"the unmutated test run failed with exit code {baseline.returncode}: "
                f"{tail[-_BASELINE_TAIL:]}",
                remedy="make the tests pass without mutants before a mutation run",
            )
        elapsed = time.monotonic() - started
        report = clean / "cov.json"
        exported = self._run(
            ["-m", "coverage", "json", "--show-contexts", "-o", str(report), "-q"],
            root,
            env,
            limits.stage_timeout_seconds,
        )
        if exported.returncode != 0 or not report.is_file():
            raise MutationBaselineError(
                "coverage json produced no test contexts",
                remedy="install pytest-cov and coverage in the project interpreter",
            )
        return elapsed, _contexts(report, root)

    def _execute(
        self,
        clean: Path,
        root: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        started = time.monotonic()
        env = _child_env(clean / "pycache")
        elapsed, contexts = self._baseline(clean, root, env, limits, tests)
        timeout = min(limits.cap, max(limits.per_mutant_min, limits.multiplier * elapsed))
        results: list[MutantResult] = []
        not_executed: list[str] = []
        for mutant in mutants:
            if time.monotonic() - started >= limits.stage_timeout_seconds:
                not_executed.append(mutant.fingerprint)
                continue
            covering = _covering_tests(contexts, mutant)
            outcome = "no_coverage" if not covering else self._outcome(
                root, mutant, covering, env, timeout
            )
            results.append(MutantResult(mutant.fingerprint, outcome, covering))
        return ExecutionResult(tuple(results), tuple(not_executed))

    def _outcome(
        self,
        root: Path,
        mutant: MutantCandidate,
        covering: tuple[str, ...],
        env: Mapping[str, str],
        timeout: float,
    ) -> str:
        target = root / mutant.path
        original = target.read_bytes()
        mutated = apply_mutant(original, mutant)
        try:
            compile(mutated, mutant.path, "exec")
        except (SyntaxError, ValueError):
            return "error"
        target.write_bytes(mutated)
        try:
            run = self._run(
                [
                    "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider",
                    "--rootdir", str(root), *covering,
                ],
                root,
                env,
                timeout,
            )
        except subprocess.TimeoutExpired:
            return "timeout"
        finally:
            target.write_bytes(original)
        return {0: "survived", 1: "killed"}.get(run.returncode, "error")
