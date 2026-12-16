"""Unit tests for the Antigravity CLI hook driver, .agents/hooks.json merge, and runtime events."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

from harness import runtime_events
from harness.health import hook_settings
from harness.health.runtime_contract import (
    ANTIGRAVITY_HOOK_BLOCK,
    ANTIGRAVITY_SUPPORT,
    RUNTIME_HOOK_DRIVER_BY_RUNTIME,
)
from harness.orchestration import hook_policy
from tests.conftest import find_bash

ROOT = Path(__file__).resolve().parents[2]
ANTIGRAVITY_TEMPLATE = ROOT / "harness/project/antigravity-hooks.json.tmpl"
DRIVERS_PATH = ROOT / "harness/project/hooks/hook_drivers.py"
PROTECT_PATH = ROOT / "harness/project/hooks/protect_hook_policy.py"


def _load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_antigravity_driver_detect_normalize_and_render() -> None:
    drivers = _load_module("test_antigravity_hook_drivers_mod", DRIVERS_PATH)
    detect_runtime = getattr(drivers, "detect_runtime")
    normalize_payload = getattr(drivers, "normalize_payload")
    render_output = getattr(drivers, "render_output")

    event = {
        "hookEventName": "PreToolUse",
        "conversationId": "conv-123",
        "workspacePaths": ["/repo"],
        "toolCall": {
            "id": "tc-1",
            "name": "run_command",
            "args": {"CommandLine": "git status"},
        },
    }
    assert detect_runtime(event, {}) == "antigravity"
    # Antigravity payload takes precedence even if CLAUDE_PROJECT_DIR happens to be set.
    assert detect_runtime(event, {"CLAUDE_PROJECT_DIR": "/repo"}) == "antigravity"

    raw = json.dumps(event).encode("utf-8")
    normalized_bytes, ok = normalize_payload("antigravity", raw, {})
    assert ok is True
    normalized = json.loads(normalized_bytes.decode("utf-8"))
    assert normalized["hook_event_name"] == "PreToolUse"
    assert normalized["session_id"] == "conv-123"
    assert normalized["cwd"] == "/repo"
    assert normalized["tool_name"] == "Bash"
    assert normalized["tool_input"]["command"] == "git status"

    write_event = {
        "hookEventName": "PreToolUse",
        "cwd": "/repo",
        "toolCall": {"name": "edit_file", "args": {"Path": "/repo/app.py"}},
    }
    w_bytes, w_ok = normalize_payload(
        "antigravity", json.dumps(write_event).encode("utf-8"), {}
    )
    assert w_ok is True
    w_norm = json.loads(w_bytes.decode("utf-8"))
    assert w_norm["tool_name"] == "Edit"
    assert w_norm["tool_input"]["file_path"] == "/repo/app.py"

    _, bad_ok = normalize_payload("antigravity", b"not-json", {})
    assert bad_ok is False

    # Blocking in Antigravity workspace hooks MUST exit 0 with {"decision": "deny", "reason": ...}.
    stdout, stderr, code = render_output(
        "antigravity",
        b"",
        b"blocked detail",
        {
            "hook_id": "block-direct-master",
            "decision": "block",
            "reason_code": "direct-commit",
            "remedy": "Create a feature branch first.",
        },
    )
    assert code == 0
    assert json.loads(stdout.decode("utf-8")) == {
        "decision": "deny",
        "reason": "Create a feature branch first.",
    }
    assert b"blocked detail" in stderr

    ask_out, _, ask_code = render_output(
        "antigravity",
        b"",
        b"",
        {"decision": "ask", "remedy": "Confirm action."},
    )
    assert ask_code == 0
    assert json.loads(ask_out.decode("utf-8")) == {
        "decision": "ask",
        "reason": "Confirm action.",
    }

    allow_out, _, allow_code = render_output(
        "antigravity", b"ignored", b"", {"decision": "allow"}
    )
    assert allow_code == 0
    assert json.loads(allow_out.decode("utf-8")) == {}


def test_antigravity_template_wiring_and_merge_preserves_user_blocks() -> None:
    driver = RUNTIME_HOOK_DRIVER_BY_RUNTIME["antigravity"]
    assert driver.config == ".agents/hooks.json"

    template = json.loads(ANTIGRAVITY_TEMPLATE.read_text(encoding="utf-8"))
    assert ANTIGRAVITY_HOOK_BLOCK in template

    wired, total, missing = hook_settings.critical_wiring(
        template, ANTIGRAVITY_SUPPORT, runtime="antigravity"
    )
    assert missing == ()
    assert wired == total == 8

    for spec in hook_settings.HOOK_CATALOG:
        if spec.wiring != "settings":
            continue
        for tool in spec.tools:
            expected = tool in hook_settings.supported_tools(
                spec, ANTIGRAVITY_SUPPORT, "antigravity"
            )
            assert (
                hook_settings.is_wired(template, spec, tool, runtime="antigravity")
                == expected
            ), (spec.hook_id, tool)

    existing = {
        "custom-user-linter": {
            "PostToolUse": [
                {
                    "matcher": "edit_file",
                    "hooks": [{"type": "command", "command": "./scripts/fmt.sh"}],
                }
            ]
        }
    }
    baseline = hook_settings.template_digests(template)
    merged = hook_settings.merge_hooks(existing, template, baseline)
    assert merged.problem is None
    assert merged.document is not None
    assert merged.changed is True
    assert merged.added > 0
    assert merged.conflicts == ()
    assert merged.document["custom-user-linter"] == existing["custom-user-linter"]
    assert isinstance(merged.document[ANTIGRAVITY_HOOK_BLOCK]["Stop"], list)

    second = hook_settings.merge_hooks(merged.document, template, baseline)
    assert second.changed is False
    assert second.added == 0
    assert second.replaced == 0


def test_antigravity_runtime_events_and_sensitive_path(tmp_path: Path) -> None:
    assert hook_policy.is_sensitive_path(".agents/hooks.json")

    # Verify protect_hook_policy classifies .agents/hooks.json as protected config.
    hooks_dir = str(PROTECT_PATH.parent)
    if hooks_dir not in sys.path:
        sys.path.insert(0, hooks_dir)
    protect = _load_module("test_antigravity_protect_mod", PROTECT_PATH)
    assert getattr(protect, "classify")(str(tmp_path / ".agents" / "hooks.json")) == getattr(
        protect, "CONFIG"
    )

    # Seed guards block in .agents/hooks.json, then sync and release runtime events.
    hooks_file = tmp_path / ".agents" / "hooks.json"
    hooks_file.parent.mkdir(parents=True, exist_ok=True)
    hooks_file.write_text(ANTIGRAVITY_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")

    manifest = tmp_path / ".harness" / "runtime-events.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "runtimes": ["antigravity"],
                "events": {"session_start": ["echo hi"], "stop": ["echo bye"]},
            }
        ),
        encoding="utf-8",
    )
    changed = runtime_events.sync(tmp_path)
    assert ".agents/hooks.json" in changed
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert ANTIGRAVITY_HOOK_BLOCK in data
    assert data["agent-harness-runtime-events"]["SessionStart"] == [
        {"type": "command", "command": "echo hi"}
    ]
    assert data["agent-harness-runtime-events"]["Stop"] == [
        {"type": "command", "command": "echo bye"}
    ]

    released = runtime_events.sync(tmp_path, release=True)
    assert ".agents/hooks.json" in released
    after = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert "agent-harness-runtime-events" not in after
    assert ANTIGRAVITY_HOOK_BLOCK in after


def test_antigravity_scratch_hook_allows_pr_body_without_claude_project_dir(
    tmp_path: Path,
) -> None:
    hook = ROOT / "harness/project/hooks/block-scratch-outside-docs-tasks.sh"
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}

    allowed_payload = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-1",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": str(
                        tmp_path / ".harness/.sandboxes/pr_body/pr-body-1519-demo.md"
                    )
                },
            },
        }
    )
    ok_proc = subprocess.run(
        [find_bash(), str(hook)],
        input=allowed_payload,
        text=True,
        capture_output=True,
        cwd=tmp_path,
        env=env,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert json.loads(ok_proc.stdout) == {}

    denied_payload = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-1",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": str(tmp_path / "docs/tasks/pr-body-1519-demo.md")
                },
            },
        }
    )
    deny_proc = subprocess.run(
        [find_bash(), str(hook)],
        input=denied_payload,
        text=True,
        capture_output=True,
        cwd=tmp_path,
        env=env,
        check=False,
    )
    assert deny_proc.returncode == 0
    verdict = json.loads(deny_proc.stdout)
    assert verdict["decision"] == "deny"

