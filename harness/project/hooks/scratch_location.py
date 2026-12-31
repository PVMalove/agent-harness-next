#!/usr/bin/env python3
"""Где агент создаёт файлы: правило `block-scratch-outside-docs-tasks`.

- Артефакты задач — в `docs/tasks/` проекта или его worktree (`.harness/instructions/artifacts.md`).
- Тело PR/MR и комментария — только в `.harness/.sandboxes/pr_body/` того checkout, где работает агент:
  имя содержит `pr-body`, `pr-comment` или `issue-comment` (git-workflow.md §1).
  Исходный код с таким именем (`pr-comment.yml`, `pr-body.ts`) — обычный файл проекта.
- Временные файлы — во временном каталоге сессии: его назначает ИИ
  (`<temp>/<каталог ИИ>/<проект>/<session_id>/scratchpad/`, короткая форма
  `<temp>/<каталог ИИ>/s/<номер>/scratchpad/`) или проект
  (`.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`).

Вне проекта разрешены ещё память ИИ и отчёт роли в inbox основного checkout. Каталоги ИИ называют
адаптеры. Память у каждого ИИ своя, а временный каталог подходит любой: один ИИ запускает другой и
ждёт от него файл. Каждый путь патча `apply_patch`, включая цель `Move`, проверяется отдельно.
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, Iterator, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks import adapters, apply_patch_payload, checkouts
    from harness.project.hooks.adapters.base import Adapter, Event
    from harness.project.hooks.guard_rules import Finding
else:
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import apply_patch_payload
    import checkouts
    from guard_rules import Finding

SCRATCH = "scratch-location"
PR_BODY = "pr-body-location"
PR_TEXT = re.compile(r"pr-body|pr-comment|issue-comment", re.I)
# Текст, который публикуют: у файла без суффикса он тоже возможен.
PR_SUFFIXES = ("", ".markdown", ".md", ".txt")
PR_BODY_FILE = re.compile(r"\.harness/\.sandboxes/pr_body/[^/]+", re.I)
PR_BODY_DIR = re.compile(r"(?:^|/)\.harness/\.sandboxes/pr_body/", re.I)
SESSIONS = (".harness", ".sandboxes", "scratch", "sessions")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
SESSION_NUMBER = re.compile(r"[0-9]{6,}")
INBOX = Path(".harness/.sandboxes/scratch/inbox")


def _all() -> Iterator[Adapter]:
    return map(adapters.get, adapters.names())


def _session_temp(name: str) -> bool:
    """Так ли ИИ называет общий каталог временных каталогов сессий."""
    return any(re.fullmatch(ai.session_temp, name) for ai in _all())


def _pr_text(path: Path) -> bool:
    """Может ли файл быть телом PR/MR или комментария."""
    return bool(PR_TEXT.search(path.name)) and path.suffix.lower() in PR_SUFFIXES


def _coordinator_inbox(project: Path) -> Optional[Path]:
    """Inbox основного checkout, куда роль из связанного worktree пишет отчёт; None — проект и есть
    основной checkout."""
    main = checkouts.main(project)
    return (main / INBOX).resolve() if main != project else None


def runtime_memory(path: Path, runtime: str) -> bool:
    """Файл в памяти этого ИИ: она лежит в его личном каталоге, вне любого проекта."""
    ai = adapters.get(runtime)
    if not ai.memory:
        return False
    variable, folder = ai.home
    home = Path(os.environ.get(variable) or Path.home() / folder).expanduser().resolve()
    if home not in path.parents:
        return False
    parts, wanted = path.relative_to(home).parts, ai.memory.split("/")
    return len(parts) > len(wanted) and all(map(fnmatchcase, parts, wanted))


def _runtime_scratchpad(path: Path, session: str) -> bool:
    """Временный каталог, который ИИ назначил сессии. Номер в короткой форме — не session_id,
    поэтому она узнаётся только по виду."""
    parts = path.parts
    for index in range(1, len(parts) - 1):
        found = parts[index : index + 2]
        if found == (session, "scratchpad"):
            if any(map(_session_temp, parts[:index])):
                return True
        elif (
            found[0] == "s"
            and parts[index + 2 : index + 3] == ("scratchpad",)
            and SESSION_NUMBER.fullmatch(found[1])
            and _session_temp(parts[index - 1])
        ):
            return True
    return False


def _checkout(path: Path, project: Path) -> Path:
    """Checkout внутри проекта, которому принадлежит путь: у worktree свои каталоги артефактов."""
    for ancestor in path.parents:
        if ancestor == project:
            break
        if (ancestor / ".git").is_file():
            return ancestor
    return project


def _outside(
    path: Path, project: Path, session: str, runtime: str
) -> Optional[Finding]:
    if runtime_memory(path, runtime):
        return None
    if path.suffix == ".json" and path.parent == _coordinator_inbox(project):
        return None
    if not _runtime_scratchpad(path, session):
        return Finding(
            f"artifacts.md: путь Write/Edit вне проекта {project} — артефакты задач пишем в "
            "docs/tasks/ внутри проекта (или его worktree), временные файлы — во временный каталог, "
            "который ИИ назначил этой сессии, или в .harness/.sandboxes/scratch/sessions/"
            f"<session_id>/scratchpad/ проекта: {path}",
            SCRATCH,
        )
    if _pr_text(path):
        return Finding(
            "git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ "
            f"того checkout, где ты работаешь, не во временный каталог сессии: {path}",
            PR_BODY,
        )
    return None


def _inside(relative: Path, session: str) -> Optional[Finding]:
    parts = relative.parts
    own_session = (
        len(parts) >= 7
        and SESSION_ID.fullmatch(session)
        and parts[4:6] == (session, "scratchpad")
    )
    if parts[:4] == SESSIONS and not own_session:
        return Finding(
            "artifacts.md: проектный scratchpad должен принадлежать текущему session_id runtime; "
            "для обычных черновиков используй docs/tasks/.",
            SCRATCH,
        )
    name = relative.as_posix()
    if PR_TEXT.search(relative.name) and PR_BODY_FILE.fullmatch(name):
        return None
    if _pr_text(relative):
        return Finding(
            "git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ "
            "(например, .harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md), не в docs/tasks/; "
            f"удали его после успешного gh/glab: {name}",
            PR_BODY,
        )
    if PR_BODY_DIR.search(name):
        return Finding(
            "git-workflow.md §1: .harness/.sandboxes/pr_body/ разрешён только для тела "
            "PR/issue-комментария — имя файла должно содержать pr-body, pr-comment или issue-comment "
            "(например, .harness/.sandboxes/pr_body/issue-comment-<issue>-<slug>.md); любой другой "
            "файл в этой директории отклоняется. Для прочих черновиков используй docs/tasks/: "
            f"{name}",
            PR_BODY,
        )
    return None


def _problem(path: str, event: Event) -> Optional[Finding]:
    project = Path(event.project).resolve()
    real = (project / path).resolve()
    session = event.text("session_id")
    if real != project and project not in real.parents:
        return None if event.remote else _outside(real, project, session, event.runtime)
    return _inside(real.relative_to(_checkout(real, project)), session)


def _paths(event: Event) -> List[str]:
    if event.tool == "apply_patch":
        return apply_patch_payload.targets(
            apply_patch_payload.operations(event.payload)
        )
    return [event.field("file_path") or event.field("notebook_path")]


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: каждый путь правки лежит там, где ему место."""
    try:
        paths = _paths(event)
    except apply_patch_payload.PatchError as error:
        return Finding(apply_patch_payload.detail(error), apply_patch_payload.REASON)
    findings = (_problem(path, event) for path in paths)
    return next((found for found in findings if found), None)
