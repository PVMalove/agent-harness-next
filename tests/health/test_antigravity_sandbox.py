"""Unit tests for Antigravity CLI sandbox and uv cache health checks."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.health.checks import runtime_sandbox
from harness.health.context import HealthContext


def _ctx(repo: Path) -> HealthContext:
    return HealthContext(repo=repo, lock=None, lock_error=None, online=False)


def test_antigravity_sandbox_skipped_when_uninstalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_CLI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(shutil, "which", lambda _name: None)

    result = runtime_sandbox.check_antigravity_sandbox(_ctx(tmp_path))
    assert result.id == "environment.antigravity_sandbox"
    assert result.status == "skipped"


def test_antigravity_sandbox_valid_with_enable_or_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    monkeypatch.setenv("ANTIGRAVITY_CLI_HOME", str(home))
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/agy")

    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": False}), encoding="utf-8"
    )
    warn_res = runtime_sandbox.check_antigravity_sandbox(_ctx(tmp_path))
    assert warn_res.status == "warn"
    assert warn_res.fix is not None

    settings_path.write_text(json.dumps({"agentMode": "auto"}), encoding="utf-8")
    auto_res = runtime_sandbox.check_antigravity_sandbox(_ctx(tmp_path))
    assert auto_res.status == "ok"

    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": True}), encoding="utf-8"
    )
    explicit_res = runtime_sandbox.check_antigravity_sandbox(_ctx(tmp_path))
    assert explicit_res.status == "ok"


def test_antigravity_uv_cache_checks_write_file_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside_cache = tmp_path / "uv-cache"
    home = tmp_path / "home"
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings_path.parent.mkdir(parents=True)

    monkeypatch.setenv("ANTIGRAVITY_CLI_HOME", str(home))
    monkeypatch.setenv("UV_CACHE_DIR", str(outside_cache))
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/agy")

    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": True, "permissions": {"allow": []}}),
        encoding="utf-8",
    )
    warn_res = runtime_sandbox.check_antigravity_uv_cache(_ctx(repo))
    assert warn_res.id == "environment.antigravity_uv_cache"
    assert warn_res.status == "warn"

    settings_path.write_text(
        json.dumps(
            {
                "enableTerminalSandbox": True,
                "permissions": {"allow": [f"write_file({outside_cache})"]},
            }
        ),
        encoding="utf-8",
    )
    ok_res = runtime_sandbox.check_antigravity_uv_cache(_ctx(repo))
    assert ok_res.status == "ok"


def _orchestration_ctx(
    repo: Path, *, runtime: str = "antigravity", transport: str = "external"
) -> HealthContext:
    harness_dir = repo / ".harness"
    harness_dir.mkdir(parents=True, exist_ok=True)
    (harness_dir / "orchestration.json").write_text(
        json.dumps(
            {
                "assignment_plans": {
                    "developer": {
                        "transport": transport,
                        "default_runtime": runtime,
                        "runtimes": {runtime: {"model": "gemini-4-neon-high"}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return HealthContext(
        repo=repo,
        lock={"capabilities": ["backend-orchestration"]},
        lock_error=None,
        online=False,
    )


def test_antigravity_sandbox_warns_for_external_workers_when_sandbox_enabled_or_access_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    monkeypatch.setenv("ANTIGRAVITY_CLI_HOME", str(home))
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/agy")
    ctx = _orchestration_ctx(repo)

    # Terminal sandbox enabled blocks linked worktree writes.
    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": True, "allowNonWorkspaceAccess": True}),
        encoding="utf-8",
    )
    res_sandbox = runtime_sandbox.check_antigravity_sandbox(ctx)
    assert res_sandbox.status == "warn"
    assert "терминальная песочница" in res_sandbox.message
    assert res_sandbox.fix is not None
    assert '"enableTerminalSandbox": false' in res_sandbox.fix.text
    assert '"allowNonWorkspaceAccess": true' in res_sandbox.fix.text
    assert "worker_write_probe.py" in res_sandbox.fix.text
    assert "ANTIGRAVITY_CLI_HOME" in res_sandbox.fix.text

    # Nested sandbox.enabled=true also warns.
    settings_path.write_text(
        json.dumps({"sandbox": {"enabled": True}, "allowNonWorkspaceAccess": True}),
        encoding="utf-8",
    )
    res_nested = runtime_sandbox.check_antigravity_sandbox(ctx)
    assert res_nested.status == "warn"

    # Missing allowNonWorkspaceAccess warns even when terminal sandbox is disabled.
    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": False}),
        encoding="utf-8",
    )
    res_no_access = runtime_sandbox.check_antigravity_sandbox(ctx)
    assert res_no_access.status == "warn"
    assert "allowNonWorkspaceAccess" in res_no_access.message

    # Explicit disable + allowNonWorkspaceAccess=true passes (even if agentMode=auto is present).
    settings_path.write_text(
        json.dumps(
            {
                "agentMode": "auto",
                "enableTerminalSandbox": False,
                "allowNonWorkspaceAccess": True,
            }
        ),
        encoding="utf-8",
    )
    res_ok = runtime_sandbox.check_antigravity_sandbox(ctx)
    assert res_ok.status == "ok"
    assert "linked worktree" in res_ok.message

    # Non-antigravity orchestration preserves the standard interactive sandbox check.
    claude_ctx = _orchestration_ctx(repo, runtime="claude", transport="external")
    settings_path.write_text(
        json.dumps({"enableTerminalSandbox": True}), encoding="utf-8"
    )
    assert runtime_sandbox.check_antigravity_sandbox(claude_ctx).status == "ok"
