#!/usr/bin/env python3
"""Вызовы `git` в команде оболочки: подкоманда, её опции и каталог.

Вызовы находит общий разбор `shell_parser.parse`, а правила о ветках, публикации и опасных операциях
получают их уже прочитанными. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Dict, FrozenSet, Iterator, List, NamedTuple

if TYPE_CHECKING:
    from harness.project.hooks.command_options import Args, options
    from harness.project.hooks.shell_parser import (
        GIT_VALUE_OPTIONS,
        Simple,
        git_action,
        parse,
        positions,
        program,
    )
else:
    from command_options import (
        Args,
        options,
    )  # sibling in the installed hooks directory
    from shell_parser import (
        GIT_VALUE_OPTIONS,
        Simple,
        git_action,
        parse,
        positions,
        program,
    )

# Опции подкоманды, после которых стоит значение: сообщение или имя опцией не считается.
VALUES: Dict[str, FrozenSet[str]] = {
    "branch": options("-u --set-upstream-to"),
    "checkout": options("-b -B --orphan --conflict --pathspec-from-file"),
    "cherry-pick": options("-m --mainline -s --strategy -X --strategy-option -S?"),
    "clean": options("-e --exclude"),
    "commit": options(
        "-C -F -c -m -t -S? -u? --author --cleanup --date --file --fixup --message"
        " --pathspec-from-file --reedit-message --reuse-message --squash --template --trailer"
    ),
    "merge": options(
        "-F -m -s -X -S? --cleanup --file --into-name --message --strategy --strategy-option"
    ),
    "notes": options("-m -F -C -c --message --file"),
    "push": options("-o --push-option --receive-pack --exec --repo"),
    "rebase": options("-s -X -x -S? --exec --onto --strategy --strategy-option"),
    "restore": options("-s -U --source --conflict --pathspec-from-file"),
    "revert": options("-m --mainline -s --strategy -X --strategy-option -S?"),
    "switch": options("-c -C --create --force-create --orphan --conflict"),
    "tag": options("-m -F -u --message --file --local-user --cleanup --sort --format"),
    "update-ref": options("-m"),
}
# С `-n` эти подкоманды только показывают, что сделали бы; у остальных `-n` значит другое.
TRIES = frozenset({"add", "clean", "prune", "push", "reflog", "rm"})
# Опции git, которые выбирают репозиторий.
LOCATION_OPTIONS = frozenset({"-C", "--git-dir", "--work-tree"})


class GitCall(NamedTuple):
    """Вызов git: команда оболочки, индекс программы в ней и прочитанные слова."""

    found: Simple
    start: int
    # Глобальные опции до подкоманды и слова после неё.
    options: List[str]
    action: str
    words: List[str]

    @property
    def args(self) -> Args:
        return Args(self.words, VALUES.get(self.action, frozenset()))

    @property
    def idle(self) -> bool:
        """Покажет ли git только справку или то, что сделал бы: `push -h`, `commit --dry-run`."""
        args, short = self.args, "-n" if self.action in TRIES else ""
        helps = args.helps or bool({"-h", "--help"} & set(self.options))
        return helps or args.has("--dry-run", short)

    @property
    def location(self) -> List[str]:
        """Опции, которые выбирают репозиторий: `-C dir`, `--git-dir=…`."""
        chosen: List[str] = []
        words = iter(self.options)
        for word in words:
            name, equals, value = word.partition("=")
            if word in LOCATION_OPTIONS:
                chosen += [word, os.path.expanduser(next(words, ""))]
            elif word in GIT_VALUE_OPTIONS:
                next(words, None)
            elif name in LOCATION_OPTIONS and equals:
                chosen += [name, value]
            elif word == "--bare":
                chosen.append(word)
        return chosen


def read(found: Simple, start: int) -> GitCall:
    """Вызов git, программа которого стоит в `found.argv[start]`."""
    words = found.argv[start + 1 :]
    index = git_action(words)
    action = "".join(words[index : index + 1])
    return GitCall(found, start, words[:index], action, words[index + 1 :])


def git_calls(command: str) -> Iterator[GitCall]:
    """Все вызовы git, которые выполнит команда, по порядку."""
    for found in parse(command).simple:
        for start in positions(found.argv):
            if program(found.argv[start]) == "git":
                yield read(found, start)
