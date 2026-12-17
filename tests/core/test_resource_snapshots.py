"""Immutable resource snapshots of a worktree profile (#1166).

`harness worktree-profile` runs as a separate process against a real main checkout and its
`git worktree add` checkout; the snapshot store is `.harness/.sandboxes/resource-snapshots/` of the
main checkout.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from tests.core.test_worktree_profiles import _write, git, run_cli, skill_text, snapshot, store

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
    assert not os.access(root / "skills/alpha/SKILL.md", os.W_OK) or os.geteuid() == 0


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


def test_a_sibling_reference_outside_the_profile_is_refused(main: Path, worktree: Path) -> None:
    _write(main / ".harness/skills/alpha/SKILL.md", skill_text("alpha", "See ../beta/SKILL.md."))
    configure(
        main,
        {"alpha": local("skill", ".harness/skills/alpha"), "beta": local("skill", ".harness/skills/beta")},
        {"work": ["alpha"], "both": ["alpha", "beta"]},
    )

    assert "requires skill 'beta', which profile 'work' does not include" in refused(main, worktree)
    assert apply(main, worktree, "both")[0] == 0
