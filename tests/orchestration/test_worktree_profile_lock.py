"""A worker launch is refused while a worktree profile switch runs or after an interrupted one (#1165).

The checks run on a real main checkout and its linked worktree; the lock is held through
`worktree_profile_lock.hold`, as `harness worktree-profile` holds it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from harness.adapters import skill_session, worktree_profile_lock
from tests.orchestration.test_skill_session import run_adapter, skill

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def git(checkout: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(checkout), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


@pytest.fixture
def main(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / ".gitignore").write_text("/.harness/\n/.agents/\n", encoding="utf-8")
    (repo / ".claude").mkdir()
    os.symlink("../.harness/skills", repo / ".claude/skills", target_is_directory=True)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: fixture")
    return repo


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "issue-worktree"
    git(main, "worktree", "add", "-b", "feature/issue-1-demo", str(path), "main")
    return path.resolve()


@pytest.fixture
def git_dir(worktree: Path) -> Path:
    found = worktree_profile_lock.git_dir(worktree)
    assert found is not None
    return found


def test_a_settled_worktree_passes_and_the_check_creates_no_state(
    main: Path, worktree: Path, git_dir: Path
) -> None:
    before = sorted(path.name for path in git_dir.iterdir())

    skill_session.require_profile_settled(main, worktree, role_profile=True)

    assert sorted(path.name for path in git_dir.iterdir()) == before


def test_a_launch_is_refused_while_a_switch_holds_the_lock(
    main: Path, worktree: Path, git_dir: Path
) -> None:
    with worktree_profile_lock.hold(git_dir):
        with pytest.raises(skill_session.SkillSessionError, match="in progress"):
            skill_session.require_profile_settled(main, worktree, role_profile=False)

    skill_session.require_profile_settled(main, worktree, role_profile=False)


def test_a_second_switch_cannot_take_a_held_lock(git_dir: Path) -> None:
    with worktree_profile_lock.hold(git_dir):
        with pytest.raises(worktree_profile_lock.SwitchBusy):
            with worktree_profile_lock.hold(git_dir):
                pass


def test_a_launch_after_an_interrupted_switch_names_the_recovery(
    main: Path, worktree: Path, git_dir: Path
) -> None:
    worktree_profile_lock.write(
        git_dir / worktree_profile_lock.JOURNAL_NAME, {"operation": "apply", "from": None}
    )

    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.require_profile_settled(main, worktree, role_profile=False)

    assert "interrupted" in refused.value.message
    assert f"harness worktree-profile {main} {worktree} --recover" in refused.value.remedy


def test_a_role_profile_session_is_refused_over_an_applied_worktree_profile(
    main: Path, worktree: Path, git_dir: Path
) -> None:
    worktree_profile_lock.write(
        git_dir / worktree_profile_lock.MANIFEST_NAME, {"profile": "bare", "links": {}}
    )

    skill_session.require_profile_settled(main, worktree, role_profile=False)
    with pytest.raises(skill_session.SkillSessionError) as refused:
        skill_session.require_profile_settled(main, worktree, role_profile=True)

    assert f"harness worktree-profile {main} {worktree} --reset" in refused.value.remedy


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_an_adapter_dry_run_refuses_a_worktree_with_an_interrupted_switch(
    main: Path, worktree: Path, git_dir: Path, runtime: str
) -> None:
    brief: dict[str, object] = {
        "dispatch_id": "dispatch-test",
        "skill_profile": {"name": "dev", "skills": [{"name": "alpha", "sha256": skill(main, "alpha")}]},
        "skill_profile_sha256": "0" * 64,
    }
    worktree_profile_lock.write(
        git_dir / worktree_profile_lock.JOURNAL_NAME, {"operation": "apply", "from": None}
    )

    result = run_adapter(main, worktree, brief, runtime, "--dry-run")

    assert result.returncode == 1
    assert "--recover" in result.stderr
