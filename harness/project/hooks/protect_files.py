#!/usr/bin/env python3
"""Файлы, которые Git не вернёт: правило `protect-files`.

Агент меняет файлы своего checkout, временных каталогов и кэшей. Команда, которая пишет, удаляет или
меняет права в другом месте, остановлена (`outside-workspace`): там лежат файлы человека и других
проектов. Внутри проекта остановлено удаление того, что не восстановить: самого checkout, `.git` и
связанного worktree (`project-loss`). Потерю проекта правило останавливает и у инструментов правки
файлов, а место новой правки проверяет `scratch_location.py`.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks import (
        apply_patch_payload,
        checkouts,
        file_effects,
        scratch_location,
    )
    from harness.project.hooks.adapters.base import MODIFY, Event
    from harness.project.hooks.guard_rules import Finding
else:
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    import checkouts
    import file_effects
    import scratch_location
    from adapters.base import MODIFY
    from guard_rules import Finding

OUTSIDE = "outside-workspace"
LOSS = "project-loss"
DEVICE = re.compile(r"/dev/(?:null|zero|full|tty|stdin|stdout|stderr|fd/\d+)")
CACHE = re.compile(r"cache", re.I)
# Служебные файлы Git, которые можно менять руками: брошенный замок, черновик сообщения, исключения.
LOOSE_GIT = re.compile(r".*\.lock|[A-Z_]*(?:MSG|DESCRIPTION)|info/.*")
# Файлы, без которых репозитория нет: по ним видно, что шаблон или `find` задел каталог Git.
GIT_FILES = (
    "HEAD config index packed-refs refs/heads/master objects/00/0 objects/pack/pack-0.pack"
    " objects/pack/pack-0.idx"
).split()


class Workspace:
    """Где агент меняет файлы и что в этих каталогах нельзя потерять."""

    def __init__(self, event: Event) -> None:
        self.runtime = event.runtime
        self.checkouts = checkouts.working(event.project, event.text("cwd"))
        self.git = [
            path
            for checkout in self.checkouts
            for path in (checkouts.git_dir(checkout), checkouts.common_dir(checkout))
            if path
        ]
        self.main = checkouts.main(self.checkouts[-1])

    def allows(self, path: Path) -> bool:
        """Может ли агент менять этот файл."""
        home, sandboxes = Path.home(), self.main / ".harness" / ".sandboxes"
        if any(checkout in (path, *path.parents) for checkout in self.checkouts):
            return True
        if checkouts.temporary(path):
            return True
        if sandboxes in path.parents:
            return sandboxes / "worktrees" not in path.parents
        if home in path.parents and CACHE.search(path.relative_to(home).as_posix()):
            return True
        return scratch_location.runtime_memory(path, self.runtime)

    def loss(self, effect: file_effects.Effect, path: Path) -> str:
        """Что пропадёт вместе с `path`; "" — ничего, что нельзя восстановить."""

        def takes(folder: Path, inner: str = ".git") -> bool:
            if effect.several:
                return file_effects.touches(effect, folder / inner)
            return path in (folder, *folder.parents)

        for git in self.git:
            loose = git in path.parents and LOOSE_GIT.fullmatch(
                path.relative_to(git).as_posix()
            )
            named = effect.selects is None and git in (path, *path.parents)
            chosen = effect.several and any(takes(git, name) for name in GIT_FILES)
            if (named and not loose) or chosen:
                return (
                    f"меняет служебные файлы Git: {git if chosen else path}. С ними пропадают "
                    "коммиты, ветки и stash. Меняй репозиторий командами git, а в `find` исключи "
                    "его: `-not -path './.git/*'`."
                )
        if effect.kind != file_effects.DELETES:
            return ""
        for checkout in self.checkouts:
            if takes(checkout):
                return (
                    f"удаляет каталог проекта {checkout} вместе с незакоммиченной работой. Назови "
                    "файл или каталог внутри проекта, который создала твоя работа."
                )
        for worktree in checkouts.worktrees(self.main):
            if takes(worktree) and worktree.is_dir():
                return (
                    f"удаляет worktree {worktree} вместе с незакоммиченной работой. Удали его "
                    f"командой `git worktree remove {worktree}`: она откажет, если работа не "
                    "сохранена."
                )
        return ""


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: команда не трогает файлы, которые некому вернуть."""
    try:
        effects = file_effects.of(event)
    except apply_patch_payload.PatchError:
        return None  # Непонятный патч останавливает protect-hook-policy.
    changed: List[file_effects.Effect] = [
        effect
        for effect in effects
        if effect.kind != file_effects.READS and not DEVICE.fullmatch(effect.path)
    ]
    if not changed:
        return None
    workspace = Workspace(event)
    for effect in changed:
        if effect.server:
            if effect.path.startswith("/tmp/"):
                continue
            return Finding(
                f"команда меняет файл на сервере: {effect.path}. Git его не вернёт. Прочитай "
                "состояние сервера без изменений, а изменение предложи человеку.",
                OUTSIDE,
            )
        path = Path(file_effects.real(effect))
        if loss := workspace.loss(effect, path):
            return Finding(f"команда {loss}", LOSS)
        if event.profile == MODIFY and not event.remote:
            continue
        # Сервер MCP может работать на другой машине, где свои каталоги проекта. Домашний каталог
        # целиком терять нельзя нигде.
        known = not event.remote or path in (Path.home(), *Path.home().parents)
        if known and not workspace.allows(path):
            return Finding(
                f"команда меняет файл вне проекта: {path}. Git его не вернёт. Работай в своём "
                "checkout, а временные файлы создавай в $TMPDIR.",
                OUTSIDE,
            )
    return None
