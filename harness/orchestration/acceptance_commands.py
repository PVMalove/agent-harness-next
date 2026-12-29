"""The project commands a ticket's acceptance criteria name, and that QA therefore must run (#1715).

A definition-of-done item such as "`make verify` passes" is verified by QA on the exact candidate,
not by the developer. The batch freezes which item names which project ``verification_commands``
entry in ``acceptance_commands``; the QA plan runs each command once, and the developer and
code-review roles leave it to QA. Only a command of the project configuration counts, so a ticket
text cannot put an arbitrary command into QA.

Pure: no Git, ledger or configuration access.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import cast

from harness.orchestration.core.utils import JsonObject

FIELD = "acceptance_commands"
# What follows a command name when the text names another, narrower command: an option, a variable
# assignment, a path, a node id or a file. ``dotnet test --filter Orders`` is not ``dotnet test``.
_ARGUMENT = r"\s+(?:-+[\w]|--(?=\s)|\w+=|[^\s`'\",;]*(?:/|::)|[^\s`'\",;]+\.\w)"


def _pattern(command: str) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(word) for word in command.split())
    return re.compile(rf"(?<![\w./-]){words}(?![\w/:=-]|\.\w)(?!{_ARGUMENT})")


def find(
    definition_of_done: Sequence[str], commands: Iterable[str]
) -> list[JsonObject]:
    """The ``{dod_item, command}`` pairs in item order; ``dod_item`` is the 1-based position."""
    patterns = [
        (command, _pattern(command))
        for command in dict.fromkeys(commands)
        if command.split()
    ]
    return [
        {"dod_item": item, "command": command}
        for item, text in enumerate(definition_of_done, start=1)
        for command, pattern in patterns
        if pattern.search(text)
    ]


def pairs(record: Mapping[str, object]) -> list[JsonObject]:
    """The frozen pairs of a batch or a brief; none for one without the field."""
    return cast(list[JsonObject], record.get(FIELD) or [])


def commands(record: Mapping[str, object]) -> list[str]:
    """The distinct commands QA must run, in item order."""
    return list(dict.fromkeys(str(pair["command"]) for pair in pairs(record)))


def criteria(brief: Mapping[str, object]) -> set[str]:
    """The texts of the brief's definition-of-done items whose command QA runs."""
    items = cast(Sequence[str], brief.get("definition_of_done") or [])
    return {items[cast(int, pair["dod_item"]) - 1] for pair in pairs(brief)}
