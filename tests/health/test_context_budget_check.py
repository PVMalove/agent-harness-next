"""Проверка здоровья `files.context_budget`: бюджет стартового контекста даёт только ok или warn (R16)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness import context_budget
from harness.health import registry
from harness.health.checks.skills import check_context_budget
from harness.health.context import HealthContext


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(repo: Path) -> None:
    _write(repo, "CLAUDE.md", "# Claude\n\n@AGENTS.md\n" + "Claude rule line.\n" * 40)
    _write(repo, "AGENTS.md", "# Agents\n" + "Shared rule line.\n" * 20)
    _write(repo, ".claude/rules/a.md", "Rule A.\n" * 10)
    for name in ("alpha", "beta"):
        _write(
            repo,
            f".harness/skills/{name}/SKILL.md",
            f"---\nname: {name}\ndescription: Skill {name}.\n---\n",
        )


def _config(repo: Path, data: object) -> None:
    _write(repo, ".harness/skill-profiles.json", json.dumps(data))


def _context(repo: Path) -> HealthContext:
    return HealthContext(
        repo=repo,
        lock={"schema": 1, "capabilities": ["engineering-suite"], "files": {}},
        online=False,
    )


def _totals(repo: Path) -> dict[str, int]:
    measurement = context_budget.measure(repo, orchestration_enabled=False, home=None)
    return {cell.label(): cell.total_tokens for cell in measurement.cells}


def test_without_a_budget_the_check_is_ok_with_totals_and_a_hint(
    tmp_path: Path,
) -> None:
    _project(tmp_path)

    result = check_context_budget(_context(tmp_path))

    totals = _totals(tmp_path)
    assert result.status == "ok"
    assert f"claude/full {totals['claude/full']}" in result.message
    assert f"codex/full {totals['codex/full']}" in result.message
    assert "utf8-ascii-split-v3" in result.message
    assert (
        "бюджет не задан: задайте budget.total_tokens или budget.profiles"
        in result.message
    )
    assert ".harness/skill-profiles.json" in result.message
    assert result.fix is None


def test_a_budget_below_one_cell_warns_with_the_total_threshold_and_largest(
    tmp_path: Path,
) -> None:
    _project(tmp_path)
    codex_total = _totals(tmp_path)["codex/full"]
    _config(tmp_path, {"budget": {"total_tokens": codex_total}})

    result = check_context_budget(_context(tmp_path))

    claude_total = _totals(tmp_path)["claude/full"]
    assert result.status == "warn"
    assert f"claude/full: итог {claude_total} > порог {codex_total}" in result.message
    assert "codex/full" not in result.message
    largest = result.message.split("крупнейшие: ", 1)[1]
    assert largest.split(", ")[0].startswith("CLAUDE.md ")
    assert largest.count(", ") == 2
    assert result.fix is not None and result.fix.command is None
    assert "сократите крупнейшие источники" in result.fix.text


def test_a_budget_that_fits_is_ok_with_the_thresholds(tmp_path: Path) -> None:
    _project(tmp_path)
    _config(tmp_path, {"budget": {"total_tokens": 1_000_000}})

    result = check_context_budget(_context(tmp_path))

    assert result.status == "ok"
    assert "порог 1000000" in result.message


@pytest.mark.parametrize(
    "config",
    [
        {"profiles": {"core": {"skills": ["ghost"]}}, "budget": {"total_tokens": 1}},
        {"budget": {"total_tokens": 0}},
        "not an object",
    ],
)
def test_an_invalid_config_warns_and_never_fails(
    tmp_path: Path, config: object
) -> None:
    _project(tmp_path)
    _config(tmp_path, config)

    result = check_context_budget(_context(tmp_path))

    assert result.status == "warn"
    assert "не проверен" in result.message
    assert "files.skill_profiles" in result.message


def test_the_user_profile_is_left_out_of_the_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, home = tmp_path / "repo", tmp_path / "home"
    _project(repo)
    _write(home, ".claude/CLAUDE.md", "Personal rule line.\n" * 5000)
    monkeypatch.setenv("HOME", str(home))
    _config(repo, {"budget": {"total_tokens": max(_totals(repo).values())}})

    result = check_context_budget(_context(repo))

    assert result.status == "ok"


def test_the_check_follows_the_skill_profiles_check_without_a_fixer() -> None:
    ids = [check_id for check_id, _ in registry.REGISTRY]
    assert ids[ids.index("files.skill_profiles") + 1] == "files.context_budget"
    assert "files.context_budget" not in registry.FIXERS
