"""FMEA recovery of the analysed hook blocks: block, apply the recovery, retry (ADR 0041, #1036).

Every test runs the installed hook through its verdict envelope, as the runtime does, in a project
copy without a tracker resolver, so ``tracker-issue.py`` skips the issue lookup.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration.hook_policy import parse_hook_response

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="the hooks are bash scripts")


def _git(project: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """An installed project: every hook, project.json and a Git checkout on `master`."""
    root = tmp_path / "project"
    (root / ".harness").mkdir(parents=True)
    (root / "docs" / "tasks").mkdir(parents=True)
    shutil.copytree(
        HOOKS, root / ".claude" / "hooks", ignore=shutil.ignore_patterns("__pycache__")
    )
    (root / ".harness" / "project.json").write_text(
        json.dumps(
            {
                "base_branch": "master",
                "branch_pattern": "^feature/issue-[0-9]+-.+",
                "qa_gate_commands": ["true"],
            }
        ),
        encoding="utf-8",
    )
    (root / ".gitignore").write_text(".claude/\n.harness/\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "master")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _env(project: Path) -> dict[str, str]:
    """The hook environment; the test interpreter's directory supplies the bare `python` hooks exec."""
    path = os.pathsep.join(
        filter(None, (str(Path(sys.executable).parent), os.environ.get("PATH")))
    )
    return {**os.environ, "CLAUDE_PROJECT_DIR": str(project), "PATH": path}


def _hook(
    project: Path, hook_id: str, payload: Mapping[str, object]
) -> tuple[int, dict[str, object]]:
    done = subprocess.run(
        [str(BASH), str(project / ".claude" / "hooks" / f"{hook_id}.sh")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_env(project),
        cwd=project,
        check=False,
        timeout=60,
    )
    return done.returncode, parse_hook_response(done.stderr)


def _assert_blocked(
    result: tuple[int, dict[str, object]], reason: str, fmea: FmeaId
) -> None:
    code, verdict = result
    entry = find_entry(fmea)
    assert entry is not None
    assert (code, verdict["decision"], verdict["reason_code"]) == (2, "block", reason)
    assert verdict["fmea"] == str(fmea)
    assert verdict["remedy"] == entry.recovery


def _assert_allowed(result: tuple[int, dict[str, object]]) -> None:
    code, verdict = result
    assert (code, verdict["decision"], verdict["fmea"]) == (0, "allow", None)


def _command(text: str, project: Path) -> dict[str, object]:
    return {"cwd": str(project), "tool_input": {"command": text}}


@pytest.mark.fmea
def test_branch_name_recovers_with_a_pattern_branch(project: Path) -> None:
    blocked = _hook(
        project, "check-branch-name", _command("git checkout -b badname", project)
    )
    _assert_blocked(blocked, "branch-name", FmeaId.HOOK_BRANCH_NAME)

    retry = _command("git checkout -b feature/issue-1-fix", project)
    _assert_allowed(_hook(project, "check-branch-name", retry))


@pytest.mark.fmea
def test_worktree_branch_name_recovers_with_a_pattern_name(project: Path) -> None:
    blocked = _hook(
        project, "check-worktree-branch-name", {"tool_input": {"name": "badname"}}
    )
    _assert_blocked(blocked, "worktree-branch-name", FmeaId.HOOK_WORKTREE_BRANCH_NAME)

    retry = {"tool_input": {"name": "feature/issue-1-fix"}}
    _assert_allowed(_hook(project, "check-worktree-branch-name", retry))


@pytest.mark.fmea
def test_scratch_location_recovers_inside_docs_tasks(project: Path) -> None:
    outside = {"tool_input": {"file_path": str(project.parent / "outside-scratch.md")}}
    blocked = _hook(project, "block-scratch-outside-docs-tasks", outside)
    _assert_blocked(blocked, "scratch-location", FmeaId.HOOK_SCRATCH_LOCATION)

    inside = {"tool_input": {"file_path": str(project / "docs" / "tasks" / "note.md")}}
    _assert_allowed(_hook(project, "block-scratch-outside-docs-tasks", inside))


@pytest.mark.fmea
def test_qa_gate_missing_recovers_after_the_qa_gate_records_the_checkout(
    project: Path,
) -> None:
    create = _command("gh pr create --title x", project)
    blocked = _hook(project, "require-qa-gate", create)
    _assert_blocked(blocked, "qa-gate-missing", FmeaId.HOOK_QA_GATE_MISSING)

    subprocess.run(
        [
            sys.executable,
            str(project / ".claude" / "hooks" / "qa-gate-state.py"),
            "record",
        ],
        env=_env(project),
        cwd=project,
        check=True,
        capture_output=True,
        timeout=60,
    )
    _assert_allowed(_hook(project, "require-qa-gate", create))


@pytest.mark.fmea
def test_unbounded_check_recovers_through_the_bounded_wrapper(project: Path) -> None:
    blocked = _hook(
        project, "require-bounded-check", _command("python -m pytest", project)
    )
    _assert_blocked(blocked, "unbounded-check", FmeaId.HOOK_UNBOUNDED_CHECK)

    wrapped = (
        "python .harness/skills/qa-gate/scripts/test_summary.py -- python -m pytest"
    )
    _assert_allowed(_hook(project, "require-bounded-check", _command(wrapped, project)))


@pytest.mark.fmea
def test_public_attribution_recovers_without_the_attribution(project: Path) -> None:
    attributed = (
        'git commit -m "feat: x" -m "Co-Authored-By: Claude <noreply@anthropic.com>"'
    )
    blocked = _hook(project, "block-public-attribution", _command(attributed, project))
    _assert_blocked(blocked, "public-attribution", FmeaId.HOOK_PUBLIC_ATTRIBUTION)

    clean = _command('git commit -m "feat: x"', project)
    _assert_allowed(_hook(project, "block-public-attribution", clean))


@pytest.mark.fmea
def test_direct_commit_recovers_on_an_issue_branch(project: Path) -> None:
    commit = _command("git commit -m x", project)
    blocked = _hook(project, "block-direct-master", commit)
    _assert_blocked(blocked, "direct-commit", FmeaId.HOOK_DIRECT_COMMIT)

    _git(project, "switch", "-q", "-c", "feature/issue-1-fix")
    _assert_allowed(_hook(project, "block-direct-master", commit))


@pytest.mark.fmea
def test_pr_body_location_recovers_in_the_worktree_pr_body_folder(
    project: Path,
) -> None:
    worktree = project / ".harness" / ".sandboxes" / "worktrees" / "issue-1-fix"
    _git(project, "worktree", "add", "-q", "-b", "feature/issue-1-fix", str(worktree))

    misplaced = worktree / "docs" / "tasks" / "issue-comment-1-fix.md"
    blocked = _hook(
        project,
        "block-scratch-outside-docs-tasks",
        {"tool_input": {"file_path": str(misplaced)}},
    )
    _assert_blocked(blocked, "pr-body-location", FmeaId.HOOK_PR_BODY_LOCATION)

    placed = worktree / ".harness" / ".sandboxes" / "pr_body" / "issue-comment-1-fix.md"
    _assert_allowed(
        _hook(
            project,
            "block-scratch-outside-docs-tasks",
            {"tool_input": {"file_path": str(placed)}},
        )
    )


@pytest.mark.fmea
def test_public_metadata_file_unreadable_recovers_with_a_written_literal_file(
    project: Path,
) -> None:
    publish = _command("gh issue comment 1 --body-file body.md", project)
    blocked = _hook(project, "block-public-attribution", publish)
    _assert_blocked(
        blocked,
        "public-metadata-file-unreadable",
        FmeaId.HOOK_PUBLIC_METADATA_FILE_UNREADABLE,
    )

    (project / "body.md").write_text("Отчёт о выполнении.\n", encoding="utf-8")
    _assert_allowed(_hook(project, "block-public-attribution", publish))


@pytest.mark.fmea
def test_direct_commit_unresolved_recovers_with_a_plain_command_from_the_checkout(
    project: Path,
) -> None:
    _git(project, "switch", "-q", "-c", "feature/issue-1-fix")
    commit = {"command": "git commit -m x", "workdir": 7}
    blocked = _hook(project, "block-direct-master", {"tool_input": commit})
    _assert_blocked(
        blocked, "direct-commit-unresolved", FmeaId.HOOK_DIRECT_COMMIT_UNRESOLVED
    )

    _assert_allowed(
        _hook(project, "block-direct-master", _command("git commit -m x", project))
    )


@pytest.mark.fmea
def test_branch_force_delete_recovers_through_harness_branch_delete(
    project: Path,
) -> None:
    blocked = _hook(
        project,
        "block-dangerous-git",
        _command("git branch -D feature/issue-1-fix", project),
    )
    _assert_blocked(blocked, "branch-force-delete", FmeaId.HOOK_BRANCH_FORCE_DELETE)

    guarded = _command(f"harness branch-delete {project} feature/issue-1-fix", project)
    _assert_allowed(_hook(project, "block-dangerous-git", guarded))


def test_a_push_to_a_protected_ref_from_an_issue_branch_has_no_recovery(
    project: Path,
) -> None:
    _git(project, "switch", "-q", "-c", "feature/issue-1-fix")
    push = _command("git push origin HEAD:master", project)

    code, verdict = _hook(project, "block-direct-master", push)

    assert (code, verdict["decision"], verdict["reason_code"]) == (
        2,
        "block",
        "direct-commit",
    )
    assert verdict["fmea"] is None


@pytest.mark.fmea
def test_a_crashed_bounded_check_names_its_own_reason_and_recovers_after_a_reinstall(
    project: Path,
) -> None:
    """Issue #1710: a crash of the hook must not look like an unbounded run."""
    helper = project / ".claude" / "hooks" / "pr_commands.py"
    installed = helper.read_text(encoding="utf-8")
    helper.write_text("raise RuntimeError('damaged')\n", encoding="utf-8")

    blocked = _hook(project, "require-bounded-check", _command("ls", project))
    _assert_blocked(blocked, "hook-check-crashed", FmeaId.HOOK_CHECK_CRASHED)

    helper.write_text(installed, encoding="utf-8")
    _assert_allowed(_hook(project, "require-bounded-check", _command("ls", project)))


@pytest.mark.parametrize("hook_id", ["require-bounded-check", "block-public-attribution"])
def test_a_command_outside_the_locale_encoding_is_checked(project: Path, hook_id: str) -> None:
    """`python -I` ignores `PYTHONUTF8`, so the hook itself selects UTF-8 (issue #1710)."""
    done = subprocess.run(
        [str(BASH), str(project / ".claude" / "hooks" / f"{hook_id}.sh")],
        input=json.dumps(_command("git log --grep=Адаптер", project), ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**_env(project), "LC_ALL": "en_US.ISO-8859-1", "PYTHONIOENCODING": "ascii"},
        cwd=project,
        check=False,
        timeout=60,
    )

    assert "UnicodeDecodeError" not in done.stderr
    _assert_allowed((done.returncode, parse_hook_response(done.stderr)))


@pytest.mark.parametrize(
    ("hook_id", "text"),
    [
        ("require-bounded-check", "git status"),
        ("block-dangerous-git", "git status"),
        ("block-public-attribution", "git status"),
        ("block-public-attribution", "git commit -m fix"),
        ("block-scratch-outside-docs-tasks", "git status"),
        ("check-branch-name", "git status"),
    ],
)
def test_a_module_of_the_working_directory_does_not_shadow_the_standard_library(
    project: Path, tmp_path: Path, hook_id: str, text: str
) -> None:
    """Issue #1710: a package such as cosmic_ray holds its own ``ast``, and every command failed."""
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    for name in ("ast", "json", "re"):
        (shadow / f"{name}.py").write_text("import parso\n", encoding="utf-8")

    done = subprocess.run(
        [str(BASH), str(project / ".claude" / "hooks" / f"{hook_id}.sh")],
        input=json.dumps(
            {"tool_input": {"file_path": str(project / "docs" / "tasks" / "note.md")}}
            if hook_id == "block-scratch-outside-docs-tasks"
            else _command(text, project)
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_env(project),
        cwd=shadow,
        check=False,
        timeout=60,
    )

    assert "parso" not in done.stderr
    _assert_allowed((done.returncode, parse_hook_response(done.stderr)))
