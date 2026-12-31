#!/usr/bin/env python3
"""Необратимые git-команды: таблица правил hook-а `block-dangerous-git`.

Вызовы git находит общий разбор (`git_calls.py`), тот же, что у остальных hooks: цепочки,
`bash -c`, `eval`, подстановки, heredoc оболочки, переменные с буквальным значением. Текст в
аргументе, сообщении или коде другого интерпретатора — данные. Опции распознаются и в сокращённом
виде (`--forc`), который принимает git. Команду, которую разбор не понял, hook пропускает: запись в
общие ветки окончательно запрещают Git-hooks и правила веток на сервере.

Правило есть только у операции, которая безвозвратно стирает работу или обходит Git-hooks. Обратимые
и обычные операции (`merge --abort`, `tag -d`, `checkout -- <файл>`, `push --delete` своей ветки)
разрешены, как и справка (`git reset -h`) и пробный запуск (`--dry-run`).

Перечень операций составлен по каталогу правил cc-safety-net
(https://github.com/kenryu42/cc-safety-net, MIT, Copyright (c) 2026 J Liew) и сверен с git.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Callable, Optional

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.command_options import Args
    from harness.project.hooks.git_calls import GitCall, git_calls
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import parse, positions, program
else:
    from command_options import (
        Args,
    )  # sibling in the installed hooks directory (sys.path[0])
    from git_calls import GitCall, git_calls
    from guard_rules import Finding
    from shell_parser import parse, positions, program

NEEDS_PERSON = "такую операцию выполняют только с разрешения человека."
SAVE_FIRST = (
    "она стирает незакоммиченную работу. Сначала сохрани её коммитом в issue-ветке."
)
NO_HOOKS = (
    "команда пропускает Git-hooks проекта. Повтори её без --no-verify, core.hooksPath и "
    "GIT_CONFIG_*, а если Git-hook откажет, устрани причину отказа."
)
STASH = (
    "стек stash общий для всех worktree, и удалить можно чужую работу. Верни изменения командой "
    "'git stash apply <запись>', а саму запись оставь: её удаляют с разрешения человека."
)
HISTORY = "она удаляет коммиты, которые ещё можно восстановить. " + NEEDS_PERSON
REMEDIES = {
    "git branch -D": (
        "локальную ветку слитого тикета удаляет 'harness branch-delete <repo> <branch>': команда "
        "сама проверяет, что ветка соответствует branch_pattern, не извлечена и сохранена на "
        "origin или в слитом PR/MR."
    ),
    "git push --force": (
        "она стирает чужие коммиты на сервере. Свою issue-ветку перезаписывает "
        "'git push --force-with-lease': он откажет, если в ней появились новые коммиты."
    ),
    "git push --mirror": (
        "она перезаписывает и удаляет все ветки на сервере. Отправь одну ветку явно: "
        "'git push origin <branch>'."
    ),
    "git worktree remove --force": (
        "она стирает незакоммиченную работу в этом worktree. Без --force git удалит только чистый "
        "worktree."
    ),
    "git stash drop": STASH,
    "git stash clear": STASH,
    "git reflog delete": HISTORY,
    "git reflog expire": HISTORY,
    "git gc --prune=now": HISTORY,
    "git prune": HISTORY,
    "git reset --hard": SAVE_FIRST,
    "git reset --merge": SAVE_FIRST,
    "git clean -f": SAVE_FIRST,
    "git checkout -f": SAVE_FIRST,
    "git checkout .": SAVE_FIRST,
    "git switch -f": SAVE_FIRST,
    "git restore .": SAVE_FIRST,
    "git rm -rf .": SAVE_FIRST,
}

# These variables carry `core.hooksPath` of the session: `GIT_CONFIG_COUNT=0` takes it away.
HOOKS_VARIABLE = re.compile(
    r"GIT_CONFIG_(?:COUNT|PARAMETERS|(?:KEY|VALUE)_\d+)(?:=.*)?", re.S
)
# `env` options that start a program without the variables of the session.
CLEARED = frozenset({"-", "-i", "--ignore-environment"})
# Subcommands that create commits or send them, so the Git hooks of the project check them.
HOOKED = frozenset(
    {"am", "cherry-pick", "commit", "merge", "pull", "push", "rebase", "revert"}
)
# A setting that makes a subcommand as unsafe as the option next to it.
UNSAFE_SETTINGS = {
    "clean": {"clean.requireforce=false": "--force"},
    "gc": {"gc.pruneexpire=now": "--prune=now", "gc.pruneexpire=all": "--prune=now"},
}
VARIABLE_COMMANDS = frozenset({"declare", "export", "typeset", "unset"})
# `--no-verify` and the abbreviations git accepts; `-n` means it for `commit`, a dry run for `push`.
NO_VERIFY = re.compile(r"--no-verif?y?")
PRUNE_NOW = frozenset({"now", "all"})


def _whole_tree(operand: str) -> bool:
    path = operand.removeprefix(":(top)").removeprefix(":/")
    return bool(operand) and all(
        part in ("", ".", "..", "*", "**") for part in path.split("/")
    )


def _covers_tree(args: Args) -> bool:
    """Есть ли операнд, который означает весь каталог: `.`, `./`, `:/`, `*`, `..`."""
    return any(map(_whole_tree, args.operands))


def _branch(args: Args) -> str:
    delete, force = args.has("--delete", "-d"), args.has("--force", "-f")
    return "git branch -D" if args.has("-D", "-D") or (delete and force) else ""


def _checkout(args: Args) -> str:
    if args.has("--force", "-f"):
        return "git checkout -f"
    return "git checkout ." if _covers_tree(args) else ""


def _clean(args: Args) -> str:
    return "git clean -f" if args.has("--force", "-f") else ""


def _gc(args: Args) -> str:
    return "git gc --prune=now" if PRUNE_NOW & set(args.given("--prune")) else ""


def _prune(args: Args) -> str:
    return "git prune"


def _push(args: Args) -> str:
    if args.has("--mirror"):
        return "git push --mirror"
    forced = any(word.startswith("+") or ":+" in word for word in args.operands)
    return "git push --force" if forced or args.has("--force", "-f") else ""


def _reflog(args: Args) -> str:
    action = "".join(args.operands[:1])
    return f"git reflog {action}" if action in ("delete", "expire") else ""


def _reset(args: Args) -> str:
    if args.has("--hard"):
        return "git reset --hard"
    return "git reset --merge" if args.has("--merge") else ""


def _restore(args: Args) -> str:
    worktree = args.has("--worktree", "-W") or not args.has("--staged", "-S")
    return "git restore ." if worktree and _covers_tree(args) else ""


def _rm(args: Args) -> str:
    forced = args.has("--force", "-f") and _covers_tree(args)
    return "git rm -rf ." if forced and not args.has("--cached") else ""


def _switch(args: Args) -> str:
    forced = args.has("--force", "-f") or args.has("--discard-changes")
    return "git switch -f" if forced else ""


def _update_ref(args: Args) -> str:
    if not args.has("-d", "-d"):
        return ""
    branch = args.operands[:1] and args.operands[0].startswith("refs/heads/")
    return "git branch -D" if branch else "git update-ref -d"


def _worktree(args: Args) -> str:
    forced = args.operands[:1] == ["remove"] and args.has("--force", "-f")
    return "git worktree remove --force" if forced else ""


RULES: dict[str, Callable[[Args], str]] = {
    "branch": _branch,
    "checkout": _checkout,
    "clean": _clean,
    "gc": _gc,
    "prune": _prune,
    "push": _push,
    "reflog": _reflog,
    "reset": _reset,
    "restore": _restore,
    "rm": _rm,
    "switch": _switch,
    "update-ref": _update_ref,
    "worktree": _worktree,
}


def _skips_hooks(call: GitCall) -> bool:
    """Отключает ли опция `--no-verify` Git-hooks проекта; `-n` значит это только у `commit`."""
    return any(
        NO_VERIFY.fullmatch(name) or (name == "-n" and call.action == "commit")
        for name, _ in call.args.options
    )


def _operation(call: GitCall, hooks_changed: bool) -> str:
    """Опасная операция вызова git; "" — её нет."""
    if call.idle:
        return ""
    action, args = call.action, call.args
    if action == "stash":
        # With an option first git takes the words as `stash push`: only the first word is the action.
        named = call.words[:1] in (["drop"], ["clear"])
        return f"git stash {call.words[0]}" if named else ""
    settings = [word.lower() for word in call.options]
    for setting, option in UNSAFE_SETTINGS.get(action, {}).items():
        if any(word.endswith(setting) for word in settings):
            name, _, value = option.partition("=")
            args.options.append((name, value))
    found = RULES[action](args) if action in RULES else ""
    if not found and action in HOOKED:
        no_hooks = any("core.hookspath=" in word for word in settings)
        if no_hooks or hooks_changed or _skips_hooks(call):
            return f"git {action} --no-verify"
    return found


def _drops_settings(argv: list[str]) -> bool:
    """Отнимает ли команда у git настройки сессии: `export`, `unset`, `env GIT_CONFIG_…= git`,
    `env -i git`."""
    names = [program(word) for word in argv]
    end = names.index("git") if "git" in names else len(argv)
    if names[0] not in VARIABLE_COMMANDS and end == len(argv):
        return False
    before = argv[:end]
    cleared = "env" in names[:end] and any(word in CLEARED for word in before)
    return cleared or any(map(HOOKS_VARIABLE.fullmatch, before))


def dangerous(command: str) -> str:
    """Опасная операция, которую запустит команда; "" — её нет."""
    commands = parse(command).simple
    hooks_changed = any(
        # Присваивание без программы меняет окружение самой оболочки.
        any(map(HOOKS_VARIABLE.fullmatch, found.assigned))
        and (not found.argv or "git" in map(program, found.argv))
        for found in commands
    ) or any(_drops_settings(found.argv) for found in commands if found.argv)
    for call in git_calls(command):
        if operation := _operation(call, hooks_changed):
            return operation
    for found in commands:
        for start in positions(found.argv):
            name, words = program(found.argv[start]), found.argv[start + 1 :]
            if name in ("gh", "glab") and words[:2] == ["repo", "delete"]:
                return "" if Args(words).helps else f"{name} repo delete"
    return ""


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: команда не запускает необратимую операцию."""
    found = dangerous(event.field("command"))
    if not found:
        return None
    default = NO_HOOKS if found.endswith("--no-verify") else NEEDS_PERSON
    remedy = REMEDIES.get(found, default)
    return Finding(
        f"операция '{found}' запрещена: {remedy}",
        "branch-force-delete" if found == "git branch -D" else "",
    )
