"""Проверка здоровья `files.skill_profiles` (ADR 0044)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness import skill_profiles
from harness.health import registry, runtime_contract
from harness.health.checks import skills as skills_check
from harness.health.checks.skills import check_skill_profiles, fix_skill_profiles
from harness.health.context import HealthContext
from harness.health.hook_catalog import runtimes


def _skill(repo: Path, name: str, body: str) -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Skill {name}.\n---\n{body}\n",
        encoding="utf-8",
    )


def _config(repo: Path, data: object) -> None:
    (repo / ".harness").mkdir(exist_ok=True)
    (repo / ".harness/skill-profiles.json").write_text(
        json.dumps(data), encoding="utf-8"
    )


def _context(repo: Path, capabilities: list[str]) -> HealthContext:
    return HealthContext(
        repo=repo,
        lock={"schema": 1, "capabilities": capabilities, "files": {}},
        online=False,
    )


def test_without_a_config_the_check_is_ok(tmp_path: Path) -> None:
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert result.status == "ok"
    assert "не настроены" in result.message


def test_a_worker_section_without_backend_orchestration_warns(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(
        tmp_path,
        {"profiles": {"core": {"skills": ["tdd"]}}, "worker": {"default": "core"}},
    )
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert result.status == "warn"
    assert "worker section does not apply" in result.message


def test_an_unknown_role_fails_with_backend_orchestration(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    roles = tmp_path / ".harness/orchestration/roles"
    roles.mkdir(parents=True)
    (roles / "common.md").write_text("", encoding="utf-8")
    (roles / "developer.md").write_text("", encoding="utf-8")
    _config(
        tmp_path,
        {
            "profiles": {"core": {"skills": ["tdd"]}},
            "worker": {"roles": {"wizard": "core"}},
        },
    )
    result = check_skill_profiles(
        _context(tmp_path, ["engineering-suite", "backend-orchestration"])
    )
    assert result.status == "fail"
    assert (
        "worker.roles: unknown role 'wizard' (installed: developer)" in result.message
    )
    assert result.fix is not None


def test_a_soft_mention_warns_and_ignore_mentions_silences_it(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Then run /grilling.")
    _skill(tmp_path, "grilling", "Ask questions.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert result.status == "warn"
    assert "mentions /grilling outside the profile" in result.message

    _config(
        tmp_path,
        {"profiles": {"core": {"skills": ["tdd"], "ignore_mentions": ["grilling"]}}},
    )
    skill_profiles.build(tmp_path, orchestration_enabled=False)
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert "mentions /grilling" not in result.message
    assert result.message.startswith("изоляция не гарантирована для runtime claude")
    assert result.fix is None


def test_schema_problems_fail_with_the_whole_list(tmp_path: Path) -> None:
    _config(tmp_path, {"profiles": {"core": {"skills": []}}, "interactive": "q"})
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert result.status == "fail"
    assert "profiles.core.skills: must not be empty" in result.message
    assert "interactive: unknown profile 'q'" in result.message
    assert result.fix is not None
    assert ".harness/skill-profiles.json" in result.fix.text
    assert "harness/project/" not in result.fix.text


def test_the_check_is_registered_right_after_the_skill_registry() -> None:
    ids = [check_id for check_id, _ in registry.REGISTRY]
    assert ids[ids.index("files.skill_registry") + 1] == "files.skill_profiles"


def test_a_config_that_is_not_built_warns_with_harness_update(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})

    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))

    assert result.status == "warn"
    assert ".harness/skill-profiles/core/tdd" in result.message
    assert ".harness/skill-profiles.lock.json" in result.message
    assert result.fix is not None
    assert result.fix.command is not None
    assert "update" in result.fix.command


def test_leftover_artifacts_without_a_config_warn(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})
    skill_profiles.build(tmp_path, orchestration_enabled=False)
    (tmp_path / ".harness/skill-profiles.json").unlink()

    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))

    assert result.status == "warn"
    assert ".harness/skill-profiles.lock.json" in result.message
    assert result.fix is not None


def test_the_fixer_rebuilds_a_drifted_profile_and_leaves_a_failure_alone(
    tmp_path: Path,
) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})
    context = _context(tmp_path, ["engineering-suite"])

    applied = fix_skill_profiles(context, check_skill_profiles(context))

    assert applied is not None
    assert (tmp_path / ".harness/skill-profiles/core/REGISTRY.md").is_file()
    assert check_skill_profiles(context).fix is None
    assert fix_skill_profiles(context, check_skill_profiles(context)) is None

    _config(tmp_path, {"profiles": {"core": {"skills": ["ghost"]}}})
    failed = check_skill_profiles(context)
    assert failed.status == "fail"
    assert fix_skill_profiles(context, failed) is None
    assert (tmp_path / ".harness/skill-profiles/core/tdd").is_symlink()


def test_the_fixer_is_registered() -> None:
    assert registry.FIXERS["files.skill_profiles"] is fix_skill_profiles


ISOLATION_WARNING = "изоляция не гарантирована для runtime"


def test_a_profile_warns_that_isolation_is_not_guaranteed_for_claude_only(
    tmp_path: Path,
) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})
    skill_profiles.build(tmp_path, orchestration_enabled=False)

    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))

    assert result.status == "warn"
    assert f"{ISOLATION_WARNING} claude" in result.message
    assert "codex" not in result.message
    assert result.fix is None


def test_a_budget_without_profiles_gives_no_isolation_warning(tmp_path: Path) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"budget": {"total_tokens": 1000}})
    skill_profiles.build(tmp_path, orchestration_enabled=False)

    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))

    assert result.status == "ok"
    assert ISOLATION_WARNING not in result.message


def test_isolation_follows_the_runtime_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _skill(tmp_path, "tdd", "Write a test.")
    _config(tmp_path, {"profiles": {"core": {"skills": ["tdd"]}}})
    skill_profiles.build(tmp_path, orchestration_enabled=False)
    verified = runtime_contract.ProfileIsolation(runtime_contract.ISOLATION_VERIFIED)
    unverified = runtime_contract.ProfileIsolation(
        runtime_contract.ISOLATION_NOT_GUARANTEED, "причина"
    )
    adapters = tuple(
        dataclasses.replace(
            adapter,
            profile_isolation=unverified if adapter.runtime == "codex" else verified,
        )
        for adapter in runtime_contract.NATIVE_ADAPTERS
    )
    monkeypatch.setattr(skills_check, "NATIVE_ADAPTERS", adapters)

    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))

    assert result.status == "warn"
    assert result.message == f"{ISOLATION_WARNING} codex: причина"


def test_the_runtime_contract_records_the_spike_facts() -> None:
    adapters = runtime_contract.NATIVE_ADAPTER_BY_RUNTIME
    # Свои команды проекта harness подключает рядом с hooks, у Claude Code — в общем файле. `grok`
    # берёт их оттуда же.
    configs = {ai.runtime: ai.config for ai in runtimes() if not ai.launched_as}
    shared = configs | {"claude": ".claude/settings.json"}
    assert {name: item.config for name, item in adapters.items()} == shared
    claude, codex, cursor = adapters["claude"], adapters["codex"], adapters["cursor"]
    assert claude.invocation_hides_metadata and codex.invocation_hides_metadata
    assert claude.profile_isolation is not None
    assert claude.profile_isolation.status == runtime_contract.ISOLATION_NOT_GUARANTEED
    assert claude.profile_isolation.reason
    assert codex.profile_isolation == runtime_contract.ProfileIsolation(
        runtime_contract.ISOLATION_VERIFIED
    )
    assert cursor.profile_isolation is None and cursor.start_context is None
    assert not cursor.invocation_hides_metadata
    assert claude.start_context == runtime_contract.StartContext(
        "CLAUDE.md",
        expand_imports=True,
        agents_dir=".claude/agents",
        outside_context_paths=("~/.claude/CLAUDE.md", "~/.claude/skills"),
    )
    assert codex.start_context == runtime_contract.StartContext(
        "AGENTS.md",
        expand_imports=False,
        agents_dir=None,
        outside_context_paths=("~/.agents/skills",),
    )
