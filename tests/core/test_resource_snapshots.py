"""Immutable resource snapshots of a worktree profile (#1166).

`harness worktree-profile` runs as a separate process against a real main checkout and its
`git worktree add` checkout; the snapshot store is `.harness/.sandboxes/resource-snapshots/` of the
main checkout.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.adapters import worktree_profile_lock
from harness.json_types import JsonObject
from tests.core.test_worktree_profiles import (
    REPO_ROOT,
    _write,
    git,
    run_cli,
    skill_text,
    snapshot,
    store,
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")

GATE_FLOW = {
    "manual": {
        "start": "approve",
        "stages": {"approve": {"kind": "gate", "gate": "human-approval", "on": {"approved": "end"}}},
    }
}


def configure(main: Path, resources: dict[str, object], profiles: dict[str, list[str]]) -> None:
    config = {
        "version": 1,
        "default_flow": "manual",
        "resources": resources,
        "profiles": {name: {"resources": items} for name, items in profiles.items()},
        "flows": GATE_FLOW,
    }
    _write(main / ".harness/flows.json", json.dumps(config))


def local(kind: str, path: str) -> dict[str, object]:
    return {"kind": kind, "source": {"type": "local", "path": path}}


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
    _write(repo / ".harness/agents/helper.md", "---\nname: helper\ndescription: Helps.\n---\n")
    return repo.resolve()


@pytest.fixture
def worktree(main: Path, tmp_path: Path) -> Path:
    path = tmp_path / "worktree"
    git(main, "worktree", "add", "-b", "feature/demo", str(path), "main")
    return path.resolve()


def apply(main: Path, worktree: Path, profile: str = "work") -> tuple[int, dict[str, object]]:
    return run_cli(str(main), str(worktree), "--profile", profile)


def test_a_snapshot_records_provenance_and_its_id_is_the_digest_of_it(
    main: Path, worktree: Path
) -> None:
    script = main / ".harness/skills/alpha/scripts/run.sh"
    _write(script, "#!/bin/sh\n")
    script.chmod(0o755)
    configure(
        main,
        {
            "alpha": local("skill", ".harness/skills/alpha"),
            "style": local("rule", ".harness/rules/style.md"),
            "helper": local("agent", ".harness/agents/helper.md"),
        },
        {"work": ["alpha", "style", "helper"]},
    )

    code, answer = apply(main, worktree)

    assert (code, answer["status"]) == (0, "applied")
    root = store(main) / str(answer["snapshot"])
    raw = (root / "provenance.json").read_bytes()
    data = json.loads(raw)
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode()).hexdigest() == answer["snapshot"]
    resources = {entry["id"]: entry for entry in data["resources"]}
    assert resources["alpha"]["link"] == "skills/alpha"
    assert resources["alpha"]["source"] == {"type": "local", "path": ".harness/skills/alpha"}
    alpha_files = resources["alpha"]["files"]
    assert alpha_files["skills/alpha/SKILL.md"] == {
        "sha256": hashlib.sha256(skill_text("alpha").encode()).hexdigest(),
        "executable": False,
    }
    assert alpha_files["skills/alpha/scripts/run.sh"]["executable"] is True
    assert set(resources["style"]["files"]) == {"rules/style.md"}
    assert set(resources["helper"]["files"]) == {"agents/helper.md"}
    assert os.access(root / "skills/alpha/scripts/run.sh", os.X_OK)
    assert not os.access(root / "skills/alpha/SKILL.md", os.W_OK) or sys.platform == "win32" or os.geteuid() == 0


def test_the_same_sources_give_the_same_snapshot_again(main: Path, worktree: Path) -> None:
    configure(main, {"alpha": local("skill", ".harness/skills/alpha")}, {"work": ["alpha"]})
    first = apply(main, worktree)[1]["snapshot"]
    assert run_cli(str(main), str(worktree), "--reset")[0] == 0

    assert apply(main, worktree)[1]["snapshot"] == first


def test_installed_sources_take_the_main_checkout_resources(main: Path, worktree: Path) -> None:
    _write(main / ".claude/rules/house.md", "# House\n")
    _write(main / ".claude/agents/scout.md", "---\nname: scout\ndescription: Scouts.\n---\n")
    configure(
        main,
        {
            "alpha": {"kind": "skill", "source": {"type": "installed", "name": "alpha"}},
            "house": {"kind": "rule", "source": {"type": "installed", "name": "house"}},
            "scout": {"kind": "agent", "source": {"type": "installed", "name": "scout"}},
        },
        {"work": ["alpha", "house", "scout"]},
    )

    code, answer = apply(main, worktree)

    assert (code, answer["links"]) == (
        0,
        [
            ".agents/skills/alpha",
            ".claude/agents/scout.md",
            ".claude/rules/house.md",
            ".claude/skills/alpha",
        ],
    )
    assert (worktree / ".claude/rules/house.md").read_text(encoding="utf-8") == "# House\n"


def test_a_file_link_inside_the_project_is_copied_by_content(main: Path, worktree: Path) -> None:
    _write(main / "docs/shared.md", "Shared.\n")
    os.symlink(main / "docs/shared.md", main / ".harness/skills/alpha/shared.md")
    configure(main, {"alpha": local("skill", ".harness/skills/alpha")}, {"work": ["alpha"]})

    code, answer = apply(main, worktree)

    assert code == 0, answer
    copied = store(main) / str(answer["snapshot"]) / "skills/alpha/shared.md"
    assert not copied.is_symlink()
    assert copied.read_text(encoding="utf-8") == "Shared.\n"


def refused(main: Path, worktree: Path) -> str:
    before = snapshot(worktree)
    code, answer = apply(main, worktree)
    assert (code, answer["status"]) == (1, "refused"), answer
    assert snapshot(worktree) == before
    return str(answer["reason"])


def test_a_file_link_that_leaves_the_project_is_refused(
    main: Path, worktree: Path, tmp_path: Path
) -> None:
    _write(tmp_path / "secret.txt", "secret\n")
    os.symlink(tmp_path / "secret.txt", main / ".harness/skills/alpha/secret.txt")
    configure(main, {"alpha": local("skill", ".harness/skills/alpha")}, {"work": ["alpha"]})

    assert "resolves outside the project" in refused(main, worktree)


def test_a_directory_link_inside_a_resource_is_refused(main: Path, worktree: Path) -> None:
    _write(main / "docs/guide/index.md", "Guide.\n")
    os.symlink(main / "docs/guide", main / ".harness/skills/alpha/guide", target_is_directory=True)
    configure(main, {"alpha": local("skill", ".harness/skills/alpha")}, {"work": ["alpha"]})

    assert "directory links inside a resource are not supported" in refused(main, worktree)


def test_a_missing_resource_is_refused(main: Path, worktree: Path) -> None:
    configure(main, {"gone": local("skill", ".harness/skills/gone")}, {"work": ["gone"]})

    reason = refused(main, worktree)
    assert "missing resource" in reason and "'gone'" in reason


@pytest.mark.parametrize(
    ("kind", "path", "text", "expected"),
    [
        pytest.param(
            "skill",
            ".harness/skills/alpha",
            "---\nname: alpha\n---\nBody.\n",
            "resource 'res' is incompatible with Claude Code and Codex",
            id="skill-without-description",
        ),
        pytest.param(
            "skill",
            ".harness/skills/alpha",
            skill_text("other"),
            "frontmatter name 'other' differs from the link name 'alpha'",
            id="skill-name-mismatch",
        ),
        pytest.param(
            "agent",
            ".harness/agents/helper.md",
            "# Helper without frontmatter\n",
            "resource 'res' is incompatible with Claude Code",
            id="agent-without-frontmatter",
        ),
    ],
)
def test_a_resource_the_runtime_cannot_load_is_refused(
    main: Path, worktree: Path, kind: str, path: str, text: str, expected: str
) -> None:
    target = main / path / "SKILL.md" if kind == "skill" else main / path
    _write(target, text)
    configure(main, {"res": local(kind, path)}, {"work": ["res"]})

    assert expected in refused(main, worktree)


def test_a_rule_that_is_not_utf8_is_refused(main: Path, worktree: Path) -> None:
    (main / ".harness/rules/style.md").write_bytes(b"\xff\xfe broken")
    configure(main, {"style": local("rule", ".harness/rules/style.md")}, {"work": ["style"]})

    assert "resource 'style' is incompatible with Claude Code" in refused(main, worktree)


def test_two_resources_with_one_link_name_are_refused(main: Path, worktree: Path) -> None:
    _write(main / "vendor/alpha/SKILL.md", skill_text("alpha"))
    configure(
        main,
        {
            "alpha": local("skill", ".harness/skills/alpha"),
            "vendored": local("skill", "vendor/alpha"),
        },
        {"work": ["alpha", "vendored"]},
    )

    assert "share the link name '.claude/skills/alpha'" in refused(main, worktree)


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    """A Git repository with one skill, one rule and a root LICENSE, reachable by file://."""
    repo = tmp_path / "upstream"
    repo.mkdir()
    git(repo, "init", "-b", "trunk")
    git(repo, "config", "user.name", "Upstream")
    git(repo, "config", "user.email", "upstream@example.invalid")
    _write(repo / "LICENSE", "MIT License\n")
    _write(repo / "skills/gamma/SKILL.md", skill_text("gamma"))
    _write(repo / "skills/gamma/run.sh", "#!/bin/sh\n")
    (repo / "skills/gamma/run.sh").chmod(0o755)
    _write(repo / "rules/house.md", "# House\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat: first")
    return repo


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def git_resource(kind: str, repo: Path, commit: str, path: str) -> dict[str, object]:
    return {
        "kind": kind,
        "source": {"type": "git", "url": f"file://{repo}", "commit": commit, "path": path},
    }


def test_a_pinned_git_commit_gives_the_snapshot_with_its_license_and_provenance(
    main: Path, worktree: Path, upstream: Path
) -> None:
    pinned = git(upstream, "rev-parse", "HEAD")
    _write(upstream / "skills/gamma/SKILL.md", skill_text("gamma", "Newer."))
    commit_all(upstream, "feat: newer")
    configure(
        main,
        {
            "gamma": git_resource("skill", upstream, pinned, "skills/gamma"),
            "house": git_resource("rule", upstream, pinned, "rules/house.md"),
        },
        {"work": ["gamma", "house"]},
    )

    code, answer = apply(main, worktree)

    assert code == 0, answer
    root = store(main) / str(answer["snapshot"])
    assert (root / "skills/gamma/SKILL.md").read_text(encoding="utf-8") == skill_text("gamma")
    assert os.access(root / "skills/gamma/run.sh", os.X_OK)
    assert (root / "licenses/gamma/LICENSE").read_text(encoding="utf-8") == "MIT License\n"
    provenance = json.loads((root / "provenance.json").read_bytes())
    gamma = next(entry for entry in provenance["resources"] if entry["id"] == "gamma")
    assert gamma["source"] == {
        "type": "git",
        "url": f"file://{upstream}",
        "commit": pinned,
        "path": "skills/gamma",
    }
    assert set(gamma["licenses"]) == {"licenses/gamma/LICENSE"}
    assert (worktree / ".claude/rules/house.md").read_text(encoding="utf-8") == "# House\n"


def test_a_git_resource_is_reproducible_from_the_cache(
    main: Path, worktree: Path, upstream: Path
) -> None:
    pinned = git(upstream, "rev-parse", "HEAD")
    configure(main, {"gamma": git_resource("skill", upstream, pinned, "skills/gamma")}, {"work": ["gamma"]})
    first = apply(main, worktree)[1]["snapshot"]
    assert run_cli(str(main), str(worktree), "--reset")[0] == 0
    upstream.rename(upstream.with_name("moved"))

    code, answer = apply(main, worktree)

    assert (code, answer["snapshot"]) == (0, first)


def test_a_missing_git_path_is_refused(main: Path, worktree: Path, upstream: Path) -> None:
    pinned = git(upstream, "rev-parse", "HEAD")
    configure(main, {"gone": git_resource("skill", upstream, pinned, "skills/gone")}, {"work": ["gone"]})

    reason = refused(main, worktree)
    assert "missing resource 'gone'" in reason and pinned in reason


def test_an_unknown_commit_makes_the_source_unavailable(
    main: Path, worktree: Path, upstream: Path
) -> None:
    configure(
        main, {"gamma": git_resource("skill", upstream, "f" * 40, "skills/gamma")}, {"work": ["gamma"]}
    )

    assert "source unavailable" in refused(main, worktree)


def test_an_unreachable_repository_makes_the_source_unavailable(
    main: Path, worktree: Path, tmp_path: Path
) -> None:
    configure(
        main,
        {"gamma": git_resource("skill", tmp_path / "nowhere", "a" * 40, "skills/gamma")},
        {"work": ["gamma"]},
    )

    reason = refused(main, worktree)
    assert "source unavailable" in reason and f"file://{tmp_path / 'nowhere'}" in reason


def test_the_unavailable_source_diagnostic_drops_url_userinfo() -> None:
    from harness import resource_snapshots

    text = "fatal: unable to access 'https://user:token@example.com/x.git/': 403"
    assert resource_snapshots.redact(text) == (
        "fatal: unable to access 'https://example.com/x.git/': 403"
    )


def test_a_git_submodule_is_refused(main: Path, worktree: Path, upstream: Path) -> None:
    head = git(upstream, "rev-parse", "HEAD")
    git(upstream, "update-index", "--add", "--cacheinfo", f"160000,{head},skills/gamma/vendor")
    git(upstream, "commit", "-m", "feat: submodule")
    pinned = git(upstream, "rev-parse", "HEAD")
    configure(main, {"gamma": git_resource("skill", upstream, pinned, "skills/gamma")}, {"work": ["gamma"]})

    assert "Git submodules are not supported" in refused(main, worktree)


def test_a_git_lfs_pointer_is_refused(main: Path, worktree: Path, upstream: Path) -> None:
    _write(
        upstream / "skills/gamma/model.bin",
        "version https://git-lfs.github.com/spec/v1\noid sha256:" + "0" * 64 + "\nsize 1\n",
    )
    pinned = commit_all(upstream, "feat: lfs pointer")
    configure(main, {"gamma": git_resource("skill", upstream, pinned, "skills/gamma")}, {"work": ["gamma"]})

    assert "Git LFS is not supported" in refused(main, worktree)


def test_a_git_lfs_attribute_is_refused(main: Path, worktree: Path, upstream: Path) -> None:
    _write(upstream / ".gitattributes", "*.dat filter=lfs diff=lfs merge=lfs -text\n")
    _write(upstream / "skills/gamma/table.dat", "plain bytes\n")
    pinned = commit_all(upstream, "feat: lfs attribute")
    configure(main, {"gamma": git_resource("skill", upstream, pinned, "skills/gamma")}, {"work": ["gamma"]})

    assert "Git LFS is not supported" in refused(main, worktree)


def test_a_symbolic_link_in_a_git_resource_is_refused(
    main: Path, worktree: Path, upstream: Path
) -> None:
    os.symlink("SKILL.md", upstream / "skills/gamma/alias.md")
    pinned = commit_all(upstream, "feat: link")
    configure(main, {"gamma": git_resource("skill", upstream, pinned, "skills/gamma")}, {"work": ["gamma"]})

    assert "symbolic links in a Git resource are not supported" in refused(main, worktree)


def test_a_sibling_reference_outside_the_profile_is_refused(main: Path, worktree: Path) -> None:
    _write(main / ".harness/skills/alpha/SKILL.md", skill_text("alpha", "See ../beta/SKILL.md."))
    configure(
        main,
        {"alpha": local("skill", ".harness/skills/alpha"), "beta": local("skill", ".harness/skills/beta")},
        {"work": ["alpha"], "both": ["alpha", "beta"]},
    )

    assert "requires skill 'beta', which profile 'work' does not include" in refused(main, worktree)
    assert apply(main, worktree, "both")[0] == 0


def snapshots_cli(main: Path, *args: str) -> tuple[int, JsonObject]:
    result = subprocess.run(
        [sys.executable, "-m", "harness.bin.harness", "resource-snapshots", str(main), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    return result.returncode, json.loads(result.stdout)


def two_profiles(main: Path) -> None:
    configure(
        main,
        {"alpha": local("skill", ".harness/skills/alpha"), "beta": local("skill", ".harness/skills/beta")},
        {"work": ["alpha"], "other": ["beta"]},
    )


def admin_dir(worktree: Path) -> Path:
    return Path(git(worktree, "rev-parse", "--absolute-git-dir"))


def test_prune_keeps_the_applied_snapshot_and_removes_one_no_profile_holds(
    main: Path, worktree: Path
) -> None:
    two_profiles(main)
    first = str(apply(main, worktree, "work")[1]["snapshot"])
    second = str(apply(main, worktree, "other")[1]["snapshot"])
    (store(main) / ".partial-leftover").mkdir()

    code, answer = snapshots_cli(main, "--prune")

    assert code == 0, answer
    assert answer["removed"] == [".partial-leftover", first]
    assert [entry["id"] for entry in answer["snapshots"]] == [second]
    assert answer["snapshots"][0]["status"] == "ok"
    assert answer["snapshots"][0]["holders"] == [f"worktree:{admin_dir(worktree).name}"]
    assert (worktree / ".claude/skills/beta/SKILL.md").is_file()


def test_prune_keeps_a_snapshot_an_interrupted_switch_still_names(
    main: Path, worktree: Path
) -> None:
    two_profiles(main)
    first = str(apply(main, worktree, "work")[1]["snapshot"])
    apply(main, worktree, "other")
    journal = admin_dir(worktree) / worktree_profile_lock.JOURNAL_NAME
    worktree_profile_lock.write(journal, {"operation": "apply", "from": {"snapshot": first}, "to": None})

    assert first not in snapshots_cli(main, "--prune")[1]["removed"]
    journal.unlink()
    assert first in snapshots_cli(main, "--prune")[1]["removed"]


def test_prune_keeps_a_snapshot_a_run_pinned_until_it_is_released(
    main: Path, worktree: Path
) -> None:
    from harness import resource_snapshots

    two_profiles(main)
    first = str(apply(main, worktree, "work")[1]["snapshot"])
    resource_snapshots.pin(main, "run-1", [first])
    apply(main, worktree, "other")

    code, answer = snapshots_cli(main, "--prune")
    assert (code, answer["removed"]) == (0, [])
    holders = {entry["id"]: entry["holders"] for entry in answer["snapshots"]}
    assert holders[first] == ["run:run-1"]

    resource_snapshots.release(main, "run-1")
    assert snapshots_cli(main, "--prune")[1]["removed"] == [first]


def test_pin_refuses_a_missing_snapshot(main: Path) -> None:
    from harness import resource_snapshots

    with pytest.raises(resource_snapshots.ResourceSnapshotError, match="is missing"):
        resource_snapshots.pin(main, "run-1", ["0" * 64])


def test_prune_removes_the_snapshot_of_a_reset_profile(main: Path, worktree: Path) -> None:
    two_profiles(main)
    first = str(apply(main, worktree, "work")[1]["snapshot"])
    assert run_cli(str(main), str(worktree), "--reset")[0] == 0

    assert snapshots_cli(main, "--prune")[1]["removed"] == [first]


def test_an_unreadable_manifest_refuses_prune_without_removing_anything(
    main: Path, worktree: Path
) -> None:
    two_profiles(main)
    apply(main, worktree, "work")
    apply(main, worktree, "other")
    before = sorted(path.name for path in store(main).iterdir())
    (admin_dir(worktree) / worktree_profile_lock.MANIFEST_NAME).write_text("{", encoding="utf-8")

    code, answer = snapshots_cli(main, "--prune")

    assert (code, answer["status"]) == (1, "refused")
    assert sorted(path.name for path in store(main).iterdir()) == before


def test_the_listing_marks_a_corrupted_snapshot(main: Path, worktree: Path) -> None:
    two_profiles(main)
    held = store(main) / str(apply(main, worktree, "work")[1]["snapshot"])
    (held / "skills/alpha").chmod(0o755)
    (held / "skills/alpha/SKILL.md").unlink()

    code, answer = snapshots_cli(main)

    assert code == 0 and "removed" not in answer
    assert answer["snapshots"] == [
        {"id": held.name, "status": "corrupted", "holders": [f"worktree:{admin_dir(worktree).name}"]}
    ]


def test_prepare_and_pin_profiles_returns_relative_links_and_pins_holder(
    main: Path,
) -> None:
    from harness import flows, resource_snapshots

    two_profiles(main)
    config, problems = flows.load_config(main)
    assert not problems and config is not None
    digest = hashlib.sha256(worktree_profile_lock.canonical_json(config)).hexdigest()

    pinned = resource_snapshots.prepare_and_pin_profiles(
        main,
        ["work", "other"],
        holder="batch-00000000-0000-4000-8000-000000000001",
        config=config,
        flows_sha256=digest,
    )

    assert set(pinned) == {"work", "other"}
    for entry in pinned.values():
        assert isinstance(entry["snapshot"], str) and len(entry["snapshot"]) == 64
        for target in entry["links"].values():
            assert not Path(target).is_absolute()
    held = resource_snapshots.references(main)
    for entry in pinned.values():
        assert "run:batch-00000000-0000-4000-8000-000000000001" in held[entry["snapshot"]]
    resource_snapshots.release(main, "batch-00000000-0000-4000-8000-000000000001")
    assert all(
        "run:batch-00000000-0000-4000-8000-000000000001" not in holders
        for holders in resource_snapshots.references(main).values()
    )
