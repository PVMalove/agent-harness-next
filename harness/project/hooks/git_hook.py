#!/usr/bin/env python3
"""Git-hooks: запрет прямых коммитов исполняет сам Git, а не разбор команды.

Git запускает файлы `pre-commit`, `pre-push` и остальные отсюда, а они — `git_hook.py <имя hook>
<аргументы>`. К ним ведут два пути:

- сессия Claude Code и worker получают `core.hooksPath` — абсолютный путь установленного каталога
  `.claude/hooks` — через переменные `GIT_CONFIG_*`;
- другим ИИ, скриптам и человеку их вызывают файлы из `.git/hooks`: их ставит `harness update`.

Ветки проверяются в репозитории проекта со всеми его worktree и в другом репозитории с установленным
harness, если он не временный (`direct_commits.in_temp` и нет remote). В остальных репозиториях
(чужих, submodule) запускается только их собственный hook.

- `pre-commit` и `pre-merge-commit` останавливают коммит в защищённую ветку (`master`, `main`,
  `base_branch`, `integration/*`, `release/*`). Исключение — документы прожарки в `integration/*`,
  которой ещё нет на `origin` (/publish-epic).
- `reference-transaction` (Git 2.28+) видит каждое перемещение ветки, в том числе `cherry-pick`,
  `revert`, `am`, `merge --no-verify` и `update-ref`. Защищённую ветку можно сдвинуть только на
  коммит, который уже есть в ней самой или на remote (`pull`, возврат назад); исключение то же.
  Если `refs/remotes` коммита не знают (`git fetch origin master:master`), hook спрашивает remote.
- `pre-push` останавливает push, который обновляет или удаляет защищённую ветку. Создать на remote
  отсутствующую `integration/*` или `release/X.Y` можно.
- `pre-commit` в любой ветке ищет секреты в добавленных строках (`commit_secrets.py`).

ИИ (`approvals.started_by`) получает отказ, и ещё два: `commit-msg` не пропускает его подпись в
сообщении, а `pre-push` — перезапись коммита, которого нет в этом репозитории, то есть чужого.
Человеку hook задаёт вопрос в терминале; ответ «да» действует десять минут для той же ветки или тех
же секретов. Без терминала вопрос задать нельзя, поэтому там человек тоже получает отказ. Если ветку
или секреты не проверить (git не ответил, `project.json` не читается), останавливается только ИИ. В
журнал (`journal.py`) попадают ответ человека и каждое решение об ИИ; разрешённые перемещения веток не
пишутся: Git сообщает о них слишком часто.

После проверки запускается hook самого репозитория с тем же именем: из `core.hooksPath` его
конфигурации или из `.git/hooks`. Код возврата 0 — действие разрешено, 1 — отказ, иначе — код hook
репозитория.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Iterator, NamedTuple, Sequence

if TYPE_CHECKING:
    from harness.project.hooks import checkouts, direct_commits, project_config
else:
    import checkouts  # sibling in the installed hooks directory (sys.path[0])
    import direct_commits
    import project_config

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
# The hooks that Git feeds through stdin.
STDIN_HOOKS = frozenset({"post-rewrite", "pre-push", "reference-transaction"})
MOVES = "reference-transaction"
CHECKS = frozenset({"commit-msg", "pre-commit", "pre-merge-commit", "pre-push"})
HEADS = "refs/heads/"
# Файлы, которые harness ставит в `.git/hooks`, несут эту строку: это не hook проекта.
MARK = "# harness: Git-hook"
# Вызывающий сам запускает hook проекта: нужна только проверка.
ONLY_CHECK = "HARNESS_ONLY_CHECK"
CONSENTS = Path("harness-hook-state") / "consents.json"
CONSENT_SECONDS = 600
YES = frozenset({"y", "yes", "д", "да"})
RULE = "Zero Direct Commits: "
STOPPED = f"Git остановил команду: {direct_commits.ISSUE_BRANCH}"
SEPARATELY = "Если это не секрет, выполни `git commit` отдельной командой: о ней hook спросит человека."
UNSEARCHED = "секреты в коммите не проверены: git не показал, что в него войдёт"
UNSEARCHED_ADVICE = "Выясни причину командой `git diff --cached` и повтори коммит."


class Refusal(NamedTuple):
    """Почему hook останавливает действие."""

    reason: str
    # Что подтверждает человек: действие с веткой или секреты; "" — ему hook не мешает.
    consent: str = ""
    # Причина из `guard_rules`. ИИ продолжит, если человек снял её для этой команды.
    code: str = "direct-commit"
    # Что делать ИИ.
    advice: str = STOPPED
    # Ветка и коммит, который она получает: отказа нет, если он уже опубликован. Спрашивать об
    # этом remote долго, поэтому только когда отказ действительно остановил бы действие.
    moved: tuple[str, str] | None = None


NO_ANSWER = Refusal(f"{RULE}git не ответил, ветку проверить нельзя")


def _module(name: str) -> ModuleType:
    """Соседний модуль, который нужен редко: Git запускает hooks на каждое изменение веток."""
    return importlib.import_module(name)


def _git(
    *args: str,
    env: dict[str, str] | None = None,
    timeout: float = direct_commits.GIT_TIMEOUT_SECONDS,
) -> tuple[int, str]:
    """Код и вывод git в текущем checkout; код -1 — git не запустился или не ответил."""
    try:
        done = subprocess.run(
            ["git", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(env or os.environ, GIT_TERMINAL_PROMPT="0"),
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return done.returncode, done.stdout.decode("utf-8", "surrogateescape")


def _common_dir(*options: str, env: dict[str, str] | None = None) -> Path | None:
    """Каталог Git, общий для всех worktree репозитория; None — git не ответил."""
    own = _git(*options, "rev-parse", "--absolute-git-dir", env=env)[1].rstrip("\n")
    return checkouts.shared(Path(own)).resolve() if os.path.isabs(own) else None


def guarded_project(options: Sequence[str] = ()) -> Path | None:
    """Проект, правила веток которого действуют в текущем репозитории; None — ничьи.

    `options` — общие опции вызова git (`-C <каталог>`), если репозиторий выбирают они."""
    common = _common_dir(*options)
    if common is None:
        return PROJECT
    # Git exports the repository of the hook (`GIT_DIR`): the question about the project drops it.
    outside = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GIT_") or name.startswith("GIT_CONFIG_")
    }
    if _common_dir("-C", str(PROJECT), env=outside) == common:
        return PROJECT
    top = Path(
        _git(*options, "rev-parse", "--show-toplevel")[1].strip() or "."
    ).resolve()
    if not (top / project_config.NAME).is_file():
        return None
    code, remotes = _git(*options, "remote")
    throwaway = not code and not remotes.strip() and direct_commits.in_temp(str(common))
    return None if throwaway else top


def _new_grill_docs(branch: str, *changes: str) -> bool:
    """Меняет ли коммит только документы прожарки в `integration/*`, которой нет на `origin`."""
    if not branch.startswith("integration/"):
        return False
    code, listed = _git("diff", "--name-only", "--no-renames", "-z", *changes)
    paths = [path for path in listed.split("\0") if path]
    if code or not paths or not all(map(direct_commits.is_grill_doc, paths)):
        return False
    return _git("ls-remote", "--exit-code", "origin", HEADS + branch)[0] == 2


def commit_refusals(base_branch: str) -> Iterator[Refusal]:
    """Отказ для коммита в текущую ветку; на detached HEAD и для первого коммита ветки его нет."""
    code, name = _git("symbolic-ref", "--quiet", "--short", "HEAD")
    branch = name.strip()
    if code not in (0, 1):
        yield NO_ANSWER
    elif (
        not code
        and direct_commits.is_protected(branch, base_branch)
        and not _git("rev-parse", "--verify", "--quiet", "HEAD")[0]
        and not _new_grill_docs(branch, "--cached")
    ):
        yield Refusal(f"{RULE}коммит в защищённую ветку '{branch}'", f"commit {branch}")


def secret_refusals() -> Iterator[Refusal]:
    """Отказ для коммита, который добавляет в историю секрет."""
    secrets = _module("commit_secrets")
    found = secrets.search()
    if found is None:
        yield Refusal(UNSEARCHED, code=secrets.REASON, advice=UNSEARCHED_ADVICE)
    elif found:
        yield Refusal(
            secrets.describe(found),
            f"secret {secrets.digest(found)}",
            secrets.REASON,
            f"{secrets.ADVICE} {SEPARATELY}",
        )


def _tip_of_remote(ref: str, commit: str) -> bool:
    """Стоит ли ветка `ref` какого-нибудь remote на этом коммите.

    `git fetch origin master:master` двигает ветку раньше, чем обновляет `refs/remotes`. Все remote
    спрашиваются сразу: недоступный не отнимает время у остальных."""
    asked = [
        subprocess.Popen(
            ["git", "ls-remote", remote, ref],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )
        for remote in _git("remote")[1].splitlines()
    ]
    waiting, answer = list(asked), f"{commit}\t{ref}".encode()
    until = time.monotonic() + direct_commits.GIT_TIMEOUT_SECONDS
    try:
        while waiting and time.monotonic() < until:
            for process in [one for one in waiting if one.poll() is not None]:
                waiting.remove(process)
                if answer in process.communicate()[0].splitlines():
                    return True
            time.sleep(0.02)
        return False
    finally:
        for process in waiting:
            process.kill()


def move_refusals(base_branch: str, updates: str) -> Iterator[Refusal]:
    """Отказы для перемещения веток по строкам `<old> <new> <ref>`."""
    for line in updates.splitlines():
        _, new, ref = (line.split(" ", 2) + ["", ""])[:3]
        branch = ref[len(HEADS) :]
        if (
            not ref.startswith(HEADS)
            or not direct_commits.is_protected(branch, base_branch)
            or set(new) == {"0"}
        ):
            continue
        # The old value of the line is zero whenever the caller did not name it.
        code, current = _git("rev-parse", "--verify", "--quiet", ref)
        current = current.strip()
        if code == 1 or current == new:
            continue  # a new branch, or `pack-refs`
        code, own = _git(
            "rev-list", "--max-count=1", new, "--not", current, "--remotes"
        )
        if code:
            yield NO_ANSWER
        elif own.strip() and not _new_grill_docs(branch, current, new):
            yield Refusal(
                f"{RULE}защищённая ветка '{branch}' получает коммит {own[:12]}, которого нет на "
                "remote",
                f"commit {branch}",
                moved=(ref, new),
            )


def push_refusals(base_branch: str, updates: str) -> Iterator[Refusal]:
    """Отказы для push по строкам `<ref> <sha> <remote ref> <remote sha>`."""
    for line in updates.splitlines():
        # The local ref is written as the user typed it and may hold spaces (`x@{1 day ago}`).
        fields = line.rsplit(" ", 3)
        if len(fields) != 4:
            yield Refusal(f"{RULE}строку push '{line}' нельзя разобрать")
            continue
        _, local, remote_ref, remote = fields
        branch = remote_ref[len(HEADS) :]
        if not remote_ref.startswith(HEADS):
            continue
        absent, deletes = set(remote) == {"0"}, set(local) == {"0"}
        if direct_commits.is_protected(branch, base_branch):
            if deletes or not absent or not direct_commits.push_may_create(branch):
                # Ветку, которой на remote ещё нет, человек отправляет без вопроса.
                consent = "" if absent else f"push {branch}"
                yield Refusal(f"{RULE}push в защищённую ветку '{branch}'", consent)
        elif not absent and not deletes and _git("cat-file", "-e", remote)[0] > 0:
            yield Refusal(
                f"push сотрёт в ветке '{branch}' коммит {remote[:12]}, которого нет в этом "
                "репозитории: его отправил кто-то другой",
                code="dangerous-git",
                advice="Получи его командой `git fetch` и перенеси свою работу поверх: `git rebase`.",
            )


def message_refusals(path: str) -> Iterator[Refusal]:
    """Отказ для сообщения коммита с подписью ассистента."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    # Ниже этой строки `git commit -v` показывает diff: в коммит он не попадает.
    message = text.split("\n# ------------------------ >8 ", 1)[0]
    rules = _module("public_attribution")
    if rules.FORBIDDEN.search(message):
        yield Refusal(rules.METADATA, code="public-attribution", advice="")


def refusals(
    project: Path, name: str, args: list[str], updates: str
) -> Iterator[Refusal]:
    """Отказы, которыми hook `name` останавливает действие в проекте."""
    if name == "commit-msg":
        yield from message_refusals(args[0])
        return
    base_branch = direct_commits.project_base_branch(project)
    if name == MOVES:
        # A broken project.json must not stop the way back from a merge: `merge --abort`.
        yield from move_refusals(base_branch or "", updates)
    elif base_branch is None:
        yield Refusal(f"{RULE}{direct_commits.NO_BASE_BRANCH}")
    elif name == "pre-push":
        yield from push_refusals(base_branch, updates)
    else:
        yield from commit_refusals(base_branch)
    if name == "pre-commit":
        yield from secret_refusals()


def _consents() -> Path | None:
    """Файл с согласиями человека: он в каталоге Git, общем для всех worktree."""
    common = _common_dir()
    return common and common / CONSENTS


def _given(record: Path) -> dict[str, float]:
    """Согласия, срок которых не вышел: действие с веткой и время, до которого они действуют."""
    try:
        found = json.loads(record.read_text(encoding="utf-8"))
        return {name: until for name, until in found.items() if until > time.time()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _confirms() -> bool:
    """Ответил ли человек «да» в своём терминале."""
    print(" Продолжить? [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        with open(
            "CONIN$" if os.name == "nt" else "/dev/tty", encoding="utf-8"
        ) as terminal:
            return terminal.readline().strip().lower() in YES
    except (OSError, UnicodeError):
        return False


def _note(
    name: str, found: Refusal | None, runtime: str, decision: str, human: str = ""
) -> None:
    """Записать решение в журнал; None — отказа нет. Сбой записи ничего не меняет."""
    try:
        journal, rules = _module("journal"), _module("guard_rules").RULES
        findings = [
            {"hook_id": rule.hook_id, "decision": decision, "reason_code": found.code}
            for rule in rules
            if found and found.code in rule.reasons
        ][:1]
        dispatch = os.environ.get(_module("approvals").DISPATCH, "")
        cwd = os.getcwd() if found else ""
        source = journal.Source(
            runtime, name, "git", dispatch=dispatch, cwd=cwd, human=human
        )
        journal.log(checkouts.main(PROJECT), source, decision, findings)
    except Exception:
        return


def _published(found: Refusal) -> bool:
    return found.moved is not None and _tip_of_remote(*found.moved)


def ask(name: str, found: Refusal) -> str:
    """Спросить человека, нарочно ли он это делает; "" — да, иначе — почему команда остановлена."""
    record = _consents()
    given = _given(record) if record else {}
    if found.consent in given or _published(found):
        return ""
    if not sys.stderr.isatty():
        _note(name, found, "", "block")
        return (
            f"{found.reason}. Если это не ошибка, повторите команду в терминале: Git спросит "
            "подтверждение."
        )
    print(f"{found.reason}.", end="", file=sys.stderr)
    if not _confirms():
        _note(name, found, "", "block", "denied")
        return "Команда отменена."
    _note(name, found, "", "warn", "allowed")
    given[found.consent] = time.time() + CONSENT_SECONDS
    try:
        if record:
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps(given), encoding="utf-8")
    except OSError:
        pass  # The next hook of the same command asks again.
    return ""


def _runtime() -> str:
    """ИИ, который запустил Git; "" — человек."""
    started: str = _module("approvals").started_by(os.environ)
    return started


def stops(name: str, found: Refusal) -> str:
    """Что ответить тому, чьё действие останавливает отказ; "" — оно продолжается."""
    runtime = _runtime()
    if not runtime:
        return ask(name, found) if found.consent else ""
    if found.code in _module("approvals").granted(PROJECT, os.environ):
        _note(name, found, runtime, "warn", "allowed")
        return ""
    if _published(found):
        return ""
    _note(name, found, runtime, "block")
    return f"{found.reason.rstrip('.')}. {found.advice}".rstrip()


def project_hook(name: str) -> Path | None:
    """Hook репозитория с этим именем, который Git запустил бы без `core.hooksPath` сессии."""
    env = dict(os.environ)
    count = env.get("GIT_CONFIG_COUNT", "")
    for index in range(int(count) if count.isdigit() else 0):
        value = env.get(f"GIT_CONFIG_VALUE_{index}", "")
        if (
            env.get(f"GIT_CONFIG_KEY_{index}", "").lower() == "core.hookspath"
            and Path(value).resolve() == HERE
        ):
            # The value of the project comes from its own settings; the other settings stay.
            env[f"GIT_CONFIG_KEY_{index}"] = "gc.auto"
            env[f"GIT_CONFIG_VALUE_{index}"] = "0"
    code, found = _git("rev-parse", "--git-path", f"hooks/{name}", env=env)
    path = Path(found.rstrip("\n"))
    if code or not os.access(path, os.X_OK) or not path.is_file():
        return None
    ours = path.resolve().parent == HERE or MARK.encode() in path.read_bytes()
    return None if ours else path.resolve()


def run_project_hook(name: str, args: list[str], data: bytes | None) -> int:
    path = project_hook(name)
    if path is None:
        return 0
    try:
        done = subprocess.run([str(path), *args], input=data, check=False)
    except OSError:  # no shebang, or Windows: Git runs such a hook through sh as well
        done = subprocess.run(["sh", str(path), *args], input=data, check=False)
    return done.returncode


def main(argv: list[str]) -> int:
    name, args = argv[1], argv[2:]
    data = sys.stdin.buffer.read() if name in STDIN_HOOKS else None
    checked = name in CHECKS or (name == MOVES and args[:1] == ["prepared"])
    if checked and (project := guarded_project()):
        found = None
        updates = (data or b"").decode("utf-8", "replace")
        for found in refusals(project, name, args, updates):
            if reason := stops(name, found):
                print(reason, file=sys.stderr)
                return 1
        runtime = "" if found or name == MOVES else _runtime()
        if runtime:
            _note(name, None, runtime, "allow")
    return 0 if os.environ.get(ONLY_CHECK) else run_project_hook(name, args, data)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
