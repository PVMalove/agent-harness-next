#!/usr/bin/env python3
"""Вызов `git`, `gh` или `glab` внутри команды ИИ: проверить его до запуска.

Hook ИИ видит команду модели, но не то, что делает скрипт, который она запускает. Поэтому первым в
PATH сессии стоит каталог `wrappers`: обёртка с именем программы передаёт её вызов сюда и запускает саму
программу, только если он разрешён. Решают правила общей таблицы, и только о том, чего уже не
вернуть (`CHECKED`): push, слияние, публикация, настройки репозитория.

- У `git` проверяются `push` и вызов с другим `core.hooksPath` в репозитории, где действуют правила
  веток. Коммиты проверяют Git-hooks, а рабочее дерево законно меняют и сами скрипты: pre-commit,
  lint-staged.
- Вызов, который человек уже разрешил модели, проходит (`approvals.granted`). О вызове из скрипта
  спросить его нельзя: ИИ выполняет этот шаг отдельной командой, и о ней спрашивает hook.
- Человека обёртка не останавливает.

Код возврата 0 — вызов разрешён. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, List

# .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
sys.dont_write_bytecode = True
if TYPE_CHECKING:
    from harness.project.hooks import (
        approvals,
        checkouts,
        git_hook,
        guard,
        guard_rules,
        pr_commands,
    )
    from harness.project.hooks.adapters.base import SHELL, Adapter, Event
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import approvals
    import checkouts
    import git_hook
    import guard
    import guard_rules
    import pr_commands
    from adapters.base import SHELL, Adapter, Event

ROOT = Path(__file__).resolve().parents[2]
WRAPPERS = "/.claude/hooks/wrappers"
REFUSED = 126
CHECKED = frozenset(
    {
        "dangerous-git",
        "direct-commit",
        "infrastructure-change",
        "pr-merge",
        "public-attribution",
        "publication",
        "qa-gate-missing",
        "system-change",
        guard_rules.REASON_INTERNAL_ERROR,
    }
)
ASK = (
    "Этот вызов сделал скрипт внутри твоей команды. Выполни такой шаг отдельной командой: о ней hook "
    "спросит человека. Скрипт целиком человек может запустить сам в своём терминале."
)


def concerns(name: str, args: List[str]) -> bool:
    """Решают ли об этом вызове правила проекта."""
    if name != "git":
        return True
    index = pr_commands.git_action(args)
    options, sends = args[:index], args[index : index + 1] == ["push"]
    if not sends and not any("core.hookspath" in word.lower() for word in options):
        return False
    return git_hook.guarded_project(options) is not None


def main(argv: List[str]) -> int:
    """`call_guard.py <программа> <аргументы>`: можно ли запустить программу."""
    runtime = approvals.started_by(os.environ)
    # Правила сами вызывают git: обёртка им не нужна.
    path = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(p for p in path if not p.endswith(WRAPPERS))
    if not runtime or not concerns(argv[0], argv[1:]):
        return 0
    cwd = os.getcwd()
    call = {"tool_name": "Bash", "tool_input": {"command": shlex.join(argv)}}
    event = Event(
        runtime,
        "PreToolUse",
        "Bash",
        SHELL,
        {"hook_event_name": "PreToolUse", "cwd": cwd, **call},
        str(checkouts.containing(Path(cwd)) or ROOT),
        str(ROOT),
    )
    profile = guard.read_profile(ROOT)
    verdicts = [
        guard.run(rule, event, profile, False)
        for rule in guard_rules.for_event(runtime, event.name, SHELL)
        if rule.guards and CHECKED.intersection(rule.reasons)
    ]
    refused = [v for v in verdicts if v.decision == "block" and v.reason in CHECKED]
    allowed = approvals.granted(ROOT, os.environ)
    if all(verdict.reason in allowed for verdict in refused):
        lifted = [verdict._replace(decision="warn") for verdict in refused]
        human = "allowed" if lifted else ""
        guard.note(event, lifted, profile, os.environ, human=human)
        return 0
    if all(verdict.reason in guard_rules.APPROVABLE for verdict in refused):
        refused[-1] = refused[-1]._replace(note=ASK)
    sys.stderr.buffer.write(Adapter.report(guard.decide(refused, profile)))
    guard.note(event, refused, profile, os.environ)
    return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
