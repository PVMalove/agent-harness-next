#!/usr/bin/env python3
"""Git-hooks сессии агента: Zero Direct Commits исполняет сам Git, а не разбор команды.

`settings.local.json` передаёт командам агента `core.hooksPath` — абсолютный путь установленного
каталога `.claude/hooks` — через переменные `GIT_CONFIG_*`. Поэтому Git в любом каталоге запускает
файлы `pre-commit`, `pre-push` и остальные отсюда, а они — `git_hook.py <имя hook> <аргументы>`.
Команды человека вне сессии переменных не получают.

Ветки проверяются в репозитории проекта со всеми его worktree и в другом репозитории с установленным
harness, если он не временный (`direct_commits.in_temp` и нет remote). В остальных репозиториях
(чужих, submodule) запускается только их собственный hook.

- `pre-commit` и `pre-merge-commit` отказывают в коммите в защищённую ветку (`master`, `main`,
  `base_branch`, `integration/*`, `release/*`). Исключение — документы прожарки в `integration/*`,
  которой ещё нет на `origin` (/publish-epic).
- `reference-transaction` (Git 2.28+) видит каждое перемещение ветки, в том числе `cherry-pick`,
  `revert`, `am`, `merge --no-verify` и `update-ref`. Защищённую ветку можно сдвинуть только на
  коммит, который уже есть в ней самой или на remote (`pull`, возврат назад); исключение то же.
- `pre-push` отказывает, если push обновляет или удаляет защищённую ветку. Создать на remote
  отсутствующую `integration/*` или `release/X.Y` можно.

Если git не ответил или `project.json` не читается, коммит и push запрещены.

После проверки запускается hook самого репозитория с тем же именем: из `core.hooksPath` его
конфигурации или из `.git/hooks`. Код возврата 0 — действие разрешено, 1 — отказ, иначе — код hook
репозитория.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.project.hooks import direct_commits
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import direct_commits  # sibling in the installed hooks directory (sys.path[0])

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
# The hooks that Git feeds through stdin.
STDIN_HOOKS = frozenset({"post-rewrite", "pre-push", "reference-transaction"})
HEADS = "refs/heads/"
COMMON_DIR = ("rev-parse", "--path-format=absolute", "--git-common-dir")
NO_ANSWER = "git не ответил, ветку проверить нельзя"


def _git(*args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
    """Код и вывод git в текущем checkout; код -1 — git не запустился или не ответил."""
    try:
        done = subprocess.run(
            ["git", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(env or os.environ, GIT_TERMINAL_PROMPT="0"),
            timeout=direct_commits.GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return done.returncode, done.stdout.decode("utf-8", "surrogateescape")


def guarded_project() -> Path | None:
    """Проект, правила веток которого действуют в текущем репозитории; None — ничьи."""
    code, common = _git(*COMMON_DIR)
    if code:
        return PROJECT
    # Git exports the repository of the hook (`GIT_DIR`): the question about the project drops it.
    outside = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GIT_") or name.startswith("GIT_CONFIG_")
    }
    own = _git("-C", str(PROJECT), *COMMON_DIR, env=outside)[1]
    if own and Path(own.strip()).resolve() == Path(common.strip()).resolve():
        return PROJECT
    top = Path(_git("rev-parse", "--show-toplevel")[1].strip() or ".").resolve()
    if not (top / direct_commits.PROJECT_JSON).is_file():
        return None
    code, remotes = _git("remote")
    throwaway = not code and not remotes.strip() and direct_commits.in_temp(common)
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


def commit_refusal(base_branch: str) -> str:
    """Причина запретить коммит в текущую ветку; "" — разрешён, в том числе на detached HEAD."""
    code, name = _git("symbolic-ref", "--quiet", "--short", "HEAD")
    if code == 1:
        return ""
    if code:
        return NO_ANSWER
    branch = name.strip()
    if not direct_commits.is_protected(branch, base_branch) or _new_grill_docs(
        branch, "--cached"
    ):
        return ""
    return f"коммит в защищённую ветку '{branch}' запрещён"


def move_refusal(base_branch: str, updates: str) -> str:
    """Причина запретить перемещение веток по строкам `<old> <new> <ref>`; "" — разрешено."""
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
            return NO_ANSWER
        if own.strip() and not _new_grill_docs(branch, current, new):
            return f"защищённая ветка '{branch}' получает коммит {own[:12]}, которого нет на remote"
    return ""


def push_refusal(base_branch: str, updates: str) -> str:
    """Причина запретить push по строкам `<ref> <sha> <remote ref> <remote sha>`; "" — разрешён."""
    for line in updates.splitlines():
        # The local ref is written as the user typed it and may hold spaces (`x@{1 day ago}`).
        fields = line.rsplit(" ", 3)
        if len(fields) != 4:
            return f"строку push '{line}' нельзя разобрать"
        _, local, remote_ref, remote = fields
        branch = remote_ref[len(HEADS) :]
        if not remote_ref.startswith(HEADS) or not direct_commits.is_protected(
            branch, base_branch
        ):
            continue
        creates = set(remote) == {"0"} and set(local) != {"0"}
        if not (creates and direct_commits.push_may_create(branch)):
            return f"push в защищённую ветку '{branch}' запрещён"
    return ""


def refusal(name: str, args: list[str], updates: str) -> str:
    """Причина, по которой hook `name` запрещает действие; "" — оно разрешено."""
    moves = name == "reference-transaction" and args[:1] == ["prepared"]
    if not moves and name not in ("pre-commit", "pre-merge-commit", "pre-push"):
        return ""
    project = guarded_project()
    if project is None:
        return ""
    base_branch = direct_commits.project_base_branch(project)
    if moves:
        # A broken project.json must not stop the way back from a merge: `merge --abort`.
        return move_refusal(base_branch or "", updates)
    if base_branch is None:
        return direct_commits.NO_BASE_BRANCH
    if name == "pre-push":
        return push_refusal(base_branch, updates)
    return commit_refusal(base_branch)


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
    if code or not path.is_file() or path.resolve().parent == HERE:
        return None
    return path.resolve() if os.access(path, os.X_OK) else None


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
    reason = refusal(name, args, (data or b"").decode("utf-8", "replace"))
    if reason:
        print(
            f"Zero Direct Commits: {reason} — {direct_commits.ISSUE_BRANCH}",
            file=sys.stderr,
        )
        return 1
    return run_project_hook(name, args, data)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
