#!/usr/bin/env python3
"""Zero Direct Commits: явные `git commit`/`git push` проверяются до запуска команды.

Запрет исполняют Git-hooks (`git_hook.py`): Git сам сообщает им ветку и целевые рефы, как бы команда
ни была записана. Этот hook отвечает раньше и понятнее на прямой вызов, а если проект задал свой
`core.hooksPath` и не вызывает из него hooks harness, остаётся единственной локальной проверкой.

Правило запрещает commit/push из защищённой ветки (`master`, `main`, `base_branch`,
`integration/*`, `release/*`) и push, который обновляет защищённый реф. Исключения: push, у которого все refspec явно задают незащищённые целевые ветки (не зависящие от
`HEAD`, включая удаление незащищённой ветки), push, который только создаёт отсутствующие на remote
`integration/*` (/publish-epic) или `release/X.Y` (release-ветка линии), и отдельный коммит
документов прожарки в ещё не опубликованную `integration/*`.

Вызовы находит общий разбор (`git_calls.py`). Checkout вызова — каталог, в котором его запустит
оболочка (`cd` раньше в команде, иначе `cwd` события), вместе с опциями git `-C`, `--git-dir`,
`--work-tree`, `--bare`: ветку спрашивает git с теми же опциями. Справка (`-h`), пробный запуск
(`--dry-run`) и отправка одних тегов ветку не меняют.
`git checkout|switch <ветка>` раньше в команде меняет ветку, в которую попадёт commit/push. Команду,
которую разбор не понял, и вызов, checkout или ветку которого не определить, hook пропускает.
Коммит во временном репозитории без remote, лежащем в системном temp вне проекта, разрешён в любой
ветке. Вызов, в котором `workdir` не строка, блокируется, как и коммит или push, если git не ответил
или `.harness/project.json` не читается.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from harness.project.hooks import checkouts, pr_commands
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.command_options import Args
    from harness.project.hooks.git_calls import VALUES, GitCall, git_calls
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import strict_steps
    from harness.project.hooks.shell_paths import Paths
else:
    import checkouts  # sibling in the installed hooks directory (sys.path[0])
    import pr_commands
    from command_options import Args
    from git_calls import VALUES, GitCall, git_calls
    from guard_rules import Finding
    from shell_parser import strict_steps
    from shell_paths import Paths

PROJECT_JSON = Path(".harness") / "project.json"
GUIDE = "(.harness/instructions/git-workflow.md)"
ISSUE_BRANCH = f"работай на issue-ветке {GUIDE}."
# Environment variables that point git at a repository other than its working directory's.
GIT_ENV = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\b")
# Subcommands that move HEAD to another branch, with the options that name a created branch.
SWITCHES = {
    "checkout": ("-b", "-B", "--orphan"),
    "switch": ("-c", "-C", "--create", "--force-create", "--orphan"),
}
# With these options `git checkout` changes files or detaches HEAD: the branch stays.
STAY_OPTIONS = frozenset({"--detach", "--ours", "--patch", "--theirs", "-d", "-p"})
# Wrapper options that start the program in another directory (`env -C`, `sudo -D`).
CHDIR_OPTIONS = frozenset({"-C", "--chdir", "-D"})
# The only `git commit` options of the /publish-epic grill docs commit: a message and output flags.
# Paths, `-a`, `--amend` and every other option commit more than the staged index.
COMMIT_MESSAGE_OPTIONS = frozenset({"-m", "--message", "-F", "--file"})
COMMIT_FLAGS = frozenset({"-q", "--quiet", "-s", "--signoff"})
# Push options that update every matching branch, protected ones included.
PUSH_EVERY_BRANCH_OPTIONS = frozenset({"--all", "--branches", "--mirror"})
# The release branch of line X.Y: the only `release/*` name a push may create.
RELEASE_LINE = re.compile(r"release/[0-9]+\.[0-9]+")
# Bound of every git call, `ls-remote` included.
GIT_TIMEOUT_SECONDS = 20
UNRESOLVED = (
    "Zero Direct Commits: workdir вызова не строка — checkout неизвестен, команда заблокирована. "
    f"Выполни commit или push отдельной простой командой {GUIDE}."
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
    # Опции git, которые выбирают репозиторий, в исходном порядке.
    location: tuple[str, ...]
    action: str
    args: tuple[str, ...]


def _git(call: Call, *args: str) -> subprocess.CompletedProcess[str] | None:
    """Запустить git в том же репозитории, что и вызов; None — checkout не определён или git
    не запустился либо не ответил за GIT_TIMEOUT_SECONDS."""
    if call.cwd is None:
        return None
    argv = ["git", "-C", str(call.cwd), *call.location]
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
    paths = Paths(command, str(start))
    return [
        Call(_folder(call, paths), tuple(call.location), call.action, tuple(call.words))
        for call in git_calls(command)
        if not call.idle
        and (
            call.action in ("commit", "push")
            or (call.action in SWITCHES and _switch_target(call.action, call.words))
        )
    ]


def _folder(call: GitCall, paths: Paths) -> Path | None:
    """Каталог, в котором оболочка запустит git; None — его не определить или его нет."""
    before = call.found.argv[: call.start]
    elsewhere = any(w in CHDIR_OPTIONS or w.startswith("--chdir=") for w in before)
    unknown = call.found.place.machine or any(map(_dynamic, call.location))
    if elsewhere or unknown or GIT_ENV.search(paths.command):
        return None
    folder = paths.folder(call.found.place.moves)
    return Path(folder) if folder is not None and os.path.isdir(folder) else None


def _dynamic(word: str) -> bool:
    """Значение слова bash вычислит при запуске: в нём есть `$` или обратная кавычка."""
    return "$" in word or "`" in word


def _switch_target(action: str, words: Sequence[str]) -> str:
    """Ветка, на которую переключает `git checkout|switch`; "" — HEAD остаётся на своей ветке.

    `git checkout <ref> -- <пути>` и `git checkout <ref> <путь>` меняют только файлы.
    """
    args = Args(words, VALUES[action])
    given = {name for name, _ in args.options}
    if STAY_OPTIONS & given or ("--" in words[:-1] and action == "checkout"):
        return ""
    if created := args.given(*SWITCHES[action]):
        return created[0]
    plain = args.operands
    if not plain or (action == "checkout" and len(plain) > 1):
        return ""
    if {"-t", "--track"} & given:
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
    positional = Args(call.args, VALUES["push"]).operands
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
    if not destinations and "--tags" in call.args:
        return True  # без refspec уйдут одни теги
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
    steps = strict_steps(command)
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


def in_temp(common: str) -> bool:
    """Лежит ли каталог git в системном каталоге временных файлов."""
    return checkouts.temporary(Path(common.strip()).resolve())


def _throwaway(call: Call, project: Path) -> bool:
    """Коммит во временном репозитории: он лежит в системном temp вне проекта и не имеет remote."""
    if call.action != "commit":
        return False
    found = _answer(call, "rev-parse", "--absolute-git-dir")
    checkout = checkouts.containing(project)
    own = checkouts.common_dir(checkout) if checkout else None
    remotes = _git(call, "remote")
    if not found or own is None or remotes is None or remotes.returncode:
        return False
    common = checkouts.shared(Path(found))
    return (
        common.resolve() != own.resolve()
        and in_temp(str(common))
        and not remotes.stdout.strip()
    )


def refusal(command: str, start: Path, project: Path) -> Finding | None:
    """Причина запретить команду, запущенную в `start`; None — команду можно выполнить."""
    base_branch = project_base_branch(project)
    switches: list[Call] = []
    for call in calls(command, start):
        if call.action in SWITCHES:
            switches.append(call)
            continue
        if base_branch is None:
            return Finding(f"Zero Direct Commits: {NO_BASE_BRANCH} {GUIDE}.")
        if call.action == "push":
            reason = _push_block_reason(call, base_branch)
            if reason:
                return Finding(reason)
            if _explicit_destinations(call):
                continue
        branch = _switched_to(call, switches, base_branch)
        if not branch:
            head = _git(call, "symbolic-ref", "--quiet", "--short", "HEAD")
            if head is None and call.cwd is not None:
                return Finding(GIT_NO_ANSWER)
            branch = head.stdout.strip() if head and not head.returncode else ""
        if (
            is_protected(branch, base_branch)
            and not _grill_docs_commit(command, call, branch)
            and not _throwaway(call, project)
        ):
            return Finding(
                f"Zero Direct Commits: коммит/push в защищённую ветку '{branch}' запрещён — "
                f"{ISSUE_BRANCH}",
                "direct-commit",
            )
    for branch in pr_commands.branches_written(command):
        if not branch or is_protected(branch, base_branch or ""):
            return Finding(
                f"Zero Direct Commits: запись через API в ветку '{branch or 'по умолчанию'}' "
                f"запрещена — {ISSUE_BRANCH}",
                "direct-commit",
            )
    return None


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


def check(event: Event) -> Finding | None:
    """Правило hook-а: commit и push не идут в защищённую ветку."""
    fields = event.payload.get("tool_input")
    if isinstance(fields, dict) and fields.get("workdir") is not None:
        # Каталог-строку адаптер уже перенёс в `cwd`; остался тот, который нельзя прочитать.
        return Finding(UNRESOLVED, "direct-commit-unresolved")
    return refusal(event.field("command"), Path(event.text("cwd")), Path(event.project))
