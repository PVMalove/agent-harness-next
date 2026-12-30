#!/usr/bin/env python3
"""Имя новой ветки или worktree: правила `check-branch-name` и `check-worktree-branch-name`.

Имя соответствует `branch_pattern` из `.harness/project.json`, а номер в нём — зарегистрированная
issue трекера («Issue First», `.harness/instructions/git-workflow.md`): одного подходящего вида мало,
номер можно и выдумать. Release-ветка линии X.Y (`release/X.Y`) не относится к issue, её имя
принимается без обеих проверок.

Вход в готовый worktree по пути и случайное имя, которое выбирает сам ИИ, веткой тикета не считаются.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Iterator, List, Optional, Sequence

if TYPE_CHECKING:
    from harness.project.hooks import pr_commands, tracker_issue
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])
    import tracker_issue
    from guard_rules import Finding

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")

DEFAULT_PATTERN = "^feature/issue-[0-9]+-.+"
RELEASE_LINE = re.compile(r"release/[0-9]+\.[0-9]+")
CREATE = {
    "checkout": ("-b", "-B"),
    "switch": ("-c", "-C", "--create", "--force-create"),
}
LOCATION_OPTIONS = ("-C", "--git-dir", "--work-tree")
GIT_TIMEOUT_SECONDS = 10


def branch_pattern(project: Path) -> str:
    """`branch_pattern` проекта; нечитаемый `.harness/project.json` — `ValueError`."""
    try:
        text = (project / ".harness" / "project.json").read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return DEFAULT_PATTERN
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"не удалось прочитать .harness/project.json: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"не удалось прочитать .harness/project.json: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(".harness/project.json должен содержать JSON-объект")
    pattern = data.get("branch_pattern")
    if pattern is not None and not isinstance(pattern, str):
        raise ValueError(
            "поле branch_pattern в .harness/project.json должно быть строкой"
        )
    return pattern or DEFAULT_PATTERN


def problem(
    names: Sequence[str], project: Path, subject: str, reason: str
) -> Optional[Finding]:
    """Что не так с именами; None — все подходят."""
    names = [name for name in names if not RELEASE_LINE.fullmatch(name)]
    if not names:
        return None
    try:
        pattern = branch_pattern(project)
    except ValueError as exc:
        return Finding(f"Невозможно проверить имя ветки: {exc}.", reason)
    for name in names:
        if not re.search(pattern, name):
            return Finding(
                f"{subject} '{name}' не соответствует branch_pattern из .harness/project.json "
                f"('{pattern}', .harness/instructions/git-workflow.md).",
                reason,
            )
        issue = re.search(r"[0-9]+", name)
        missing = tracker_issue.problem(project, issue.group(), name) if issue else ""
        if missing:
            return Finding(missing)
    return None


def _repository(location: Sequence[str], start: str) -> str:
    """Общий каталог git, с которым работает git с этими опциями; "" — git не ответил."""
    query = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
    try:
        done = subprocess.run(
            ["git", *location, *query],
            cwd=start,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""
    return os.path.realpath(done.stdout.strip()) if done.returncode == 0 else ""


def _created(words: List[str], event: Event) -> Iterator[str]:
    """Ветки, которые git с этими аргументами создаёт в проекте."""
    index = 0
    location: List[str] = []
    while index < len(words) and words[index].startswith("-"):
        size = 2 if words[index] in pr_commands.GIT_VALUE_OPTIONS else 1
        if words[index].startswith(LOCATION_OPTIONS):
            location += words[index : index + size]
        index += size
    options = CREATE.get(words[index]) if index < len(words) else None
    if options is None:
        return
    if location:
        # `git -C <путь>` может назвать другой репозиторий, у которого свои имена веток.
        target = _repository(location, event.text("cwd"))
        if not target or target != _repository((), event.project):
            return
    rest = words[index + 1 :]
    for option, value in zip(rest, [*rest[1:], ""]):
        if option == "--":
            break
        name, _, attached = option.partition("=")
        if option in options:
            yield value
        elif name in options and name.startswith("--"):
            yield attached


def check_branches(event: Event) -> Optional[Finding]:
    """Правило hook-а: имена веток, которые создаёт команда."""
    parsed = pr_commands.parse(pr_commands.expand_literals(event.field("command")))
    names = [
        name
        for argv in parsed.commands
        for start in pr_commands.positions(argv)
        if pr_commands.program(argv[start]) == "git"
        for name in _created(argv[start + 1 :], event)
        if name
    ]
    return problem(
        list(dict.fromkeys(names)), Path(event.project), "Ветка", "branch-name"
    )


def check_worktree(event: Event) -> Optional[Finding]:
    """Правило hook-а: имя worktree, которое задал ИИ."""
    name = event.field("name")
    return problem(
        [name] if name else [],
        Path(event.project),
        "Имя worktree/ветки",
        "worktree-branch-name",
    )
