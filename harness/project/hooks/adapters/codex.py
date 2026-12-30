"""Codex CLI: `.codex/hooks.json`. Правка файлов приходит одним инструментом `apply_patch`."""

from __future__ import annotations

from .base import HUMAN_SECONDS, MCP, MODIFY, POWERSHELL, SHELL, Adapter, Tool


class Codex(Adapter):
    runtime = "codex"
    title = "Codex"
    config = ".codex/hooks.json"
    integration_id = "engineering-suite-codex-hooks"
    verify = (
        "Trust the project hooks layer in the second coding runtime, open a fresh session "
        "and confirm a guarded action (e.g. a direct commit to the base branch) is blocked."
    )
    events = {
        "PreToolUse": "PreToolUse",
        "PostToolUse": "PostToolUse",
        "Stop": "Stop",
        "SubagentStop": "SubagentStop",
        "SessionStart": "SessionStart",
        "UserPromptSubmit": "UserPromptSubmit",
        "SubagentStart": "SubagentStart",
    }
    tools = (
        Tool("Bash", "Bash", SHELL),
        Tool("apply_patch", "apply_patch", MODIFY),
        Tool("Write", "Write", MODIFY),
        Tool("Edit", "Edit", MODIFY),
        Tool("mcp__.*", "mcp", MCP),
    )
    failure_policy = {"onFailure": "block"}
    windows_dialect = POWERSHELL
    session_variables = ("CODEX_THREAD_ID", "CODEX_SANDBOX", "CODEX_CI")
    settings_files = (
        ".codex/config.toml",
        ".codex/hooks.json",
        ".codex/hooks/*",
        ".codex/rules/*",
    )
    logins = (".codex/auth.json",)
    programs = ("codex",)
    unrestricted = (
        r"--yolo|--dangerously-bypass-.*|(?:-s|--sandbox)=danger-full-access"
        r"|(?:-c|--config)=(?:sandbox_mode\W+danger-full-access.*|features\.\w*hooks\W+false)"
    )
    patience_seconds = HUMAN_SECONDS


ADAPTER = Codex()
