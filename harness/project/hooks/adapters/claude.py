"""Claude Code: `.claude/settings.local.json`, события и инструменты под своими именами."""

from __future__ import annotations

from typing import Dict, Mapping, Sequence

from .base import (
    HUMAN_SECONDS,
    MCP,
    MODIFY,
    POWERSHELL,
    READ,
    SHELL,
    SKILL,
    WEB,
    WORKTREE,
    Adapter,
    Answer,
    Decision,
    Event,
    Switch,
    Tool,
)

COORDINATOR = "Bash(python .harness/orchestration/coordinator.py --repo * "


class Claude(Adapter):
    runtime = "claude"
    title = "Claude Code"
    config = ".claude/settings.local.json"
    integration_id = "engineering-suite-hooks"
    verify = (
        "Open a fresh Claude Code session and confirm a guarded action "
        "(e.g. a direct commit to the base branch) is blocked by the wired hooks."
    )
    events = {
        "PreToolUse": "PreToolUse",
        "PostToolUse": "PostToolUse",
        "Stop": "Stop",
        "SubagentStop": "SubagentStop",
        "SessionStart": "SessionStart",
        "UserPromptSubmit": "UserPromptSubmit",
        "SubagentStart": "SubagentStart",
        "PreCompact": "PreCompact",
    }
    tools = (
        Tool("Bash", "Bash", SHELL),
        Tool("PowerShell", "Bash", SHELL, dialect=POWERSHELL),
        Tool("Monitor", "Bash", SHELL),
        Tool("Write", "Write", MODIFY),
        Tool("Edit", "Edit", MODIFY),
        Tool("MultiEdit", "MultiEdit", MODIFY),
        Tool("NotebookEdit", "NotebookEdit", MODIFY),
        Tool("Read", "Read", READ),
        Tool("Grep", "Grep", READ, (("file_path", "path"),)),
        Tool("WebFetch", "WebFetch", WEB),
        Tool("WebSearch", "WebFetch", WEB),
        Tool("EnterWorktree", "EnterWorktree", WORKTREE),
        Tool("Skill", "Skill", SKILL),
        Tool("mcp__.*", "mcp", MCP),
    )
    failure_policy = {"onFailure": "block"}
    launcher = 'bash "${CLAUDE_PROJECT_DIR}/.claude/hooks/guard.sh" {}'
    project_variables = ("CLAUDE_PROJECT_DIR",)
    session_variables = ("CLAUDECODE",)
    session_id_variable = "CLAUDE_CODE_SESSION_ID"
    settings_files = (".claude/settings*.json", ".claude/hooks/*", ".claude.json")
    mcp_files = (".mcp.json",)
    switches = (Switch(".claude/settings*.json", ("disableAllHooks",), True),)
    home = ("CLAUDE_CONFIG_DIR", ".claude")
    memory = "projects/*/memory"
    session_temp = r"claude(?:-[^/]+)?"
    logins = (".claude/.credentials.json",)
    programs = ("claude", "claude-code")
    unrestricted = (
        r"--(?:allow-)?dangerously-skip-permissions|--permission-mode=bypassPermissions|--bare"
        r"|--setting-sources=.*"
    )
    patience_seconds = HUMAN_SECONDS

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        found = dict(payload)
        call, tool = found.get("tool_input"), found.get("tool_name")
        if isinstance(call, dict) and tool == "Monitor" and "ws" in call:
            # Monitor слушает WebSocket и команды не запускает.
            found["tool_input"] = {"command": "", **call}
        if isinstance(call, dict) and tool == "Grep":
            # Без этого поля Grep называет файлы, но не показывает строки.
            found["tool_input"] = {"output_mode": "files_with_matches", **call}
        done = found.get("tool_response")
        moved = isinstance(done, dict) and done.get("backgroundTaskId")
        given = found.get("tool_input")
        if isinstance(given, dict) and (tool == "Monitor" or moved):
            # Команда работает и после ответа: Monitor или та, которую перевели в фон.
            found["tool_input"] = {**given, "run_in_background": True}
        return found

    def asks(self, env: Mapping[str, str], payload: Mapping[str, object]) -> bool:
        # Worker работает в режиме `dontAsk`: вопрос в нём сразу становится отказом.
        attended = payload.get("permission_mode") != "dontAsk"
        return attended and bool(env.get("CLAUDE_PROJECT_DIR"))

    def answer(self, event: Event, decision: Decision) -> Answer:
        found = super().answer(event, decision)
        if event.name == "PreCompact":
            # Этот текст, а не JSON, Claude Code добавляет к указаниям для сводки.
            return found._replace(stdout=decision.context.encode("utf-8"))
        return found

    def settings(
        self, wanted: Mapping[str, Sequence[str]], hooks_dir: str
    ) -> Dict[str, object]:
        return {
            "attribution": {"commit": "", "pr": ""},
            # Git-hooks проекта работают в каждой команде git этой сессии.
            "env": {
                "GIT_CONFIG_COUNT": "2",
                "GIT_CONFIG_KEY_0": "gc.auto",
                "GIT_CONFIG_VALUE_0": "0",
                "GIT_CONFIG_KEY_1": "core.hooksPath",
                "GIT_CONFIG_VALUE_1": hooks_dir,
            },
            "permissions": {
                "allow": [
                    f"{COORDINATOR}{action}*)"
                    for action in (
                        "dispatch wait",
                        "dispatch status",
                        "batch auto-decide",
                        "batch auto-report",
                        "batch decision-packet",
                        "ledger validate",
                    )
                ]
            },
            **super().settings(wanted, hooks_dir),
        }


ADAPTER = Claude()
