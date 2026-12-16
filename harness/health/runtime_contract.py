# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""Native integration paths, events and invocation capabilities shared by the packager."""

from dataclasses import dataclass

from harness.json_types import JsonObject

FRONTMATTER_INVOCATION = "disable-model-invocation"
CODEX_INVOCATION = "policy.allow_implicit_invocation"
CODEX_HOOKS = ".codex/hooks.json"
GEMINI_SETTINGS = ".gemini/settings.json"
ANTIGRAVITY_HOOKS = ".agents/hooks.json"
ANTIGRAVITY_HOOK_BLOCK = "agent-harness-guards"
ANTIGRAVITY_RUNTIME_EVENTS_BLOCK = "agent-harness-runtime-events"
ISOLATION_VERIFIED = "verified"
ISOLATION_NOT_GUARANTEED = "not_guaranteed"

EventTool = tuple[str, str]


@dataclass(frozen=True)
class ProfileIsolation:
    """Видит ли runtime только скиллы профиля (ADR 0044, H4); `reason` обязателен при not_guaranteed."""

    status: str
    reason: str = ""


@dataclass(frozen=True)
class StartContext:
    """Состав стартового контекста runtime в проекте (ADR 0044, A3)."""

    instructions: str
    expand_imports: bool
    agents_dir: str | None
    rules_dir: str = ".claude/rules"
    outside_context_paths: tuple[str, ...] = ()


def _format_hook_entry(command: str, *, flat_hooks: bool) -> JsonObject:
    if flat_hooks:
        return {"command": command}
    return {"hooks": [{"type": "command", "command": command}]}


def _extract_hook_commands(entry: object, *, flat_hooks: bool) -> set[str]:
    if not isinstance(entry, dict):
        return set()
    handlers = [entry] if flat_hooks else entry.get("hooks", [])
    if not isinstance(handlers, list):
        return set()
    return {
        handler["command"]
        for handler in handlers
        if isinstance(handler, dict) and isinstance(handler.get("command"), str)
    }


@dataclass(frozen=True)
class NativeAdapter:
    runtime: str
    config: str
    skill_root: str
    invocation_policy: str
    events: dict[str, str]
    flat_hooks: bool = False
    guard_config: str | None = None
    # Скрытый явный вызов убирает метаданные скилла из стартового контекста (ADR 0044, H1/H2).
    invocation_hides_metadata: bool = False
    # None: спайк #1312 этот runtime не проверял.
    profile_isolation: ProfileIsolation | None = None
    # None: стартовый контекст runtime не измеряется.
    start_context: StartContext | None = None

    def guard_path(self) -> str:
        if self.guard_config is None:
            raise ValueError(f"{self.runtime} has no built-in guard wiring")
        return self.guard_config

    def hook(self, command: str) -> JsonObject:
        return _format_hook_entry(command, flat_hooks=self.flat_hooks)

    def commands(self, entry: object) -> set[str]:
        return _extract_hook_commands(entry, flat_hooks=self.flat_hooks)


CANONICAL_EVENTS = {
    "session_start": "SessionStart",
    "session_end": "SessionEnd",
    "stop": "Stop",
}
GEMINI_EVENTS = {
    "session_start": "SessionStart",
    "session_end": "SessionEnd",
    "stop": "AfterAgent",
}
NATIVE_ADAPTERS = (
    NativeAdapter(
        "claude",
        ".claude/settings.json",
        ".claude/skills",
        FRONTMATTER_INVOCATION,
        CANONICAL_EVENTS,
        guard_config=".claude/settings.local.json",
        # H1 подтверждена (Claude Code 2.1.332).
        invocation_hides_metadata=True,
        profile_isolation=ProfileIsolation(
            ISOLATION_NOT_GUARANTEED,
            "в linked worktree без ссылки .claude/skills Claude Code находит полный набор "
            "скиллов main checkout через Git (ADR 0044, H4)",
        ),
        start_context=StartContext(
            "CLAUDE.md",
            expand_imports=True,
            agents_dir=".claude/agents",
            outside_context_paths=("~/.claude/CLAUDE.md", "~/.claude/skills"),
        ),
    ),
    NativeAdapter(
        "codex",
        CODEX_HOOKS,
        ".agents/skills",
        CODEX_INVOCATION,
        CANONICAL_EVENTS,
        guard_config=CODEX_HOOKS,
        # H2 опровергнута: `policy.allow_implicit_invocation: false` убирает описание (Codex CLI 0.172.0).
        invocation_hides_metadata=True,
        # H4 для Codex опровергнута.
        profile_isolation=ProfileIsolation(ISOLATION_VERIFIED),
        start_context=StartContext(
            "AGENTS.md",
            expand_imports=False,
            agents_dir=None,
            outside_context_paths=("~/.agents/skills",),
        ),
    ),
    NativeAdapter(
        "gemini",
        GEMINI_SETTINGS,
        ".agents/skills",
        FRONTMATTER_INVOCATION,
        GEMINI_EVENTS,
        guard_config=GEMINI_SETTINGS,
        # Подтверждено в #1445 (Gemini CLI 0.73.0): disable-model-invocation не скрывает метаданные,
        # но linked worktree видит только локальный .agents/skills (H4 опровергнута).
        invocation_hides_metadata=False,
        profile_isolation=ProfileIsolation(ISOLATION_VERIFIED),
        start_context=StartContext(
            "GEMINI.md",
            expand_imports=True,
            agents_dir=".gemini/agents",
            outside_context_paths=("~/.gemini/GEMINI.md", "~/.agents/skills"),
        ),
    ),
    NativeAdapter(
        "antigravity",
        ANTIGRAVITY_HOOKS,
        ".agents/skills",
        FRONTMATTER_INVOCATION,
        {"session_start": "SessionStart", "stop": "Stop"},
        flat_hooks=True,
        guard_config=ANTIGRAVITY_HOOKS,
        invocation_hides_metadata=True,
        profile_isolation=ProfileIsolation(ISOLATION_VERIFIED),
        start_context=StartContext(
            "AGENTS.md",
            expand_imports=False,
            agents_dir=None,
            outside_context_paths=("~/.gemini/config/skills",),
        ),
    ),
    NativeAdapter(
        "cursor",
        ".cursor/hooks.json",
        ".agents/skills",
        FRONTMATTER_INVOCATION,
        {"session_start": "sessionStart", "session_end": "sessionEnd", "stop": "stop"},
        flat_hooks=True,
    ),
)


NATIVE_ADAPTER_BY_RUNTIME = {adapter.runtime: adapter for adapter in NATIVE_ADAPTERS}


@dataclass(frozen=True)
class RuntimeHookDriver:
    """Declarative hook driver for a coding runtime (ADR 0051)."""

    runtime: str
    config: str
    template: str
    integration_id: str
    verify: str
    support: frozenset[EventTool]
    canonical_to_native: tuple[tuple[EventTool, EventTool], ...] = ()
    flat_hooks: bool = False

    def native_event_tool(self, event: str, tool: str) -> EventTool:
        for canonical, native in self.canonical_to_native:
            if canonical == (event, tool):
                return native
        return (event, tool)

    def canonical_event_tool(self, event: str, tool: str) -> EventTool:
        for canonical, native in self.canonical_to_native:
            if native == (event, tool):
                return canonical
        return (event, tool)

    def hook_entry(self, command: str) -> JsonObject:
        return _format_hook_entry(command, flat_hooks=self.flat_hooks)

    def parse_commands(self, entry: object) -> set[str]:
        return _extract_hook_commands(entry, flat_hooks=self.flat_hooks)


GEMINI_CANONICAL_TO_NATIVE: tuple[tuple[EventTool, EventTool], ...] = (
    (("PreToolUse", "Bash"), ("BeforeTool", "run_shell_command")),
    (("PreToolUse", "Write"), ("BeforeTool", "write_file")),
    (("PreToolUse", "Edit"), ("BeforeTool", "replace")),
    (("PreToolUse", "Skill"), ("BeforeTool", "activate_skill")),
    (("Stop", "*"), ("AfterAgent", "*")),
)

GEMINI_SUPPORT: frozenset[EventTool] = frozenset(
    {
        ("PreToolUse", "Bash"),
        ("PreToolUse", "Write"),
        ("PreToolUse", "Edit"),
        ("PreToolUse", "Skill"),
        ("Stop", "*"),
    }
)

ANTIGRAVITY_CANONICAL_TO_NATIVE: tuple[tuple[EventTool, EventTool], ...] = (
    (("PreToolUse", "Bash"), ("PreToolUse", "run_command")),
    (("PreToolUse", "Write"), ("PreToolUse", "write_file")),
    (("PreToolUse", "Edit"), ("PreToolUse", "edit_file")),
)

ANTIGRAVITY_SUPPORT: frozenset[EventTool] = frozenset(
    {
        ("PreToolUse", "Bash"),
        ("PreToolUse", "Write"),
        ("PreToolUse", "Edit"),
        ("Stop", "*"),
    }
)

CODEX_HOOK_SUPPORT: frozenset[EventTool] = frozenset(
    {
        ("PreToolUse", "Bash"),
        ("PreToolUse", "apply_patch"),
        ("Stop", "*"),
        ("SubagentStop", "*"),
    }
)

CLAUDE_HOOK_SUPPORT: frozenset[EventTool] = frozenset(
    {
        ("PreToolUse", "Bash"),
        ("PreToolUse", "Write"),
        ("PreToolUse", "Edit"),
        ("PreToolUse", "MultiEdit"),
        ("PreToolUse", "NotebookEdit"),
        ("PreToolUse", "EnterWorktree"),
        ("PreToolUse", "Skill"),
        ("PostToolUse", "Bash"),
        ("Stop", "*"),
        ("SubagentStop", "*"),
    }
)

RUNTIME_HOOK_DRIVERS: tuple[RuntimeHookDriver, ...] = (
    RuntimeHookDriver(
        runtime="claude",
        config=NATIVE_ADAPTER_BY_RUNTIME["claude"].guard_path(),
        template="settings.local.json.tmpl",
        integration_id="engineering-suite-hooks",
        verify=(
            "Open a fresh Claude Code session and confirm a guarded action "
            "(e.g. a direct commit to the base branch) is blocked by the wired hooks."
        ),
        support=CLAUDE_HOOK_SUPPORT,
    ),
    RuntimeHookDriver(
        runtime="codex",
        config=NATIVE_ADAPTER_BY_RUNTIME["codex"].guard_path(),
        template="codex-hooks.json.tmpl",
        integration_id="engineering-suite-codex-hooks",
        verify=(
            "Trust the project hooks layer in the second coding runtime, open a fresh session "
            "and confirm a guarded action (e.g. a direct commit to the base branch) is blocked."
        ),
        support=CODEX_HOOK_SUPPORT,
    ),
    RuntimeHookDriver(
        runtime="gemini",
        config=NATIVE_ADAPTER_BY_RUNTIME["gemini"].guard_path(),
        template="gemini-settings.json.tmpl",
        integration_id="engineering-suite-gemini-hooks",
        verify=(
            "Trust the project folder in ~/.gemini/trustedFolders.json (TRUST_FOLDER), open a "
            "fresh Gemini CLI session and confirm a guarded action (e.g. a direct commit to "
            "the base branch) is blocked."
        ),
        support=GEMINI_SUPPORT,
        canonical_to_native=GEMINI_CANONICAL_TO_NATIVE,
    ),
    RuntimeHookDriver(
        runtime="antigravity",
        config=NATIVE_ADAPTER_BY_RUNTIME["antigravity"].guard_path(),
        template="antigravity-hooks.json.tmpl",
        integration_id="engineering-suite-antigravity-hooks",
        verify=(
            "Trust the project workspace in Antigravity CLI, open a fresh session and confirm "
            "a guarded action (e.g. a direct commit to the base branch) is blocked by .agents/hooks.json."
        ),
        support=ANTIGRAVITY_SUPPORT,
        canonical_to_native=ANTIGRAVITY_CANONICAL_TO_NATIVE,
    ),
)

RUNTIME_HOOK_DRIVER_BY_RUNTIME: dict[str, RuntimeHookDriver] = {
    driver.runtime: driver for driver in RUNTIME_HOOK_DRIVERS
}

OBSERVED_HOOK_RUNTIMES: tuple[str, ...] = (
    *(driver.runtime for driver in RUNTIME_HOOK_DRIVERS),
    "unknown",
)
