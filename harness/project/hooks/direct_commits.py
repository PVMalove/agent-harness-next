#!/usr/bin/env python3
"""Zero Direct Commits: явные `git commit`/`git push` проверяются до запуска команды.

Запрет в сессии Claude Code исполняют Git-hooks (`git_hook.py`): Git сам сообщает им ветку и целевые
рефы, как бы команда ни была записана. Этот hook отвечает раньше и
понятнее на прямой вызов и остаётся единственной локальной проверкой в runtime, которые не передают
командам `core.hooksPath`.

`python direct_commits.py < payload.json` печатает `allow` и завершается с кодом 0, если ни один
вызов commit/push не идёт из защищённой ветки (`master`, `main`, `base_branch`, `integration/*`,
`release/*`) и ни один push не обновляет защищённый реф. Иначе причина выводится в stderr, код — 2.
Исключения: push, у которого все refspec явно задают незащищённые целевые ветки (не зависящие от
`HEAD`, включая удаление незащищённой ветки), push, который только создаёт отсутствующие на remote
`integration/*` (/publish-epic) или `release/X.Y` (release-ветка линии), и отдельный коммит
документов прожарки в ещё не опубликованную `integration/*`.

Вызовы находит разбор `pr_commands.parse`. Checkout вызова — каталог запуска (`cd` раньше в команде,
иначе `workdir` вызова `exec_command`, иначе `cwd` из payload, иначе `CLAUDE_PROJECT_DIR`) вместе с
опциями git `-C`, `--git-dir`, `--work-tree`, `--bare`: ветку спрашивает git с теми же опциями.
`git checkout|switch <ветка>` раньше в команде меняет ветку, в которую попадёт commit/push. Команду,
которую разбор не понял, и вызов, checkout или ветку которого не определить, hook пропускает.
Коммит во временном репозитории без remote, лежащем в системном temp вне проекта, разрешён в любой
ветке. Payload, в котором команда или `workdir` не строка, блокируется, как и коммит или push, если git
не ответил или `.harness/project.json` не читается.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.project.hooks import pr_commands
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")

PROJECT_JSON = Path(".harness") / "project.json"
GUIDE = "(.harness/instructions/git-workflow.md)"
ISSUE_BRANCH = f"работай на issue-ветке {GUIDE}."
# Префикс проанализированного режима отказа direct-commit (каталог FMEA, ADR 0041).
DIRECT_COMMIT = "[direct-commit] "
CALL_TEXT = re.compile(r"\bgit\b[\s\S]*\b(?:commit|push)\b")
# Environment variables that point git at a repository other than its working directory's.
GIT_ENV = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\b")
DIR_COMMANDS = frozenset({"cd", "pushd", "popd"})
# Subcommands that move HEAD to another branch, with the options that name a created branch.
SWITCHES = {
    "checkout": ("-b", "-B", "--orphan"),
    "switch": ("-c", "-C", "--create", "--force-create", "--orphan"),
}
# With these options `git checkout` changes files or detaches HEAD: the branch stays.
STAY_OPTIONS = frozenset({"--detach", "--ours", "--patch", "--theirs", "-p"})
PIPES = frozenset({"|", "|&"})
# Wrapper options that start the program in another directory (`env -C`, `sudo -D`).
CHDIR_OPTIONS = frozenset({"-C", "--chdir", "-D"})
# Global git options that choose the repository: replayed when asking for the branch.
LOCATION_OPTIONS = frozenset({"-C", "--git-dir", "--work-tree"})
# The only `git commit` options of the /publish-epic grill docs commit: a message and output flags.
# Paths, `-a`, `--amend` and every other option commit more than the staged index.
COMMIT_MESSAGE_OPTIONS = frozenset({"-m", "--message", "-F", "--file"})
COMMIT_FLAGS = frozenset({"-q", "--quiet", "-s", "--signoff"})
# Push options that update every matching branch, protected ones included.
PUSH_EVERY_BRANCH_OPTIONS = frozenset({"--all", "--branches", "--mirror"})
# Push options whose value is the next word, not the remote or a refspec.
PUSH_VALUE_OPTIONS = frozenset(
    {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
)
# The release branch of line X.Y: the only `release/*` name a push may create.
RELEASE_LINE = re.compile(r"release/[0-9]+\.[0-9]+")
# Bound of every git call, `ls-remote` included.
GIT_TIMEOUT_SECONDS = 20
UNRESOLVED = (
    "[direct-commit-unresolved] Zero Direct Commits: в payload вызова команда или workdir не строка — "
    "checkout неизвестен, команда заблокирована. Выполни commit или push отдельной простой "
    f"командой {GUIDE}."
)


NO_BASE_BRANCH = (
    "base_branch неизвестна: .harness/project.json не читается как JSON-объект. Исправь файл и "
    "повтори команду"
)
GIT_NO_ANSWER = (
    "Zero Direct Commits: git не ответил, ветку коммита или push проверить нельзя. Повтори "
    f"команду {GUIDE}."
)


@dataclass(frozen=True)
class Call:
    """Вызов `git commit`, `git push` или смена ветки (`git checkout|switch <ветка>`): каталог
    запуска (None — не определить) и argv git."""

    cwd: Path | None
    # (option, value) of LOCATION_OPTIONS and `--bare`, in the order git applies them.
    location: tuple[tuple[str, str], ...]
    action: str
    args: tuple[str, ...]


def _git(call: Call, *args: str) -> subprocess.CompletedProcess[str] | None:
    """Запустить git в том же репозитории, что и вызов; None — checkout не определён или git
    не запустился либо не ответил за GIT_TIMEOUT_SECONDS."""
    if call.cwd is None:
        return None
    argv = ["git", "-C", str(call.cwd)]
    for option, value in call.location:
        argv += [option] if option == "--bare" else [option, value]
    try:
        return subprocess.run(
            [*argv, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def calls(command: str, start: Path) -> list[Call]:
    """Вызовы git commit/push и смены ветки по порядку; у вызова с неизвестным checkout `cwd` —
    None."""
    commands = pr_commands.parse(command).commands
    found = _calls_in(commands, start)
    walked: list[Call] | None = found
    if any(_dir_change(argv) for argv in commands):
        walked = _walk(command, start)
    # The walk must account for every call: one in a heredoc a shell reads is not a step.
    if GIT_ENV.search(command) or walked is None or len(walked) != len(found):
        return [replace(call, cwd=None) for call in found]
    return walked


def _dynamic(word: str) -> bool:
    """Значение слова bash вычислит при запуске: в нём есть `$` или обратная кавычка."""
    return "$" in word or "`" in word


def _dir_change(argv: list[str]) -> list[str]:
    """argv `cd`/`pushd`/`popd` команды, в том числе после `builtin`/`command`; [] — не они."""
    while len(argv) > 1 and pr_commands.program(argv[0]) in ("builtin", "command"):
        argv = argv[1:]
    return argv if pr_commands.program(argv[0]) in DIR_COMMANDS else []


def _calls_in(commands: list[list[str]], cwd: Path | None) -> list[Call]:
    """Вызовы commit/push в simple commands, запущенных в каталоге `cwd`."""
    found: list[Call] = []
    for argv in commands:
        for index in pr_commands.positions(argv):
            if pr_commands.program(argv[index]) != "git":
                continue
            call = _git_call(argv[index + 1 :], cwd)
            if call is None:
                continue
            if any(
                word in CHDIR_OPTIONS or word.startswith("--chdir=")
                for word in argv[:index]
            ):
                call = replace(call, cwd=None)
            found.append(call)
    return found


def _walk(command: str, start: Path) -> list[Call] | None:
    """Вызовы простой цепочки с учётом `cd`; None — команда вне подмножества строгого лексера.

    `cd` меняет каталог последующих вызовов, только если выполнится наверняка: не в конвейере
    и не в and-or списке с `||`. `cd` не первым в списке `&&` (`x && cd p`) действует до конца
    списка; список, запущенный в фоне (`&`), каталог оболочки не меняет. Вызов в тексте, который
    исполняет команда шага (`bash -c`), получает каталог шага, если в тексте нет своего `cd`.
    """
    steps = pr_commands.strict_steps(command)
    if steps is None:
        return None
    lists: list[
        list[tuple[str, list[str]]]
    ] = []  # and-or lists: (operator before, argv)
    starts: list[str] = []  # the separator that starts each list
    for link, argv in steps:
        kind = link.replace("\n", "")
        if not lists or kind in ("", ";", "&"):
            lists.append([])
            starts.append(kind)
            kind = ""
        elif kind not in ("&&", "||", *PIPES):
            return None
        lists[-1].append((kind, argv))
    found: list[Call] = []
    current: Path | None = start
    for number, items in enumerate(lists):
        background = starts[number + 1 : number + 2] == ["&"]
        has_or = any(kind == "||" for kind, _ in items)
        entry = after = current
        for position, (kind, argv) in enumerate(items):
            nested = pr_commands.parse(shlex.join(argv)).commands
            inner = nested[1:] if nested[:1] == [argv] else nested
            found += _calls_in(
                nested, None if any(map(_dir_change, inner)) else current
            )
            change = _dir_change(argv)
            if not change:
                continue
            following = items[position + 1][0] if position + 1 < len(items) else ""
            if (
                pr_commands.program(change[0]) == "popd"
                or has_or
                or {kind, following} & PIPES
            ):
                current = after = None
                continue
            current = _cd(current, change[1:])
            after = current if position == 0 else None
        current = entry if background else after
    return found


def _cd(current: Path | None, args: list[str]) -> Path | None:
    """Каталог после `cd args`; None — его не определить или `cd` не сработает."""
    while args and args[0].startswith("-") and args[0] != "-":
        option, args = args[0], args[1:]
        if option == "--":
            break
    if not args:
        return Path.home()
    target = args[0]
    if target == "-" or _dynamic(target):
        return None
    path = Path(os.path.expanduser(target))
    if not path.is_absolute():
        if current is None:
            return None
        path = current / path
    return path if path.is_dir() else None


def _git_call(args: list[str], cwd: Path | None) -> Call | None:
    """Вызов commit/push из аргументов git после имени программы; None — другая подкоманда."""
    location: list[tuple[str, str]] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in pr_commands.GIT_VALUE_OPTIONS:
            if index + 1 == len(args):
                return None
            if arg in LOCATION_OPTIONS:
                location.append((arg, os.path.expanduser(args[index + 1])))
            index += 2
        elif arg.startswith(("--git-dir=", "--work-tree=")):
            option, value = arg.split("=", 1)
            location.append((option, value))
            index += 1
        elif arg == "--bare":
            location.append((arg, ""))
            index += 1
        elif arg.startswith("-"):
            index += 1
        elif arg in ("commit", "push"):
            if any(_dynamic(value) for _, value in location):
                cwd = None
            return Call(cwd, tuple(location), arg, tuple(args[index + 1 :]))
        elif arg in SWITCHES:
            if any(_dynamic(value) for _, value in location):
                cwd = None
            rest = tuple(args[index + 1 :])
            moves = bool(_switch_target(arg, rest))
            return Call(cwd, tuple(location), arg, rest) if moves else None
        else:
            return None
    return None


def _switch_target(action: str, args: tuple[str, ...]) -> str:
    """Ветка, на которую переключает `git checkout|switch`; "" — HEAD остаётся на своей ветке.

    `git checkout <ref> -- <пути>` и `git checkout <ref> <путь>` меняют только файлы.
    """
    if STAY_OPTIONS & set(args) or ("--" in args[:-1] and action == "checkout"):
        return ""
    plain: list[str] = []
    for index, arg in enumerate(args):
        for option in SWITCHES[action]:
            if arg == option:
                return args[index + 1] if index + 1 < len(args) else ""
            if option.startswith("--") and arg.startswith(option + "="):
                return arg[len(option) + 1 :]
            if not option.startswith("--") and arg.startswith(option):
                return arg[len(option) :]
        if arg == "-" or not arg.startswith("-"):
            plain.append(arg)
    if not plain or (action == "checkout" and len(plain) > 1):
        return ""
    if any(arg == "-t" or arg.startswith("--track") for arg in args):
        # `--track origin/x` creates the local branch `x`.
        return plain[0].removeprefix("refs/remotes/").partition("/")[2]
    return plain[0]


def is_protected(branch: str, base_branch: str) -> bool:
    """Защищённая ли ветка: master, main, base_branch проекта, integration/* или release/*."""
    return branch in {"master", "main", base_branch} - {""} or branch.startswith(
        ("integration/", "release/")
    )


def push_may_create(branch: str) -> bool:
    """Защищённая ветка, которую push может создать, пока её нет на remote:
    `integration/*` (/publish-epic) или `release/X.Y`."""
    return branch.startswith("integration/") or bool(RELEASE_LINE.fullmatch(branch))


def _push_destinations(call: Call) -> tuple[str, list[str]]:
    """Remote push-вызова и целевые ветки его refspec без `+` и `refs/heads/`."""
    positional: list[str] = []
    args = iter(call.args)
    for arg in args:
        if arg == "--":
            positional.extend(args)
            break
        if arg in PUSH_VALUE_OPTIONS:
            next(args, None)
        elif not arg.startswith("-"):
            positional.append(arg)
    remote, refspecs = (positional[0], positional[1:]) if positional else ("", [])
    return remote, [
        re.sub(r"^refs/heads/", "", refspec.lstrip("+").rsplit(":", 1)[-1])
        for refspec in refspecs
    ]


def _push_block_reason(call: Call, base_branch: str) -> str:
    """Причина запретить push по целевым рефам; "" — нет."""
    remote, destinations = _push_destinations(call)
    every_branch = [arg for arg in call.args if arg in PUSH_EVERY_BRANCH_OPTIONS] + [
        dest for dest in destinations if "*" in dest
    ]
    if every_branch:
        return (
            f"Zero Direct Commits: push с '{every_branch[0]}' может обновить защищённую ветку — "
            f"запрещён; укажи целевую ветку явно и {ISSUE_BRANCH}"
        )
    for dest in destinations:
        if not push_may_create(dest):
            if is_protected(dest, base_branch):
                return (
                    f"Zero Direct Commits: push с целевым рефом '{dest}' "
                    "запрещён — "
                    f"{ISSUE_BRANCH}"
                )
            continue
        if call.cwd is None:
            continue
        code = _ls_remote(call, remote, dest)
        if code == 0:
            return (
                f"Zero Direct Commits: push в существующую ветку '{dest}' запрещён — "
                f"{ISSUE_BRANCH}"
            )
        if code != 2:
            return (
                f"Zero Direct Commits: не удалось проверить на remote '{remote}', существует "
                f"ли '{dest}', — push заблокирован. Проверь доступ к remote и повтори {GUIDE}."
            )
    return ""


def _explicit_destinations(call: Call) -> bool:
    """Все refspec push-вызова явно задают целевую ветку, не зависящую от `HEAD`.

    Пустое назначение (`:`, `HEAD:`) и цель `HEAD`/`@` используют ветку checkout, поэтому без
    проверки `HEAD` их пропускать нельзя. Защищённые цели и отсутствие создаваемых `integration/*`
    или `release/X.Y` проверяет `_push_block_reason`, вызванный раньше.
    """
    _, destinations = _push_destinations(call)
    return bool(destinations) and all(
        dest and dest not in ("HEAD", "@") for dest in destinations
    )


def _ls_remote(call: Call, remote: str, branch: str) -> int | None:
    """Код `git ls-remote --exit-code` для ветки: 0 — она есть, 2 — нет, иначе не проверить."""
    result = _git(call, "ls-remote", "--exit-code", remote, "refs/heads/" + branch)
    return None if result is None else result.returncode


def is_grill_doc(path: str) -> bool:
    """Путь документации прожарки: `CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`,
    `docs/adr/**`, `**/docs/adr/**`."""
    parts = path.split("/")
    return (
        parts[-1] == "CONTEXT.md"
        or path == "CONTEXT-MAP.md"
        or any(parts[i : i + 2] == ["docs", "adr"] for i in range(len(parts) - 2))
    )


def _message_only(args: tuple[str, ...]) -> bool:
    """У `git commit` только опции сообщения и флаги вывода: он коммитит один индекс."""
    words = iter(args)
    for arg in words:
        if arg in COMMIT_MESSAGE_OPTIONS:
            if next(words, None) is None:
                return False
        elif not (
            arg in COMMIT_FLAGS
            or arg.startswith(("--message=", "--file="))
            or (arg[:2] in ("-m", "-F") and len(arg) > 2)
        ):
            return False
    return True


def _grill_docs_commit(command: str, call: Call, branch: str) -> bool:
    """Коммит документов прожарки в новую `integration/*` до её публикации (/publish-epic).

    Разрешён, только если команда — один простой `git commit` с сообщением, индекс содержит
    только пути документации прожарки, а ветки нет на `origin`. Другая команда в том же вызове
    могла бы изменить индекс после проверки, поэтому она отменяет исключение.
    """
    if call.action != "commit" or not branch.startswith("integration/"):
        return False
    steps = pr_commands.strict_steps(command)
    if steps is None or len(steps) != 1:
        return False
    _, argv = steps[0]
    if argv[:1] != ["git"] or not _message_only(call.args):
        return False
    staged = _git(call, "diff", "--cached", "--name-only", "--no-renames", "-z")
    if staged is None or staged.returncode:
        return False
    paths = [path for path in staged.stdout.split("\0") if path]
    if not paths or not all(map(is_grill_doc, paths)):
        return False
    return _ls_remote(call, "origin", branch) == 2


def _answer(call: Call, *args: str) -> str:
    """Строка ответа git в репозитории вызова; "" — git не ответил или отказал."""
    result = _git(call, *args)
    return "" if result is None or result.returncode else result.stdout.strip()


def _switched_to(call: Call, switches: list[Call], base_branch: str) -> str:
    """Ветка, на которую команда переключила checkout вызова до него; "" — осталась или вернулась
    на ветку, с которой команда начала."""
    # `-` goes back to the branch before the last switch; None — the one before this command.
    current: str | None = ""
    previous: str | None = None
    for switch in switches:
        same = (switch.cwd, switch.location) == (call.cwd, call.location)
        if not same and switch.cwd is not None:
            top = ("rev-parse", "--show-toplevel")
            same = _answer(switch, *top) == _answer(call, *top)
        if not same:
            continue
        branch = _switch_target(switch.action, switch.args)
        if branch in ("-", "@{-1}"):
            current, previous = previous, current
        elif _names_branch(call, switch, branch, base_branch):
            current, previous = branch, current
    if current is None:
        return _answer(call, "rev-parse", "--abbrev-ref", "@{-1}")
    return current


def _names_branch(call: Call, switch: Call, name: str, base_branch: str) -> bool:
    """Имя в `git checkout|switch <имя>` — ветка, а не файл. Защищённая ветка может быть только на
    remote: git создаст локальную при переключении."""
    return (
        any(
            arg.startswith((*SWITCHES[switch.action], "-t", "--track"))
            for arg in switch.args
        )
        or _dynamic(name)
        or is_protected(name, base_branch)
        or bool(_answer(call, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"))
    )


def _temp_dirs() -> set[Path]:
    """Системные каталоги временных файлов: `TMPDIR` сессии и общий `/tmp`."""
    return {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}


def in_temp(common: str) -> bool:
    """Лежит ли каталог git в системном каталоге временных файлов."""
    return not _temp_dirs().isdisjoint(Path(common.strip()).resolve().parents)


def _throwaway(call: Call, project: Path) -> bool:
    """Коммит во временном репозитории: он лежит в системном temp вне проекта и не имеет remote."""
    if call.action != "commit":
        return False
    where = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    common = _answer(call, *where)
    own = _answer(Call(project, (), "commit", ()), *where)
    remotes = _git(call, "remote")
    if not common or not own or remotes is None or remotes.returncode:
        return False
    return (
        Path(common).resolve() != Path(own).resolve()
        and in_temp(common)
        and not remotes.stdout.strip()
    )


def block_reason(command: str, start: Path, project: Path) -> str:
    """Причина запретить команду, запущенную в `start`; "" — команду можно выполнить."""
    command = pr_commands.expand_literals(command)
    base_branch = project_base_branch(project)
    switches: list[Call] = []
    for call in calls(command, start):
        if call.action in SWITCHES:
            switches.append(call)
            continue
        if base_branch is None:
            return f"Zero Direct Commits: {NO_BASE_BRANCH} {GUIDE}."
        if call.action == "push":
            reason = _push_block_reason(call, base_branch)
            if reason:
                return reason
            if _explicit_destinations(call):
                continue
        branch = _switched_to(call, switches, base_branch)
        if not branch:
            head = _git(call, "symbolic-ref", "--quiet", "--short", "HEAD")
            if head is None and call.cwd is not None:
                return GIT_NO_ANSWER
            branch = head.stdout.strip() if head and not head.returncode else ""
        if (
            is_protected(branch, base_branch)
            and not _grill_docs_commit(command, call, branch)
            and not _throwaway(call, project)
        ):
            return (
                f"{DIRECT_COMMIT}Zero Direct Commits: коммит/push в защищённую ветку "
                f"'{branch}' запрещён — "
                f"{ISSUE_BRANCH}"
            )
    return ""


def project_base_branch(project: Path) -> str | None:
    """`base_branch` из `.harness/project.json` проекта; "" — файла или ключа нет, None — файл не
    читается, и ветка неизвестна."""
    try:
        data = json.loads((project / PROJECT_JSON).read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return ""
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    branch = data.get("base_branch", "")
    return branch if isinstance(branch, str) else ""


def command_start(data: object, project: Path) -> Path | None:
    """Каталог запуска команды из payload: `exec_command.workdir`, `cwd` payload, проект.

    `exec_command` второго runtime может выполнить команду не в `cwd` payload, поэтому явный
    `workdir` важнее. Относительный `workdir` разрешается от `cwd` payload; пустой — как
    отсутствующий. None — `workdir` есть, но он не строка: фактический checkout неизвестен.
    """
    payload = data if isinstance(data, dict) else {}
    tool_input = payload.get("tool_input")
    workdir = tool_input.get("workdir") if isinstance(tool_input, dict) else None
    cwd = payload.get("cwd")
    base = Path(cwd) if isinstance(cwd, str) and cwd else project
    if workdir is None or workdir == "":
        return base
    if not isinstance(workdir, str):
        return None
    path = Path(workdir)
    return path if path.is_absolute() else base / path


def main() -> int:
    """CLI для shell-хука: `direct_commits.py < payload.json`.

    Разрешение — код 0 и слово `allow` в stdout: частичная копия модуля, которая завершается
    без решения, слова не печатает, и хук блокирует команду.
    """
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data: object = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = None
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR", "."))
    if isinstance(command, str):
        start = command_start(data, project)
        reason = UNRESOLVED if start is None else block_reason(command, start, project)
    else:
        # A payload without a string command is checked by its raw text (fail closed).
        reason = UNRESOLVED if CALL_TEXT.search(raw) else ""
    if reason:
        print(reason, file=sys.stderr)
        return 2
    print("allow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
