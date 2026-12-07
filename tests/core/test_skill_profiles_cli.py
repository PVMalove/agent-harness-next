"""`harness init|adopt|update` stop with exit code 2 on an invalid `.harness/skill-profiles.json` (ADR 0044)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from harness import skill_profiles
from tests.core.test_uninstall import git, harness

CONFIG = ".harness/skill-profiles.json"


def _init(tmp_path: Path, *capabilities: str) -> Path:
    root = tmp_path / "project"
    root.mkdir(parents=True)
    git(root, "init", "-b", "main")
    flags = [arg for name in capabilities or ("engineering-suite",) for arg in ("--capability", name)]
    result = harness("init", str(root), *flags)
    assert result.returncode == 0, result.stderr
    return root


def _write_config(repo: Path, data: object) -> None:
    (repo / CONFIG).write_text(json.dumps(data), encoding="utf-8")


def _own_skill(repo: Path, name: str, body: str) -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Project-owned test skill.\n---\n{body}\n",
        encoding="utf-8",
    )


def _harness_files(repo: Path) -> dict[str, str]:
    root = repo / ".harness"
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _health_check(repo: Path) -> dict[str, object]:
    result = harness("health", str(repo), "--json")
    report = json.loads(result.stdout)
    return next(check for check in report["checks"] if check["id"] == "files.skill_profiles")


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        (
            {"profiles": {"core": {"skills": ["tdd"], "extra": True}}},
            "profiles.core: unexpected key 'extra'",
        ),
        ({"profiles": {"core": {"skills": []}}}, "profiles.core.skills: must not be empty"),
        ({"profiles": {"Core": {"skills": ["tdd"]}}}, "profiles: invalid name 'Core'"),
        (
            {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "missing"},
            "interactive: unknown profile 'missing'",
        ),
    ],
)
def test_update_refuses_a_schema_problem_without_touching_harness_files(
    tmp_path: Path, config: dict[str, object], problem: str
) -> None:
    repo = _init(tmp_path)
    _write_config(repo, config)
    before = _harness_files(repo)

    result = harness("update", str(repo))

    assert result.returncode == 2, result.stdout + result.stderr
    assert problem in result.stderr
    assert _harness_files(repo) == before
    check = _health_check(repo)
    assert check["status"] == "fail"
    assert problem in str(check["message"])


def test_update_refuses_a_skill_that_is_not_installed(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _write_config(repo, {"profiles": {"core": {"skills": ["tdd", "ghost"]}}})

    result = harness("update", str(repo))

    assert result.returncode == 2
    assert "profile 'core': skill 'ghost' is not installed in .harness/skills" in result.stderr


def test_update_refuses_a_hard_dependency_outside_the_profile(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _own_skill(repo, "mine", "Follow [the cycle](../tdd/SKILL.md).")
    _write_config(repo, {"profiles": {"core": {"skills": ["mine"]}}})

    result = harness("update", str(repo))

    assert result.returncode == 2
    assert (
        "profile 'core': skill 'mine' references ../tdd/ but 'tdd' is not in the profile"
        in result.stderr
    )


def test_update_prints_a_warning_for_a_soft_mention_and_respects_ignore_mentions(
    tmp_path: Path,
) -> None:
    repo = _init(tmp_path)
    _own_skill(repo, "mine", "Then run /tdd.")
    _write_config(repo, {"profiles": {"core": {"skills": ["mine"]}}})

    result = harness("update", str(repo))

    assert result.returncode == 0, result.stderr
    assert (
        "warning: profile 'core': skill 'mine' mentions /tdd outside the profile; "
        "add 'tdd' or list it in ignore_mentions"
    ) in result.stdout
    assert _health_check(repo)["status"] == "warn"

    _write_config(
        repo, {"profiles": {"core": {"skills": ["mine"], "ignore_mentions": ["tdd"]}}}
    )
    result = harness("update", str(repo))
    assert result.returncode == 0, result.stderr
    assert "warning:" not in result.stdout


def test_update_refuses_an_unknown_role(tmp_path: Path) -> None:
    repo = _init(tmp_path, "backend-orchestration")
    _write_config(
        repo,
        {"profiles": {"core": {"skills": ["tdd"]}}, "worker": {"roles": {"wizard": "core"}}},
    )
    before = _harness_files(repo)

    result = harness("update", str(repo))

    assert result.returncode == 2
    assert "worker.roles: unknown role 'wizard' (installed: " in result.stderr
    assert "developer" in result.stderr
    assert _harness_files(repo) == before


def test_adopt_refuses_an_invalid_config_before_writing(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    (repo / ".harness").mkdir(parents=True)
    git(repo, "init", "-b", "main")
    _write_config(repo, {"profiles": {"core": {"skills": ["ghost"]}}})

    result = harness("adopt", str(repo), "--capability", "engineering-suite")

    assert result.returncode == 2
    assert "skill 'ghost' is not installed" in result.stderr
    assert not (repo / ".harness/harness.lock").exists()


def test_init_refuses_an_invalid_config_before_writing(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    (repo / ".harness").mkdir(parents=True)
    git(repo, "init", "-b", "main")
    _write_config(repo, {"profiles": {"core": {"skills": []}}})

    result = harness("init", str(repo), "--capability", "engineering-suite")

    assert result.returncode == 2
    assert "profiles.core.skills: must not be empty" in result.stderr
    assert not (repo / "AGENTS.md").exists()
    assert not (repo / ".harness/harness.lock").exists()


def test_without_a_config_update_keeps_its_behavior_and_health_is_ok(
    tmp_path: Path,
) -> None:
    repo = _init(tmp_path)

    result = harness("update", str(repo))

    assert result.returncode == 0, result.stderr
    assert "warning:" not in result.stdout
    check = _health_check(repo)
    assert check["status"] == "ok"
    assert "не настроены" in str(check["message"])


def test_record_seed_baseline_skips_the_profile_check_and_leaves_skills_untouched(
    tmp_path: Path,
) -> None:
    # The --record-seed-baseline branch only rewrites harness.lock and installs no skill, so it
    # returns before the preflight (accepted design for #1313); health still reports the config.
    repo = _init(tmp_path)
    _write_config(repo, {"profiles": {"core": {"skills": []}}})
    skills_before = {
        name: digest
        for name, digest in _harness_files(repo).items()
        if name.startswith("skills/")
    }

    result = harness("update", str(repo), "--record-seed-baseline")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "skill-profiles.json" not in result.stdout + result.stderr
    skills_after = {
        name: digest
        for name, digest in _harness_files(repo).items()
        if name.startswith("skills/")
    }
    assert skills_after == skills_before
    assert _health_check(repo)["status"] == "fail"


PROFILES = ".harness/skill-profiles"
RESOLVED = ".harness/skill-profiles.lock.json"


def _profile_state(repo: Path) -> dict[str, object]:
    """Link targets and file bytes of the profile directories plus the resolved file."""
    state: dict[str, object] = {}
    root = repo / PROFILES
    if root.exists():
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(repo).as_posix()
            if path.is_symlink():
                state[relative] = ("link", os.readlink(path))
                continue
            if path.is_file():
                state[relative] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
    resolved = repo / RESOLVED
    if resolved.exists():
        state[RESOLVED] = ("file", resolved.read_bytes(), resolved.stat().st_mtime_ns)
    return state


def test_update_builds_the_profiles_and_a_repeated_update_changes_no_byte(
    tmp_path: Path,
) -> None:
    repo = _init(tmp_path)
    _write_config(repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"})

    first = harness("update", str(repo))
    assert first.returncode == 0, first.stderr
    built = _profile_state(repo)
    assert built[f"{PROFILES}/core/tdd"] == ("link", os.path.join("..", "..", "skills", "tdd"))
    assert f"{PROFILES}/core/REGISTRY.md" in built

    second = harness("update", str(repo))
    assert second.returncode == 0, second.stderr
    assert _profile_state(repo) == built


def test_the_resolved_file_has_the_resolver_format_and_digest(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _write_config(repo, {"profiles": {"core": {"skills": ["tdd"]}}})

    result = harness("update", str(repo))

    assert result.returncode == 0, result.stderr
    resolved = json.loads((repo / RESOLVED).read_text(encoding="utf-8"))
    assert list(resolved) == ["schema", "config_sha256", "profiles", "interactive", "worker"]
    core = resolved["profiles"]["core"]
    assert list(core) == ["skills", "skill_profile_sha256"]
    assert [list(skill) for skill in core["skills"]] == [["name", "path", "sha256"]]
    expected = skill_profiles.check(repo, orchestration_enabled=False)
    assert expected is not None
    assert resolved == expected.resolved
    assert (repo / RESOLVED).read_bytes() == skill_profiles.resolved_bytes(expected.resolved)


def test_an_invalid_config_after_a_build_keeps_the_built_bytes(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _write_config(repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"})
    assert harness("update", str(repo)).returncode == 0
    built = _profile_state(repo)
    _write_config(repo, {"profiles": {"core": {"skills": ["ghost"]}}})

    result = harness("update", str(repo))

    assert result.returncode == 2
    assert "skill 'ghost' is not installed" in result.stderr
    assert _profile_state(repo) == built


def _bytes_only(state: dict[str, object]) -> dict[str, object]:
    return {
        relative: entry[:2] if isinstance(entry, tuple) else entry
        for relative, entry in state.items()
    }


def test_update_and_health_fix_build_identical_bytes(tmp_path: Path) -> None:
    config = {
        "profiles": {
            "core": {"skills": ["tdd", "grill-me"]},
            "lean": {"skills": ["grill-me"]},
        },
        "interactive": "core",
    }
    by_update = _init(tmp_path / "a")
    by_fix = _init(tmp_path / "b")
    for repo in (by_update, by_fix):
        _write_config(repo, config)

    assert harness("update", str(by_update)).returncode == 0
    harness("health", str(by_fix), "--fix", "--json")

    built = _bytes_only(_profile_state(by_update))
    assert f"{PROFILES}/lean/REGISTRY.md" in built
    assert _bytes_only(_profile_state(by_fix)) == built
