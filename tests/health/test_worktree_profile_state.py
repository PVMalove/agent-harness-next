"""Read-only state of a worktree resource profile for health and the installer (#1167).

A real main checkout and its `git worktree add` checkout; the profile is applied by the writer
(`harness.worktree_profiles.apply_profile`), and the reader in `harness.health.worktree_profile`
only inspects the result.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness import worktree_profiles
from harness.adapters import worktree_profile_lock
from harness.health import worktree_profile
from tests.health._helpers import make_profile_checkouts

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def checkouts(tmp_path: Path) -> tuple[Path, Path]:
    return make_profile_checkouts(tmp_path)


@pytest.fixture
def main(checkouts: tuple[Path, Path]) -> Path:
    return checkouts[0]


@pytest.fixture
def worktree(checkouts: tuple[Path, Path]) -> Path:
    return checkouts[1]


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


def test_a_removed_project_source_keeps_the_snapshot_profile_settled(
    main: Path, applied: Path
) -> None:
    (main / ".harness/rules/style.md").unlink()

    assert worktree_profile.inspect(applied).damaged == ()


def test_a_removed_snapshot_entry_is_damage(applied: Path) -> None:
    target = Path(worktree_profile.inspect(applied).links[".claude/rules/style.md"])
    target.parent.chmod(0o755)
    target.unlink()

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
