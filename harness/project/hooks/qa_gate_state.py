#!/usr/bin/env python3
"""Сохранение свидетельств QA в том checkout, чья ветка тестируется или публикуется.

Правило `require-qa-gate` (`require`) требует свидетельство перед созданием PR/MR, учёт
`mark-qa-gate-passed` (`mark`) записывает его после последней QA-команды проекта.
`qa_gate_state.py record` записывает его из skill qa-gate (`record-qa-gate-pass.sh`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from harness.project.hooks import pr_commands
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])
    from guard_rules import Finding

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")


EVIDENCE_TIMEOUT_SECONDS = 60
# Bound of each local git call: a git that does not answer ends the hook with exit 2, not a hang.
GIT_TIMEOUT_SECONDS = 60
# The local journal of qa-gate passes in the main checkout: the console matches a commit to the
# tree its tests passed for. Append-only, ids and a timestamp only, one generation rotated to
# `.1` at the cap, written only beside an existing `.harness/.sandboxes`.
PASS_JOURNAL = Path(".harness/.sandboxes/logs/qa-gate-passes.jsonl")
PASS_JOURNAL_BYTES = 64 * 1024
MARKER = Path(".claude/.qa-gate/passed")


def git(checkout: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    """Выполнить команду Git в указанном checkout и вернуть stdout в виде байтов."""
    return subprocess.run(
        ["git", "-C", str(checkout), *args],
        input=input_bytes,
        capture_output=True,
        check=True,
        timeout=GIT_TIMEOUT_SECONDS,
    ).stdout


def worktrees(project: Path) -> list[tuple[Path, str]]:
    """Получить список всех привязанных worktree репозитория и их веток."""
    entries: list[tuple[Path, str]] = []
    path: Path | None = None
    branch = ""
    for line in git(
        project, "worktree", "list", "--porcelain"
    ).decode().splitlines() + [""]:
        if line.startswith("worktree "):
            path = Path(line[9:]).resolve()
        elif line.startswith("branch refs/heads/"):
            branch = line[len("branch refs/heads/") :]
        elif not line:
            if path is not None:
                entries.append((path, branch))
            path, branch = None, ""
    return entries


# The flag before a shell's command string: `bash -lc '<cmd>'`, `sh -c`, `powershell -Command`.
SHELL_COMMAND_FLAG = re.compile(r"-[A-Za-z]*c|-(?i:command)")
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "powershell", "pwsh"})


def wraps_qa_command(argv: list[str], qa_command: str) -> bool:
    """Получает ли оболочка из argv `qa_command` целиком строкой команды (`bash -lc '<qa>'`)."""
    for index in range(2, len(argv)):
        if argv[index] != qa_command or not SHELL_COMMAND_FLAG.fullmatch(
            argv[index - 1]
        ):
            continue
        # The shell is the nearest word before the flag that is not an option itself.
        shell = next(
            (word for word in reversed(argv[: index - 1]) if not word.startswith("-")),
            "",
        )
        if pr_commands.program(shell).lower() in SHELLS:
            return True
    return False


def runs_qa_command(command: str, qa_command: str) -> bool:
    """Выполняет ли `command` QA-команду целиком так, что успех вызова Bash означает её успех.

    QA-команда — это её simple commands подряд с теми же разделителями или одна строка команды
    оболочки (`bash -lc '<qa_command>'`, как её запускает /qa-gate). Перед ней не стоит `||`,
    после неё идут только `&&`, и она не запущена в фоне: иначе код возврата вызова не отражает
    её результат (`<qa> || true`, `<qa>; true`, `<qa> | tail`). Команда, которая лишь содержит
    текст QA-команды (`<qa_command> test_one`), и команда вне подмножества строгого лексера
    (`$(...)`, присваивание `FOO=1 <qa>`) QA-прогоном не считаются.
    """
    steps = pr_commands.strict_steps(command)
    tail = command.rstrip()
    if steps is None or (tail.endswith("&") and not tail.endswith("&&")):
        return False
    expected = pr_commands.strict_steps(qa_command) or []
    for start, (link, argv) in enumerate(steps):
        if (
            expected
            and argv == expected[0][1]
            and steps[start + 1 : start + len(expected)] == expected[1:]
        ):
            end = start + len(expected)
        elif wraps_qa_command(argv, qa_command):
            end = start + 1
        else:
            continue
        if "||" not in link and all(
            after.replace("\n", "") == "&&" for after, _ in steps[end:]
        ):
            return True
    return False


def head_of(command: str) -> str | None:
    """Ветка создаваемого PR/MR: None — ветка checkout из cwd, "" — ветку не определить."""
    if not pr_commands.CREATE_TEXT.search(command):
        return None
    heads = pr_commands.create_heads(command)
    # More than one distinct branch is ambiguous: one checkout's QA evidence cannot cover it.
    return "" if len(heads) > 1 else next(iter(heads), None)


class NoCheckout(ValueError):
    """Checkout, чья ветка тестируется или публикуется, не определить."""


def checkout_for(project: Path, command: str, start: str) -> Path:
    """Checkout проекта, чью ветку публикует команда; `start` — каталог её запуска."""
    available = worktrees(project)
    head = head_of(command)
    if head == "":
        raise NoCheckout("cannot resolve PR/MR head branch")
    if head:
        matches = [path for path, branch in available if branch == head]
        if len(matches) != 1:
            raise NoCheckout(f"branch {head!r} has no unique linked checkout")
        return matches[0]
    requested = Path(start).resolve()
    matches = [
        path for path, _ in available if path == requested or path in requested.parents
    ]
    if not matches:
        raise NoCheckout("command cwd is not a checkout of this project")
    return max(matches, key=lambda path: len(path.parts))


def state(checkout: Path) -> str:
    """Вычислить текущий хэш состояния checkout (HEAD и незакоммиченный diff)."""
    head = git(checkout, "rev-parse", "HEAD").decode().strip()
    diff = git(checkout, "diff", "HEAD")
    digest = git(checkout, "hash-object", "--stdin", input_bytes=diff).decode().strip()
    return f"{head}:{digest}"


def work_tree(checkout: Path) -> str:
    """Дерево работы checkout, как его проиндексировал бы `git add -A`.

    Дерево строится во временной копии индекса: индекс и refs checkout не меняются, в базу
    объектов попадают только blob и tree этой работы.
    """
    index = (
        checkout / git(checkout, "rev-parse", "--git-path", "index").decode().strip()
    )
    with tempfile.TemporaryDirectory() as scratch:
        temporary = Path(scratch) / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(temporary)}
        steps = [["add", "-A"], ["write-tree"]]
        if index.is_file():
            shutil.copyfile(index, temporary)
        else:
            steps.insert(0, ["read-tree", "HEAD"])
        found = b""
        for step in steps:
            found = subprocess.run(
                ["git", "-C", str(checkout), *step],
                env=env,
                capture_output=True,
                check=True,
                timeout=GIT_TIMEOUT_SECONDS,
            ).stdout
    return found.decode().strip()


def journal_pass(project: Path, checkout: Path, mode: str, head: str) -> None:
    """Дописать проход qa-gate в журнал главного checkout; сбой записи не роняет хук."""
    try:
        root = main_worktree(project)
        if not (root / PASS_JOURNAL.parent.parent).is_dir():
            return
        record = {
            "at": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "head": head,
            "tree": work_tree(checkout),
        }
        path = root / PASS_JOURNAL
        path.parent.mkdir(exist_ok=True)
        try:
            if path.stat().st_size >= PASS_JOURNAL_BYTES:
                path.replace(path.with_name(path.name + ".1"))
        except FileNotFoundError:
            pass
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # The journal has no authority over the qa-gate verdict.


def main_worktree(project: Path) -> Path:
    """Основной worktree репозитория: Git перечисляет его первым."""
    return worktrees(project)[0][0]


def qa_gate_commands(project: Path, checkout: Path) -> list[str]:
    """Команды `qa_gate_commands` проекта; пусто, если конфигурации нет."""
    # A linked worktree lacks the gitignored .harness/: use the project root config,
    # then the main worktree's when the session itself runs in a linked worktree.
    configs = [
        path / ".harness" / "project.json"
        for path in (checkout, project, main_worktree(project))
    ]
    config = next((path for path in configs if path.is_file()), None)
    if config is None:
        return []
    commands = json.loads(config.read_text(encoding="utf-8")).get(
        "qa_gate_commands", []
    )
    return cast(list[str], commands)


def coordinator_evidence(project: Path, checkout: Path) -> bool:
    """Принял ли координатор оркестрации зелёный QA ровно для HEAD чистого checkout."""
    commands = qa_gate_commands(project, checkout)
    if not commands or git(checkout, "diff", "HEAD"):
        return False
    main_checkout = main_worktree(project)
    script = main_checkout / ".harness" / "orchestration" / "coordinator.py"
    branch = dict(worktrees(project)).get(checkout, "")
    issue = re.search(r"(?:^|/)issue-(\d+)(?:-|$)", branch)
    if issue is None or not script.is_file():
        return False
    head = git(checkout, "rev-parse", "HEAD").decode().strip()
    # The CLI checks the accept decision, the pinned candidate and the report's integrity hash.
    # It takes the ledger lock, so a busy coordinator must not hang the PR hook: give up and block.
    try:
        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--repo",
                str(main_checkout),
                "qa",
                "evidence",
                "--ticket",
                f"#{issue.group(1)}",
                "--branch",
                branch,
                "--candidate-commit",
                head,
            ],
            cwd=main_checkout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=EVIDENCE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    try:
        evidence = json.loads(result.stdout)
        report = evidence["qa_report"]
        passed = {
            check["command"]
            for check in report["checks_run"]
            if check["result"] in {"pass", "passed"}
        }
        return (
            evidence["candidate_commit"] == head
            and report["outcome"] == "completed"
            and all(command in passed for command in commands)
        )
    except (ValueError, KeyError, TypeError):
        return False


def save(project: Path, checkout: Path, mode: str) -> None:
    """Записать свидетельство QA для текущего состояния checkout."""
    current = state(checkout)
    # Before the marker: the tree is the work the QA commands ran on.
    journal_pass(project, checkout, mode, current.partition(":")[0])
    marker = checkout / MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(current + "\n", encoding="utf-8")


def require(event: Event) -> Finding | None:
    """Правило hook-а: PR/MR создаётся после зелёного QA ровно этого состояния checkout."""
    command = event.field("command")
    if not pr_commands.creates_pr(command):
        return None
    project = Path(event.project).resolve()
    try:
        checkout = checkout_for(project, command, event.text("cwd"))
    except NoCheckout as exc:
        return Finding(f"qa-gate: {exc}")
    marker = checkout / MARKER
    if (
        marker.is_file()
        and marker.read_text(encoding="utf-8").strip() == state(checkout)
    ) or coordinator_evidence(project, checkout):
        return None
    return Finding(
        "qa-gate: сначала запусти skill qa-gate для checkout ветки PR/MR",
        "qa-gate-missing",
    )


def mark(event: Event) -> None:
    """Учёт: последняя QA-команда проекта прошла."""
    command = event.field("command")
    project = Path(event.project).resolve()
    try:
        checkout = checkout_for(project, command, event.text("cwd"))
    except NoCheckout:
        return
    commands = qa_gate_commands(project, checkout)
    if commands and runs_qa_command(command, commands[-1]):
        save(project, checkout, "mark")


def main(argv: list[str]) -> int:
    """`record`: skill qa-gate прошёл все команды в текущем checkout."""
    if argv != ["record"]:
        print("usage: qa_gate_state.py record", file=sys.stderr)
        return 2
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    try:
        save(project, checkout_for(project, "", os.getcwd()), "record")
    except Exception as exc:  # the skill must see that nothing was recorded
        print(f"qa-gate: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
