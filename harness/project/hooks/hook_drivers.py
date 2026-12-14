#!/usr/bin/env python3
"""Stdlib runtime hook drivers for Claude Code, Codex CLI and Google Gemini CLI (ADR 0051).

Installed alongside ``hook_response.py`` in ``.claude/hooks/`` and imported with
``sys.dont_write_bytecode = True`` so ``.claude/hooks/`` never acquires ``__pycache__``.
Only Python 3.9+ standard library is used.
"""

from __future__ import annotations

import json
import os
from typing import Dict, Mapping, Optional, Tuple

GEMINI_EVENT_MAP: Dict[str, str] = {
    "BeforeTool": "PreToolUse",
    "AfterTool": "PostToolUse",
    "AfterAgent": "Stop",
}

GEMINI_TOOL_MAP: Dict[str, str] = {
    "run_shell_command": "Bash",
    "write_file": "Write",
    "replace": "Edit",
    "activate_skill": "Skill",
}

GEMINI_EVENTS = frozenset(GEMINI_EVENT_MAP)
GEMINI_TOOLS = frozenset(GEMINI_TOOL_MAP)

EXIT_CODES: Dict[str, int] = {"allow": 0, "warn": 0, "ask": 0, "block": 2}


def detect_runtime(
    event: object, environ: Optional[Mapping[str, str]] = None
) -> str:
    """Identify the active runtime from documented payload and environment signals.

    Gemini CLI 0.73.0 exports both ``GEMINI_PROJECT_DIR``/``GEMINI_SESSION_ID`` and
    ``CLAUDE_PROJECT_DIR`` for compatibility, so Gemini signals are checked strictly before
    ``CLAUDE_PROJECT_DIR`` (ADR 0051).
    """
    env = os.environ if environ is None else environ
    fields = event if isinstance(event, dict) else {}
    if (
        env.get("GEMINI_PROJECT_DIR")
        or env.get("GEMINI_SESSION_ID")
        or fields.get("hook_event_name") in GEMINI_EVENTS
        or fields.get("tool_name") in GEMINI_TOOLS
    ):
        return "gemini"
    # `turn_id` and `model` are Codex extensions of the hook payload; `apply_patch` is its tool.
    if "turn_id" in fields or fields.get("tool_name") == "apply_patch":
        return "codex"
    if env.get("CLAUDE_PROJECT_DIR"):
        return "claude"
    if "model" in fields:
        return "codex"
    return "unknown"


def normalize_payload(
    runtime: str, payload: bytes, environ: Optional[Mapping[str, str]] = None
) -> Tuple[bytes, bool]:
    """Normalize a runtime-specific stdin payload into canonical hook script JSON.

    Returns ``(normalized_bytes, parse_ok)``. For Claude and Codex, the payload passes through
    unchanged (preserving ``apply_patch_payload.py`` compatibility). For Gemini, malformed or
    non-object JSON returns ``parse_ok = False`` so critical hooks can fail closed.
    """
    if runtime != "gemini":
        return payload, True
    if not payload or not payload.strip():
        return payload, False
    try:
        parsed = json.loads(payload)
    except (ValueError, RecursionError):
        return payload, False
    if not isinstance(parsed, dict):
        return payload, False

    normalized = dict(parsed)
    event_name = normalized.get("hook_event_name")
    if isinstance(event_name, str) and event_name in GEMINI_EVENT_MAP:
        normalized["hook_event_name"] = GEMINI_EVENT_MAP[event_name]

    tool_name = normalized.get("tool_name")
    if isinstance(tool_name, str) and tool_name in GEMINI_TOOL_MAP:
        canonical_tool = GEMINI_TOOL_MAP[tool_name]
        normalized["tool_name"] = canonical_tool
        tool_input = normalized.get("tool_input")
        if canonical_tool == "Skill" and isinstance(tool_input, dict):
            updated_input = dict(tool_input)
            if "skill" not in updated_input and isinstance(updated_input.get("name"), str):
                updated_input["skill"] = updated_input["name"]
            normalized["tool_input"] = updated_input

    env = os.environ if environ is None else environ
    if "cwd" not in normalized and env.get("GEMINI_PROJECT_DIR"):
        normalized["cwd"] = env["GEMINI_PROJECT_DIR"]

    return json.dumps(normalized, ensure_ascii=False).encode("utf-8"), True


def supports_ask(
    runtime: str, environ: Optional[Mapping[str, str]] = None
) -> bool:
    """Whether ``runtime`` supports interactive ``ask`` responses without hanging headless runs."""
    env = os.environ if environ is None else environ
    if runtime == "claude":
        return bool(env.get("CLAUDE_PROJECT_DIR"))
    # Gemini CLI headless `-p` hangs waiting for input on `{"decision": "ask"}` (ADR 0051).
    return False


def render_output(
    runtime: str,
    stdout: bytes,
    stderr: bytes,
    response: Mapping[str, object],
) -> Tuple[bytes, bytes, int]:
    """Render ``(stdout_bytes, stderr_bytes, exit_code)`` according to the active runtime."""
    decision = response["decision"]
    assert isinstance(decision, str)
    envelope_line = (
        json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        + b"\n"
    )
    if stderr and not stderr.endswith(b"\n"):
        stderr = stderr + b"\n"
    stderr_out = stderr + envelope_line

    if runtime == "gemini":
        if decision == "block":
            return b"", stderr_out, 2
        if decision == "ask":
            body = json.dumps(
                {"decision": "ask", "reason": response.get("remedy", "")},
                ensure_ascii=False,
            ).encode("utf-8") + b"\n"
            return body, stderr_out, 0
        # Allow/warn: Gemini CLI expects valid JSON (e.g. `{}`) on stdout when exiting 0.
        stdout_out = stdout
        if not stdout_out or not stdout_out.strip():
            stdout_out = b"{}\n"
        else:
            try:
                parsed = json.loads(stdout_out)
                if not isinstance(parsed, dict):
                    stdout_out = b"{}\n"
            except (ValueError, RecursionError):
                stdout_out = b"{}\n"
        return stdout_out, stderr_out, 0

    stdout_out = stdout
    if decision == "ask":
        # PreToolUse in Claude Code: prompt the human with the reason.
        stdout_out = json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": response.get("remedy", ""),
                }
            },
            ensure_ascii=False,
        ).encode("utf-8")
    return stdout_out, stderr_out, EXIT_CODES[decision]
