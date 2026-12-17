"""Read-only state of a worktree resource profile for health and the installer (#1167).

A real main checkout and its `git worktree add` checkout; the profile is applied by the writer
(`harness.worktree_profiles.apply_profile`), and the reader in `harness.health.worktree_profile`
only inspects the result.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from harness import worktree_profiles
from harness.adapters import worktree_profile_lock
from harness.health import worktree_profile

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def main(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / ".gitignore").write_text("/.harness/\n/.agents/\n/.claude/*\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: initial fixture")
    _write(repo / ".harness/skills/alpha/SKILL.md", "---\nname: alpha\n---\nBody.\n")
    _write(repo / ".harness/rules/style.md", "# Style\n")
    local = {"type": "local"}
    config = {
        "version": 1,
        "default_flow": "manual",
        "resources": {
            "alpha": {"kind": "skill", "source": {**local, "path": ".harness/skills/alpha"}},
            "style": {"kind": "rule", "source": {**local, "path": ".harness/rules/style.md"}},
        },
        "profiles": {"full": {"resources": ["alpha", "style"]}},
        "flows": {
            "manual": {
                "start": "approve",
                "stages": {
                    "approve": {"kind": "gate", "gate": "human-approval", "on": {"approved": "end"}}
                },
            }
        },
    }
    _write(repo / ".harness/flows.json", json.dumps(config))
    return repo.resolve()


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "user-worktree"
    git(main, "worktree", "add", "-b", "feature/demo", str(path), "main")
    (path / ".claude").mkdir()
    os.symlink("../.harness/skills", path / ".claude/skills", target_is_directory=True)
    return path.resolve()


@pytest.fixture
def applied(main: Path, worktree: Path) -> Path:
    worktree_profiles.apply_profile(main, worktree, "full")
    return worktree


def _git_dir(worktree: Path) -> Path:
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    return git_dir


def test_main_checkout_and_worktree_without_profile_have_no_profile(
    main: Path, worktree: Path
) -> None:
    assert worktree_profile.inspect(main).state == "none"
    assert worktree_profile.inspect(worktree).state == "none"
    assert worktree_profile.owned_roots(worktree_profile.inspect(worktree)) == frozenset()


def test_a_path_outside_git_has_no_profile(tmp_path: Path) -> None:
    assert worktree_profile.inspect(tmp_path).state == "none"


def test_an_applied_profile_is_settled(main: Path, applied: Path) -> None:
    state = worktree_profile.inspect(applied)

    assert state.state == "applied"
    assert state.profile == "full"
    assert state.main == main
    assert sorted(state.links) == [
        ".agents/skills/alpha",
        ".claude/rules/style.md",
        ".claude/skills/alpha",
    ]
    assert state.damaged == ()
    assert state.foreign == ()
    assert worktree_profile.owned_roots(state) == frozenset({".claude/skills", ".agents/skills"})


def test_a_user_entry_in_a_profile_root_is_foreign(applied: Path) -> None:
    _write(applied / ".claude/rules/seed.md", "# User rule\n")

    state = worktree_profile.inspect(applied)

    assert state.state == "applied"
    assert state.foreign == (".claude/rules/seed.md",)
    assert state.damaged == ()


def test_a_removed_managed_link_is_damage(applied: Path) -> None:
    (applied / ".claude/skills/alpha").unlink()

    assert worktree_profile.inspect(applied).damaged != ()


def test_a_managed_link_replaced_by_a_file_is_damage(applied: Path) -> None:
    (applied / ".claude/rules/style.md").unlink()
    _write(applied / ".claude/rules/style.md", "# Replaced\n")

    state = worktree_profile.inspect(applied)

    assert state.damaged != ()
    assert ".claude/rules/style.md" not in state.foreign


def test_a_removed_link_source_is_damage(main: Path, applied: Path) -> None:
    (main / ".harness/rules/style.md").unlink()

    assert worktree_profile.inspect(applied).damaged != ()


def test_a_root_turned_back_into_a_link_is_damage(applied: Path) -> None:
    root = applied / ".claude/skills"
    for entry in root.iterdir():
        entry.unlink()
    root.rmdir()
    os.symlink("../.harness/skills", root, target_is_directory=True)

    assert worktree_profile.inspect(applied).damaged != ()


def test_a_journal_marks_an_interrupted_switch(applied: Path) -> None:
    (_git_dir(applied) / worktree_profile_lock.JOURNAL_NAME).write_text("{}", encoding="utf-8")

    state = worktree_profile.inspect(applied)

    assert state.state == "interrupted"
    assert worktree_profile.owned_roots(state) == frozenset({".claude/skills", ".agents/skills"})


def test_a_garbage_manifest_is_unreadable(applied: Path) -> None:
    (_git_dir(applied) / worktree_profile_lock.MANIFEST_NAME).write_text("[", encoding="utf-8")

    assert worktree_profile.inspect(applied).state == "unreadable"


def test_a_manifest_without_links_is_unreadable(applied: Path) -> None:
    manifest = _git_dir(applied) / worktree_profile_lock.MANIFEST_NAME
    manifest.write_text(json.dumps({"schema": 1, "profile": "full"}), encoding="utf-8")

    assert worktree_profile.inspect(applied).state == "unreadable"


def test_constants_match_the_writer() -> None:
    assert worktree_profile.MANIFEST_NAME == worktree_profile_lock.MANIFEST_NAME
    assert worktree_profile.JOURNAL_NAME == worktree_profile_lock.JOURNAL_NAME
    assert worktree_profile.SCHEMA == worktree_profile_lock.SCHEMA
    assert worktree_profile.SKILL_ROOTS == worktree_profiles.SKILL_ROOTS
    assert worktree_profile.ROOTS == worktree_profiles.ROOTS


def test_external_roots_mark_existence_under_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude/skills").mkdir(parents=True)

    roots = {path: (runtimes, exists) for path, runtimes, exists in worktree_profile.external_roots()}

    assert roots["~/.claude/skills"] == (("claude",), True)
    assert roots["~/.agents/skills"] == (("codex", "gemini"), False)
    assert "~/.claude/CLAUDE.md" not in roots
