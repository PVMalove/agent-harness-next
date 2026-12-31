"""Antigravity CLI: `.agents/hooks.json`, событие в camelCase.

Любой код кроме 0 Antigravity считает сбоем hook-а и выполняет действие, поэтому отказ — это код 0
и JSON `{"decision": "deny"}`. Подсказку модели перед действием и в конце хода передать нечем, после
действия она дописывается к его результату, а в начале сессии и перед ответом на запрос вставляется
отдельным сообщением.
"""

from __future__ import annotations

import json
from typing import Dict, List, Mapping

from .base import (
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
    Switch,
    Tool,
    to_json,
)


class Antigravity(Adapter):
    runtime = "antigravity"
    title = "Antigravity"
    config = ".agents/hooks.json"
    integration_id = "engineering-suite-antigravity-hooks"
    verify = (
        "Trust the project workspace in Antigravity CLI, open a fresh session and confirm "
        "a guarded action (e.g. a direct commit to the base branch) is blocked by "
        ".agents/hooks.json."
    )
    events = {
        "PreToolUse": "PreToolUse",
        "PostToolUse": "PostToolUse",
        "Stop": "Stop",
        "SessionStart": "SessionStart",
        "UserPromptSubmit": "PreInvocation",
    }
    tools = (
        Tool(
            "run_command",
            "Bash",
            SHELL,
            (("command", "CommandLine"), ("workdir", "Cwd")),
        ),
        Tool(
            "write_file",
            "Write",
            MODIFY,
            (("file_path", "Path"), ("content", "Content"), ("append", "Append")),
        ),
        Tool(
            "edit_file",
            "Edit",
            MODIFY,
            (
                ("file_path", "Path"),
                ("old_string", "Target"),
                ("new_string", "Replacement"),
            ),
        ),
        Tool("read_file", "Read", READ, (("file_path", "Path"),)),
        Tool("search_web", "WebFetch", WEB),
        Tool("call_mcp_tool", "mcp", MCP),
        Tool("mcp_.*", "mcp", MCP),
    )
    windows_dialect = POWERSHELL
    session_variables = ("ANTIGRAVITY_AGENT",)
    settings_files = (".agents/hooks.json", ".gemini/antigravity-cli/settings.json")
    programs = ("agy", "antigravity")
    unrestricted = "--dangerously-skip-permissions"
    hooks_key = "agent-harness-guards"
    switches = (Switch(".agents/hooks.json", (hooks_key, "enabled"), False),)
    timeout_seconds = 30
    flat_events = ("SessionStart", "PreInvocation", "PostInvocation", "Stop")
    refuses_in_json = True
    # `\042` — кавычка JSON для printf: двойных кавычек внутри команды быть не должно.
    on_failure = (
        r" || printf '{\042decision\042:\042deny\042,"
        r"\042reason\042:\042hooks did not start: run harness update\042}'"
    )

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        found = dict(payload)
        call = payload.get("toolCall")
        if isinstance(call, dict):
            found["tool_name"] = call.get("name")
            args = call.get("args")
            found["tool_input"] = args if isinstance(args, dict) else {}
        found.setdefault("session_id", payload.get("conversationId"))
        found.setdefault("prompt", payload.get("lastUserInput"))
        folders = payload.get("workspacePaths")
        if isinstance(folders, list) and folders:
            found.setdefault("cwd", folders[0])
        return found

    def mcp_call(
        self, native: str, payload: Mapping[str, object], fields: Dict[str, object]
    ) -> Dict[str, object]:
        """Общий `call_mcp_tool` называет инструмент в данных, отдельный — в своём имени."""
        if native == "call_mcp_tool":
            return {
                "server": str(fields.get("ServerName")),
                "tool": str(fields.get("ToolName")),
                "arguments": fields.get("Arguments"),
            }
        return {"server": "", "tool": native.partition("_")[2], "arguments": fields}

    def answer(self, event: Event, decision: Decision) -> Answer:
        said = {"block": "deny", "ask": "ask"}.get(decision.action)
        output: Dict[str, object] = {}
        if event.name == "PostToolUse":
            result = event.payload.get("result")
            told = decision.message if said else decision.context
            # Ответ заменяет результат действия целиком: другого поля для модели здесь нет.
            if told and isinstance(result, str):
                output["overwriteResult"] = f"{result}\n\n{told}"
        elif event.name in ("SessionStart", "UserPromptSubmit"):
            steps: List[object] = []
            if decision.context:
                steps.append({"systemMessage": {"systemMessage": decision.context}})
            if decision.notice:
                steps.append({"errorMessage": {"userMessage": decision.notice}})
            output = {"injectSteps": steps} if steps else {}
        elif said:
            output = {"decision": said, "reason": decision.message}
        return Answer(to_json(output), self.report(decision), 0)

    def shell_event(self, command: str, project: str) -> Dict[str, object]:
        return {
            "hookEventName": self.events["PreToolUse"],
            "conversationId": "trial",
            "workspacePaths": [project],
            "toolCall": {
                "name": self.shell_tool.native,
                "args": {"CommandLine": command},
            },
        }

    def refused(self, code: int, stdout: bytes) -> bool:
        return code == 0 and json.loads(stdout).get("decision") == "deny"


ADAPTER = Antigravity()
