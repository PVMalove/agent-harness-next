"""Оценка стартового контекста по runtime и профилям скиллов: `harness context-budget` (ADR 0044, R15)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness import context_budget
from harness.health import runtime_contract
from harness.token_estimator import (
    TOKEN_ESTIMATOR_VERSION,
    estimate_tokens,
    estimate_tokens_for_counts,
    utf8_byte_counts,
)
from tests.core.test_uninstall import harness


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _skill(repo: Path, name: str, extra: str = "") -> None:
    _write(
        repo,
        f".harness/skills/{name}/SKILL.md",
        f"---\nname: {name}\ndescription: Skill {name}.\n{extra}---\n\nBody of {name}.\n",
    )


def _fixture(repo: Path) -> None:
    _write(
        repo,
        "CLAUDE.md",
        "# Claude\n\n@AGENTS.md\n\nMail user@example.com, inline `@docs/inline.md`.\n\n"
        "```\n@docs/fenced.md\n```\n\nSee @docs/guide.md.\n",
    )
    _write(repo, "AGENTS.md", "# Agents\n\nBack to @CLAUDE.md here.\n")
    _write(repo, "docs/guide.md", "Guide text.\n")
    _write(repo, "docs/fenced.md", "Never imported.\n")
    _write(repo, "docs/inline.md", "Never imported.\n")
    _write(repo, ".claude/rules/a.md", "Rule A.\n")
    _write(repo, ".claude/rules/nested/b.md", "Not a top-level rule.\n")
    _write(
        repo,
        ".claude/agents/x.md",
        "---\nname: x\ndescription: Agent x.\n---\n\nLong agent prompt.\n",
    )
    _skill(repo, "alpha")
    _skill(repo, "hidden", "disable-model-invocation: true\n")
    _skill(repo, "quiet")
    _write(
        repo,
        ".harness/skills/quiet/agents/openai.yaml",
        "interface:\n  display_name: Quiet\npolicy:\n  allow_implicit_invocation: false\n",
    )


def _file_tokens(repo: Path, relative: str) -> int:
    return estimate_tokens_for_counts(*utf8_byte_counts((repo / relative).read_bytes()))


def _cell(
    measurement: context_budget.Measurement, runtime: str, scope: str
) -> context_budget.Cell:
    return next(
        cell
        for cell in measurement.cells
        if cell.runtime == runtime and cell.scope == scope
    )


def _rows(cell: context_budget.Cell) -> list[tuple[str, str, int, bool]]:
    return [
        (source.kind, source.path, source.tokens, source.hidden)
        for source in cell.sources
    ]


def test_the_composition_of_each_runtime_follows_a3(tmp_path: Path) -> None:
    _fixture(tmp_path)

    measurement = context_budget.measure(
        tmp_path, orchestration_enabled=False, home=None
    )

    assert [(cell.runtime, cell.scope) for cell in measurement.cells] == [
        ("claude", "full"),
        ("codex", "full"),
        ("gemini", "full"),
        ("antigravity", "full"),
    ]
    meta = estimate_tokens
    assert _rows(_cell(measurement, "claude", "full")) == [
        ("instructions", "CLAUDE.md", _file_tokens(tmp_path, "CLAUDE.md"), False),
        ("import", "AGENTS.md", _file_tokens(tmp_path, "AGENTS.md"), False),
        ("import", "docs/guide.md", _file_tokens(tmp_path, "docs/guide.md"), False),
        (
            "rule",
            ".claude/rules/a.md",
            _file_tokens(tmp_path, ".claude/rules/a.md"),
            False,
        ),
        ("skill", ".harness/skills/alpha/SKILL.md", meta("alpha: Skill alpha."), False),
        ("skill", ".harness/skills/hidden/SKILL.md", 0, True),
        ("skill", ".harness/skills/quiet/SKILL.md", meta("quiet: Skill quiet."), False),
        ("agent", ".claude/agents/x.md", meta("x: Agent x."), False),
    ]
    assert _rows(_cell(measurement, "codex", "full")) == [
        ("instructions", "AGENTS.md", _file_tokens(tmp_path, "AGENTS.md"), False),
        (
            "rule",
            ".claude/rules/a.md",
            _file_tokens(tmp_path, ".claude/rules/a.md"),
            False,
        ),
        ("skill", ".harness/skills/alpha/SKILL.md", meta("alpha: Skill alpha."), False),
        (
            "skill",
            ".harness/skills/hidden/SKILL.md",
            meta("hidden: Skill hidden."),
            False,
        ),
        ("skill", ".harness/skills/quiet/SKILL.md", 0, True),
    ]
    claude = _cell(measurement, "claude", "full")
    assert claude.total_tokens == sum(source.tokens for source in claude.sources)
    assert claude.budget_tokens is None
    assert [source.path for source in claude.largest()][0] == "CLAUDE.md"
    assert measurement.config_problems == ()


def test_hidden_skills_count_only_where_the_runtime_marks_the_hiding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fixture(tmp_path)
    adapters = tuple(
        dataclasses.replace(adapter, invocation_hides_metadata=False)
        for adapter in runtime_contract.NATIVE_ADAPTERS
    )
    monkeypatch.setattr(context_budget, "NATIVE_ADAPTERS", adapters)

    measurement = context_budget.measure(
        tmp_path, orchestration_enabled=False, home=None
    )

    hidden = [
        source
        for cell in measurement.cells
        for source in cell.sources
        if source.kind == "skill" and (source.hidden or source.tokens == 0)
    ]
    assert hidden == []


def test_profiles_give_a_cell_per_runtime_and_scope_with_the_window_share(
    tmp_path: Path,
) -> None:
    _fixture(tmp_path)
    _write(tmp_path, ".harness/orchestration/roles/common.md", "")
    _write(tmp_path, ".harness/orchestration/roles/developer.md", "")
    _write(
        tmp_path,
        ".harness/skill-profiles.json",
        json.dumps(
            {
                "profiles": {
                    "core": {"skills": ["alpha"]},
                    "wide": {"skills": ["alpha", "quiet"]},
                },
                "interactive": "core",
                "worker": {"default": "core", "roles": {"developer": "wide"}},
                "budget": {"total_tokens": 100000, "profiles": {"wide": 5}},
                "context_window_tokens": 200000,
            }
        ),
    )

    measurement = context_budget.measure(
        tmp_path, orchestration_enabled=True, home=None
    )

    scopes = ["full", "interactive", "worker.default", "worker.roles.developer"]
    assert [(cell.runtime, cell.scope) for cell in measurement.cells] == [
        (runtime, scope)
        for runtime in ("claude", "codex", "gemini", "antigravity")
        for scope in scopes
    ]
    wide = _cell(measurement, "codex", "worker.roles.developer")
    assert wide.profile == "wide"
    assert wide.budget_tokens == 5
    assert [source.path for source in wide.sources if source.kind == "skill"] == [
        ".harness/skills/alpha/SKILL.md",
        ".harness/skills/quiet/SKILL.md",
    ]
    interactive = _cell(measurement, "claude", "interactive")
    assert interactive.profile == "core"
    assert interactive.budget_tokens == 100000
    assert context_budget.over_budget(measurement) == (
        _cell(measurement, "claude", "worker.roles.developer"),
        wide,
        _cell(measurement, "gemini", "worker.roles.developer"),
        _cell(measurement, "antigravity", "worker.roles.developer"),
    )
    payload = context_budget.to_json(measurement)
    assert payload["context_window_tokens"] == 200000
    cells = payload["cells"]
    assert isinstance(cells, list) and len(cells) == 16
    first = cells[0]
    assert first["window_share_percent"] == round(
        first["total_tokens"] * 100 / 200000, 1
    )
    assert "профиль wide" in context_budget.render_text(measurement)


def test_an_invalid_config_measures_only_the_full_set(tmp_path: Path) -> None:
    _fixture(tmp_path)
    _write(
        tmp_path,
        ".harness/skill-profiles.json",
        json.dumps({"profiles": {"c": {"skills": ["ghost"]}}}),
    )

    measurement = context_budget.measure(
        tmp_path, orchestration_enabled=False, home=None
    )

    assert [cell.scope for cell in measurement.cells] == [
        "full",
        "full",
        "full",
        "full",
    ]
    assert measurement.config_problems
    assert "не учтены" in context_budget.render_text(measurement)


def test_outside_the_project_is_measured_from_home_and_kept_out_of_the_total(
    tmp_path: Path,
) -> None:
    repo, home = tmp_path / "repo", tmp_path / "home"
    _fixture(repo)
    _write(home, ".claude/CLAUDE.md", "Personal profile.\n")
    _write(
        home,
        ".claude/skills/mine/SKILL.md",
        "---\nname: mine\ndescription: Skill mine.\n---\n",
    )
    _write(home, ".gemini/GEMINI.md", "Gemini profile.\n")

    without_home = context_budget.measure(repo, orchestration_enabled=False, home=None)
    with_home = context_budget.measure(repo, orchestration_enabled=False, home=home)

    assert [cell.total_tokens for cell in with_home.cells] == [
        cell.total_tokens for cell in without_home.cells
    ]
    claude = next(item for item in with_home.outside if item.runtime == "claude")
    assert claude.paths == ("~/.claude/CLAUDE.md", "~/.claude/skills")
    assert claude.tokens == _file_tokens(home, ".claude/CLAUDE.md") + estimate_tokens(
        "mine: Skill mine."
    )
    codex = next(item for item in with_home.outside if item.runtime == "codex")
    assert codex.paths == ("~/.agents/skills",)
    assert codex.tokens == 0
    gemini = next(item for item in with_home.outside if item.runtime == "gemini")
    assert gemini.paths == ("~/.gemini/GEMINI.md", "~/.agents/skills")
    assert gemini.tokens == _file_tokens(home, ".gemini/GEMINI.md")
    assert all(item.tokens is None for item in without_home.outside)


def _tree(repo: Path) -> dict[str, bytes]:
    return {
        path.relative_to(repo).as_posix(): path.read_bytes()
        for path in sorted(repo.rglob("*"))
        if path.is_file()
    }


def test_the_command_prints_a_stable_table_and_json_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _fixture(repo)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    before = _tree(repo)

    first = harness("context-budget", str(repo))
    second = harness("context-budget", str(repo))
    first_json = harness("context-budget", str(repo), "--json")
    second_json = harness("context-budget", str(repo), "--json")

    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert first_json.returncode == 0, first_json.stderr
    assert first_json.stdout == second_json.stdout
    assert _tree(repo) == before
    text = first.stdout
    assert TOKEN_ESTIMATOR_VERSION in text
    assert "claude · full" in text and "codex · full" in text
    assert "вне проекта (в итог не входит)" in text
    assert text.rstrip().endswith("MCP: не измерено")
    assert str(tmp_path) not in text
    payload = json.loads(first_json.stdout)
    assert payload["schema"] == 1
    assert payload["token_estimator_version"] == TOKEN_ESTIMATOR_VERSION
    assert payload["mcp"] == {"status": "not_measured"}
    assert [(cell["runtime"], cell["scope"]) for cell in payload["cells"]] == [
        ("claude", "full"),
        ("codex", "full"),
        ("gemini", "full"),
        ("antigravity", "full"),
    ]
    assert [item["status"] for item in payload["outside_project"]] == [
        "measured",
        "measured",
        "measured",
        "measured",
    ]
    assert str(tmp_path) not in first_json.stdout
