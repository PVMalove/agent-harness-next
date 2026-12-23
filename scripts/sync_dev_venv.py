#!/usr/bin/env python3
"""Sync .harness/.venv to uv.lock unless it is the main checkout's venv, linked into a worktree.

`make` calls this when pyproject.toml or uv.lock is newer than the venv stamp. A worktree
checkout, a rebase or a merge gives both files a new mtime without changing them. When the
worktree's venv is a link to the main checkout's (`harness worktree-venv`), `uv sync` would
re-sync that shared venv, and under the agent sandbox it cannot even write there (#1188). So a
linked venv is compared by content: the same files need no sync, different files are refused,
because the worktree then needs a venv of its own.

    sync_dev_venv.py <venv> <python>

Standard library only: it runs with the bootstrap Python before the venv exists.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

LOCK_FILES = ("pyproject.toml", "uv.lock")
STAMP_NAME = ".requirements-installed"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def installed_groups(checkout: Path, venv: Path) -> list[str]:
    """Optional dependency groups with a package already in the venv (#1598).

    `uv sync --locked` removes packages of a group it is not given, so an installed optional
    group such as `standards-rag` is synced with `--group` and kept.
    """
    try:
        import tomllib

        groups = tomllib.loads(
            (checkout / "pyproject.toml").read_text(encoding="utf-8")
        ).get("dependency-groups", {})
    except (ImportError, OSError, ValueError):
        return []
    site_dirs = [
        *venv.glob("lib/python*/site-packages"),
        venv / "Lib" / "site-packages",
    ]
    installed = {
        _normalize(entry.name.split("-", 1)[0])
        for site in site_dirs
        for entry in site.glob("*.dist-info")
    }
    kept = []
    for group, requirements in groups.items() if isinstance(groups, dict) else ():
        if group == "dev" or not isinstance(requirements, list):
            continue
        names = {
            _normalize(match.group(0))
            for requirement in requirements
            if isinstance(requirement, str) and (match := _NAME.match(requirement))
        }
        if names & installed:
            kept.append(group)
    return kept


def sync(checkout: Path, venv: Path, python: str) -> int:
    if venv.is_symlink():
        main = venv.resolve().parent.parent
        differing = [
            name for name in LOCK_FILES if _read(checkout / name) != _read(main / name)
        ]
        if not differing:
            print(f"{venv} links to {main}'s venv with the same lock files: no sync")
            return 0
        print(
            f"{venv} links to {main}'s venv, but {', '.join(differing)} differ; a sync would "
            "change the main checkout's venv. Replace the link with a venv of the worktree: "
            f"rm {venv} && UV_PROJECT_ENVIRONMENT={venv} uv sync --locked",
            file=sys.stderr,
        )
        return 1
    group_args = [
        arg for group in installed_groups(checkout, venv) for arg in ("--group", group)
    ]
    result = subprocess.run(
        ["uv", "sync", "--locked", "--python", python] + group_args, check=False
    )
    if result.returncode == 0:
        (venv / STAMP_NAME).touch()
    return result.returncode


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(sync(Path.cwd(), Path(sys.argv[1]), sys.argv[2]))
