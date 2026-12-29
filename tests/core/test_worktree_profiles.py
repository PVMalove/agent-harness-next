"""`harness worktree-profile`: manual apply, reset and recovery of a resource profile (#1165).

The CLI runs as a separate process against a real main checkout and its `git worktree add`
checkout. The worktree starts like a harness checkout: `.claude/skills` is the full-set link
`../.harness/skills`, `.claude/rules` holds a user file, `.agents/skills` and `.claude/agents` are
absent, and Git ignores all of them.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from harness import worktree_profiles, worktree_skills
from harness.adapters import worktree_profile_lock

REPO_ROOT = Path(__file__).resolve().parents[2]
WINDOWS_PREFIX = "\\\\?\\"
FULL_SET = "../.harness/skills"
FULL_LINKS = [
    ".agents/skills/alpha",
    ".claude/agents/helper.md",
    ".claude/rules/style.md",
    ".claude/skills/alpha",
]
KILL_ON_SECOND_LINK = """\
import os, sys
from pathlib import Path
from harness import worktree_profiles
real, calls = os.symlink, []
def dying(*args, **kwargs):
    calls.append(args)
    if len(calls) == 2:
        os._exit(9)
    real(*args, **kwargs)
os.symlink = dying
worktree_profiles.apply_profile(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
"""

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def git(repo: Path, *args: str) -> str:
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
    """Run `harness worktree-profile` as a separate process; return its code and JSON answer."""
    result = subprocess.run(
        [sys.executable, "-m", "harness.bin.harness", "worktree-profile", *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    return result.returncode, json.loads(result.stdout)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill_text(name: str, body: str = "Body.") -> str:
    return f"---\nname: {name}\ndescription: The {name} skill.\n---\n{body}\n"


def store(main: Path) -> Path:
    return main / ".harness/.sandboxes/resource-snapshots"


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
    _write(repo / ".harness/skills/alpha/SKILL.md", skill_text("alpha"))
    _write(repo / ".harness/skills/beta/SKILL.md", skill_text("beta"))
    _write(repo / ".harness/rules/style.md", "# Style\n")
    _write(
        repo / ".harness/agents/helper.md",
        "---\nname: helper\ndescription: Helps.\n---\n# Helper\n",
    )
    local = {"type": "local"}
    config = {
        "version": 1,
        "default_flow": "manual",
        "resources": {
            "alpha": {"kind": "skill", "source": {**local, "path": ".harness/skills/alpha"}},
            "style": {"kind": "rule", "source": {**local, "path": ".harness/rules/style.md"}},
            "helper": {"kind": "agent", "source": {**local, "path": ".harness/agents/helper.md"}},
        },
        "profiles": {
            "full": {"resources": ["alpha", "style", "helper"]},
            "bare": {"resources": []},
        },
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
    os.symlink(FULL_SET, path / ".claude/skills", target_is_directory=True)
    _write(path / ".claude/rules/seed.md", "# User rule\n")
    return path.resolve()


def snapshot(worktree: Path) -> dict[str, str]:
    """Every entry under the discovery roots: a link target, `dir` or `file`."""
    entries: dict[str, str] = {}
    for root in worktree_profiles.ROOTS:
        path = worktree / root
        if path.is_symlink():
            entries[root] = "-> " + os.readlink(path)
            continue
        if not path.is_dir():
            continue
        entries[root] = "dir"
        for entry in sorted(path.iterdir()):
            relative = f"{root}/{entry.name}"
            entries[relative] = "-> " + os.readlink(entry) if entry.is_symlink() else "file"
    return entries


def state_files(worktree: Path) -> list[str]:
    git_dir = Path(git(worktree, "rev-parse", "--absolute-git-dir"))
    return sorted(path.name for path in git_dir.iterdir() if "worktree-profile" in path.name)


def test_a_plain_worktree_add_initializes_no_profile(worktree: Path) -> None:
    assert state_files(worktree) == []
    assert os.readlink(worktree / ".claude/skills") == FULL_SET


def test_apply_creates_an_individual_link_per_resource_and_a_repeat_changes_nothing(
    main: Path, worktree: Path
) -> None:
    code, answer = run_cli(str(main), str(worktree), "--profile", "full")

    assert (code, answer["status"], answer["links"]) == (0, "applied", FULL_LINKS)
    held = store(main) / str(answer["snapshot"])
    assert snapshot(worktree) == {
        ".claude/skills": "dir",
        ".claude/skills/alpha": f"-> {held}/skills/alpha",
        ".agents/skills": "dir",
        ".agents/skills/alpha": f"-> {held}/skills/alpha",
        ".claude/rules": "dir",
        ".claude/rules/seed.md": "file",
        ".claude/rules/style.md": f"-> {held}/rules/style.md",
        ".claude/agents": "dir",
        ".claude/agents/helper.md": f"-> {held}/agents/helper.md",
    }
    assert git(worktree, "status", "--porcelain") == ""

    before = snapshot(worktree)
    assert run_cli(str(main), str(worktree), "--profile", "full") == (
        0,
        {**answer, "status": "unchanged"},
    )
    assert snapshot(worktree) == before


def test_a_source_change_never_alters_the_applied_snapshot_and_a_repeat_takes_a_new_one(
    main: Path, worktree: Path
) -> None:
    code, first = run_cli(str(main), str(worktree), "--profile", "full")
    assert code == 0
    linked = worktree / ".claude/skills/alpha/SKILL.md"
    original = linked.read_text(encoding="utf-8")

    _write(main / ".harness/skills/alpha/SKILL.md", skill_text("alpha", "Edited."))

    assert linked.read_text(encoding="utf-8") == original
    code, second = run_cli(str(main), str(worktree), "--profile", "full")
    assert (code, second["status"]) == (0, "applied")
    assert second["snapshot"] != first["snapshot"]
    assert "Edited." in linked.read_text(encoding="utf-8")
    assert (store(main) / str(first["snapshot"]) / "skills/alpha/SKILL.md").read_text(
        encoding="utf-8"
    ) == original


def test_a_snapshot_is_read_only_so_an_edit_through_the_link_fails(
    main: Path, worktree: Path
) -> None:
    if sys.platform == "win32" or os.geteuid() == 0:
        pytest.skip("root ignores file permissions")
    assert run_cli(str(main), str(worktree), "--profile", "full")[0] == 0

    with pytest.raises(PermissionError):
        (worktree / ".claude/skills/alpha/SKILL.md").write_text("changed", encoding="utf-8")
    with pytest.raises(PermissionError):
        (worktree / ".claude/skills/alpha/extra.md").write_text("new", encoding="utf-8")


def test_a_local_source_that_resolves_outside_the_project_is_refused_before_any_write(
    main: Path, worktree: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside-skill"
    _write(outside / "SKILL.md", skill_text("alpha"))
    alpha = main / ".harness/skills/alpha"
    (alpha / "SKILL.md").unlink()
    alpha.rmdir()
    os.symlink(outside, alpha, target_is_directory=True)
    before = snapshot(worktree)

    code, answer = run_cli(str(main), str(worktree), "--profile", "full")

    assert (code, answer["status"]) == (1, "refused")
    assert "resolves outside the project" in str(answer["reason"])
    assert snapshot(worktree) == before
    assert state_files(worktree) == ["harness-worktree-profile.lock"]


def test_an_explicitly_empty_profile_leaves_empty_roots_instead_of_the_full_set(
    main: Path, worktree: Path
) -> None:
    code, answer = run_cli(str(main), str(worktree), "--profile", "bare")

    assert (code, answer["status"], answer["links"]) == (0, "applied", [])
    assert snapshot(worktree) == {
        ".claude/skills": "dir",
        ".agents/skills": "dir",
        ".claude/rules": "dir",
        ".claude/rules/seed.md": "file",
        ".claude/agents": "dir",
    }


def test_switching_profiles_removes_only_the_links_of_the_previous_profile(
    main: Path, worktree: Path
) -> None:
    assert run_cli(str(main), str(worktree), "--profile", "full")[0] == 0
    _write(worktree / ".claude/agents/mine.md", "# Mine\n")

    code, answer = run_cli(str(main), str(worktree), "--profile", "bare")

    assert (code, answer["status"]) == (0, "applied")
    assert snapshot(worktree) == {
        ".claude/skills": "dir",
        ".agents/skills": "dir",
        ".claude/rules": "dir",
        ".claude/rules/seed.md": "file",
        ".claude/agents": "dir",
        ".claude/agents/mine.md": "file",
    }


def test_an_unmanaged_entry_with_a_link_name_stops_apply_before_any_write(
    main: Path, worktree: Path
) -> None:
    _write(worktree / ".claude/rules/style.md", "# My own style\n")
    before = snapshot(worktree)

    code, answer = run_cli(str(main), str(worktree), "--profile", "full")

    assert (code, answer["status"]) == (1, "refused")
    assert ".claude/rules/style.md" in str(answer["reason"])
    assert snapshot(worktree) == before
    assert (worktree / ".claude/rules/style.md").read_text(encoding="utf-8") == "# My own style\n"
    assert state_files(worktree) == ["harness-worktree-profile.lock"]


def test_an_unknown_profile_is_refused_with_the_defined_names(main: Path, worktree: Path) -> None:
    before = snapshot(worktree)

    code, answer = run_cli(str(main), str(worktree), "--profile", "frontend")

    assert (code, answer["status"]) == (1, "refused")
    assert "defined: bare, full" in str(answer["reason"])
    assert snapshot(worktree) == before


def test_reset_returns_the_full_set_and_keeps_user_entries(main: Path, worktree: Path) -> None:
    before = snapshot(worktree)
    assert run_cli(str(main), str(worktree), "--profile", "full")[0] == 0

    code, answer = run_cli(str(main), str(worktree), "--reset")

    assert (code, answer["status"], answer["profile"]) == (0, "reset", "full")
    assert snapshot(worktree) == before
    assert state_files(worktree) == ["harness-worktree-profile.lock"]
    assert run_cli(str(main), str(worktree), "--reset")[1]["status"] == "not_applied"


def test_reset_refuses_to_replace_a_root_that_holds_a_user_entry(
    main: Path, worktree: Path
) -> None:
    assert run_cli(str(main), str(worktree), "--profile", "full")[0] == 0
    _write(worktree / ".claude/skills/mine/SKILL.md", "# Mine\n")
    before = snapshot(worktree)

    code, answer = run_cli(str(main), str(worktree), "--reset")

    assert (code, answer["status"]) == (1, "refused")
    assert "mine" in str(answer["reason"])
    assert snapshot(worktree) == before


def test_a_held_lock_refuses_a_second_switch(main: Path, worktree: Path) -> None:
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    before = snapshot(worktree)

    with worktree_profile_lock.hold(git_dir):
        code, answer = run_cli(str(main), str(worktree), "--profile", "full")

    assert (code, answer["status"]) == (1, "refused")
    assert "in progress" in str(answer["reason"])
    assert snapshot(worktree) == before


def kill_during_apply(main: Path, worktree: Path, profile: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", KILL_ON_SECOND_LINK, str(main), str(worktree), profile],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    assert "harness-worktree-profile.journal.json" in state_files(worktree)


def test_explicit_recovery_after_a_killed_switch_restores_the_previous_profile(
    main: Path, worktree: Path
) -> None:
    assert run_cli(str(main), str(worktree), "--profile", "bare")[0] == 0
    before = snapshot(worktree)
    kill_during_apply(main, worktree, "full")
    assert snapshot(worktree) != before

    code, answer = run_cli(str(main), str(worktree), "--recover")

    assert (code, answer["status"], answer["profile"]) == (0, "recovered", "bare")
    assert snapshot(worktree) == before
    assert "harness-worktree-profile.journal.json" not in state_files(worktree)


def test_recovery_from_a_first_apply_returns_the_original_roots(
    main: Path, worktree: Path
) -> None:
    before = snapshot(worktree)
    kill_during_apply(main, worktree, "full")

    code, answer = run_cli(str(main), str(worktree), "--recover")

    assert (code, answer["status"], answer["profile"]) == (0, "recovered", None)
    assert snapshot(worktree) == before


def test_the_next_apply_on_this_host_recovers_a_killed_switch_first(
    main: Path, worktree: Path
) -> None:
    kill_during_apply(main, worktree, "full")

    code, answer = run_cli(str(main), str(worktree), "--profile", "full")

    assert (code, answer["status"], answer["links"]) == (0, "applied", FULL_LINKS)
    assert "harness-worktree-profile.journal.json" not in state_files(worktree)


def test_a_journal_of_another_host_requires_explicit_recovery(
    main: Path, worktree: Path
) -> None:
    before = snapshot(worktree)
    kill_during_apply(main, worktree, "full")
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    journal_path = git_dir / worktree_profile_lock.JOURNAL_NAME
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    journal["owner"]["hostname"] = socket.gethostname() + "-elsewhere"
    worktree_profile_lock.write(journal_path, journal)

    code, answer = run_cli(str(main), str(worktree), "--profile", "full")
    assert (code, answer["status"]) == (1, "refused")
    assert "--recover" in str(answer["remedy"])

    assert run_cli(str(main), str(worktree), "--recover")[1]["status"] == "recovered"
    assert snapshot(worktree) == before


def test_a_failed_link_rolls_back_to_the_previous_state_in_a_live_process(
    main: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot(worktree)
    real, calls = os.symlink, []

    def failing(*args: object, **kwargs: object) -> None:
        calls.append(args)
        if len(calls) == 3:
            raise PermissionError("symlink privilege")
        real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "symlink", failing)

    with pytest.raises(PermissionError):
        worktree_profiles.apply_profile(main, worktree, "full")

    assert snapshot(worktree) == before
    assert state_files(worktree) == ["harness-worktree-profile.lock"]


def test_a_repeat_on_windows_sees_its_own_links_and_rewrites_nothing(
    main: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.readlink

    def readlink(path: str | os.PathLike[str]) -> str:
        target = real(path)
        return target if not os.path.isabs(target) else WINDOWS_PREFIX + target

    monkeypatch.setattr(os, "readlink", readlink)
    assert worktree_profiles.apply_profile(main, worktree, "full")["status"] == "applied"
    inodes = {link: (worktree / link).lstat().st_ino for link in FULL_LINKS}

    assert worktree_profiles.apply_profile(main, worktree, "full")["status"] == "unchanged"
    assert {link: (worktree / link).lstat().st_ino for link in FULL_LINKS} == inodes


def test_directory_links_are_removed_by_rmdir_where_unlink_refuses_them_as_on_windows(
    main: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = snapshot(worktree)
    real_symlink, real_unlink, real_rmdir = os.symlink, Path.unlink, os.rmdir
    # Windows keeps the directory flag of a link even when its target is missing.
    directory_links, removed = {str(worktree / ".claude/skills")}, []

    def symlink(
        source: str | os.PathLike[str], path: str | os.PathLike[str], target_is_directory: bool = False
    ) -> None:
        real_symlink(source, path)
        if target_is_directory:
            directory_links.add(str(path))

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.is_symlink() and str(self) in directory_links:
            raise PermissionError(f"access denied: '{self}'")
        real_unlink(self, missing_ok=missing_ok)

    def rmdir(path: str | os.PathLike[str]) -> None:
        if os.path.islink(path):
            assert str(path) in directory_links, f"rmdir on a file link: {path}"
            directory_links.discard(str(path))
            removed.append(os.path.relpath(path, worktree))
            os.unlink(path)
            return
        real_rmdir(path)

    monkeypatch.setattr(os, "symlink", symlink)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(os, "rmdir", rmdir)

    assert worktree_profiles.apply_profile(main, worktree, "full")["status"] == "applied"
    assert worktree_profiles.apply_profile(main, worktree, "bare")["status"] == "applied"
    assert snapshot(worktree)[".claude/skills"] == "dir"
    assert worktree_profiles.reset_profile(main, worktree)["status"] == "reset"

    assert sorted(removed) == [".agents/skills/alpha", ".claude/skills", ".claude/skills/alpha"]
    assert snapshot(worktree) == before


def test_worktree_skills_refuses_a_worktree_with_an_applied_profile(
    main: Path, worktree: Path
) -> None:
    assert run_cli(str(main), str(worktree), "--profile", "bare")[0] == 0

    with pytest.raises(worktree_skills.WorktreeSkillsError) as refused:
        worktree_skills.clear_worktree_skills(main, worktree)

    assert "--reset" in refused.value.remedy


def test_apply_pinned_profile_does_not_read_flows_json_and_refuses_corruption(
    main: Path, worktree: Path
) -> None:
    import hashlib
    from harness import flows, resource_snapshots

    config, problems = flows.load_config(main)
    assert not problems and config is not None
    digest = hashlib.sha256(worktree_profile_lock.canonical_json(config)).hexdigest()
    pinned = resource_snapshots.prepare_and_pin_profiles(
        main, ["full"], holder="batch-1", config=config, flows_sha256=digest
    )["full"]
    (main / ".harness/flows.json").unlink()

    res = worktree_profiles.apply_pinned_profile(
        main,
        worktree,
        profile="full",
        snapshot=pinned["snapshot"],
        links=pinned["links"],
        flows_sha256=digest,
    )
    assert res["status"] == "applied"
    assert (worktree / ".claude/skills/alpha/SKILL.md").is_file()

    # Corrupt snapshot -> fail-closed
    snap_dir = main / worktree_profile_lock.SNAPSHOTS_REL / pinned["snapshot"]
    (snap_dir / "skills/alpha").chmod(0o755)
    (snap_dir / "skills/alpha/SKILL.md").unlink()
    with pytest.raises(worktree_profiles.WorktreeProfileError, match="not intact"):
        worktree_profiles.apply_pinned_profile(
            main,
            worktree,
            profile="work",
            snapshot=pinned["snapshot"],
            links=pinned["links"],
            flows_sha256=digest,
        )
