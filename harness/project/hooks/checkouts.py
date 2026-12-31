"""Checkout-ы репозитория: основной и связанные worktree.

Модуль читает служебные файлы Git сам и процесс `git` не запускает: его спрашивают на каждое действие.
Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import List, Optional

# В Windows это каталоги текущего диска: `/tmp` пишут команды Git Bash.
TEMPORARY = ("/tmp", "/var/tmp", "/private/tmp", "/var/folders", "/dev/shm")


def _pointer(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def containing(path: Path) -> Optional[Path]:
    """Checkout, в котором лежит `path`; None — это не репозиторий."""
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


def working(project: str, cwd: str) -> List[Path]:
    """Checkout-ы, в которых работает ИИ: проект и тот, где стоит его команда."""
    found = [Path(os.path.realpath(project)), containing(Path(os.path.realpath(cwd)))]
    return list(dict.fromkeys(path for path in found if path))


def temporary(path: Path) -> bool:
    """Лежит ли путь внутри временного каталога; сам каталог — нет."""
    named = (tempfile.gettempdir(), *TEMPORARY)
    return any(Path(os.path.realpath(name)) in path.parents for name in named)


def git_dir(checkout: Path) -> Optional[Path]:
    """Каталог Git этого checkout: у связанного worktree он свой."""
    marker = checkout / ".git"
    if marker.is_dir():
        return marker
    prefix, _, named = _pointer(marker).partition(":")
    return (checkout / named.strip()).resolve() if prefix == "gitdir" else None


def common_dir(checkout: Path) -> Optional[Path]:
    """Каталог Git, общий для всех worktree репозитория."""
    own = git_dir(checkout)
    return None if own is None else shared(own)


def shared(own: Path) -> Path:
    """Общий каталог Git по каталогу Git одного checkout."""
    named = _pointer(own / "commondir")
    return (own / named).resolve() if named else own


def main(checkout: Path) -> Path:
    """Основной checkout репозитория."""
    common = common_dir(checkout)
    return common.parent if common is not None and common.name == ".git" else checkout


def worktrees(checkout: Path) -> List[Path]:
    """Связанные worktree репозитория."""
    common = common_dir(checkout)
    if common is None:
        return []
    records = (_pointer(record) for record in common.glob("worktrees/*/gitdir"))
    return [Path(os.path.realpath(record)).parent for record in records if record]
