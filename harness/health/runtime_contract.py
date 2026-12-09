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
        if self.flat_hooks:
            return {"command": command}
        return {"hooks": [{"type": "command", "command": command}]}

    def commands(self, entry: object) -> set[str]:
        if not isinstance(entry, dict):
            return set()
        handlers = [entry] if self.flat_hooks else entry.get("hooks", [])
        if not isinstance(handlers, list):
            return set()
        return {
            handler["command"]
            for handler in handlers
            if isinstance(handler, dict) and isinstance(handler.get("command"), str)
        }


CANONICAL_EVENTS = {
    "session_start": "SessionStart",
    "session_end": "SessionEnd",
    "stop": "Stop",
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
        start_context=StartContext("CLAUDE.md", expand_imports=True, agents_dir=".claude/agents"),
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
        start_context=StartContext("AGENTS.md", expand_imports=False, agents_dir=None),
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
