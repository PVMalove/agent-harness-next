"""The structural diff-guard: does an edit weaken a Python test file (docs/adr/0054, section 6)?

Used by test-author-guard.py, which loads this file by its path, and by the Codex, Gemini and
Antigravity launchers. Standard library only, and no import of another harness module.

The comparison is structural: it finds removed test functions, checks and parameter cases. It does
not judge whether a replaced assertion is weaker, and it does not see `skip`, `xfail` or an early
`return`: these stay with the review of the test diff.
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

FUNCTION_REMOVED = "test_function_removed"
ASSERTION_REMOVED = "assertion_removed"
CASE_REMOVED = "parameter_case_removed"
UNPARSABLE = "test_file_unparsable"
CHECK_CALLS = frozenset({"raises", "warns", "fail"})


class _Unit(NamedTuple):
    """What one function, one class body or the module body checks by itself."""

    is_test: bool
    checks: int
    cases: Counter[str]


def diff_guard_enabled(project: object) -> bool:
    """`quality_metrics.mutation.hardening.diff_guard` of project.json; only `false` disables."""
    value = project
    for key in ("quality_metrics", "mutation", "hardening", "diff_guard"):
        if not isinstance(value, Mapping) or key not in value:
            return True
        value = value[key]
    return value is not False


def python_weakening(before: str, after: str | None) -> str | None:
    """The reason why `after` weakens the test file `before`; None for an additive edit.

    `after` is None when the edit deletes or moves the file.
    """
    try:
        old, new = _units(before), _units(after or "")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return UNPARSABLE
    if any(unit.is_test and name not in new for name, unit in old.items()):
        return FUNCTION_REMOVED
    missing = _Unit(False, 0, Counter())
    pairs = [(unit, new.get(name, missing)) for name, unit in old.items()]
    if any(unit.checks > other.checks for unit, other in pairs):
        return ASSERTION_REMOVED
    if any(unit.cases - other.cases for unit, other in pairs):
        return CASE_REMOVED
    return None


def proposal_weakens(repo: Path, name: str, before: str, after: str) -> bool:
    """Whether a launcher must refuse this edit of the existing test file `name`."""
    if not before or not name.lower().endswith(".py"):
        return False
    project = json.loads((repo / ".harness/project.json").read_text(encoding="utf-8"))
    return diff_guard_enabled(project) and python_weakening(before, after) is not None


def _units(source: str) -> dict[str, _Unit]:
    """The units by qualified name; the last definition of a name wins, as at import time."""
    tree = ast.parse(source)
    units: dict[str, _Unit] = {}
    _collect(tree, "", _module_literals(tree), units)
    return units


def _module_literals(tree: ast.Module) -> dict[str, ast.expr]:
    """Module-level names bound to a list, tuple or set literal."""
    literals: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                literals.pop(target.id, None)
                if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
                    literals[target.id] = value
    return literals


def _collect(
    owner: ast.Module | ast.ClassDef,
    name: str,
    literals: Mapping[str, ast.expr],
    units: dict[str, _Unit],
) -> None:
    """Add the unit of a module or class body and, separately, of every definition in it."""
    own: list[ast.AST] = []
    prefix = f"{name}." if name else ""

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if not isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                own.append(child)
                visit(child)
                continue
            qualified = prefix + child.name
            for shadowed in [key for key in units if key.startswith(qualified + ".")]:
                del units[shadowed]
            if isinstance(child, ast.ClassDef):
                _collect(child, qualified, literals, units)
            else:
                units[qualified] = _unit(
                    child.name.startswith("test"), list(ast.walk(child)), literals
                )

    visit(owner)
    # A class body holds no test itself, but `class TestX(Base): pass` runs the inherited ones.
    is_test = isinstance(owner, ast.ClassDef) and owner.name.startswith("Test")
    units[name] = _unit(is_test, own, literals)


def _unit(
    is_test: bool, nodes: list[ast.AST], literals: Mapping[str, ast.expr]
) -> _Unit:
    return _Unit(
        is_test,
        sum(map(_is_check, nodes)),
        Counter(case for node in nodes for case in _cases(node, literals)),
    )


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _is_check(node: ast.AST) -> bool:
    """An `assert` that can fail, or a call of an assertion helper."""
    if isinstance(node, ast.Assert):
        return not isinstance(node.test, ast.Constant)
    if not isinstance(node, ast.Call):
        return False
    name = _call_name(node)
    return name.startswith("assert") or name in CHECK_CALLS


def _cases(node: ast.AST, literals: Mapping[str, ast.expr]) -> Iterator[str]:
    """The cases of one `parametrize(...)` or `fixture(params=...)` call."""
    if not isinstance(node, ast.Call):
        return
    keywords = {item.arg: item.value for item in node.keywords}
    name = _call_name(node)
    values: ast.expr | None = None
    if name == "parametrize":
        values = node.args[1] if len(node.args) > 1 else keywords.get("argvalues")
    elif name == "fixture":
        values = keywords.get("params")
    if values is not None:
        yield from _elements(values, literals, frozenset())


def _elements(
    node: ast.expr, literals: Mapping[str, ast.expr], seen: frozenset[str]
) -> Iterator[str]:
    """Each element of a literal; any other expression counts as one case."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for item in node.elts:
            if isinstance(item, ast.Starred):
                yield from _elements(item.value, literals, seen)
            else:
                yield ast.dump(item)
    elif isinstance(node, ast.Name) and node.id in literals and node.id not in seen:
        yield from _elements(literals[node.id], literals, seen | {node.id})
    else:
        yield ast.dump(node)
