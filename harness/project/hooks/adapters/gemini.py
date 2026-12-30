"""Google Gemini CLI: `.gemini/settings.json`, свои имена событий и инструментов (ADR 0051).

При коде 0 Gemini CLI ждёт в stdout JSON, поэтому и обычное разрешение отвечает `{}`. Вопрос
человеку (`ask`) без терминала останавливает `gemini -p`, поэтому его получает только harness, если
он сам запустил hook, а для Gemini CLI вопрос остаётся отказом. `AfterTool` приходит и после команды
с ошибкой, поэтому событие не подключено: по нему нельзя судить об успехе проверок.
"""

from __future__ import annotations

from typing import Dict, Mapping, Sequence

from .base import MCP, MODIFY, POWERSHELL, SHELL, SKILL, Adapter, Answer, Decision, Tool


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
    events = {"PreToolUse": "BeforeTool", "Stop": "AfterAgent"}
    tools = (
        Tool("run_shell_command", "Bash", SHELL, (("workdir", "dir_path"),)),
        Tool("write_file", "Write", MODIFY),
        Tool("replace", "Edit", MODIFY),
        Tool("activate_skill", "Skill", SKILL, (("skill", "name"),)),
        Tool("mcp_.*", "mcp", MCP),
    )
    timeout_unit = 1000
    on_failure = " || exit 2"
    windows_dialect = POWERSHELL
    # Ради совместимости Gemini CLI задаёт обе переменные.
    project_variables = ("GEMINI_PROJECT_DIR", "CLAUDE_PROJECT_DIR")
    session_variables = ("GEMINI_CLI",)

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

    def answer(self, name: str, decision: Decision) -> Answer:
        found = super().answer(name, decision)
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
