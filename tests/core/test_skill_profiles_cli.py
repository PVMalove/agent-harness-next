"""`harness init|adopt|update` stop with exit code 2 on an invalid `.harness/skill-profiles.json` (ADR 0044)."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from harness import skill_profiles
from harness.uninstall import CONFIRM_WORD, apply_uninstall, plan_uninstall
from tests.core.test_uninstall import copy_installed_repo, git, harness

CONFIG = ".harness/skill-profiles.json"


_TEMPLATE_CACHE: dict[tuple[str, ...], Path] = {}


def _init(tmp_path: Path, *capabilities: str) -> Path:
    key = tuple(capabilities) if capabilities else ("engineering-suite",)
    template = _TEMPLATE_CACHE.get(key)
    if template is None:
        base = Path(tempfile.mkdtemp(prefix="skill-profiles-template-"))
        atexit.register(shutil.rmtree, base, ignore_errors=True)
        template = base / "project"
        template.mkdir(parents=True)
        git(template, "init", "-b", "main")
        flags = [arg for name in key for arg in ("--capability", name)]
        result = harness("init", str(template), *flags)
        assert result.returncode == 0, result.stderr
        _TEMPLATE_CACHE[key] = template
    return copy_installed_repo(template, tmp_path / "project")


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
        if path.is_file()
        and not path.is_symlink()
        # The runtime state (logs, scratch) is no harness file: a refusal journals itself there.
        and ".sandboxes" not in path.relative_to(root).parts
    }


def _health_check(repo: Path) -> dict[str, object]:
    result = harness("health", str(repo), "--json")
    report = json.loads(result.stdout)
    return next(
        check for check in report["checks"] if check["id"] == "files.skill_profiles"
    )


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        (
            {"profiles": {"core": {"skills": ["tdd"], "extra": True}}},
            "profiles.core: unexpected key 'extra'",
        ),
        (
            {"profiles": {"core": {"skills": []}}},
            "profiles.core.skills: must not be empty",
        ),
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
    assert (
        "profile 'core': skill 'ghost' is not installed in .harness/skills"
        in result.stderr
    )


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
        {
            "profiles": {"core": {"skills": ["tdd"]}},
            "worker": {"roles": {"wizard": "core"}},
        },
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
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )

    first = harness("update", str(repo))
    assert first.returncode == 0, first.stderr
    built = _profile_state(repo)
    assert built[f"{PROFILES}/core/tdd"] == (
        "link",
        os.path.join("..", "..", "skills", "tdd"),
    )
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
    assert list(resolved) == [
        "schema",
        "config_sha256",
        "profiles",
        "interactive",
        "worker",
    ]
    core = resolved["profiles"]["core"]
    assert list(core) == ["skills", "skill_profile_sha256"]
    assert [list(skill) for skill in core["skills"]] == [["name", "path", "sha256"]]
    expected = skill_profiles.check(repo, orchestration_enabled=False)
    assert expected is not None
    assert resolved == expected.resolved
    assert (repo / RESOLVED).read_bytes() == skill_profiles.resolved_bytes(
        expected.resolved
    )


def test_an_invalid_config_after_a_build_keeps_the_built_bytes(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )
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


@pytest.mark.parametrize(
    ("raw", "managed"),
    [
        ("../.harness/skills", True),
        ("../.harness/skill-profiles/core", True),
        ("..\\.harness\\skill-profiles\\core", True),
        ("../.harness/skill-profiles/Core", False),
        ("../.harness/skill-profiles/core/alpha", False),
        ("../elsewhere", False),
    ],
)
def test_managed_discovery_targets(raw: str, managed: bool) -> None:
    if "\\" in raw and os.sep != "\\":
        managed = False
    assert skill_profiles.is_managed_discovery_target(raw) is managed


def test_expected_discovery_target_follows_the_resolved_file(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    assert skill_profiles.expected_discovery_target(repo) == "../.harness/skills"
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )
    skill_profiles.build(repo, orchestration_enabled=False)
    assert (
        skill_profiles.expected_discovery_target(repo)
        == "../.harness/skill-profiles/core"
    )
    assert skill_profiles.discovery_target(None) == "../.harness/skills"
    assert skill_profiles.discovery_target("lean") == "../.harness/skill-profiles/lean"


DISCOVERY = (".agents/skills", ".claude/skills")


def _links(repo: Path) -> dict[str, str]:
    return {
        relative: os.readlink(repo / relative).replace(os.sep, "/")
        for relative in DISCOVERY
    }


def test_discovery_links_follow_interactive_and_return_to_the_whole_set(
    tmp_path: Path,
) -> None:
    repo = _init(tmp_path)
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )

    assert harness("update", str(repo)).returncode == 0
    assert _links(repo) == dict.fromkeys(DISCOVERY, "../.harness/skill-profiles/core")
    assert (repo / ".claude/skills/tdd/SKILL.md").is_file()
    assert not (repo / ".claude/skills/grill-me").exists()
    checks = json.loads(harness("health", str(repo), "--json").stdout)["checks"]
    assert (
        next(c for c in checks if c["id"] == "files.discovery_links")["status"] == "ok"
    )

    _write_config(repo, {"profiles": {"core": {"skills": ["tdd"]}}})
    assert harness("update", str(repo)).returncode == 0
    assert _links(repo) == dict.fromkeys(DISCOVERY, "../.harness/skills")
    checks = json.loads(harness("health", str(repo), "--json").stdout)["checks"]
    assert (
        next(c for c in checks if c["id"] == "files.discovery_links")["status"] == "ok"
    )


@pytest.mark.parametrize("kind", ["foreign-link", "directory"])
def test_update_does_not_replace_a_foreign_discovery_path(
    tmp_path: Path, kind: str
) -> None:
    repo = _init(tmp_path)
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )
    path = repo / ".claude/skills"
    path.unlink()
    if kind == "directory":
        path.mkdir()
        (path / "mine.md").write_text("own\n", encoding="utf-8")
    else:
        (repo / "elsewhere").mkdir()
        path.symlink_to(os.path.join("..", "elsewhere"), target_is_directory=True)

    result = harness("update", str(repo))

    assert result.returncode != 0
    assert str(path) in result.stderr
    if kind == "directory":
        assert (path / "mine.md").is_file()
    else:
        assert os.readlink(path) == os.path.join("..", "elsewhere")


def test_the_schema_is_installed_as_a_managed_file(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    schema = repo / ".harness/skill-profiles.schema.json"
    source = (
        Path(__file__).resolve().parents[2]
        / "harness/project/skill-profiles.schema.json"
    )

    assert schema.read_bytes() == source.read_bytes()
    lock = json.loads((repo / ".harness/harness.lock").read_text(encoding="utf-8"))
    assert ".harness/skill-profiles.schema.json" in lock["files"]


def test_uninstall_leaves_no_profile_artifacts(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _write_config(
        repo, {"profiles": {"core": {"skills": ["tdd"]}}, "interactive": "core"}
    )
    assert harness("update", str(repo)).returncode == 0

    plan = plan_uninstall(repo)
    assert plan["blocked"] is None
    assert {"kind": "link", "path": ".claude/skills", "backup": False} in plan["remove"]
    assert ".harness/skill-profiles.json" in plan["backup"]
    assert not any(
        relative.startswith(".harness/skill-profiles/")
        or relative
        in (".harness/skill-profiles.lock.json", ".harness/skill-profiles.schema.json")
        for relative in plan["backup"]
    )
    result = apply_uninstall(repo, plan, confirm=CONFIRM_WORD)

    assert result["failed"] == []
    for relative in (
        PROFILES,
        RESOLVED,
        ".harness/skill-profiles.schema.json",
        *DISCOVERY,
    ):
        path = repo / relative
        assert not path.exists() and not path.is_symlink(), relative
