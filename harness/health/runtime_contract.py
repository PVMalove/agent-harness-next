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
ANTIGRAVITY_RUNTIME_EVENTS_BLOCK = "agent-harness-runtime-events"
ISOLATION_VERIFIED = "verified"
ISOLATION_NOT_GUARANTEED = "not_guaranteed"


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
    # Скрытый явный вызов убирает метаданные скилла из стартового контекста (ADR 0044, H1/H2).
    invocation_hides_metadata: bool = False
    # None: спайк #1312 этот runtime не проверял.
    profile_isolation: ProfileIsolation | None = None
    # None: стартовый контекст runtime не измеряется.
    start_context: StartContext | None = None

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
