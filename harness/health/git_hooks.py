"""Git-hooks в `.git/hooks`: они работают в любом git, а не только в сессии ИИ.

Claude Code и worker-ы получают hooks через `core.hooksPath` в окружении (`hook_settings.py`).
Остальным ИИ, скриптам и человеку их даёт этот модуль: файл в `.git/hooks` передаёт вызов hook-у с тем
же именем из `.claude/hooks`.

Чужой hook не вытесняется: занятое имя остаётся за ним, а `harness health` называет, чего из-за этого
не хватает. Если проект сам задал `core.hooksPath`, Git не читает `.git/hooks`, и ставить нечего. У
связанного worktree каталог hooks общий с основным checkout, поэтому их ставит только основной.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import NamedTuple

from .hook_catalog import HOOKS_DIR

GIT_HOOKS = (
    "pre-commit",
    "pre-merge-commit",
    "commit-msg",
    "pre-push",
    "reference-transaction",
)
# По этой строке `git_hook.py` отличает файл harness от hook-а проекта.
MARK = "# harness: Git-hook"
SCRIPT = f"""\
#!/bin/sh
{MARK}
# Ставит и обновляет `harness update`, удаляет `harness uninstall`: правки здесь не сохранятся.
HOOKS=@HOOKS@
# Менеджер hooks мог переименовать этот файл в `<имя>.legacy`: тогда он запускает его перед своим.
NAME="${{0##*[/\\\\]}}"
NAME="${{NAME%.legacy}}"
# Git вызывает этот hook на каждом шаге изменения веток, а остановить можно только первый.
[ "$NAME" != reference-transaction ] || [ "$1" = prepared ] || exit 0
# Другого hook-а с этим именем у Git здесь нет, запускать после проверки нечего.
HARNESS_ONLY_CHECK=1
export HARNESS_ONLY_CHECK
GUARD="${{0%[/\\\\]*}}/$HOOKS/$NAME"
[ ! -x "$GUARD" ] || exec "$GUARD" "$@"
"""


# Настройки сессии ИИ и репозиторий вызывающего git: вопрос задаётся о самом проекте.
_INHERITED = re.compile(
    r"GIT_(?:CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)|DIR|COMMON_DIR|WORK_TREE|INDEX_FILE)"
)


class GitHooks(NamedTuple):
    """Git-hooks репозитория: чего не хватает и что занято."""

    folder: Path
    # Файлы, которых нет или которые отличаются от нужных.
    stale: tuple[Path, ...] = ()
    # Имена, под которыми уже стоит чужой hook.
    taken: tuple[str, ...] = ()
    # Каталог hooks, который назвал сам проект; "" — Git читает `.git/hooks`.
    elsewhere: str = ""
    # Git не ответил: установлены ли hooks, неизвестно.
    unanswered: bool = False

    @property
    def gap(self) -> str:
        """Какие Git-hooks harness здесь не работают и почему; "" — работают все."""
        if self.unanswered:
            return (
                "git не ответил, где лежат hooks этого репозитория: Git-hooks harness в "
                f"{self.folder} не установлены и не проверены. Причину покажет `git status`"
            )
        if self.elsewhere:
            return (
                f"проект задал core.hooksPath ({self.elsewhere}): Git-hooks harness работают "
                "только в сессиях Claude Code"
            )
        if self.taken:
            return (
                f"в {self.folder} уже стоят hooks проекта ({', '.join(self.taken)}): harness их не "
                "меняет, его проверки с этими именами работают только в сессиях Claude Code"
            )
        return ""


def _ask_git(repo: Path, *args: str) -> list[str]:
    """Строки ответа git без настроек сессии ИИ; пусто — ответа нет."""
    env = {name: v for name, v in os.environ.items() if not _INHERITED.fullmatch(name)}
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [] if done.returncode else done.stdout.splitlines()


def _ours(path: Path) -> bool:
    try:
        return MARK in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _script(repo: Path, folder: Path) -> str:
    where = os.path.relpath(repo.resolve() / HOOKS_DIR, folder)
    return SCRIPT.replace("@HOOKS@", shlex.quote(Path(where).as_posix()))


def state(repo: Path) -> GitHooks | None:
    """Git-hooks проекта; None — это не репозиторий или его связанный worktree."""
    found = _ask_git(repo, "rev-parse", "--absolute-git-dir", "--git-path", "hooks")
    # Слишком старый Git печатает незнакомую опцию вместо ответа.
    if len(found) != 2 or not os.path.isabs(found[0]):
        main = repo / ".git"
        return GitHooks(main / "hooks", unanswered=True) if main.is_dir() else None
    git_dir = Path(os.path.realpath(found[0]))
    if (git_dir / "commondir").is_file():
        return None
    folder = git_dir / "hooks"
    # Git называет каталог hooks относительно checkout-а.
    named = repo.resolve() / found[1]
    if os.path.realpath(named) != os.path.realpath(folder):
        return GitHooks(folder, elsewhere=named.as_posix())
    wanted = _script(repo, folder).encode("utf-8")
    stale: list[Path] = []
    taken: list[str] = []
    for name in GIT_HOOKS:
        own = [
            path for path in (folder / name, folder / f"{name}.legacy") if _ours(path)
        ]
        if not own and os.path.lexists(folder / name):
            taken.append(name)
            continue
        for path in own or [folder / name]:
            runs = os.name == "nt" or os.access(path, os.X_OK)
            if not own or path.read_bytes() != wanted or not runs:
                stale.append(path)
    return GitHooks(folder, tuple(stale), tuple(taken))


def install(repo: Path) -> GitHooks | None:
    """Поставить недостающие и обновить прежние файлы; ответ — что было до этого."""
    found = state(repo)
    if found is not None and found.stale:
        found.folder.mkdir(parents=True, exist_ok=True)
        content = _script(repo, found.folder).encode("utf-8")
        for path in found.stale:
            path.write_bytes(content)
            path.chmod(0o755)
    return found


def installed(repo: Path) -> list[Path]:
    """Файлы harness в `.git/hooks`: их убирает удаление harness."""
    found = state(repo)
    if found is None or not found.folder.is_dir():
        return []
    return [path for path in sorted(found.folder.iterdir()) if _ours(path)]
