"""Сборка каталогов профилей скиллов и resolved-файла (`harness/skill_profiles.py`, ADR 0044)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness import skill_profiles

LOCK = skill_profiles.LOCK_REL
PROFILES = skill_profiles.PROFILES_REL


def _skill(repo: Path, name: str, body: str = "Body.") -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Skill {name}.\n---\n{body}\n",
        encoding="utf-8",
    )


def _config(repo: Path, data: object) -> None:
    (repo / skill_profiles.CONFIG_REL).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _skill(tmp_path, "alpha", "See [dep](../beta/SKILL.md).")
    _skill(tmp_path, "beta")
    _skill(tmp_path, "gamma")
    _config(
        tmp_path,
        {
            "profiles": {
                "core": {"skills": ["alpha", "beta"]},
                "lean": {"skills": ["gamma"]},
            },
            "interactive": "core",
        },
    )
    return tmp_path


def _tree(repo: Path) -> dict[str, tuple[str, str | bytes]]:
    root = repo / PROFILES
    state: dict[str, tuple[str, str | bytes]] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(repo).as_posix()
        if path.is_symlink():
            state[relative] = ("link", os.readlink(path))
        elif path.is_file():
            state[relative] = ("file", path.read_bytes())
    state[LOCK.as_posix()] = ("file", (repo / LOCK).read_bytes())
    return state


def test_build_writes_profile_links_registries_and_the_resolved_file(
    repo: Path,
) -> None:
    result = skill_profiles.build(repo, orchestration_enabled=False)

    assert result.interactive == "core"
    core = repo / PROFILES / "core"
    assert sorted(path.name for path in core.iterdir()) == [
        "REGISTRY.md",
        "alpha",
        "beta",
    ]
    assert os.readlink(core / "alpha") == os.path.join("..", "..", "skills", "alpha")
    assert (core / "alpha" / "SKILL.md").read_text(encoding="utf-8").startswith("---")
    # A hard reference `../beta/` from inside the profile resolves to the profile's own link.
    assert (core / "alpha" / ".." / "beta" / "SKILL.md").is_file()
    registry = (core / "REGISTRY.md").read_text(encoding="utf-8")
    assert registry.startswith("# Skill Profile Registry: core\n")
    assert "| `alpha` | `.harness/skills/alpha` | Skill alpha. |" in registry
    assert "gamma" not in registry
    lean = repo / PROFILES / "lean"
    assert sorted(path.name for path in lean.iterdir()) == ["REGISTRY.md", "gamma"]


def test_the_resolved_file_equals_the_resolver_output(repo: Path) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)

    resolved = json.loads((repo / LOCK).read_text(encoding="utf-8"))
    expected = skill_profiles.check(repo, orchestration_enabled=False)
    assert expected is not None
    assert resolved == expected.resolved
    assert list(resolved) == [
        "schema",
        "config_sha256",
        "profiles",
        "interactive",
        "worker",
    ]
    assert set(resolved["profiles"]["core"]) == {"skills", "skill_profile_sha256"}
    assert resolved["profiles"]["core"]["skills"][0] == {
        "name": "alpha",
        "path": ".harness/skills/alpha",
        "sha256": expected.resolved["profiles"]["core"]["skills"][0]["sha256"],
    }
    assert (repo / LOCK).read_bytes() == skill_profiles.resolved_bytes(
        expected.resolved
    )


def test_a_repeated_build_changes_nothing(repo: Path) -> None:
    first = skill_profiles.build(repo, orchestration_enabled=False)
    before = _tree(repo)
    stamps = {path: path.lstat().st_mtime_ns for path in (repo / ".harness").rglob("*")}

    second = skill_profiles.build(repo, orchestration_enabled=False)

    assert first.changed
    assert second.changed == ()
    assert _tree(repo) == before
    assert {
        path: path.lstat().st_mtime_ns for path in (repo / ".harness").rglob("*")
    } == stamps


def test_a_profile_removed_from_the_config_loses_its_directory(repo: Path) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)
    _config(repo, {"profiles": {"core": {"skills": ["alpha", "beta"]}}})

    result = skill_profiles.build(repo, orchestration_enabled=False)

    assert result.interactive is None
    assert not (repo / PROFILES / "lean").exists()
    assert (repo / PROFILES / "core").is_dir()
    assert ".harness/skill-profiles/lean" in result.changed


def test_without_a_config_the_build_removes_its_artifacts(repo: Path) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)
    (repo / skill_profiles.CONFIG_REL).unlink()

    result = skill_profiles.build(repo, orchestration_enabled=False)

    assert result.interactive is None
    assert not (repo / PROFILES).exists()
    assert not (repo / LOCK).exists()
    assert (repo / ".harness/skills/alpha/SKILL.md").is_file()


def test_without_a_config_or_artifacts_the_build_is_a_no_op(tmp_path: Path) -> None:
    _skill(tmp_path, "alpha")

    result = skill_profiles.build(tmp_path, orchestration_enabled=False)

    assert result == skill_profiles.BuildResult(interactive=None, changed=())
    assert not (tmp_path / PROFILES).exists()
    assert not (tmp_path / LOCK).exists()


def test_an_invalid_config_raises_and_leaves_the_built_state_unchanged(
    repo: Path,
) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)
    before = _tree(repo)
    _config(repo, {"profiles": {"core": {"skills": ["ghost"]}}})

    with pytest.raises(skill_profiles.SkillProfileError) as error:
        skill_profiles.build(repo, orchestration_enabled=False)

    assert "skill 'ghost' is not installed" in str(error.value)
    assert _tree(repo) == before


def test_drift_names_each_divergent_path(repo: Path) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)
    resolution = skill_profiles.check(repo, orchestration_enabled=False)
    assert resolution is not None
    assert skill_profiles.drift(repo, resolution.resolved) == []

    (repo / PROFILES / "core/REGISTRY.md").write_text("stale\n", encoding="utf-8")
    os.symlink(
        os.path.join("..", "..", "skills", "gamma"),
        repo / PROFILES / "core/gamma",
        target_is_directory=True,
    )
    for path in (repo / PROFILES / "lean").iterdir():
        path.unlink()
    (repo / PROFILES / "lean").rmdir()

    assert skill_profiles.drift(repo, resolution.resolved) == [
        ".harness/skill-profiles/core/REGISTRY.md",
        ".harness/skill-profiles/core/gamma",
        ".harness/skill-profiles/lean/REGISTRY.md",
        ".harness/skill-profiles/lean/gamma",
    ]


def test_drift_without_a_config_lists_the_leftover_artifacts(repo: Path) -> None:
    skill_profiles.build(repo, orchestration_enabled=False)

    assert skill_profiles.drift(repo, None) == [
        ".harness/skill-profiles",
        ".harness/skill-profiles.lock.json",
    ]
