"""Tests for RuntimeHookDriver, hook_drivers.py, Gemini hooks and runtime-events (#1447)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from harness import runtime_events
from harness.health.hook_settings import (
    ADAPTERS,
    GEMINI_SUPPORT,
    HOOK_CATALOG,
    critical_wiring,
    is_wired,
    supported_tools,
)
from harness.health.runtime_contract import (
    NATIVE_ADAPTER_BY_RUNTIME,
    RUNTIME_HOOK_DRIVER_BY_RUNTIME,
)

ROOT = Path(__file__).resolve().parents[2]
HOOKS_SRC = ROOT / "harness/project/hooks"
GEMINI_TEMPLATE = ROOT / "harness/project/gemini-settings.json.tmpl"


def _setup_hook_project(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    hooks_dir = repo / ".claude/hooks"
    hooks_dir.mkdir(parents=True)
    for name in (
        "hook_response.py",
        "hook_drivers.py",
        "hook-envelope.sh",
        "pr_commands.py",
        "shell_parser.py",
        "block-pr-merge.sh",
        "block-scratch-outside-docs-tasks.sh",
        "protect-hook-policy.sh",
    ):
        src = HOOKS_SRC / name
        dst = hooks_dir / name
        shutil.copy2(src, dst)
    (repo / ".harness/.sandboxes/logs").mkdir(parents=True)
    (repo / ".harness/project.json").write_text(
        json.dumps(
            {
                "language": "ru",
                "base_branch": "master",
                "branch_pattern": "^feature/issue-[0-9]+-.+",
                "qa_gate_commands": ["pytest -q"],
                "hook_policy": {"profile": "standard"},
            }
        ),
        encoding="utf-8",
    )
    return repo


def _run_envelope(
    repo: Path,
    hook_id: str,
    script: str,
    payload: bytes,
    extra_env: dict[str, str],
) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, **extra_env}
    bash = shutil.which("bash") or "bash"
    return subprocess.run(
        [
            sys.executable,
            str(repo / ".claude/hooks/hook_response.py"),
            "run",
            hook_id,
            bash,
            (repo / ".claude/hooks" / script).as_posix(),
        ],
        input=payload,
        capture_output=True,
        env=env,
        cwd=repo,
        check=False,
    )


def test_gemini_allowed_call_returns_zero_valid_json_no_pycache_and_observes_gemini(
    tmp_path: Path,
) -> None:
    repo = _setup_hook_project(tmp_path)
    payload = json.dumps(
        {
            "session_id": "g-1",
            "cwd": str(repo),
            "hook_event_name": "BeforeTool",
            "tool_name": "run_shell_command",
            "tool_input": {"command": "git status"},
        }
    ).encode("utf-8")

    # Gemini CLI 0.73.0 exports both GEMINI_PROJECT_DIR and CLAUDE_PROJECT_DIR.
    done = _run_envelope(
        repo,
        "block-pr-merge",
        "block-pr-merge.sh",
        payload,
        {
            "GEMINI_PROJECT_DIR": str(repo),
            "CLAUDE_PROJECT_DIR": str(repo),
        },
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert json.loads(done.stdout.decode("utf-8")) == {}
    assert not (repo / ".claude/hooks/__pycache__").exists()

    obs_path = repo / ".harness/.sandboxes/logs/hook-observations/block-pr-merge.json"
    obs = json.loads(obs_path.read_text(encoding="utf-8"))
    assert obs["runtime"] == "gemini"
    assert obs["event"] == "BeforeTool"
    assert obs["tool"] == "run_shell_command"
    assert obs["decision"] == "allow"

    from harness.health.checks.hooks import last_hook_observation

    loaded = last_hook_observation(repo, "block-pr-merge")
    assert loaded is not None
    assert loaded["runtime"] == "gemini"


def test_gemini_blocked_critical_hook_returns_exit_2_with_verdict_in_stderr(
    tmp_path: Path,
) -> None:
    repo = _setup_hook_project(tmp_path)
    payload = json.dumps(
        {
            "session_id": "g-2",
            "cwd": str(repo),
            "hook_event_name": "BeforeTool",
            "tool_name": "run_shell_command",
            "tool_input": {"command": "gh pr merge 42"},
        }
    ).encode("utf-8")

    done = _run_envelope(
        repo,
        "block-pr-merge",
        "block-pr-merge.sh",
        payload,
        {"GEMINI_PROJECT_DIR": str(repo)},
    )
    assert done.returncode == 2
    assert done.stdout == b""
    verdict = json.loads(done.stderr.decode("utf-8").strip().splitlines()[-1])
    assert verdict["hook_id"] == "block-pr-merge"
    assert verdict["decision"] == "block"
    assert verdict["reason_code"] == "pr-merge"
    assert not (repo / ".claude/hooks/__pycache__").exists()


def test_gemini_write_file_and_replace_normalize_for_file_hooks(tmp_path: Path) -> None:
    repo = _setup_hook_project(tmp_path)
    for tool_name in ("write_file", "replace"):
        payload = json.dumps(
            {
                "session_id": "g-3",
                "cwd": str(repo),
                "hook_event_name": "BeforeTool",
                "tool_name": tool_name,
                "tool_input": {"file_path": str(repo / ".harness/project.json")},
            }
        ).encode("utf-8")
        done = _run_envelope(
            repo,
            "protect-hook-policy",
            "protect-hook-policy.sh",
            payload,
            {"GEMINI_PROJECT_DIR": str(repo), "CLAUDE_PROJECT_DIR": str(repo)},
        )
        assert (
            done.returncode == 2
        ), f"{tool_name} must be blocked by protect-hook-policy"
        verdict = json.loads(done.stderr.decode("utf-8").strip().splitlines()[-1])
        assert verdict["decision"] == "block"


def test_gemini_malformed_payload_fails_closed_for_critical_hook(
    tmp_path: Path,
) -> None:
    repo = _setup_hook_project(tmp_path)
    done = _run_envelope(
        repo,
        "block-pr-merge",
        "block-pr-merge.sh",
        b"{broken json",
        {"GEMINI_PROJECT_DIR": str(repo)},
    )
    assert done.returncode == 2
    verdict = json.loads(done.stderr.decode("utf-8").strip().splitlines()[-1])
    assert verdict["decision"] == "block"
    assert verdict["reason_code"] == "internal-error"


def test_gemini_driver_normalization_for_activate_skill_and_after_agent() -> None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HOOKS_SRC))
    try:
        import hook_drivers  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(HOOKS_SRC))

    skill_raw = json.dumps(
        {
            "hook_event_name": "BeforeTool",
            "tool_name": "activate_skill",
            "tool_input": {"name": "tdd"},
        }
    ).encode("utf-8")
    norm_bytes, ok = hook_drivers.normalize_payload("gemini", skill_raw)
    assert ok is True
    norm = json.loads(norm_bytes.decode("utf-8"))
    assert norm["hook_event_name"] == "PreToolUse"
    assert norm["tool_name"] == "Skill"
    assert norm["tool_input"]["skill"] == "tdd"

    stop_raw = json.dumps(
        {"hook_event_name": "AfterAgent", "stop_hook_active": False}
    ).encode("utf-8")
    stop_bytes, ok2 = hook_drivers.normalize_payload("gemini", stop_raw)
    assert ok2 is True
    stop_norm = json.loads(stop_bytes.decode("utf-8"))
    assert stop_norm["hook_event_name"] == "Stop"

    assert (
        hook_drivers.supports_ask(
            "gemini", {"GEMINI_PROJECT_DIR": "/repo", "CLAUDE_PROJECT_DIR": "/repo"}
        )
        is False
    )
    assert hook_drivers.supports_ask("claude", {"CLAUDE_PROJECT_DIR": "/repo"}) is True


def test_gemini_template_agrees_with_hook_catalog_and_excludes_after_tool() -> None:
    template = json.loads(GEMINI_TEMPLATE.read_text(encoding="utf-8"))
    assert template["contextFileName"] == "GEMINI.md"
    assert template["hooksConfig"]["enabled"] is True
    assert "AfterTool" not in template["hooks"]
    assert ("PostToolUse", "Bash") not in GEMINI_SUPPORT

    driver = RUNTIME_HOOK_DRIVER_BY_RUNTIME["gemini"]
    assert driver.config == ".gemini/settings.json"
    assert driver.integration_id == "engineering-suite-gemini-hooks"
    assert "trustedFolders.json" in driver.verify
    assert any(adapter.runtime == "gemini" for adapter in ADAPTERS)

    wired, total, missing = critical_wiring(template, GEMINI_SUPPORT, runtime="gemini")
    assert missing == ()
    assert wired == total == 8

    for spec in HOOK_CATALOG:
        if spec.wiring != "settings":
            continue
        supported = supported_tools(spec, GEMINI_SUPPORT, "gemini")
        for tool in spec.tools:
            assert is_wired(template, spec, tool, runtime="gemini") == (
                tool in supported
            ), (
                spec.hook_id,
                tool,
            )


def test_runtime_events_preserves_gemini_guards_and_user_sections(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    (repo / ".gemini").mkdir(parents=True)

    template = json.loads(GEMINI_TEMPLATE.read_text(encoding="utf-8"))
    template["theme"] = "dark"
    template["customUserSection"] = {"keep": True}
    settings_path = repo / ".gemini/settings.json"
    settings_path.write_text(json.dumps(template, indent=2), encoding="utf-8")

    (repo / ".harness/runtime-events.json").write_text(
        json.dumps(
            {
                "runtimes": ["gemini"],
                "events": {
                    "session_start": ["echo start-gemini"],
                    "session_end": ["echo end-gemini"],
                    "stop": ["echo stop-gemini"],
                },
            }
        ),
        encoding="utf-8",
    )

    assert NATIVE_ADAPTER_BY_RUNTIME["gemini"].events["stop"] == "AfterAgent"

    changed = runtime_events.sync(repo)
    assert ".gemini/settings.json" in changed

    after_sync = json.loads(settings_path.read_text(encoding="utf-8"))
    assert after_sync["theme"] == "dark"
    assert after_sync["customUserSection"] == {"keep": True}
    assert after_sync["contextFileName"] == "GEMINI.md"
    # Guards remain intact.
    wired, total, missing = critical_wiring(
        after_sync, GEMINI_SUPPORT, runtime="gemini"
    )
    assert missing == () and wired == total == 8
    # Lifecycle commands added to native Gemini events.
    assert any(
        "echo start-gemini" in str(entry)
        for entry in after_sync["hooks"]["SessionStart"]
    )
    assert any(
        "echo end-gemini" in str(entry) for entry in after_sync["hooks"]["SessionEnd"]
    )
    assert any(
        "echo stop-gemini" in str(entry) for entry in after_sync["hooks"]["AfterAgent"]
    )
    # Ownership recorded.
    lock = json.loads(
        (repo / ".harness/runtime-events.lock.json").read_text(encoding="utf-8")
    )
    assert len(lock["gemini"]) == 3

    # Release removes lifecycle entries while preserving guards and user fields.
    released = runtime_events.sync(repo, release=True)
    assert ".gemini/settings.json" in released
    after_release = json.loads(settings_path.read_text(encoding="utf-8"))
    assert after_release["theme"] == "dark"
    assert after_release["customUserSection"] == {"keep": True}
    assert after_release["hooks"] == template["hooks"]
    lock_after = json.loads(
        (repo / ".harness/runtime-events.lock.json").read_text(encoding="utf-8")
    )
    assert "gemini" not in lock_after


def test_hook_policy_marks_gemini_paths_sensitive() -> None:
    from harness.orchestration import hook_policy

    assert hook_policy.is_sensitive_path(".gemini/settings.json")
    assert hook_policy.is_sensitive_path(".gemini/hooks/guard.sh")
    assert hook_policy.is_sensitive_path(".gemini/agents/reviewer.md")


def test_hook_drivers_maps_agree_with_runtime_contract() -> None:
    from harness.health.runtime_contract import GEMINI_CANONICAL_TO_NATIVE
    from harness.project.hooks import hook_drivers

    for (canon_event, canon_tool), (
        native_event,
        native_tool,
    ) in GEMINI_CANONICAL_TO_NATIVE:
        assert hook_drivers.GEMINI_EVENT_MAP[native_event] == canon_event
        if native_tool != "*":
            assert hook_drivers.GEMINI_TOOL_MAP[native_tool] == canon_tool
