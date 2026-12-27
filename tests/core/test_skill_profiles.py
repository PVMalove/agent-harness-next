"""Схема, сканер зависимостей и resolver профилей скиллов (`harness/skill_profiles.py`, ADR 0044)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness import skill_profiles
from harness.orchestration.contract import ROLE_CONTRACT_STEMS

_REPO_ROOT = Path(__file__).resolve().parents[2]

ALPHA = b"---\nname: alpha\n---\nSee [dep](../beta/SKILL.md).\n"
BETA = b"---\nname: beta\n---\nThen run /gamma.\n"
GAMMA = b"---\nname: gamma\n---\nNothing else.\n"


def _tree() -> dict[str, dict[str, bytes]]:
    return {
        "alpha": {"SKILL.md": ALPHA},
        "beta": {"SKILL.md": BETA},
        "gamma": {"SKILL.md": GAMMA},
    }


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            {"profiles": {"core": {"skills": ["alpha"], "extra": 1}}},
            "profiles.core: unexpected key 'extra'",
        ),
        (
            {"profiles": {"core": {"skills": []}}},
            "profiles.core.skills: must not be empty",
        ),
        (
            {"profiles": {"Bad_Name": {"skills": ["alpha"]}}},
            "profiles: invalid name 'Bad_Name'",
        ),
        (
            {"profiles": {"core": {"skills": ["alpha"]}}, "interactive": "q"},
            "interactive: unknown profile 'q'",
        ),
        ({"surprise": True}, "skill-profiles.json: unexpected key 'surprise'"),
        (
            {"profiles": {"core": {"skills": ["alpha", "alpha"]}}},
            "profiles.core.skills: duplicate 'alpha'",
        ),
        (
            {"profiles": {"core": {"skills": ["alpha"]}}, "worker": {"default": "x"}},
            "worker.default: unknown profile 'x'",
        ),
        (
            {
                "profiles": {"core": {"skills": ["alpha"]}},
                "budget": {"total_tokens": 0},
            },
            "budget.total_tokens: must be an integer >= 1",
        ),
        (
            {"context_window_tokens": True},
            "context_window_tokens: must be an integer >= 1",
        ),
        (
            {
                "profiles": {"core": {"skills": ["alpha"]}},
                "budget": {"profiles": {"x": 5}},
            },
            "budget.profiles: unknown profile 'x'",
        ),
    ],
)
def test_validate_config_reports_each_schema_problem(
    config: dict[str, object], expected: str
) -> None:
    assert expected in skill_profiles.validate_config(config)


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            {"profiles": {"core\n": {"skills": ["alpha"]}}},
            "profiles: invalid name 'core\\n'",
        ),
        (
            {"profiles": {"core": {"skills": ["alpha\n"]}}},
            "profiles.core.skills: invalid name 'alpha\\n'",
        ),
        (
            {
                "profiles": {
                    "core": {"skills": ["alpha"], "ignore_mentions": ["beta\n"]}
                }
            },
            "profiles.core.ignore_mentions: invalid name 'beta\\n'",
        ),
        (
            {
                "profiles": {"core": {"skills": ["alpha"]}},
                "worker": {"roles": {"qa\n": "core"}},
            },
            "worker.roles: invalid name 'qa\\n'",
        ),
    ],
)
def test_validate_config_rejects_a_name_with_a_trailing_newline(
    config: dict[str, object], expected: str
) -> None:
    assert expected in skill_profiles.validate_config(config)


def test_validate_config_collects_every_problem_at_once() -> None:
    config = {
        "profiles": {"core": {"skills": [], "x": 1}},
        "interactive": "missing",
    }
    problems = skill_profiles.validate_config(config)
    assert "profiles.core: unexpected key 'x'" in problems
    assert "profiles.core.skills: must not be empty" in problems
    assert "interactive: unknown profile 'missing'" in problems


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"budget": {"total_tokens": 40000}},
        {
            "$schema": "./skill-profiles.schema.json",
            "profiles": {"core": {"skills": ["alpha"], "ignore_mentions": ["gamma"]}},
            "interactive": "core",
            "worker": {"default": "core", "roles": {"developer": "core"}},
            "budget": {"total_tokens": 40000, "profiles": {"core": 12000}},
            "context_window_tokens": 200000,
        },
    ],
)
def test_validate_config_accepts_valid_files(config: dict[str, object]) -> None:
    assert skill_profiles.validate_config(config) == []


def test_validate_config_rejects_a_non_object() -> None:
    assert skill_profiles.validate_config(["profiles"]) == [
        "skill-profiles.json: must be a JSON object"
    ]


def test_scan_dependencies_splits_hard_references_from_soft_mentions() -> None:
    files = {"SKILL.md": b"see [x](../dep/SKILL.md) then /other"}
    assert skill_profiles.scan_dependencies("me", files, {"me", "dep", "other"}) == (
        frozenset({"dep"}),
        frozenset({"other"}),
    )


def test_scan_dependencies_ignores_paths_self_and_unknown_names() -> None:
    files = {
        "SKILL.md": (
            b"Read .harness/skills/dep/SKILL.md and docs/tasks/x.md; "
            b"run /me and /unknown; see ../me/ and ../dep/ and /dep."
        ),
        "references/bin.dat": b"\xff\xfe../other/",
    }
    hard, soft = skill_profiles.scan_dependencies(
        "me", files, {"me", "dep", "tasks", "other"}
    )
    assert hard == frozenset({"dep"})
    assert soft == frozenset()


def test_resolve_rejects_a_skill_that_is_not_installed() -> None:
    config = {"profiles": {"core": {"skills": ["alpha", "ghost"]}}}
    resolution = skill_profiles.resolve(config, _tree(), None)
    assert (
        "profile 'core': skill 'ghost' is not installed in .harness/skills"
        in resolution.errors
    )
    assert resolution.resolved == {}


def test_resolve_rejects_a_hard_dependency_outside_the_profile() -> None:
    config = {"profiles": {"core": {"skills": ["alpha"]}}}
    resolution = skill_profiles.resolve(config, _tree(), None)
    assert resolution.errors == (
        "profile 'core': skill 'alpha' references ../beta/ but 'beta' is not in the profile",
    )


def test_resolve_warns_about_a_soft_mention_and_ignore_mentions_silences_it() -> None:
    config = {"profiles": {"core": {"skills": ["alpha", "beta"]}}}
    resolution = skill_profiles.resolve(config, _tree(), None)
    assert resolution.errors == ()
    assert resolution.warnings == (
        "profile 'core': skill 'beta' mentions /gamma outside the profile; "
        "add 'gamma' or list it in ignore_mentions",
    )

    config["profiles"]["core"]["ignore_mentions"] = ["gamma"]
    assert skill_profiles.resolve(config, _tree(), None).warnings == ()


def test_resolve_skips_the_worker_section_without_backend_orchestration() -> None:
    config = {
        "profiles": {"core": {"skills": ["gamma"]}},
        "worker": {"default": "core", "roles": {"developer": "core"}},
    }
    resolution = skill_profiles.resolve(config, _tree(), None)
    assert resolution.errors == ()
    assert resolution.warnings == (
        "worker section does not apply: backend-orchestration is not installed",
    )
    assert resolution.resolved["worker"] is None


def test_resolve_rejects_an_unknown_role() -> None:
    config = {
        "profiles": {"core": {"skills": ["gamma"]}},
        "worker": {"roles": {"wizard": "core"}},
    }
    resolution = skill_profiles.resolve(config, _tree(), {"developer", "qa"})
    assert resolution.errors == (
        "worker.roles: unknown role 'wizard' (installed: developer, qa)",
    )


def test_resolve_builds_the_resolved_structure_and_role_lookup() -> None:
    config = {
        "profiles": {
            "core": {"skills": ["gamma"]},
            "full": {"skills": ["beta", "alpha", "gamma"]},
        },
        "interactive": "full",
        "worker": {"default": "core", "roles": {"developer": "full"}},
    }
    resolution = skill_profiles.resolve(config, _tree(), {"developer", "qa"})
    assert resolution.errors == () and resolution.warnings == ()
    resolved = resolution.resolved
    assert resolved["schema"] == 1
    assert resolved["interactive"] == "full"
    assert (
        resolved["config_sha256"]
        == hashlib.sha256(skill_profiles.canonical_json(config)).hexdigest()
    )
    assert [entry["name"] for entry in resolved["profiles"]["full"]["skills"]] == [
        "alpha",
        "beta",
        "gamma",
    ]
    assert resolved["profiles"]["core"]["skills"] == [
        {
            "name": "gamma",
            "path": ".harness/skills/gamma",
            "sha256": hashlib.sha256(GAMMA).hexdigest(),
        }
    ]
    assert skill_profiles.profile_for_role(resolved, "developer") == "full"
    assert skill_profiles.profile_for_role(resolved, "qa") == "core"


def test_skill_profile_sha256_matches_the_golden_value() -> None:
    config = {"profiles": {"full": {"skills": ["gamma", "beta", "alpha"]}}}
    resolution = skill_profiles.resolve(config, _tree(), None)
    actual = resolution.resolved["profiles"]["full"]["skill_profile_sha256"]

    payload = {
        "profile": "full",
        "skills": [
            {"name": name, "sha256": hashlib.sha256(content).hexdigest()}
            for name, content in (("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA))
        ],
    }
    recomputed = hashlib.sha256(
        json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    assert actual == recomputed
    assert actual == GOLDEN_FULL_SHA256


GOLDEN_FULL_SHA256 = "147056258c3ebca30acbf981e4bf236e82955531e2322ebf43c5bd9259286226"


def test_resolve_ignores_environment_variables_naming_another_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = {
        "profiles": {
            "core": {"skills": ["gamma"]},
            "other": {"skills": ["alpha", "beta"]},
        },
        "interactive": "core",
        "worker": {"default": "core"},
    }
    before = skill_profiles.resolve(config, _tree(), {"developer"})
    monkeypatch.setenv("HARNESS_SKILL_PROFILE", "other")
    monkeypatch.setenv("HARNESS_INTERACTIVE_PROFILE", "other")
    after = skill_profiles.resolve(config, _tree(), {"developer"})
    assert after == before
    assert after.resolved["interactive"] == "core"
    assert skill_profiles.profile_for_role(after.resolved, "developer") == "core"


def test_role_contract_stems_match_the_orchestration_contract() -> None:
    assert skill_profiles.ROLE_CONTRACT_STEMS == ROLE_CONTRACT_STEMS


def test_hand_written_validator_mirrors_the_json_schema() -> None:
    schema = json.loads(
        (_REPO_ROOT / "harness/project/skill-profiles.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == skill_profiles.TOP_LEVEL_KEYS
    profile = schema["definitions"]["profile"]
    assert set(profile["properties"]) == {"skills", "ignore_mentions"}
    assert profile["required"] == ["skills"]
    assert (
        schema["definitions"]["name"]["pattern"] == skill_profiles.NAME_PATTERN.pattern
    )
    assert set(schema["properties"]["worker"]["properties"]) == {"default", "roles"}
    assert set(schema["properties"]["budget"]["properties"]) == {
        "total_tokens",
        "profiles",
    }


def test_planned_skills_and_roles_come_from_the_package_and_project_skills(
    tmp_path: Path,
) -> None:
    own = tmp_path / ".harness/skills/own"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_bytes(b"own")
    stale = tmp_path / ".harness/skills/stale"
    stale.mkdir(parents=True)
    (stale / "SKILL.md").write_bytes(b"stale")
    package = {
        ".harness/skills/alpha/SKILL.md": ALPHA,
        ".harness/skills/alpha/references/x.md": b"x",
        ".harness/skills/REGISTRY.md": b"registry",
        ".harness/orchestration/roles/common.md": b"",
        ".harness/orchestration/roles/developer.md": b"",
        ".harness/orchestration/roles/references/developer-retry.md": b"",
    }
    skills = skill_profiles.planned_skills(
        tmp_path, package, previous_managed={"stale"}
    )
    assert skills == {
        "alpha": {"SKILL.md": ALPHA, "references/x.md": b"x"},
        "own": {"SKILL.md": b"own"},
    }
    assert skill_profiles.planned_roles(package) == frozenset({"developer"})
    assert (
        skill_profiles.planned_roles({".harness/skills/alpha/SKILL.md": ALPHA}) is None
    )


def test_preflight_without_a_config_returns_none(tmp_path: Path) -> None:
    assert skill_profiles.preflight(tmp_path, {}, previous_managed=set()) is None


def test_preflight_remedy_names_only_files_of_the_target_project(
    tmp_path: Path,
) -> None:
    config = tmp_path / skill_profiles.CONFIG_REL
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({"profiles": {"core": {"skills": []}}}), encoding="utf-8"
    )

    with pytest.raises(skill_profiles.SkillProfileError) as raised:
        skill_profiles.preflight(tmp_path, {}, previous_managed=set())

    assert "profiles.core.skills: must not be empty" in raised.value.message
    assert ".harness/skill-profiles.json" in raised.value.remedy
    assert "harness/project/" not in raised.value.remedy


def test_disk_roles_includes_valid_project_roles_and_reports_problems(tmp_path: Path) -> None:
    builtin = tmp_path / ".harness/orchestration/roles"
    builtin.mkdir(parents=True)
    (builtin / "developer.md").write_text(
        "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
        encoding="utf-8",
    )
    project = tmp_path / ".harness/roles"
    project.mkdir(parents=True)
    (project / "auditor.md").write_text(
        "---\nname: auditor\nmode: read-only\ntools:\n  - Read\n  - Bash\nrequired_resources: []\n---\n",
        encoding="utf-8",
    )
    assert skill_profiles.disk_roles(tmp_path) == frozenset({"developer", "auditor"})
    roles, deps, problems = skill_profiles.role_inventory(tmp_path)
    assert roles == frozenset({"developer", "auditor"})
    assert deps["auditor"] == ()
    assert problems == []

    # Invalid read-only project role declaring write tool
    (project / "bad.md").write_text(
        "---\nname: bad\nmode: read-only\ntools:\n  - Read\n  - Write\n---\n",
        encoding="utf-8",
    )
    roles, deps, problems = skill_profiles.role_inventory(tmp_path)
    assert "bad" not in roles
    assert any("write tool" in p for p in problems)
