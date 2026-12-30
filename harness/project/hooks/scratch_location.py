#!/usr/bin/env python3
"""Где агент создаёт файлы: правило `block-scratch-outside-docs-tasks`.

- Артефакты задач — в `docs/tasks/` проекта или его worktree (`.harness/instructions/artifacts.md`).
- Тело PR/MR и комментария — только в `.harness/.sandboxes/pr_body/` того checkout, где работает агент:
  имя содержит `pr-body`, `pr-comment` или `issue-comment` (git-workflow.md §1).
- Временные файлы — во временном каталоге сессии: его назначает runtime
  (`<temp>/claude-<uid>/<проект>/<session_id>/scratchpad/`, короткая форма
  `<temp>/claude-<uid>/s/<номер>/scratchpad/`) или проект
  (`.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`).

Вне проекта разрешены ещё память runtime и отчёт роли в inbox основного checkout. Каждый путь патча
`apply_patch`, включая цель `Move`, проверяется отдельно.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    from guard_rules import Finding

SCRATCH = "scratch-location"
PR_BODY = "pr-body-location"
PR_TEXT = re.compile(r"pr-body|pr-comment|issue-comment", re.I)
PR_BODY_FILE = re.compile(r"\.harness/\.sandboxes/pr_body/[^/]+", re.I)
PR_BODY_DIR = re.compile(r"(?:^|/)\.harness/\.sandboxes/pr_body/", re.I)
SANDBOXES = re.compile(
    r"(?:^|/)\.harness/\.sandboxes/(?:cache|logs|runs|reports|worktrees)(?:/|$)", re.I
)
DRAFTS = re.compile(r"(?:^|/)\.harness/\.sandboxes/(?:scratch|pr_body)(?:/|$)", re.I)
OWN_TEMP = re.compile(
    r"(?:^|/)(?:\.scratch|\.claude|\.agents)/(?:tmp|scratch|temp)(?:/|$)", re.I
)
SYSTEM_TEMP = re.compile(r"AppData.(?:Local|Roaming).Temp|/tmp/|/scratchpad/", re.I)
SESSIONS = (".harness", ".sandboxes", "scratch", "sessions")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
RUNTIME_TEMP = re.compile(r"claude(?:-[^/]+)?")
SESSION_NUMBER = re.compile(r"[0-9]{6,}")
INBOX = Path(".harness/.sandboxes/scratch/inbox")


def _coordinator_inbox(project: Path) -> Optional[Path]:
    """Inbox основного checkout, куда роль из связанного worktree пишет отчёт; None — проект и есть
    основной checkout: его `.git` — каталог."""
    try:
        pointer = (project / ".git").read_text(encoding="utf-8").strip()
        admin = project / pointer[len("gitdir:") :].strip()
        common = admin / (admin / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return (common.resolve().parent / INBOX).resolve()


def _runtime_memory(path: Path) -> bool:
    """Память runtime: `<config>/projects/<slug>/memory/` лежит вне любого проекта."""
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    config = config.expanduser().resolve()
    if config not in path.parents:
        return False
    parts = path.relative_to(config).parts
    return len(parts) > 3 and parts[0] == "projects" and parts[2] == "memory"


def _runtime_scratchpad(path: Path, session: str) -> bool:
    """Временный каталог, который runtime назначил сессии. Номер в короткой форме — не session_id,
    поэтому она узнаётся только по виду."""
    parts = path.parts
    for index in range(1, len(parts) - 1):
        found = parts[index : index + 2]
        if found == (session, "scratchpad"):
            if any(part.startswith("claude") for part in parts[:index]):
                return True
        elif (
            found[0] == "s"
            and parts[index + 2 : index + 3] == ("scratchpad",)
            and RUNTIME_TEMP.fullmatch(parts[index - 1])
            and SESSION_NUMBER.fullmatch(found[1])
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


def _outside(path: Path, project: Path, session: str) -> Optional[Finding]:
    if _runtime_memory(path):
        return None
    if path.suffix == ".json" and path.parent == _coordinator_inbox(project):
        return None
    if not _runtime_scratchpad(path, session):
        return Finding(
            f"artifacts.md: путь Write/Edit вне проекта {project} — артефакты задач пишем в "
            "docs/tasks/ внутри проекта (или его worktree), временные файлы — во временный каталог "
            "сессии runtime (<temp>/claude-*/<project>/<session_id>/scratchpad/ или "
            f"<temp>/claude-*/s/<номер>/scratchpad/): {path}",
            SCRATCH,
        )
    if PR_TEXT.search(path.name):
        return Finding(
            "git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ "
            f"того checkout, где ты работаешь, не во временный каталог сессии: {path}",
            PR_BODY,
        )
    return None


def _inside(relative: Path, session: str) -> Optional[Finding]:
    parts = relative.parts
    own_session = False
    if parts[:4] == SESSIONS:
        own_session = (
            len(parts) >= 7
            and bool(SESSION_ID.fullmatch(session))
            and parts[4:6] == (session, "scratchpad")
        )
        if not own_session:
            return Finding(
                "artifacts.md: проектный scratchpad должен принадлежать текущему session_id runtime; "
                "для обычных черновиков используй docs/tasks/.",
                SCRATCH,
            )
    name = relative.as_posix()
    if PR_TEXT.search(relative.name):
        if PR_BODY_FILE.fullmatch(name):
            return None
        return Finding(
            "git-workflow.md §1: тело PR/комментария пишется только в .harness/.sandboxes/pr_body/ "
            "(например, .harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md), не в docs/tasks/; "
            f"удали его после успешного gh/glab: {name}",
            PR_BODY,
        )
    if own_session or (SANDBOXES.search(name) and not DRAFTS.search(name)):
        return None
    if PR_BODY_DIR.search(name):
        return Finding(
            "git-workflow.md §1: .harness/.sandboxes/pr_body/ разрешён только для тела "
            "PR/issue-комментария — имя файла должно содержать pr-body, pr-comment или issue-comment "
            "(например, .harness/.sandboxes/pr_body/issue-comment-<issue>-<slug>.md); любой другой "
            "файл в этой директории отклоняется. Для прочих черновиков используй docs/tasks/: "
            f"{name}",
            PR_BODY,
        )
    if SYSTEM_TEMP.search(name) and not OWN_TEMP.search(name):
        return Finding(
            "artifacts.md: спецификации и скретчпады пишем в docs/tasks/, не в системный temp: "
            f"{name}",
            SCRATCH,
        )
    return None


def _problem(path: str, event: Event) -> Optional[Finding]:
    project = Path(event.project).resolve()
    real = (project / path).resolve()
    session = event.text("session_id")
    if real != project and project not in real.parents:
        return None if event.remote else _outside(real, project, session)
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
