"""Что ИИ должен знать о проекте: правило `session-context`.

Памятку получает модель в начале сессии и субагент при запуске: ветка, тикет, защищённые ветки и то, что
делает только человек. Без неё модель узнала бы о запрете из первого отказа.

После сжатия контекста и в продолженной сессии памятка называет и открытые ошибки: файлы, которые
всё ещё не разбираются (`edited_files.py`), и действия, которые hooks остановили. Их помнит журнал
(`journal.py`). Те же сведения перед сжатием получает тот, кто пишет сводку, если ИИ это умеет.

Человеку правило сообщает, какая часть защиты не работает: Git-hooks или обёртки `git`, `gh`, `glab`.
Worker-у памятка не нужна: условия задачи ставит его brief.

Правило ничего не записывает. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Iterator, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks import (
        approvals,
        branch_names,
        checkouts,
        direct_commits,
        edited_files,
        git_hook,
        journal,
    )
    from harness.project.hooks.adapters.base import WINDOWS, Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import approvals  # sibling in the installed hooks directory (sys.path[0])
    import branch_names
    import checkouts
    import direct_commits
    import edited_files
    import git_hook
    import journal
    from adapters.base import WINDOWS
    from guard_rules import Finding

SECONDS = 10
WRAPPERS = "/.claude/hooks/wrappers"
# Столько последних ошибок каждого вида называет памятка.
SHOWN = 5
SHOWN_CHARS = 120
RULES = (
    "Защищены ветки {protected}: commit и push — только в ветку тикета.\n"
    "Сливать PR, менять hooks и настройки ИИ и отвечать на запросы hooks может только человек.\n"
    "Если hook остановил действие, не ищи обход: возьми вариант из его ответа или спроси человека так, "
    "как там сказано."
)
NEEDS_BRANCH = "до первого commit создай ветку тикета, её имя подходит под `{pattern}`"
KEEP = "Сохрани в сводке:"
NO_GIT_HOOKS = (
    "Git-hooks harness здесь не работают: commit и push из скриптов не проверяются. Причину назовёт "
    "команда `harness health .`"
)
NO_WRAPPERS = (
    "Обёрток git, gh и glab нет в PATH: действия внутри скриптов ИИ не проверяются. Запускайте ИИ "
    "командой `harness run {runtime}`."
)


def _git(checkout: Path, *args: str) -> Optional[str]:
    """Ответ git; None — он не ответил."""
    try:
        done = subprocess.run(
            ["git", "-C", str(checkout), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    answer = done.stdout.decode("utf-8", "replace").strip()
    return answer if done.returncode in (0, 1) else None


# --- памятка ---


def _branch(checkout: Path, project: Path, base: str) -> str:
    """Ветка checkout-а, её тикет и совет, если коммитить в неё нельзя."""
    try:
        pattern = branch_names.branch_pattern(project)
    except ValueError:
        pattern = branch_names.DEFAULT_PATTERN
    needs = NEEDS_BRANCH.format(pattern=pattern)
    name = _git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD")
    if name is None:
        return ""
    if not name:
        return f"HEAD не на ветке: {needs}."
    if direct_commits.is_protected(name, base):
        return f"Ветка: {name}, она защищена: {needs}."
    issue = re.search(r"[0-9]+", name) if re.search(pattern, name) else None
    return f"Ветка: {name}, тикет #{issue[0]}." if issue else f"Ветка: {name}."


def _memo(checkout: Path, project: Path) -> List[str]:
    base = direct_commits.project_base_branch(project) or ""
    named = dict.fromkeys(filter(None, (base, "master", "main")))
    protected = ", ".join([*named, "integration/*", "release/*"])
    branch = _branch(checkout, project, base)
    return [*filter(None, [branch]), RULES.format(protected=protected)]


# --- открытые ошибки ---


def _broken(records: List[Dict[str, object]]) -> Iterator[str]:
    """Файлы, на которые правило `check-edited-file` указало раньше и которые не исправлены."""
    places = (
        str(finding.get("evidence_ref"))
        for record in records
        for finding in edited_files.findings(record)
    )
    for name in dict.fromkeys("\n".join(places).split("\n")):
        path = Path(name)
        problem = edited_files.broken(path) if path.is_file() else ""
        if problem:
            yield f"Не исправлен файл {name}: {problem}."


def _refused(records: List[Dict[str, object]]) -> Iterator[str]:
    """Последние действия, которые hooks остановили."""
    said: Dict[str, str] = {}
    for record in records:
        action = " ".join(str(record.get("action", "")).split())
        if action and record.get("decision") == "block":
            said.pop(action, None)
            denied = record.get("human") == "denied"
            said[action] = "Человек отказал" if denied else "Hook остановил"
    for action, what in list(said.items())[-SHOWN:]:
        dots = "…" if len(action) > SHOWN_CHARS else ""
        yield f"{what}: `{action[:SHOWN_CHARS]}{dots}`."


def _open_errors(event: Event) -> List[str]:
    session = event.text("session_id")
    records = journal.recent(checkouts.main(Path(event.root)), session)
    return [*list(_broken(records))[-SHOWN:], *_refused(records)]


# --- состояние защиты ---


def _gaps(checkout: Path, runtime: str) -> Iterator[str]:
    """Что из защиты в этой сессии не работает."""
    named = _git(checkout, "rev-parse", "--git-path", "hooks/pre-commit")
    try:
        text = (checkout / str(named)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    if named and "git_hook.py" not in text and git_hook.MARK not in text:
        yield NO_GIT_HOOKS
    # Сессии Claude Code обёртки добавляет правило `session-start`, а в Windows их нет.
    ready = WINDOWS or os.environ.get("CLAUDE_ENV_FILE")
    if not ready and WRAPPERS not in os.environ.get("PATH", ""):
        yield NO_WRAPPERS.format(runtime=runtime)


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: памятка модели и сообщение человеку о защите."""
    where = Path(os.path.realpath(event.text("cwd")))
    checkout = checkouts.containing(where)
    if checkout is None:
        return None
    worker, source = bool(os.environ.get(approvals.DISPATCH)), event.text("source")
    summary = event.name == "PreCompact"
    lines = [] if worker else _memo(checkout, Path(event.project))
    if summary or source in ("compact", "resume"):
        lines += _open_errors(event)
    if summary and lines:
        lines.insert(0, KEEP)
    starts = event.name == "SessionStart" and source not in ("clear", "compact")
    gaps = _gaps(checkout, event.runtime) if starts and not worker else ()
    return Finding("", context="\n".join(lines), notice="\n".join(gaps))
