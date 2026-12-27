"""`harness worktree-skills` gives a user worktree the `interactive` skill profile (ADR 0044 §2)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness import skill_profiles, worktree_skills

REPO_ROOT = Path(__file__).resolve().parents[2]
TRACKED = ".claude/skills"
IGNORED = ".agents/skills"
# Windows returns an absolute link target with this prefix.
WINDOWS_PREFIX = "\\\\?\\"


def git(repo: Path, *args: str) -> str:
    """Выполнить команду git в указанном репозитории и вернуть stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.strip()


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    """Запустить `harness worktree-skills` отдельным процессом и вернуть код и JSON-ответ."""
    result = subprocess.run(
        [sys.executable, "-m", "harness.bin.harness", "worktree-skills", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    return result.returncode, json.loads(result.stdout)


def _skill(repo: Path, name: str) -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Skill {name}.\n---\nBody.\n", encoding="utf-8"
    )


def _config(repo: Path, data: object) -> None:
    (repo / skill_profiles.CONFIG_REL).write_text(json.dumps(data), encoding="utf-8")


def _links(worktree: Path) -> dict[str, str | None]:
    return {
        relative: os.readlink(worktree / relative).removeprefix(WINDOWS_PREFIX)
        if (worktree / relative).is_symlink()
        else None
        for relative in (TRACKED, IGNORED)
    }


@pytest.fixture
def main(tmp_path: Path) -> Path:
    """Main checkout: `.claude/skills` is a tracked link, `.agents/` is ignored and absent."""
    repo = tmp_path / "main"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / ".gitignore").write_text("/.harness/\n/.agents/\n", encoding="utf-8")
    (repo / ".claude").mkdir()
    os.symlink("../.harness/skills", repo / TRACKED, target_is_directory=True)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: initial fixture")
    _skill(repo, "alpha")
    _skill(repo, "beta")
    _config(repo, {"profiles": {"core": {"skills": ["alpha"]}}, "interactive": "core"})
    skill_profiles.build(repo, orchestration_enabled=False)
    return repo


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "user-worktree"
    git(main, "worktree", "add", "-b", "feature/demo", str(path), "main")
    return path


def test_apply_points_links_at_the_main_profile_hides_them_from_git_and_is_idempotent(
    main: Path, worktree: Path
) -> None:
    code, answer = run_cli(str(main), str(worktree))

    assert (code, answer["status"], answer["profile"]) == (0, "applied", "core")
    profile = str(main.resolve() / skill_profiles.PROFILES_REL / "core")
    assert _links(worktree) == {TRACKED: profile, IGNORED: profile}
    assert sorted(path.name for path in (worktree / TRACKED).iterdir()) == [
        "REGISTRY.md",
        "alpha",
    ]
    assert git(worktree, "ls-files", "-v", "--", TRACKED) == f"S {TRACKED}"
    assert git(worktree, "status", "--porcelain") == ""

    links = _links(worktree)
    assert run_cli(str(main), str(worktree)) == (0, {**answer, "status": "unchanged"})
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v", "--", TRACKED) == f"S {TRACKED}"


def windows_readlink(monkeypatch: pytest.MonkeyPatch) -> None:
    """Emulate Windows: `os.readlink` returns an absolute target with the `\\\\?\\` prefix."""
    real = os.readlink

    def readlink(path: str | os.PathLike[str]) -> str:
        target = real(path)
        if target.startswith(WINDOWS_PREFIX) or not os.path.isabs(target):
            return target  # a real Windows target already carries the prefix
        return WINDOWS_PREFIX + target

    monkeypatch.setattr(os, "readlink", readlink)


def test_a_repeat_on_windows_sees_its_own_links_and_rewrites_nothing(
    main: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows_readlink(monkeypatch)
    assert worktree_skills.apply_worktree_skills(main, worktree)["status"] == "applied"
    inodes = {
        relative: (worktree / relative).lstat().st_ino
        for relative in (TRACKED, IGNORED)
    }

    assert (
        worktree_skills.apply_worktree_skills(main, worktree)["status"] == "unchanged"
    )

    assert {
        relative: (worktree / relative).lstat().st_ino
        for relative in (TRACKED, IGNORED)
    } == inodes


def test_clear_restores_the_link_targets_and_index_flags_from_before(
    main: Path, worktree: Path
) -> None:
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")
    assert run_cli(str(main), str(worktree))[0] == 0

    code, answer = run_cli(str(main), str(worktree), "--clear")

    assert (code, answer["status"]) == (0, "cleared")
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags
    assert git(worktree, "status", "--porcelain") == ""
    assert run_cli(str(main), str(worktree), "--clear")[1]["status"] == "not_applied"


def test_unregistered_worktree_is_refused_without_changes(
    main: Path, tmp_path: Path
) -> None:
    stranger = tmp_path / "stranger"
    (stranger / ".claude").mkdir(parents=True)
    os.symlink("../.harness/skills", stranger / TRACKED, target_is_directory=True)

    code, answer = run_cli(str(main), str(stranger))

    assert (code, answer["status"]) == (1, "refused")
    assert "git worktree list" in str(answer["reason"])
    assert os.readlink(stranger / TRACKED) == "../.harness/skills"
    assert not (stranger / IGNORED).is_symlink()


def test_without_interactive_reports_and_leaves_links_unchanged(
    main: Path, worktree: Path
) -> None:
    _config(main, {"profiles": {"core": {"skills": ["alpha"]}}})
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")

    code, answer = run_cli(str(main), str(worktree))

    assert (code, answer["status"]) == (0, "skipped")
    assert "interactive" in str(answer["reason"])
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags


def test_untracked_link_git_does_not_ignore_is_refused_before_any_write(
    main: Path, worktree: Path
) -> None:
    (worktree / ".gitignore").write_text("/.harness/\n", encoding="utf-8")
    git(worktree, "commit", "-am", "test: stop ignoring .agents")
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")

    code, answer = run_cli(str(main), str(worktree))

    assert (code, answer["status"]) == (1, "refused")
    assert IGNORED in str(answer["reason"])
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags


def test_clear_keeps_a_skip_worktree_flag_that_was_set_before_the_command(
    main: Path, worktree: Path
) -> None:
    git(worktree, "update-index", "--skip-worktree", "--", TRACKED)
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")
    assert run_cli(str(main), str(worktree))[0] == 0

    assert run_cli(str(main), str(worktree), "--clear")[1]["status"] == "cleared"

    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags
    assert git(worktree, "ls-files", "-v", "--", TRACKED) == f"S {TRACKED}"


def test_missing_profile_directory_is_refused_with_the_rebuild_remedy(
    main: Path, worktree: Path
) -> None:
    shutil.rmtree(main / skill_profiles.PROFILES_REL / "core")
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")

    code, answer = run_cli(str(main), str(worktree))

    assert (code, answer["status"]) == (1, "refused")
    assert f"harness health --fix {main.resolve()}" in str(answer["remedy"])
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags


def test_discovery_path_taken_by_a_directory_is_refused_before_any_write(
    main: Path, worktree: Path
) -> None:
    (worktree / IGNORED).mkdir(parents=True)
    links, flags = _links(worktree), git(worktree, "ls-files", "-v")

    code, answer = run_cli(str(main), str(worktree))

    assert (code, answer["status"]) == (1, "refused")
    assert str(Path(IGNORED)) in str(answer["reason"])
    assert _links(worktree) == links
    assert git(worktree, "ls-files", "-v") == flags
    assert run_cli(str(main), str(worktree), "--clear")[1]["status"] == "not_applied"


def test_corrupt_saved_state_is_refused_with_a_remedy_that_lifts_skip_worktree(
    main: Path, worktree: Path
) -> None:
    assert run_cli(str(main), str(worktree))[0] == 0
    git_dir = Path(git(worktree, "rev-parse", "--absolute-git-dir"))
    (git_dir / worktree_skills.STATE_NAME).write_text("{", encoding="utf-8")

    code, answer = run_cli(str(main), str(worktree), "--clear")

    assert (code, answer["status"]) == (1, "refused")
    remedy = str(answer["remedy"])
    assert remedy.index("git update-index --no-skip-worktree") < remedy.index(
        "git restore"
    )
