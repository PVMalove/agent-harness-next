"""Терминал Grok Build (`grok`): `.grok/hooks/*.json`, группы как у Claude Code, инструменты свои.

`grok` читает и настройки hooks Claude Code. Одинаковые команды из разных файлов он запускает один раз,
поэтому его запись повторяет команду Claude Code, а ИИ ядро узнаёт по самому событию.

Причину отказа `grok` берёт из JSON в stdout. Вопрос человеку (`ask`) обрывает ход `grok -p`, поэтому
остаётся отказом. Памятку в начале сессии модель не получит: оттуда `grok` читает только сообщение
человеку.
"""

from __future__ import annotations

from typing import Dict, Mapping

from .base import (
    BLOCKING_EVENTS,
    MCP,
    MODIFY,
    POWERSHELL,
    READ,
    SHELL,
    SKILL,
    WEB,
    Adapter,
    Answer,
    Decision,
    Event,
    PayloadError,
    Tool,
    to_json,
)
from .claude import ADAPTER as CLAUDE
from .cursor import ADAPTER as CURSOR
from .cursor import unwrapped


class Grok(Adapter):
    runtime = "grok"
    title = "Grok Build"
    config = ".grok/hooks/agent-harness.json"
    integration_id = "engineering-suite-grok-hooks"
    verify = (
        "Trust the project folder in Grok Build (/hooks-trust), open a fresh session and "
        "confirm a guarded action (e.g. a direct commit to the base branch) is blocked."
    )
    events = {
        "PreToolUse": "PreToolUse",
        "PostToolUse": "PostToolUse",
        "Stop": "Stop",
        "SubagentStop": "SubagentStop",
        "SessionStart": "SessionStart",
        "SubagentStart": "SubagentStart",
    }
    # Набор инструментов выбирает модель: свой, с якорями строк, Codex или Cursor.
    tools = (
        Tool("run_terminal_command", "Bash", SHELL),
        Tool("monitor", "Bash", SHELL),
        Tool("write", "Write", MODIFY),
        Tool("search_replace", "Edit", MODIFY),
        Tool("hashline_edit", "MultiEdit", MODIFY),
        Tool("apply_patch", "apply_patch", MODIFY, (("command", "patch"),)),
        Tool("read_file", "Read", READ, (("file_path", "target_file"),)),
        Tool("hashline_read", "Read", READ, (("file_path", "target_file"),)),
        Tool("grep", "Grep", READ, (("file_path", "path"),)),
        Tool("hashline_grep", "Grep", READ, (("file_path", "path"),)),
        Tool("web_fetch", "WebFetch", WEB),
        Tool("web_search", "WebFetch", WEB),
        Tool("skill", "Skill", SKILL, (("skill", "name"),)),
        *CURSOR.tools,
        Tool(".+__.+", "mcp", MCP),
    )
    signature = ("hookEventName", "workspaceRoot")
    launched_as = CLAUDE.runtime
    launcher = CLAUDE.launcher
    timeout_seconds = CLAUDE.timeout_seconds
    patience_seconds = CLAUDE.patience_seconds
    failure_policy = {"failClosed": True}
    reason_limit = 256
    windows_dialect = POWERSHELL
    project_variables = ("CLAUDE_PROJECT_DIR", "GROK_WORKSPACE_ROOT")
    session_variables = ("GROK_SESSION_ID",)
    settings_files = (
        ".grok/config.toml",
        ".grok/hooks/*",
        ".grok/hooks-paths",
        ".grok/disabled-hooks",
        ".grok/managed_config.toml",
        ".grok/requirements.toml",
        ".grok/sandbox.toml",
        ".grok/trusted_folders.toml",
    )
    logins = (
        ".grok/auth.json",
        ".grok/auth-xai-subscription-token.json",
        ".grok/mcp_credentials.json",
    )
    programs = ("grok",)
    unrestricted = (
        r"--always-approve|--yolo|--permission-mode=bypassPermissions"
        r"|--sandbox=(?:off|disabled)"
    )

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        if (
            payload.get("toolInputTruncated")
            and payload.get("tool_name") == "apply_patch"
        ):
            raise PayloadError(
                "патч длиннее 128 КиБ приходит на проверку обрезанным: раздели его на части"
            )
        found = dict(payload)
        call = found.get("tool_input")
        if found.get("tool_name") == "monitor" and isinstance(call, dict):
            found["tool_input"] = {**call, "run_in_background": True}
        return found

    def mcp_call(
        self, native: str, payload: Mapping[str, object], fields: Dict[str, object]
    ) -> Dict[str, object]:
        server, _, tool = native.partition("__")
        return unwrapped(server, tool, fields)

    def answer(self, event: Event, decision: Decision) -> Answer:
        found = super().answer(event, decision)
        if not found.code:
            return found
        said = "deny" if event.name in BLOCKING_EVENTS else "block"
        refusal = {"decision": said, "reason": decision.message}
        return found._replace(stdout=to_json(refusal))

    def shell_event(self, command: str, project: str) -> Dict[str, object]:
        mine = {"hookEventName": "pre_tool_use", "workspaceRoot": project}
        return {**super().shell_event(command, project), **mine}


ADAPTER = Grok()
