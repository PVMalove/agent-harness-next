"""Отказ называет режим отказа из каталога FMEA, и его сценарий восстановления проходит (ADR 0041)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.hooks import HOOK_FAILURE_MODES

from .support import (
    FILES,
    ISSUE,
    MAIN,
    Action,
    Call,
    Worktree,
    Write,
    git,
    judge,
    make_project,
    rule_module,
)

COMMIT = "git commit -m x"
CREATE = "gh pr create --title x"
PUBLISH = "gh issue comment 1 --body-file body.md"
SIGNED = 'git commit -m "feat: x" -m "Co-Authored-By: Claude <noreply@example.invalid>"'
SUMMARY = ".harness/skills/qa-gate/scripts/test_summary.py"


class Case(NamedTuple):
    """Запрещённое действие и повтор, который называет сценарий восстановления."""

    rule: str
    refused: Action
    retried: Action
    # Что сделано между ними.
    recover: Callable[[Path], object] = Path.exists
    branch: str = ISSUE


def _record_qa(root: Path) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(root)
        assert rule_module("qa_gate_state").main(["record"]) == 0


def _write_body(root: Path) -> None:
    (root / "body.md").write_text("Отчёт о выполнении.\n", encoding="utf-8")


def _switch(root: Path) -> None:
    git(root, "switch", "-q", "-c", ISSUE)


CASES = {
    "branch-name": Case(
        "check-branch-name",
        "git checkout -b badname",
        "git checkout -b feature/issue-1-fix",
    ),
    "worktree-branch-name": Case(
        "check-worktree-branch-name",
        Worktree("badname"),
        Worktree("feature/issue-1-fix"),
    ),
    "scratch-location": Case(
        "block-scratch-outside-docs-tasks",
        Write("../outside-scratch.md"),
        Write("docs/tasks/note.md"),
    ),
    "qa-gate-missing": Case("require-qa-gate", CREATE, CREATE, _record_qa),
    "unbounded-check": Case(
        "require-bounded-check",
        "python -m pytest",
        f"python {SUMMARY} -- python -m pytest",
    ),
    "public-attribution": Case(
        "block-public-attribution", SIGNED, 'git commit -m "feat: x"'
    ),
    "direct-commit": Case("block-direct-master", COMMIT, COMMIT, _switch, MAIN),
    "pr-body-location": Case(
        "block-scratch-outside-docs-tasks",
        Write("docs/tasks/issue-comment-1-fix.md"),
        Write(".harness/.sandboxes/pr_body/issue-comment-1-fix.md"),
    ),
    "public-metadata-file-unreadable": Case(
        "block-public-attribution", PUBLISH, PUBLISH, _write_body
    ),
    "direct-commit-unresolved": Case(
        "block-direct-master",
        Call("claude", "Bash", {"command": COMMIT, "workdir": 7}),
        COMMIT,
    ),
    "branch-force-delete": Case(
        "block-dangerous-git",
        "git branch -D feature/issue-1-fix",
        "harness branch-delete . feature/issue-1-fix",
    ),
    "hook-check-crashed": Case("require-bounded-check", "ls", "ls"),
}


@pytest.mark.fmea
@pytest.mark.parametrize("reason", HOOK_FAILURE_MODES)
def test_a_refusal_names_the_recovery_that_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    case = CASES[reason]
    root = make_project(tmp_path / "project", {**FILES, ".gitignore": ".claude/\n"})
    if case.branch != MAIN:
        git(root, "switch", "-q", "-c", case.branch)
    if reason == "hook-check-crashed":
        # Сбой проверки не должен выглядеть как запуск без ограничений (#1710).
        monkeypatch.setattr(rule_module("bounded_check"), "unbounded_run", None)

    refused = judge("claude", case.refused, root)

    entry = find_entry(HOOK_FAILURE_MODES[reason])
    assert refused is not None and entry is not None
    assert refused.of(case.rule) == ("block", reason) and refused.stopped
    verdict = refused.verdicts[case.rule]
    assert (verdict.fmea, verdict.recovery) == (str(entry.id), entry.recovery)
    assert f"remedy: {entry.recovery}" in refused.answer.stderr.decode("utf-8")

    monkeypatch.undo()
    case.recover(root)
    retried = judge("claude", case.retried, root)
    assert retried is not None and not retried.stopped
    assert retried.of(case.rule) == ("allow", "ok")
