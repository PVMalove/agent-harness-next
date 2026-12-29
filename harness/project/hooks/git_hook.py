#!/usr/bin/env python3
"""Git-hooks сессии агента: Zero Direct Commits исполняет сам Git, а не разбор команды.

`settings.local.json` передаёт командам агента `core.hooksPath=.claude/hooks` через переменные
`GIT_CONFIG_*`, поэтому Git запускает файлы `pre-commit`, `pre-push` и остальные из этого каталога, а
они — `git_hook.py <имя hook> <аргументы>`. Путь относительный: в репозитории без `.claude/hooks`
(временном, чужом) эти hooks не работают. Команды человека вне сессии переменных не получают.

- `pre-commit` и `pre-merge-commit` отказывают в коммите в защищённую ветку (`master`, `main`,
  `base_branch`, `integration/*`, `release/*`). Исключение — документы прожарки в `integration/*`,
  которой ещё нет на `origin` (/publish-epic).
- `pre-push` отказывает, если push обновляет или удаляет защищённую ветку. Создать на remote
  отсутствующую `integration/*` или `release/X.Y` можно.

После проверки запускается hook самого проекта с тем же именем: из `core.hooksPath` его конфигурации
или из `.git/hooks`. Код возврата 0 — действие разрешено, 1 — отказ, иначе — код hook проекта.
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
STDIN_HOOKS = frozenset({"pre-push", "post-rewrite"})
HEADS = "refs/heads/"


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


def commit_refusal(base_branch: str) -> str:
    """Причина запретить коммит в текущую ветку; "" — разрешён, в том числе на detached HEAD."""
    branch = _git("symbolic-ref", "--quiet", "--short", "HEAD")[1].strip()
    if not direct_commits.is_protected(branch, base_branch):
        return ""
    if branch.startswith("integration/"):
        staged = _git("diff", "--cached", "--name-only", "--no-renames", "-z")[1]
        paths = [path for path in staged.split("\0") if path]
        if paths and all(map(direct_commits.is_grill_doc, paths)):
            code, _ = _git("ls-remote", "--exit-code", "origin", HEADS + branch)
            if code == 2:
                return ""
    return f"коммит в защищённую ветку '{branch}' запрещён"


def push_refusal(base_branch: str, updates: str) -> str:
    """Причина запретить push по строкам `<ref> <sha> <remote ref> <remote sha>`; "" — разрешён."""
    for line in updates.splitlines():
        fields = line.split()
        if len(fields) != 4 or not fields[2].startswith(HEADS):
            continue
        branch = fields[2][len(HEADS) :]
        if not direct_commits.is_protected(branch, base_branch):
            continue
        creates = set(fields[3]) == {"0"} and set(fields[1]) != {"0"}
        if not (creates and direct_commits.push_may_create(branch)):
            return f"push в защищённую ветку '{branch}' запрещён"
    return ""


def project_hook(name: str) -> Path | None:
    """Hook проекта с этим именем, который Git запустил бы без `core.hooksPath` сессии."""
    env = dict(os.environ)
    count = env.get("GIT_CONFIG_COUNT", "")
    for index in range(int(count) if count.isdigit() else 0):
        if env.get(f"GIT_CONFIG_KEY_{index}", "").lower() == "core.hookspath":
            # The value of the project comes from its config files; the other settings stay.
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
    base_branch = direct_commits.project_base_branch(PROJECT)
    reason = ""
    if name in ("pre-commit", "pre-merge-commit"):
        reason = commit_refusal(base_branch)
    elif name == "pre-push":
        reason = push_refusal(base_branch, (data or b"").decode("utf-8", "replace"))
    if reason:
        print(
            f"Zero Direct Commits: {reason} — {direct_commits.ISSUE_BRANCH}",
            file=sys.stderr,
        )
        return 1
    return run_project_hook(name, args, data)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
