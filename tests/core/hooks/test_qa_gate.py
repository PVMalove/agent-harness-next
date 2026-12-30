"""Свидетельство QA: PR/MR открывают отметка skill-а qa-gate или QA, который координатор принял
ровно для HEAD чистого checkout."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from harness.console.backend.infrastructure.batch_git import QA_PASS_JOURNAL

from .support import git, judge, make_project, rule_module

ROOT = Path(__file__).resolve().parents[3]
HOOKS = ROOT / "harness/project/hooks"
SKILLS = ROOT / "skills/first-party/engineering"
BASH = shutil.which("bash") or "bash"
BRANCH = "feature/issue-7-demo"
QA = "make verify"
MARKER = ".claude/.qa-gate/passed"
CREATE = f"gh pr create --head {BRANCH}"
# Стоит на месте CLI координатора: повторяет заданный ответ `qa evidence` и записывает аргументы.
STUB = """\
import json, sys, time
from pathlib import Path

here = Path(__file__).parent
(here / "argv.json").write_text(json.dumps(sys.argv[1:]))
answer = json.loads((here / "answer.json").read_text())
time.sleep(answer.get("sleep", 0))
print(json.dumps(answer["evidence"]))
sys.exit(answer["code"])
"""


class Project(NamedTuple):
    """Основной checkout с координатором и worktree задачи, в котором harness не установлен."""

    main: Path
    linked: Path

    @property
    def head(self) -> str:
        return git(self.linked, "rev-parse", "HEAD")

    def configure(self, *commands: str) -> None:
        """Команды `qa_gate_commands` проекта; без них ключа нет."""
        document = {"qa_gate_commands": list(commands)} if commands else {}
        path = self.main / ".harness/project.json"
        path.write_text(json.dumps(document), encoding="utf-8")

    def answer(self, code: int = 0, sleep: int = 0, **evidence: object) -> None:
        """Что ответит координатор."""
        document = {"code": code, "sleep": sleep, "evidence": evidence}
        path = self.main / ".harness/orchestration/answer.json"
        path.write_text(json.dumps(document), encoding="utf-8")

    def accepted(
        self, *checks: tuple[str, str], candidate: str = "", outcome: str = "completed"
    ) -> None:
        """Координатор отвечает отчётом QA: пары (команда, результат)."""
        run = [{"command": c, "result": r} for c, r in checks or ((QA, "pass"),)]
        report = {"outcome": outcome, "checks_run": run}
        self.answer(candidate_commit=candidate or self.head, qa_report=report)

    def without_coordinator(self) -> None:
        (self.main / ".harness/orchestration/coordinator.py").unlink()

    def opens(self, command: str = CREATE) -> bool:
        """Откроется ли PR: из worktree у Codex и из основного checkout у Claude Code."""
        found = set()
        for runtime, where in (("codex", self.linked), ("claude", self.main)):
            outcome = judge(runtime, command, where)
            assert outcome is not None
            decision, reason = outcome.of("require-qa-gate")
            assert reason == ("ok" if decision == "allow" else "qa-gate-missing")
            found.add(decision)
        [decision] = found
        return decision == "allow"

    def mark(self, command: str = QA) -> None:
        """Claude Code сообщает hook-у, что команда прошла."""
        outcome = judge("claude", command, self.linked, "PostToolUse")
        assert outcome is not None and not outcome.stopped

    def record(self) -> int:
        """Skill qa-gate записывает проход текущего checkout."""
        return subprocess.run(
            [sys.executable, str(HOOKS / "qa_gate_state.py"), "record"],
            cwd=self.linked,
            capture_output=True,
            check=False,
        ).returncode


@pytest.fixture
def project(tmp_path: Path) -> Project:
    files = {".gitignore": ".harness/\n.claude/\n", "a.txt": "a\n"}
    main = make_project(tmp_path / "main", files)
    (main / ".harness/orchestration").mkdir(parents=True)
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", BRANCH, str(linked))
    (linked / "b.txt").write_text("b\n", encoding="utf-8")
    git(linked, "add", ".")
    git(linked, "commit", "-q", "-m", "work")
    found = Project(main, linked)
    found.configure(QA)
    coordinator = main / ".harness/orchestration/coordinator.py"
    coordinator.write_text(STUB, encoding="utf-8")
    found.accepted()
    return found


def test_accepted_qa_of_the_same_sha_opens_the_pr(project: Project) -> None:
    create = (
        "GITLAB_HOST=gitlab.example.invalid glab api projects/7/merge_requests -X POST "
        f"-f source_branch={BRANCH} -f target_branch=main -F description=@body.md"
    )
    for command in (CREATE, create):
        assert project.opens(command)
        path = project.main / ".harness/orchestration/argv.json"
        argv: list[str] = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        assert argv[argv.index("--ticket") + 1] == "#7"
        assert argv[argv.index("--branch") + 1] == BRANCH
        assert argv[argv.index("--candidate-commit") + 1] == project.head


LINT = "make lint"
EVIDENCE: dict[str, tuple[Callable[[Project], object], bool]] = {
    "passed": (lambda p: p.accepted((QA, "passed")), True),
    "other-sha": (lambda p: p.accepted(candidate="0" * 40), False),
    "failed": (lambda p: p.accepted(outcome="failed"), False),
    "blocked": (lambda p: p.accepted(outcome="blocked"), False),
    "failed-check": (lambda p: p.accepted((QA, "fail")), False),
    "other-command": (lambda p: p.accepted((LINT, "pass")), False),
    # Не принятый QA и чужой хэш отчёта: CLI отказывает.
    "refusal": (lambda p: p.answer(code=1), False),
    "empty-answer": (lambda p: p.answer(), False),
    "no-coordinator": (lambda p: p.without_coordinator(), False),
    "no-commands": (lambda p: p.configure(), False),
    "one-of-two": (lambda p: p.configure(LINT, QA), False),
    "dirty-tree": (lambda p: (p.linked / "b.txt").write_text("changed\n"), False),
}


@pytest.mark.parametrize("case", EVIDENCE)
def test_only_green_qa_of_this_very_state_opens_the_pr(
    project: Project, case: str
) -> None:
    change, opens = EVIDENCE[case]
    change(project)
    assert project.opens() is opens


def test_every_qa_command_needs_a_passed_check(project: Project) -> None:
    project.configure(LINT, QA)
    project.accepted((LINT, "pass"), (QA, "pass"))
    assert project.opens()


def test_the_branch_of_the_pr_needs_its_own_checkout(project: Project) -> None:
    for command in (
        "gh pr create --head feature/issue-8-other",
        f"{CREATE} && gh pr create --head feature/issue-8-other",
    ):
        outcome = judge("codex", command, project.linked)
        assert outcome is not None
        assert outcome.of("require-qa-gate")[0] == "block"
    # Ветка без номера issue: координатору не о чем отчитаться.
    git(project.linked, "branch", "-m", "scratch")
    assert not project.opens("gh pr create --head scratch")


def test_a_coordinator_that_does_not_answer_opens_nothing(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.answer(sleep=600)
    monkeypatch.setattr(rule_module("qa_gate_state"), "EVIDENCE_TIMEOUT_SECONDS", 0.5)
    outcome = judge("codex", CREATE, project.linked)
    assert outcome is not None and outcome.stopped


def test_the_mark_of_the_last_qa_command_opens_the_pr_until_the_next_change(
    project: Project,
) -> None:
    project.without_coordinator()
    project.configure(LINT, QA)

    for command in (LINT, f"{QA} || true"):
        project.mark(command)
        assert not project.opens()
    project.mark()
    assert project.opens()

    (project.linked / "b.txt").write_text("changed\n", encoding="utf-8")
    assert not project.opens()
    assert project.record() == 0
    assert project.opens()


COMPOUND = "cd backend && make test"
RUNS: list[tuple[str, str, bool]] = [
    (QA, QA, True),
    (f"{QA} 2>&1", QA, True),
    (f"cd sub && {QA}", QA, True),
    (f"{QA} && echo done", QA, True),
    (f"python3 t.py -- bash -lc '{QA}'", QA, True),
    (f'python3 t.py -- bash -lc "{QA}"', QA, True),
    (f"t.py -- powershell -NoProfile -NonInteractive -Command '{QA}'", QA, True),
    (f"python t.py -- pwsh -command '{QA}'", QA, True),
    (COMPOUND, COMPOUND, True),
    (f"python3 t.py -- bash -lc '{COMPOUND}'", COMPOUND, True),
    # Команда уже или шире: она лишь содержит текст QA-команды.
    (f"{QA} test_greeting", QA, False),
    (f"python3 t.py -- bash -lc '{QA} test_greeting'", QA, False),
    (f"echo '{QA}'", QA, False),
    ("make test", COMPOUND, False),
    ("cd backend; make test", COMPOUND, False),
    # Код возврата вызова больше не говорит о QA-команде.
    (f"{QA} || true", QA, False),
    (f"{QA}; true", QA, False),
    (f"{QA} | tail -n 5", QA, False),
    (f"{QA} &", QA, False),
    (f"true || {QA}", QA, False),
    (f"python3 t.py -- bash -lc '{QA}' || true", QA, False),
    # Строку команды выполняет только оболочка.
    (f"mytool -c '{QA}'", QA, False),
    # Вне подмножества строгого лексера не считается ничего.
    (f"FOO=1 {QA}", QA, False),
    ('python3 t.py -- bash -lc "$(jq -r .x f)"', QA, False),
]


def test_only_a_run_of_the_whole_qa_command_counts() -> None:
    runs = rule_module("qa_gate_state").runs_qa_command
    for command, qa_command, counts in RUNS:
        assert runs(command, qa_command) is counts, command


# --- запись отметки skill-ом ---------------------------------------------------------------------


@pytest.mark.parametrize("skill", ["qa-gate", "to-pull-requests"])
def test_the_command_of_the_skill_records_the_mark(
    project: Project, skill: str
) -> None:
    project.without_coordinator()
    ignored = shutil.ignore_patterns("__pycache__")
    shutil.copytree(HOOKS, project.main / ".claude/hooks", ignore=ignored)
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    [command] = re.findall(r"`(bash [^`]*record-qa-gate-pass\.sh[^`]*)`", text)
    assert not project.opens()

    done = subprocess.run([BASH, "-c", command], cwd=project.linked, check=False)

    assert done.returncode == 0
    assert project.opens()


def _path_with(directory: Path, *programs: str) -> str:
    """PATH, в котором есть только эти программы."""
    directory.mkdir()
    for name in programs:
        target = sys.executable if name == "python3" else shutil.which(name)
        assert target, f"hook-у нужна программа {name}"
        (directory / name).symlink_to(target)
    return str(directory)


@pytest.mark.fmea
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="symlinking a venv python.exe without pyvenv.cfg fails on Windows (exit 106)",
)
def test_record_hook_writes_the_marker_when_path_offers_only_python3(
    project: Project, tmp_path: Path
) -> None:
    def record(path: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(HOOKS / "record-qa-gate-pass.sh")],
            cwd=project.linked,
            env={**os.environ, "PATH": path},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    refused = record(_path_with(tmp_path / "empty", "git", "dirname"))
    assert refused.returncode == 2
    assert "Python 3.9+ не найден" in refused.stderr
    assert not (project.linked / MARKER).exists()

    done = record(_path_with(tmp_path / "bin", "git", "dirname", "python3"))
    assert done.returncode == 0, done.stderr
    marker = (project.linked / MARKER).read_text(encoding="utf-8")
    assert marker.startswith(project.head)


# --- журнал проходов: по нему Console находит commit, чьи тесты прошли до него -------------------


def _entries(project: Project) -> list[dict[str, object]]:
    text = (project.main / QA_PASS_JOURNAL).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_a_pass_names_the_tree_of_the_commit_made_after_it(project: Project) -> None:
    (project.main / ".harness/.sandboxes").mkdir()
    (project.linked / "b.txt").write_text("b2\n", encoding="utf-8")
    (project.linked / "c.txt").write_text("new\n", encoding="utf-8")
    index = git(project.linked, "ls-files", "--stage")

    assert project.record() == 0
    project.mark()

    # Hook читает работу и не трогает индекс checkout-а.
    assert git(project.linked, "ls-files", "--stage") == index
    git(project.linked, "add", "-A")
    git(project.linked, "commit", "-q", "-m", "after the pass")
    tree = git(project.linked, "rev-parse", "HEAD^{tree}")
    parent = git(project.linked, "rev-parse", "HEAD~1")
    entries = _entries(project)
    assert [entry["mode"] for entry in entries] == ["record", "mark"]
    for entry in entries:
        # Только идентификаторы и время: без команд, путей и сообщений.
        assert set(entry) == {"at", "mode", "head", "tree"}
        assert (entry["head"], entry["tree"]) == (parent, tree)


def test_the_journal_is_bounded_and_never_fails_the_pass(project: Project) -> None:
    journal = project.main / QA_PASS_JOURNAL
    # Без каталога песочниц harness журнала нет, а отметка есть.
    assert project.record() == 0
    assert not journal.exists() and (project.linked / MARKER).is_file()

    journal.parent.mkdir(parents=True)
    journal.write_text("x" * (64 * 1024) + "\n", encoding="utf-8")
    assert project.record() == 0
    assert len(_entries(project)) == 1
    rotated = journal.with_name(f"{journal.name}.1")
    assert rotated.read_text(encoding="utf-8").startswith("x")

    journal.unlink()
    journal.mkdir()
    (project.linked / MARKER).unlink()
    assert project.record() == 0
    assert (project.linked / MARKER).is_file()
