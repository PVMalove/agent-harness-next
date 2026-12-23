#!/usr/bin/env python3
"""Sync .harness/.venv to uv.lock, isolating a linked worktree venv when lock files differ.

`make` calls this when pyproject.toml or uv.lock is newer than the venv stamp. A worktree
checkout, a rebase or a merge gives both files a new mtime without changing them. When the
worktree's venv is a link to the main checkout's (`harness worktree-venv`), `uv sync` would
re-sync that shared venv, and under the agent sandbox it cannot even write there (#1188). So a
linked venv is compared by content: the same files need no sync; when they differ, the link is
removed and replaced with the worktree's own venv synced to the worktree's lock files (#1602),
leaving the main checkout's venv untouched.

    sync_dev_venv.py <venv> <python>

An installed optional dependency group, such as `standards-rag`, is synced with `--group`, so the
sync keeps it (`harness/dependency_groups.py`, #1598).

Standard library only: it runs with the bootstrap Python before the venv exists. The one harness
module it imports, `harness.dependency_groups`, is standard library only too.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.dependency_groups import group_args, installed_optional_groups  # noqa: E402

LOCK_FILES = ("pyproject.toml", "uv.lock")
STAMP_NAME = ".requirements-installed"


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _is_dir_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _remove_dir_link(path: Path) -> None:
    # Remove only the link/junction entry itself, never the target directory's contents.
    if os.name == "nt":
        os.rmdir(path)
    else:
        path.unlink()


def sync(checkout: Path, venv: Path, python: str) -> int:
    venv_path = venv if venv.is_absolute() else checkout / venv
    if _is_dir_link(venv_path):
        main = venv_path.resolve().parent.parent
        differing = [
            name for name in LOCK_FILES if _read(checkout / name) != _read(main / name)
        ]
        if not differing:
            print(f"{venv} links to {main}'s venv with the same lock files: no sync")
            return 0
        # Capture installed optional groups before removing the link so the new venv keeps them.
        groups = group_args(installed_optional_groups(checkout, venv_path))
        print(
            f"{venv} links to {main}'s venv, but {', '.join(differing)} differ; "
            f"replacing the link with an own venv at {venv}"
        )
        _remove_dir_link(venv_path)
    else:
        groups = group_args(installed_optional_groups(checkout, venv_path))
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)}
    result = subprocess.run(
        ["uv", "sync", "--locked", "--python", python] + groups,
        cwd=checkout,
        env=env,
        check=False,
    )
    if result.returncode == 0:
        (venv_path / STAMP_NAME).touch()
    return result.returncode


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(sync(Path.cwd(), Path(sys.argv[1]), sys.argv[2]))
