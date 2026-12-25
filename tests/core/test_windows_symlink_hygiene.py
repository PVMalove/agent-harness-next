"""Repo-wide static and behavioral guards against Windows NTFS symlink regressions.

Linux symlinks are untyped path strings, so three Windows-only traps pass silently on Linux
and only explode on Windows runners with ``PermissionError: [WinError 5] Access is denied``:

1. ``shutil.copytree(..., symlinks=True)`` visits ``.agents``/``.claude`` before ``.harness``
   and calls ``os.symlink(target, dst)`` without ``target_is_directory=True`` before the target
   directory exists, producing Windows file symlinks that fail ``Path.is_dir()`` with WinError 5.
2. Production ``os.symlink(...)`` / ``Path.symlink_to(...)`` calls omitting explicit
   ``target_is_directory=``.
3. ``path.is_dir() and not path.is_symlink()`` calling ``os.stat()`` before short-circuiting on
   ``is_symlink()``.
"""

from __future__ import annotations

import ast
import errno
import functools
import os
from pathlib import Path
from unittest import mock

import pytest

from harness.bin import harness as cli
from harness.health.checks.files import broken_discovery_links
from harness.health.project_files import DISCOVERY_LINKS, native_link_target

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("harness", "scripts", "tests")


def _python_files(*roots: str) -> list[Path]:
    found: list[Path] = []
    for name in roots:
        base = REPO_ROOT / name
        for path in sorted(base.rglob("*.py")):
            rel_parts = path.relative_to(REPO_ROOT).parts
            if "__pycache__" in rel_parts or ".sandboxes" in rel_parts:
                continue
            found.append(path)
    assert found, f"expected Python files under {roots}"
    return found


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _is_method_call(node: ast.AST, method: str) -> ast.AST | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == method
        and not node.args
        and not node.keywords
    ):
        return node.func.value
    return None


@functools.lru_cache(maxsize=None)
def _parsed(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_no_copytree_with_symlinks_true_in_repo() -> None:
    """Ban `copytree(..., symlinks=True)` everywhere; use deferred directory-symlink copying."""
    offenders: list[str] = []
    for path in _python_files(*SCAN_ROOTS):
        tree = _parsed(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) != "copytree":
                continue
            for kw in node.keywords:
                if (
                    kw.arg == "symlinks"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "shutil.copytree(..., symlinks=True) creates broken file symlinks on Windows when "
        "symlinks are copied before their target directories (causing WinError 5 on Path.is_dir). "
        "Use tests.core.test_uninstall.copy_installed_repo (or defer os.symlink(..., "
        "target_is_directory=is_dir) until after copytree). Offenders:\n  "
        + "\n  ".join(offenders)
    )


def test_production_symlink_calls_declare_target_is_directory() -> None:
    """Every production symlink creation in `harness/` must pass explicit `target_is_directory=`."""
    offenders: list[str] = []
    for path in _python_files("harness"):
        tree = _parsed(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            is_os_symlink = (
                name == "symlink"
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
            )
            if not (is_os_symlink or name == "symlink_to"):
                continue
            if not any(kw.arg == "target_is_directory" for kw in node.keywords):
                offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "Production symlink calls in harness/ must pass explicit target_is_directory=... "
        "for Windows NTFS compatibility. Offenders:\n  " + "\n  ".join(offenders)
    )


def test_production_checks_is_symlink_before_is_dir() -> None:
    """In `harness/`, check `not x.is_symlink()` before `x.is_dir()` to avoid WinError 5 on stat."""
    offenders: list[str] = []
    for path in _python_files("harness"):
        tree = _parsed(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.BoolOp) or not isinstance(node.op, ast.And):
                continue
            seen_is_dir: set[str] = set()
            for value in node.values:
                dir_target = _is_method_call(value, "is_dir")
                if dir_target is not None:
                    seen_is_dir.add(ast.dump(dir_target))
                if isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not):
                    link_target = _is_method_call(value.operand, "is_symlink")
                    if link_target is not None and ast.dump(link_target) in seen_is_dir:
                        offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "Write `not path.is_symlink() and path.is_dir()` so is_symlink() short-circuits before "
        "os.stat() (which raises WinError 5 on broken Windows symlinks). Offenders:\n  "
        + "\n  ".join(offenders)
    )


def test_ensure_links_repairs_broken_windows_file_symlink_on_winerror_5(
    tmp_path: Path,
) -> None:
    """Simulate Windows WinError 5 on a broken discovery file symlink: `ensure_links` must heal it."""
    if os.name == "nt":
        pytest.skip(
            "uses POSIX symlink creation to simulate a Windows WinError 5 stat failure"
        )
    repo = tmp_path / "project"
    (repo / ".harness" / "skills").mkdir(parents=True)
    for relative, target in DISCOVERY_LINKS.items():
        link = repo / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(native_link_target(target), target_is_directory=True)

    broken = repo / ".agents" / "skills"
    real_is_dir = Path.is_dir
    real_exists = Path.exists
    real_symlink_to = Path.symlink_to
    recreated: list[tuple[Path, str, bool]] = []
    failed_once = {"broken": True}

    def flaky_is_dir(self: Path) -> bool:
        if self == broken and failed_once["broken"]:
            raise PermissionError(errno.EACCES, "Access is denied", str(self))
        return real_is_dir(self)

    def flaky_exists(self: Path) -> bool:
        if self == broken and failed_once["broken"]:
            raise PermissionError(errno.EACCES, "Access is denied", str(self))
        return real_exists(self)

    def record_symlink_to(
        self: Path, target: str | os.PathLike[str], target_is_directory: bool = False
    ) -> None:
        if self == broken:
            failed_once["broken"] = False
        recreated.append((self, os.fspath(target), target_is_directory))
        real_symlink_to(self, target, target_is_directory=target_is_directory)

    with (
        mock.patch.object(Path, "is_dir", flaky_is_dir),
        mock.patch.object(Path, "exists", flaky_exists),
        mock.patch.object(Path, "symlink_to", record_symlink_to),
    ):
        changed = cli.ensure_links(repo)

    assert changed == [".agents/skills"]
    assert recreated == [(broken, native_link_target("../.harness/skills"), True)]
    assert broken.is_symlink() and broken.is_dir()


def test_broken_discovery_links_reports_instead_of_crashing_on_winerror_5(
    tmp_path: Path,
) -> None:
    """`harness health` reports a broken Windows discovery symlink instead of raising WinError 5."""
    if os.name == "nt":
        pytest.skip(
            "uses POSIX symlink creation to simulate a Windows WinError 5 stat failure"
        )
    repo = tmp_path / "project"
    (repo / ".harness" / "skills").mkdir(parents=True)
    for relative, target in DISCOVERY_LINKS.items():
        link = repo / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(native_link_target(target), target_is_directory=True)

    broken = repo / ".agents" / "skills"
    real_is_dir = Path.is_dir

    def winerror_5_is_dir(self: Path) -> bool:
        if self == broken:
            raise PermissionError(errno.EACCES, "Access is denied", str(self))
        return real_is_dir(self)

    with mock.patch.object(Path, "is_dir", winerror_5_is_dir):
        problems = broken_discovery_links(repo)

    assert problems == [
        "discovery-ссылка не резолвится: .agents/skills -> ../.harness/skills"
    ]
