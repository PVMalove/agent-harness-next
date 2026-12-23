#!/usr/bin/env python3
"""Fail fast if production Python code formats `Path.relative_to(...)` with `str(...)`.

`str(path.relative_to(root))` yields backslashes on Windows and forward slashes on Linux,
breaking cross-platform comparisons, logs, JSON contracts, and UI strings. Use
`harness.storage.rel_posix(path, root)` (or `.as_posix()` in standalone stdlib scripts).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("harness", "scripts")
SKIP_PARTS = frozenset({"__pycache__", "node_modules", "vendor"})


def find_violations(source: str, filename: str = "<string>") -> list[tuple[int, str]]:
    """Return ``(lineno, message)`` for every ``str(expr.relative_to(...))`` call."""
    tree = ast.parse(source, filename=filename)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "str"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Call)
            and isinstance(node.args[0].func, ast.Attribute)
            and node.args[0].func.attr == "relative_to"
        ):
            found.append(
                (
                    node.lineno,
                    "use harness.storage.rel_posix(path, root) or .as_posix() instead of str(...relative_to(...))",
                )
            )
    found.sort(key=lambda item: item[0])
    return found


def scan_repo(root: Path = ROOT) -> list[str]:
    """Scan ``harness/`` and ``scripts/`` for platform-dependent ``str(...relative_to(...))`` calls."""
    messages: list[str] = []
    for folder in SCAN_DIRS:
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if any(part in SKIP_PARTS for part in path.relative_to(root).parts):
                continue
            text = path.read_text(encoding="utf-8")
            for lineno, msg in find_violations(text, filename=str(path)):
                rel = path.relative_to(root).as_posix()
                messages.append(f"{rel}:{lineno}: {msg}")
    return messages


def main() -> int:
    violations = scan_repo(ROOT)
    if violations:
        for line in violations:
            print(line, file=sys.stderr)
        print(
            f"posix-paths: {len(violations)} violation(s) found",
            file=sys.stderr,
        )
        return 1
    print("posix-paths: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
