"""Приложение Grok Build, бывший Cursor: `.cursor/hooks.json`, плоские записи и свой вид ответа.

Приложение читает JSON из stdout и при коде 0, поэтому любой ответ — это JSON, а отказ —
`{"permission": "deny"}`. Полный список инструментов оно не публикует, так что перед действием hook
получает каждый. Настройки Claude Code приложение читает тоже и выполняет обе записи: одно действие
проверяется дважды, и отказ любой из проверок его останавливает.
"""

from __future__ import annotations

import json
import re
from typing import Dict, Mapping, Sequence

from .base import (
    BLOCKING_EVENTS,
    MCP,
    MODIFY,
    POWERSHELL,
    READ,
    SHELL,
    WEB,
    Adapter,
    Answer,
    Decision,
    Event,
    Tool,
    to_json,
)

# Путь и текст файла документация называет по-разному.
PATH = (("file_path", "target_file"), ("file_path", "path"))
# Так начинается путь Windows в `workspace_roots`: `/c:/project`.
DRIVE = re.compile(r"/(?=[A-Za-z]:)")


def unwrapped(server: str, tool: str, fields: Dict[str, object]) -> Dict[str, object]:
    """Вызов MCP; `grok` кладёт его целиком в данные общего инструмента: `{tool_name, tool_input}` или
    `{server, toolName, arguments}`."""
    if set(fields) == {"tool_name", "tool_input"}:
        fields = {"arguments": fields["tool_input"]}
    if "arguments" in fields and set(fields) <= {"server", "toolName", "arguments"}:
        return {"server": server, "tool": tool, "arguments": fields["arguments"]}
    return {"server": server, "tool": tool, "arguments": fields}


class Cursor(Adapter):
    runtime = "cursor"
    title = "Grok Build (Cursor)"
    config = ".cursor/hooks.json"
    integration_id = "engineering-suite-cursor-hooks"
    verify = (
        "Trust the workspace in the Grok Build app (formerly Cursor), open a fresh agent chat "
        "and confirm a guarded action (e.g. a direct commit to the base branch) is blocked by "
        ".cursor/hooks.json."
    )
    events = {
        "PreToolUse": "preToolUse",
        "PostToolUse": "postToolUse",
        "Stop": "stop",
        "SubagentStop": "subagentStop",
        "SessionStart": "sessionStart",
    }
    tools = (
        Tool(
            "Shell",
            "Bash",
            SHELL,
            (("workdir", "cwd"), ("workdir", "working_directory")),
        ),
        Tool("Write", "Write", MODIFY, (*PATH, ("content", "contents"))),
        Tool("StrReplace", "Edit", MODIFY, PATH),
        Tool("Edit", "Edit", MODIFY, PATH),
        Tool(
            "EditNotebook",
            "NotebookEdit",
            MODIFY,
            (("notebook_path", "target_notebook"),),
        ),
        Tool("Delete", "Delete", MCP),
        Tool("Read", "Read", READ, PATH),
        Tool("Grep", "Grep", READ, PATH),
        Tool("WebFetch", "WebFetch", WEB),
        Tool("WebSearch", "WebFetch", WEB),
        Tool("MCP:.*", "mcp", MCP),
    )
    every_tool = True
    signature = ("cursor_version",)
    failure_policy = {"failClosed": True}
    windows_dialect = POWERSHELL
    flat_events = tuple(events.values())
    project_variables = ("CURSOR_PROJECT_DIR", "CLAUDE_PROJECT_DIR")
    session_variables = ("CURSOR_AGENT",)
    settings_files = (
        ".cursor/hooks.json",
        ".cursor/hooks/*",
        ".cursor/permissions.json",
        ".cursor/sandbox.json",
        ".cursor/cli.json",
        ".cursor/cli-config.json",
    )
    mcp_files = (".cursor/mcp.json",)
    programs = ("cursor-agent", "cursor")
    unrestricted = r"-f|--force|--yolo|--sandbox=disabled"

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        found = dict(payload)
        found["session_id"] = payload.get("conversation_id") or found.get("session_id")
        folders = payload.get("workspace_roots")
        if not found.get("cwd") and isinstance(folders, list) and folders:
            found["cwd"] = DRIVE.sub("", str(folders[0]), count=1)
        given = found.get("tool_input")
        if isinstance(given, str):
            try:
                found["tool_input"] = json.loads(given)
            except (ValueError, RecursionError):
                pass  # Это сами данные, а не JSON с ними.
        return found

    def mcp_call(
        self, native: str, payload: Mapping[str, object], fields: Dict[str, object]
    ) -> Dict[str, object]:
        return unwrapped("", native.partition(":")[2], fields)

    def answer(self, event: Event, decision: Decision) -> Answer:
        refused = decision.action in ("ask", "block")
        output: Dict[str, object] = {}
        told = decision.context
        if event.name in BLOCKING_EVENTS:
            output["permission"] = "deny" if refused else "allow"
            if refused:
                output["user_message"] = output["agent_message"] = decision.message
        elif refused:
            told = decision.message
        if told and event.name in ("PreToolUse", "PostToolUse", "SessionStart"):
            output["additional_context"] = told
        return Answer(to_json(output), self.report(decision), 0)

    def shell_event(self, command: str, project: str) -> Dict[str, object]:
        mine = {"cursor_version": "trial", "workspace_roots": [project]}
        return {**super().shell_event(command, project), **mine}

    def refused(self, code: int, stdout: bytes) -> bool:
        return code == 2 or json.loads(stdout).get("permission") == "deny"

    def settings(
        self, wanted: Mapping[str, Sequence[str]], hooks_dir: str
    ) -> Dict[str, object]:
        return {"version": 1, **super().settings(wanted, hooks_dir)}


ADAPTER = Cursor()
