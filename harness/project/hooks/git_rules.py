#!/usr/bin/env python3
"""Необратимые git-команды: таблица правил hook-а `block-dangerous-git`.

`python git_rules.py < payload.json` печатает `allow` и завершается с кодом 0, если команда не
запускает ни одной из этих операций. Иначе причина выводится в stderr, код — 2.

Вызовы git находит общий разбор `shell_parser.runs`, тот же, что у остальных hooks: цепочки,
`bash -c`, `eval`, подстановки, heredoc оболочки, переменные с буквальным значением. Текст в
аргументе, сообщении или коде другого интерпретатора — данные. Опции распознаются и в сокращённом
виде (`--forc`), который принимает git. Команду, которую разбор не понял, hook пропускает: запись в
общие ветки окончательно запрещают Git-hooks и правила веток на сервере.

Правило есть только у операции, которая безвозвратно стирает работу или обходит Git-hooks. Обратимые
и обычные операции (`merge --abort`, `tag -d`, `checkout -- <файл>`, `push --delete` своей ветки)
разрешены.

Перечень операций составлен по каталогу правил cc-safety-net
(https://github.com/kenryu42/cc-safety-net, MIT, Copyright (c) 2026 J Liew) и сверен с git.
"""

from __future__ import annotations

import json
import re
import sys
from typing import TYPE_CHECKING, Callable, Optional

if TYPE_CHECKING:
    from harness.project.hooks import pr_commands
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")

ASK_USER = "такие операции требуют явного запроса пользователя."
SAVE_FIRST = (
    "она стирает незакоммиченную работу. Сначала сохрани её коммитом в issue-ветке, "
    "а если стереть её просил пользователь, пусть выполнит команду сам."
)
NO_HOOKS = (
    "команда пропускает Git-hooks проекта. Повтори её без --no-verify, core.hooksPath и "
    "GIT_CONFIG_*, а если Git-hook откажет, устрани причину отказа."
)
STASH = (
    "стек stash общий для всех worktree, и удалить можно чужую работу. Верни изменения командой "
    "'git stash apply <запись>', а саму запись оставь: её удаляет пользователь."
)
HISTORY = "она удаляет коммиты, которые ещё можно восстановить. " + ASK_USER
REMEDIES = {
    "git branch -D": (
        "локальную ветку слитого тикета удаляет 'harness branch-delete <repo> <branch>': команда "
        "сама проверяет, что ветка соответствует branch_pattern, не извлечена и сохранена на "
        "origin или в слитом PR/MR."
    ),
    "git push --force": (
        "безусловная перезапись стирает чужие коммиты в удалённой ветке. Свою issue-ветку "
        "перезаписывает 'git push --force-with-lease': он откажет, если в ней появились новые "
        "коммиты."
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
# Prefix of the analysed failure mode branch-force-delete (FMEA catalogue, ADR 0041).
BRANCH_DELETE = "[branch-force-delete] "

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
COMMIT_NO_VERIFY = re.compile(r"-[aeiopqsvz]*n")
# `git commit` options that take the next word as their value: a message is not an option.
COMMIT_VALUE = re.compile(
    r"-[aeiopqsvz]*[CFcmt]|--(?:author|date|file|message|trailer)"
)
PRUNE_NOW = re.compile(r"--prune=(?:now|all)")


class Args:
    """Аргументы подкоманды git: опции до `--` и операнды.

    `value_letters` — короткие опции со значением: остаток их слова (`-bname`) или следующее слово
    опциями не являются.
    """

    def __init__(self, words: list[str], value_letters: str = "") -> None:
        self.words = words
        self.letters: set[str] = set()
        self.long: list[str] = []
        self.operands: list[str] = []
        rest = iter(words)
        for word in rest:
            if word == "--":
                self.operands += rest
            elif word.startswith("--"):
                self.long.append(word)
            elif len(word) > 1 and word.startswith("-"):
                for index, letter in enumerate(word[1:], start=2):
                    self.letters.add(letter)
                    if letter in value_letters:
                        if index == len(word):
                            next(rest, None)
                        break
            else:
                self.operands.append(word)

    def has(self, option: str, letter: str = "") -> bool:
        """Задана ли опция: короткой буквой, полным именем или сокращением (`--forc`)."""
        names = (word.split("=", 1)[0] for word in self.long)
        return (letter != "" and letter in self.letters) or any(
            len(name) > 2 and option.startswith(name) for name in names
        )

    def whole_tree(self) -> bool:
        """Есть ли операнд, который означает весь каталог: `.`, `./`, `:/`, `*`, `..`."""
        return any(map(_whole_tree, self.operands))


def _whole_tree(operand: str) -> bool:
    path = operand.removeprefix(":(top)").removeprefix(":/")
    return bool(operand) and all(
        part in ("", ".", "..", "*", "**") for part in path.split("/")
    )


def _branch(words: list[str]) -> str:
    args = Args(words, "u")
    delete, force = args.has("--delete", "d"), args.has("--force", "f")
    return "git branch -D" if "D" in args.letters or (delete and force) else ""


def _checkout(words: list[str]) -> str:
    args = Args(words, "bB")
    if args.has("--force", "f"):
        return "git checkout -f"
    return "git checkout ." if args.whole_tree() else ""


def _clean(words: list[str]) -> str:
    args = Args(words, "e")
    forced = args.has("--force", "f") and not args.has("--dry-run", "n")
    return "git clean -f" if forced else ""


def _gc(words: list[str]) -> str:
    return "git gc --prune=now" if any(map(PRUNE_NOW.fullmatch, words)) else ""


def _prune(words: list[str]) -> str:
    return "" if Args(words).has("--dry-run", "n") else "git prune"


def _push(words: list[str]) -> str:
    args = Args(words, "o")
    if args.has("--mirror"):
        return "git push --mirror"
    refspecs = args.operands
    if args.has("--force", "f") or any(
        word.startswith("+") or ":+" in word for word in refspecs
    ):
        return "git push --force"
    return ""


def _reflog(words: list[str]) -> str:
    if words[:1] not in (["delete"], ["expire"]) or Args(words).has("--dry-run", "n"):
        return ""
    return f"git reflog {words[0]}"


def _reset(words: list[str]) -> str:
    args = Args(words)
    if args.has("--hard"):
        return "git reset --hard"
    return "git reset --merge" if args.has("--merge") else ""


def _restore(words: list[str]) -> str:
    args = Args(words, "sU")
    worktree = args.has("--worktree", "W") or not args.has("--staged", "S")
    return "git restore ." if worktree and args.whole_tree() else ""


def _rm(words: list[str]) -> str:
    args = Args(words)
    safe = args.has("--cached") or args.has("--dry-run", "n")
    forced = args.has("--force", "f") and args.whole_tree()
    return "git rm -rf ." if forced and not safe else ""


def _stash(words: list[str]) -> str:
    # With an option first git takes the words as `stash push`: only the first word is the action.
    return f"git stash {words[0]}" if words[:1] in (["drop"], ["clear"]) else ""


def _switch(words: list[str]) -> str:
    args = Args(words, "cC")
    forced = args.has("--force", "f") or args.has("--discard-changes")
    return "git switch -f" if forced else ""


def _update_ref(words: list[str]) -> str:
    args = Args(words, "m")
    if "d" not in args.letters:
        return ""
    branch = args.operands[:1] and args.operands[0].startswith("refs/heads/")
    return "git branch -D" if branch else "git update-ref -d"


def _worktree(words: list[str]) -> str:
    forced = words[:1] == ["remove"] and Args(words).has("--force", "f")
    return "git worktree remove --force" if forced else ""


RULES: dict[str, Callable[[list[str]], str]] = {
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
    "stash": _stash,
    "switch": _switch,
    "update-ref": _update_ref,
    "worktree": _worktree,
}


def _skips_hooks(words: list[str], action: str) -> bool:
    """Отключает ли опция `--no-verify` Git-hooks проекта; `-n` значит это только у `commit`."""
    commit, message = action == "commit", action in ("commit", "merge")
    value = False
    for word in words:
        if value:
            value = False
        elif word == "--":
            break
        elif NO_VERIFY.fullmatch(word) or (commit and COMMIT_NO_VERIFY.match(word)):
            return True
        else:
            value = message and bool(COMMIT_VALUE.fullmatch(word))
    return False


def _git(words: list[str], hooks_changed: bool) -> str:
    """Опасная операция в аргументах `git`; "" — её нет."""
    index = pr_commands.git_action(words)
    action, args = "".join(words[index : index + 1]), words[index + 1 :]
    settings = [word.lower() for word in words[:index]]
    for setting, option in UNSAFE_SETTINGS.get(action, {}).items():
        if any(word.endswith(setting) for word in settings):
            args = [option, *args]
    found = RULES[action](args) if action in RULES else ""
    if not found and action in HOOKED:
        no_hooks = any("core.hookspath=" in word for word in settings)
        if no_hooks or hooks_changed or _skips_hooks(args, action):
            return f"git {action} --no-verify"
    return found


def _drops_settings(argv: list[str]) -> bool:
    """Отнимает ли команда у git настройки сессии: `export`, `unset`, `env GIT_CONFIG_…= git`,
    `env -i git`."""
    names = [pr_commands.program(word) for word in argv]
    end = names.index("git") if "git" in names else len(argv)
    if names[0] not in VARIABLE_COMMANDS and end == len(argv):
        return False
    before = argv[:end]
    cleared = "env" in names[:end] and any(word in CLEARED for word in before)
    return cleared or any(map(HOOKS_VARIABLE.fullmatch, before))


def dangerous(command: str) -> str:
    """Опасная операция, которую запустит команда; "" — её нет."""
    parsed = pr_commands.runs(command)
    hooks_changed = any(
        HOOKS_VARIABLE.fullmatch(word)
        and (not argv or "git" in map(pr_commands.program, argv))
        for word, argv in parsed.assignments
    ) or any(map(_drops_settings, parsed.commands))
    for argv in parsed.commands:
        for index in pr_commands.positions(argv):
            name = pr_commands.program(argv[index])
            words = argv[index + 1 :]
            if name == "git" and (found := _git(words, hooks_changed)):
                return found
            if name in ("gh", "glab") and words[:2] == ["repo", "delete"]:
                return f"{name} repo delete"
    return ""


def refusal(command: str) -> Optional[str]:
    """Причина запретить команду; None — команду можно выполнить."""
    found = dangerous(command)
    if not found:
        return None
    prefix = BRANCH_DELETE if found == "git branch -D" else ""
    default = NO_HOOKS if found.endswith("--no-verify") else ASK_USER
    remedy = REMEDIES.get(found, default)
    return f"{prefix}Заблокировано: команда матчит деструктивный паттерн '{found}' — {remedy}"


def main() -> int:
    """CLI для shell-hook-а: разрешение — код 0 и слово `allow`, отказ — код 2 и причина."""
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data: object = json.loads(raw)
    except ValueError:
        data = None
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    reason = refusal(command) if isinstance(command, str) else None
    if reason:
        print(reason, file=sys.stderr)
        return 2
    print("allow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
