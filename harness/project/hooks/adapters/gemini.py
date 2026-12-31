"""Google Gemini CLI: `.gemini/settings.json`, свои имена событий и инструментов (ADR 0051).

При коде 0 Gemini CLI ждёт в stdout JSON, поэтому и обычное разрешение отвечает `{}`. Вопрос
человеку (`ask`) без терминала останавливает `gemini -p`, поэтому его получает только harness, если
он сам запустил hook, а для Gemini CLI вопрос остаётся отказом. О запуске субагента Gemini CLI hook-у
не сообщает, а контекст перед сжатием дополнить не даёт.
"""

from __future__ import annotations

from typing import Dict, Mapping, Sequence

from .base import (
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
    Switch,
    Tool,
)

# `search_file_content` — прежнее имя того же инструмента.
SEARCH = (("file_path", "dir_path"), ("glob", "include_pattern"))


class Gemini(Adapter):
    runtime = "gemini"
    title = "Gemini CLI"
    config = ".gemini/settings.json"
    integration_id = "engineering-suite-gemini-hooks"
    verify = (
        "Trust the project folder in ~/.gemini/trustedFolders.json (TRUST_FOLDER), open a "
        "fresh Gemini CLI session and confirm a guarded action (e.g. a direct commit to "
        "the base branch) is blocked."
    )
    events = {
        "PreToolUse": "BeforeTool",
        "PostToolUse": "AfterTool",
        "Stop": "AfterAgent",
        "SessionStart": "SessionStart",
        "UserPromptSubmit": "BeforeAgent",
    }
    tools = (
        Tool("run_shell_command", "Bash", SHELL, (("workdir", "dir_path"),)),
        Tool("write_file", "Write", MODIFY),
        Tool("replace", "Edit", MODIFY),
        Tool("read_file", "Read", READ),
        Tool("read_many_files", "Read", READ, (("file_paths", "include"),)),
        Tool("grep_search", "Grep", READ, SEARCH),
        Tool("search_file_content", "Grep", READ, SEARCH),
        Tool("web_fetch", "WebFetch", WEB),
        Tool("google_web_search", "WebFetch", WEB),
        Tool("activate_skill", "Skill", SKILL, (("skill", "name"),)),
        Tool("mcp_.*", "mcp", MCP),
    )
    timeout_unit = 1000
    on_failure = " || exit 2"
    windows_dialect = POWERSHELL
    # Ради совместимости Gemini CLI задаёт обе переменные.
    project_variables = ("GEMINI_PROJECT_DIR", "CLAUDE_PROJECT_DIR")
    session_variables = ("GEMINI_CLI",)
    settings_files = (
        ".gemini/settings.json",
        ".gemini/trustedFolders.json",
        ".gemini/hooks/*",
        ".gemini/policies/*",
    )
    switches = (Switch(".gemini/settings.json", ("hooksConfig", "enabled"), False),)
    logins = (".gemini/oauth_creds.json", ".gemini/mcp-oauth-tokens.json")
    programs = ("gemini", "gemini-cli")
    unrestricted = r"-y|--yolo|--approval-mode=yolo"

    def mcp_call(
        self, native: str, payload: Mapping[str, object], fields: Dict[str, object]
    ) -> Dict[str, object]:
        """`mcp_<сервер>_<инструмент>` не делится однозначно: имена называет `mcp_context`."""
        context = payload.get("mcp_context")
        named = context if isinstance(context, dict) else {}
        tool = named.get("tool_name")
        return {
            "server": str(named.get("server_name", "")),
            "tool": tool if isinstance(tool, str) else native.partition("_")[2],
            "arguments": fields,
        }

    def output(self, name: str, decision: Decision) -> Dict[str, object]:
        if decision.action == "ask":
            return {"decision": "ask", "reason": decision.message}
        return super().output(name, decision)

    def answer(self, event: Event, decision: Decision) -> Answer:
        found = super().answer(event, decision)
        return found if found.code or found.stdout else found._replace(stdout=b"{}\n")

    def settings(
        self, wanted: Mapping[str, Sequence[str]], hooks_dir: str
    ) -> Dict[str, object]:
        return {
            "contextFileName": "GEMINI.md",
            "hooksConfig": {"enabled": True},
            **super().settings(wanted, hooks_dir),
        }


ADAPTER = Gemini()
