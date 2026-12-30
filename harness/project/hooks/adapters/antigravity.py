"""Antigravity CLI: `.agents/hooks.json`, событие в camelCase.

Любой код кроме 0 Antigravity считает сбоем hook-а и выполняет действие, поэтому отказ — это код 0
и JSON `{"decision": "deny"}`. Подсказок для модели в ответе нет.
"""

from __future__ import annotations

from typing import Dict

from .base import MODIFY, SHELL, Adapter, Answer, Decision, Tool, to_json


class Antigravity(Adapter):
    runtime = "antigravity"
    config = ".agents/hooks.json"
    integration_id = "engineering-suite-antigravity-hooks"
    verify = (
        "Trust the project workspace in Antigravity CLI, open a fresh session and confirm "
        "a guarded action (e.g. a direct commit to the base branch) is blocked by "
        ".agents/hooks.json."
    )
    events = {"PreToolUse": "PreToolUse", "Stop": "Stop"}
    tools = (
        Tool("run_command", "Bash", SHELL, (("command", "CommandLine"),)),
        Tool("write_file", "Write", MODIFY, (("file_path", "Path"),)),
        Tool("edit_file", "Edit", MODIFY, (("file_path", "Path"),)),
    )
    hooks_key = "agent-harness-guards"
    timeout_seconds = 30
    flat_events = ("SessionStart", "PreInvocation", "PostInvocation", "Stop")
    refuses_in_json = True

    def canonical(self, payload: Dict[str, object]) -> Dict[str, object]:
        found = dict(payload)
        call = payload.get("toolCall")
        if isinstance(call, dict):
            found["tool_name"] = call.get("name")
            args = call.get("args")
            found["tool_input"] = args if isinstance(args, dict) else {}
        found.setdefault("session_id", payload.get("conversationId"))
        folders = payload.get("workspacePaths")
        if isinstance(folders, list) and folders:
            found.setdefault("cwd", folders[0])
        return found

    def answer(self, name: str, decision: Decision) -> Answer:
        refused = decision.action == "block"
        output = {"decision": "deny", "reason": decision.message} if refused else {}
        return Answer(to_json(output), self.report(decision), 0)


ADAPTER = Antigravity()
