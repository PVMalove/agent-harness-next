"""Regression tests for Wave 1 Block 2 (#1495): project.json SSOT, health fix errors,
git_worktrees extraction, MCP server isolation, shell_parser split, and import-safe CLI."""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

from harness import branch_delete, git_worktrees, mcp_server, seed_install
from harness.health import project_files, registry
from harness.health.checks import test_author as test_author_checks
from harness.health.context import HealthContext
from harness.health.model import CheckResult
from harness.project.hooks import pr_commands, shell_parser


def _valid_project() -> dict[str, object]:
    return {
        "language": "ru",
        "base_branch": "main",
        "branch_pattern": "^feature/issue-[0-9]+-.+",
        "qa_gate_commands": ["pytest -q"],
    }


def test_validate_project_data_rejects_empty_qa_command_and_non_finite_story_point_hours() -> None:
    empty_cmd = {**_valid_project(), "qa_gate_commands": ["pytest -q", ""]}
    problems: list[str] = []
    project_files.validate_project_data(empty_cmd, problems)
    assert any("qa_gate_commands" in p for p in problems)

    for bad_hours in (float("nan"), float("inf"), float("-inf")):
        bad_sp = {
            **_valid_project(),
            "story_points": {
                "scale": [1, 2, 3],
                "fast_threshold": 1,
                "full_threshold": 3,
                "gray_zone": 2,
                "hours": {"1": bad_hours},
            },
        }
        sp_problems: list[str] = []
        project_files.validate_project_data(bad_sp, sp_problems)
        assert any("story_points.hours" in p for p in sp_problems)


def test_health_registry_records_crashing_fixer_in_fix_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(_ctx: HealthContext) -> CheckResult:
        return CheckResult(id="test.fix", group="test", status="fail", message="broken")

    def boom(_ctx: HealthContext, _res: CheckResult) -> str | None:
        raise OSError("disk full")

    monkeypatch.setattr(registry, "REGISTRY", [("test.fix", check)])
    monkeypatch.setattr(registry, "FIXERS", {"test.fix": boom})

    report = registry.run(tmp_path, fix=True)
    assert report.fixes_applied == []
    assert len(report.fix_errors) == 1
    assert "test.fix" in report.fix_errors[0]
    assert "OSError" in report.fix_errors[0]
    assert "disk full" in report.fix_errors[0]


def test_branch_delete_and_mcp_server_avoid_private_cross_module_imports() -> None:
    branch_src = Path(branch_delete.__file__).read_text(encoding="utf-8")
    assert "from harness.cleanup import" not in branch_src
    assert "from harness.git_worktrees import" in branch_src
    assert hasattr(git_worktrees, "git_run")
    assert hasattr(git_worktrees, "registered_worktrees")

    mcp_tree = ast.parse(Path(mcp_server.__file__).read_text(encoding="utf-8"))
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    for node in ast.walk(mcp_tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)
            if node.module.startswith("harness.orchestration"):
                imported_names.update(alias.name for alias in node.names)
    assert "argparse" not in imported_modules
    assert not any(name.startswith("_") for name in imported_names)
    assert set(mcp_server._TOOL_HANDLERS) == {
        mcp_server.INVENTORY,
        mcp_server.ARTIFACTS,
        mcp_server.REPO_MAP,
        mcp_server.CONTEXT,
        mcp_server.QA,
    }


def test_shell_parser_reexported_from_pr_commands_and_test_author_checks_registered() -> None:
    assert pr_commands.parse is shell_parser.parse
    assert pr_commands.StrictLexer is shell_parser.StrictLexer
    parsed = shell_parser.parse("git status && echo hello")
    assert parsed.commands == [["git", "status"], ["echo", "hello"]]

    registered_by_id = dict(registry.REGISTRY)
    assert registered_by_id["hooks.test_author"] is test_author_checks.check_test_author
    assert (
        registry.FIXERS["hooks.test_author_config"]
        is test_author_checks.fix_test_author_config
    )


def test_importing_harness_cli_has_no_stdio_reconfigure_side_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reconfigured: list[str] = []

    class _Stream:
        encoding = "utf-8"

        def reconfigure(self, **kwargs: object) -> None:
            reconfigured.append(str(kwargs))

    monkeypatch.setattr(sys, "stdout", _Stream())
    monkeypatch.setattr(sys, "stderr", _Stream())
    sys.modules.pop("harness.bin.harness", None)
    mod = importlib.import_module("harness.bin.harness")
    assert reconfigured == []
    assert mod.SeedInstall is seed_install.SeedInstall
