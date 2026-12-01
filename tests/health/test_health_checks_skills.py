"""Проверка здоровья `files.skill_profiles` (ADR 0044)."""

from __future__ import annotations

import json
from pathlib import Path

from harness.health import registry
from harness.health.checks.skills import check_skill_profiles
from harness.health.context import HealthContext


def _skill(repo: Path, name: str, body: str) -> None:
    root = repo / ".harness/skills" / name
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(f"---\nname: {name}\n---\n{body}\n", encoding="utf-8")


def _config(repo: Path, data: object) -> None:
    (repo / ".harness").mkdir(exist_ok=True)
    (repo / ".harness/skill-profiles.json").write_text(json.dumps(data), encoding="utf-8")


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
        {"profiles": {"core": {"skills": ["tdd"]}}, "worker": {"roles": {"wizard": "core"}}},
    )
    result = check_skill_profiles(
        _context(tmp_path, ["engineering-suite", "backend-orchestration"])
    )
    assert result.status == "fail"
    assert "worker.roles: unknown role 'wizard' (installed: developer)" in result.message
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
    result = check_skill_profiles(_context(tmp_path, ["engineering-suite"]))
    assert result.status == "ok"
    assert result.message == "профили скиллов корректны, профилей: 1"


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
