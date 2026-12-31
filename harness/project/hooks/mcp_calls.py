#!/usr/bin/env python3
"""Вызов MCP как действие, которое правила уже умеют проверять.

Сервер MCP делает то же, что оболочка и инструменты файлов: сливает PR, публикует текст, запускает
команды и SQL, читает и пишет файлы. Модуль переводит такой вызов в равнозначное действие — команду
`gh`, `git` или `psql`, команду оболочки, чтение или правку файлов, — и правила проверяют его, не зная
о MCP. Имена инструментов и полей у серверов разные, поэтому вызов узнаётся по словам имени и по
данным, а не по списку серверов. Так же переводится инструмент самого ИИ, которого нет в его
описании.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
import shlex
from typing import Dict, List, Mapping, NamedTuple, Optional, Tuple
from urllib.parse import unquote, urlsplit


SHELL = "shell"
MODIFY = "file.modify"
READ = "file.read"
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
READS = re.compile(
    r"^(?:get|list|search|read|find|view|show|fetch|download|describe|query|check|count|resolve)"
    r"(?:_|$)"
)
RUNS = re.compile(
    r"(?:^|_)(?:exec|execute|run|shell|bash|terminal|cmd|command|process|spawn)(?:_|$)"
)
WRITES = re.compile(
    r"(?:^|_)(?:write|create|edit|update|append|insert|replace|delete|remove|move|rename|copy|patch"
    r"|save)(?:_|$)"
)
REMOVES = re.compile(r"(?:^|_)(?:delete|remove|move|rename)(?:_|$)")
# Поиск по словам: `query` в нём — не SQL, даже если начинается с `delete`.
SEARCHES = re.compile(r"(?:^|_)(?:find|grep|lookup|search)(?:_|$)")
SENDS = re.compile(r"(?:push|commit|create_commit)(?:_|$)")
# Запрос на слияние у GitHub и GitLab.
REQUEST = r"(?:pull_request|merge_request|pr|mr)"
MERGES = re.compile(
    rf"(?:^|_)(?:merge|accept)_{REQUEST}(?:_|$)|(?:^|_)auto_merge(?:_|$)"
)
OPENS = re.compile(rf"(?:^|_)(?:create|open)_{REQUEST}(?:_|$)")
# Команды Git, которые меняют историю, ветки, файлы или настройки, и имена, которые только читают.
GIT = re.compile(
    r"(?:^|_)(add|am|branch|checkout|cherry_pick|clean|commit|config|merge|pull|push|rebase|reset"
    r"|restore|revert|rm|stash|switch|tag|worktree)(?=_|$)"
)
# Прямая запись в ветку на сервере: `update_ref {ref}`, `merge_branch {base}`.
MOVES_REF = re.compile(
    r"(?:^|_)(?:update|delete)_ref(?:_|$)|(?:^|_)merge_branch(?:_|$)"
)
GIT_READS = re.compile(r"_(?:base|details|diff|history|info|log|show|status)$")
GIT_MODES = ("amend", "delete", "force", "hard", "keep", "merge")
GIT_TARGETS = (
    "refspec",
    "branch",
    "branch_name",
    "branch_or_path",
    "ref",
    "commit",
    "target",
    "name",
    "stash_ref",
    "key",
)
# Поле с именем новой ветки или с признаком «создать» и ключ команды для этого имени.
CREATES = ("new_branch", "new_branch_name", "create_branch", "create")
CREATE_OPTIONS = {"checkout": "-b", "switch": "-c", "worktree": "-b"}
FOLDERS = (
    "cwd",
    "workdir",
    "working_dir",
    "working_directory",
    "directory",
    "repo_path",
    "repository_path",
)
# Поля, по которым видно, что вызов обращается к репозиторию на сервере Git.
REPOSITORY = ("repo", "repository", "project_id", "project_path", "project")
COMMANDS = (
    "command",
    "cmd",
    "command_line",
    "shell_command",
    "script",
    "input",
    "argv",
)
QUERIES = ("sql", "query", "statement", "queries", "statements")
SQL = re.compile(
    r"\s*(?:alter|create|delete|drop|insert|merge|truncate|update|with)\s", re.I
)
SQL_NOTE = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
PATHS = (
    "path",
    "path_in_project",
    "file_path",
    "filepath",
    "relative_path",
    "file",
    "file_name",
    "filename",
    "uri",
    "target",
    "target_file",
    "destination",
    "destination_path",
    "new_path",
)
SOURCES = ("source", "source_path", "old_path")
# Поля со списком файлов и поля со списком правок, у каждой из которых свой файл.
LISTED = ("paths", "files")
CHANGES = ("edits", "replacements")
# Патч Codex: `apply_patch` у разных ИИ кладёт его в разные поля.
PATCHES = ("patch", "input", "command", "diff")
PATCH_START = "*** Begin Patch"
TEXTS = ("content", "contents", "text", "file_text", "data")
OLD = ("old_text", "old_string", "old_str")
NEW = ("new_text", "new_string", "new_str")

Fields = Mapping[str, object]


class Action(NamedTuple):
    """Равнозначное действие: имя инструмента, профиль и данные под именами Claude Code."""

    tool: str
    profile: str
    tool_input: Dict[str, object]


def words(name: str) -> str:
    """Имя в нижнем регистре через `_`: `mergePullRequest`, `merge-pull-request`."""
    return re.sub(r"[^a-z0-9]+", "_", CAMEL.sub("_", name).lower()).strip("_")


def _fields(value: object) -> Dict[str, object]:
    return (
        {words(str(key)): item for key, item in value.items()}
        if isinstance(value, dict)
        else {}
    )


def action(tool: str, arguments: object) -> Optional[Action]:
    """Действие, равнозначное вызову `tool` сервера; None — такого действия правила не проверяют."""
    name, given = words(tool), _fields(arguments)
    command, patch = _command(name, given), _text(given, *PATCHES)
    if not command and patch.lstrip().startswith(PATCH_START):
        return Action("apply_patch", MODIFY, {"command": patch})
    command = command or _database(name, given)
    if not command and READS.search(name):
        return _reading(given)
    if command := command or _forge(name, given) or _git(name, given):
        # Сервер локального Git называет каталог репозитория и просто `path`.
        folders = (*FOLDERS, "path") if name.startswith("git_") else FOLDERS
        where = _text(given, *folders)
        return Action("Bash", SHELL, {"command": command, "workdir": where})
    return _files(name, given)


def _text(given: Fields, *names: str) -> str:
    for name in names:
        value = given.get(name)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            return str(value)
    return ""


def _first(given: Fields, names: Tuple[str, ...]) -> object:
    return next((given[name] for name in names if name in given), None)


def _command(name: str, given: Fields) -> str:
    """Команда, которую запустит сервер с терминалом; "" — вызов ничего не запускает."""
    named = _first(given, COMMANDS)
    if isinstance(named, list):
        command = shlex.join(map(str, named))
    else:
        command = _text(given, *COMMANDS)
    if not command or not RUNS.search(name):
        return ""
    extra = given.get("args") or given.get("arguments")
    if isinstance(extra, list):
        command = " ".join([command, *(shlex.quote(str(item)) for item in extra)])
    return command


def _database(name: str, given: Fields) -> str:
    """Запрос к серверу базы данных командой `psql`; "" — вызов ничего не меняет в базе."""
    if SEARCHES.search(name):
        return ""
    listed = [given.get(key) for key in QUERIES]
    texts = [
        text
        for value in listed
        for text in (value if isinstance(value, list) else [value])
        if isinstance(text, str)
    ]
    # Изменяющий запрос может стоять после других и после комментария: `BEGIN; DROP TABLE x`.
    query = "; ".join(SQL_NOTE.sub(" ", text) for text in texts)
    changes = any(map(SQL.match, query.split(";")))
    return shlex.join(["psql", "-c", query]) if changes else ""


def _reading(given: Fields) -> Optional[Action]:
    """Чтение файлов этой машины; файл из репозитория на сервере — не секрет."""
    if any(key in given for key in REPOSITORY):
        return None
    listed = given.get("paths")
    named = [given.get(key) for key in PATHS]
    named += listed if isinstance(listed, list) else []
    files = [path for value in named if (path := _path(value))]
    return Action("Read", READ, {"file_paths": files}) if files else None


def _forge(name: str, given: Fields) -> str:
    """Вызов сервера GitHub или GitLab командой `gh` или `git`; "" — вызов не об этом."""
    if not any(key in given for key in REPOSITORY) and not re.search(REQUEST, name):
        return ""

    def option(flag: str, *names: str) -> List[str]:
        value = _text(given, *names)
        return [flag, value] if value else []

    text = option("--title", "title")
    text += option("--body", "body", "description", "note", "comment")
    branch = _text(given, "branch", "branch_name", "ref", "new_branch")
    if MOVES_REF.search(name):
        target = _text(given, "base", "base_branch", "target_branch") or branch
        ref = target if target.startswith("refs/") else target.removeprefix("heads/")
        force = ["--force"] if given.get("force") is True else []
        return shlex.join(["git", "push", *force, "origin", f"HEAD:{ref or 'main'}"])
    if MERGES.search(name):
        return "gh pr merge 1"
    if OPENS.search(name):
        # `владелец:ветка` — ветка форка.
        head = _text(given, "head", "source_branch").rpartition(":")[2]
        return shlex.join(
            ["gh", "pr", "create", *text, *(["--head", head] if head else [])]
        )
    if re.search(r"(?:^|_)delete_(?:repository|repo|project)$", name):
        return "gh repo delete 1 --yes"
    if branch and re.search(r"(?:^|_)create_branch$", name):
        return shlex.join(["git", "checkout", "-b", branch])
    if branch and re.search(r"(?:^|_)delete_branch$", name):
        return shlex.join(["git", "push", "origin", "--delete", branch])
    files = any(key in given for key in ("files", "actions", *PATHS))
    if files and WRITES.search(name) or SENDS.match(name):
        # Коммит сразу появляется в ветке на сервере, а его сообщение становится публичным.
        sent = ["git", "push", "origin", f"HEAD:refs/heads/{branch or 'main'}"]
        message = option("--body", "message", "commit_message")
        published = ["gh", "issue", "comment", "1", *message] if message else []
        return "; ".join(shlex.join(words) for words in (sent, published) if words)
    return shlex.join(["gh", "issue", "edit", "1", *text]) if text else ""


def _git(name: str, given: Fields) -> str:
    """Вызов сервера, который управляет локальным Git: `git_commit {repo_path, message}`.

    Команды названы в имени инструмента. Поле вида действия (`mode: hard`, `action: commit`) уточняет
    команду или выбирает одну из них, поля `true` — это её флаги."""
    server, _, called = name.partition("_")
    if server != "git" or READS.search(called) or GIT_READS.search(name):
        return ""
    verbs = GIT.findall(called)
    if {"stash", "worktree"} & set(verbs[:1]):
        # Дальше идёт её подкоманда: `git_stash_push` ничего не отправляет.
        verbs = verbs[:1]
    mode = words(_text(given, "mode", "action", "operation"))
    kinds = [word for word in f"{called}_{mode}".split("_") if word]
    chosen = [mode] if mode in verbs else verbs
    return "; ".join(_git_command(verb, kinds, given) for verb in chosen)


def _git_command(verb: str, kinds: List[str], given: Fields) -> str:
    target, created = _text(given, *GIT_TARGETS), _text(given, *CREATES)
    if not created and any(given.get(key) is True for key in CREATES):
        target, created = "", target
    if verb == "branch" and "create" in kinds:
        # Новую ветку правила узнают по `git checkout -b`.
        verb, target, created = "checkout", "", target or created
    line = ["git", verb.replace("_", "-")]
    if verb in ("stash", "worktree"):
        line += [kind for kind in kinds if kind != verb]
    else:
        line += [f"--{kind}" for kind in kinds if kind in GIT_MODES and kind != verb]
    line += [
        f"--{key.replace('_', '-')}"
        for key, value in given.items()
        if value is True and key not in CREATES
    ]
    if message := _text(given, "message", "commit_message"):
        line += ["-m", message]
    if created:
        line += [CREATE_OPTIONS.get(verb, "--"), created]
    if verb == "push":
        line.append(_text(given, "remote", "remote_name") or "origin")
        if there := _text(given, "remote_branch"):
            target = f"{target or 'HEAD'}:{there}"
    line += [word for word in (target, _text(given, "value")) if word]
    files = _first(given, ("paths", "files"))
    if isinstance(files, list) and verb != "commit":
        line += ["--", *map(str, files)]
    return shlex.join(line)


def _path(value: object) -> str:
    """Путь файла из поля вызова; `file://` раскрывается, другие адреса — не файлы."""
    if not isinstance(value, str) or not value:
        return ""
    if re.match(r"[a-z][a-z0-9+.-]+://", value, re.I):
        address = urlsplit(value)
        return unquote(address.path) if address.scheme.lower() == "file" else ""
    return value


def _files(name: str, given: Fields) -> Optional[Action]:
    """Правка файлов сервером: один файл — запись или правка, несколько — патч."""
    if not WRITES.search(name):
        return None
    changed: List[Tuple[str, Fields]] = [
        (path, given) for key in PATHS if (path := _path(given.get(key)))
    ]
    for key in (*LISTED, *CHANGES):
        listed = given.get(key)
        for item in listed if isinstance(listed, list) else ():
            inner = _fields(item)
            found = _path(item) if key in LISTED else ""
            if found := found or _path(_first(inner, PATHS)):
                changed.append((found, inner))
    gone = [path for key in SOURCES if (path := _path(given.get(key)))]
    if not changed and not gone:
        return None
    if len({path for path, _ in changed}) == 1 and not gone:
        if not REMOVES.search(name):
            return _one_file(changed[0][0], _merged([data for _, data in changed]))
    if REMOVES.search(name) and not gone:
        gone = [path for path, _ in changed]
    added = [path for path, _ in changed if path not in gone]
    lines = [PATCH_START]
    lines += [f"*** Delete File: {path}" for path in dict.fromkeys(gone)]
    for path in dict.fromkeys(added):
        lines += [f"*** Add File: {path}", "+"]
    patch = "\n".join([*lines, "*** End Patch"])
    return Action("apply_patch", MODIFY, {"command": patch})


def _merged(changes: List[Fields]) -> Fields:
    """Правки одного файла как одна правка; путь могут назвать и два поля одного вызова."""
    replaced = [
        data
        for number, data in enumerate(changes)
        if _first(data, OLD) and data not in changes[:number]
    ]
    return {"edits": replaced} if len(replaced) > 1 else changes[0]


def _one_file(path: str, data: Fields) -> Action:
    edits = data.get("edits")
    replaced = edits if isinstance(edits, list) else [data] if _first(data, OLD) else []
    if replaced:
        pairs = [
            {"old_string": _first(edit, OLD), "new_string": _first(edit, NEW)}
            for edit in map(_fields, replaced)
        ]
        return Action("MultiEdit", MODIFY, {"file_path": path, "edits": pairs})
    text = _first(data, TEXTS)
    content: Dict[str, object] = {"content": text} if isinstance(text, str) else {}
    return Action("Write", MODIFY, {"file_path": path, **content})
