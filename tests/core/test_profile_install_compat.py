"""`harness init|update` in a linked worktree keep its resource profile (#1167).

The main checkout and its `git worktree add` checkout each have a harness install; the main
checkout's `.harness/flows.json` defines the profile, and `harness worktree-profile` applies it.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from harness import worktree_profiles
from harness.adapters import worktree_profile_lock
from tests.core.test_uninstall import git, harness

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")

ROOTS = (".claude/skills", ".agents/skills", ".claude/rules", ".claude/agents")


def _flows(rule: str) -> dict[str, object]:
    local = {"type": "local"}
    return {
        "version": 1,
        "default_flow": "manual",
        "resources": {
            "tdd": {"kind": "skill", "source": {**local, "path": ".harness/skills/tdd"}},
            "style": {"kind": "rule", "source": {**local, "path": f".harness/rules/{rule}"}},
        },
        "profiles": {"lean": {"resources": ["tdd", "style"]}},
        "flows": {
            "manual": {
                "start": "approve",
                "stages": {
                    "approve": {"kind": "gate", "gate": "human-approval", "on": {"approved": "end"}}
                },
            }
        },
    }


def _main(tmp_path: Path, rule: str = "style.md") -> Path:
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-b", "main")
    git(main, "config", "user.name", "Test")
    git(main, "config", "user.email", "test@example.invalid")
    (main / ".gitignore").write_text("/.harness/\n/.agents/\n/.claude/*\n", encoding="utf-8")
    git(main, "add", ".gitignore")
    git(main, "commit", "-m", "test: initial fixture")
    result = harness("init", str(main), "--capability", "engineering-suite")
    assert result.returncode == 0, result.stderr
    (main / ".harness/rules").mkdir(parents=True)
    (main / ".harness/rules" / rule).write_text("# Style\n", encoding="utf-8")
    (main / ".harness/flows.json").write_text(json.dumps(_flows(rule)), encoding="utf-8")
    return main.resolve()


def _worktree(main: Path, tmp_path: Path, *, install: bool = True) -> Path:
    worktree = tmp_path / "worktree"
    git(main, "worktree", "add", "-b", "feature/demo", str(worktree), "main")
    if install:
        result = harness("init", str(worktree), "--capability", "engineering-suite")
        assert result.returncode == 0, result.stderr
    return worktree.resolve()


def _snapshot(worktree: Path) -> dict[str, str]:
    """Every entry under the discovery roots: a link target, `dir` or a file digest."""
    entries: dict[str, str] = {}
    for root in ROOTS:
        path = worktree / root
        if path.is_symlink():
            entries[root] = "link:" + os.readlink(path)
            continue
        for entry in sorted(path.rglob("*")) if path.is_dir() else []:
            key = entry.relative_to(worktree).as_posix()
            if entry.is_symlink():
                entries[key] = "link:" + os.readlink(entry)
            elif entry.is_file():
                entries[key] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return entries


def _tree(repo: Path) -> dict[str, str]:
    """Digest of every regular file outside `.git` and the runtime state."""
    return {
        path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(repo.rglob("*"))
        if path.is_file()
        and not path.is_symlink()
        and ".git" not in path.relative_to(repo).parts
        and ".sandboxes" not in path.relative_to(repo).parts
    }


def _check(repo: Path, check_id: str) -> dict[str, object]:
    report = json.loads(harness("health", str(repo), "--json").stdout)
    return next(check for check in report["checks"] if check["id"] == check_id)


def test_update_keeps_the_profile_and_the_user_configuration(tmp_path: Path) -> None:
    main = _main(tmp_path)
    worktree = _worktree(main, tmp_path)
    worktree_profiles.apply_profile(main, worktree, "lean")
    roots, flows, main_tree = _snapshot(worktree), (main / ".harness/flows.json").read_bytes(), _tree(main)

    result = harness("update", str(worktree))

    assert result.returncode == 0, result.stderr
    assert _snapshot(worktree) == roots
    assert (main / ".harness/flows.json").read_bytes() == flows
    assert _tree(main) == main_tree
    assert _check(worktree, "files.discovery_links")["status"] == "ok"
    assert _check(worktree, "files.worktree_profile")["status"] in {"ok", "warn"}


def test_init_keeps_a_profile_applied_before_the_install(tmp_path: Path) -> None:
    main = _main(tmp_path)
    worktree = _worktree(main, tmp_path, install=False)
    worktree_profiles.apply_profile(main, worktree, "lean")
    links = {key: value for key, value in _snapshot(worktree).items() if value.startswith("link:")}

    result = harness("init", str(worktree), "--capability", "engineering-suite")

    assert result.returncode == 0, result.stderr
    after = _snapshot(worktree)
    assert {key: after[key] for key in links} == links
    assert not (worktree / ".claude/skills").is_symlink()
    assert not (worktree / ".agents/skills").is_symlink()


def test_update_refuses_an_interrupted_switch_before_the_first_write(tmp_path: Path) -> None:
    main = _main(tmp_path)
    worktree = _worktree(main, tmp_path)
    worktree_profiles.apply_profile(main, worktree, "lean")
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    (git_dir / worktree_profile_lock.JOURNAL_NAME).write_text("{}", encoding="utf-8")
    roots, tree = _snapshot(worktree), _tree(worktree)

    result = harness("update", str(worktree))

    assert result.returncode != 0
    assert "--recover" in result.stderr
    assert _snapshot(worktree) == roots
    assert _tree(worktree) == tree


def test_update_refuses_to_write_through_a_managed_link(tmp_path: Path) -> None:
    main = _main(tmp_path)
    worktree = _worktree(main, tmp_path)
    seed_rule = sorted((worktree / ".claude/rules").glob("*.md"))[0].name
    (main / ".harness/rules" / seed_rule).write_text("# Main rule\n", encoding="utf-8")
    (main / ".harness/flows.json").write_text(json.dumps(_flows(seed_rule)), encoding="utf-8")
    (worktree / ".claude/rules" / seed_rule).unlink()
    worktree_profiles.apply_profile(main, worktree, "lean")
    roots, main_tree = _snapshot(worktree), _tree(main)

    result = harness("update", str(worktree))

    assert result.returncode != 0
    assert f".claude/rules/{seed_rule}" in result.stderr
    assert "--reset" in result.stderr
    assert _snapshot(worktree) == roots
    assert _tree(main) == main_tree


def test_update_of_the_main_checkout_leaves_the_worktree_profile(tmp_path: Path) -> None:
    main = _main(tmp_path)
    worktree = _worktree(main, tmp_path)
    worktree_profiles.apply_profile(main, worktree, "lean")
    roots = _snapshot(worktree)

    result = harness("update", str(main))

    assert result.returncode == 0, result.stderr
    assert _snapshot(worktree) == roots
    assert _check(worktree, "files.discovery_links")["status"] == "ok"
    assert _check(worktree, "files.worktree_profile")["status"] in {"ok", "warn"}
