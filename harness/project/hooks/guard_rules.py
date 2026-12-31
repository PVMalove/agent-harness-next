"""Правила hooks одной таблицей: что проверяется, на каких действиях и чем грозит нарушение.

Правило описывает действие, а не ИИ: `on` называет событие и профили действий (`shell`,
`file.modify`, …), которые адаптер каждого ИИ сопоставляет со своими инструментами. Проверка —
функция `check(event)` в соседнем модуле; ядро (`guard.py`) загружает её, только когда она нужна.
Правило с `agent` работает у одного субагента: его подключает frontmatter агента, а не `guard.sh`.

Таблицу читает и пакет harness (установка, `harness health`, Console), поэтому модуль ничего не
импортирует из соседних. `hook_id` и причины зарегистрированы в systemFields.v1.
"""

from __future__ import annotations

from typing import Dict, FrozenSet, NamedTuple, Tuple

PROFILES = ("minimal", "standard", "strict")
REASON_OK = "ok"
REASON_INTERNAL_ERROR = "internal-error"

SHELL = ("shell",)
MODIFY = ("file.modify",)
READ = ("file.read",)
WEB = ("web.fetch",)
# Вызов MCP, который не удалось перевести в команду или действие с файлом.
MCP = ("mcp",)
# Событие без инструмента: конец хода агента.
TURN_END: Dict[str, Tuple[str, ...]] = {"Stop": (), "SubagentStop": ()}


class Finding(NamedTuple):
    """Что нашло правило.

    Пустая `reason` — причина правила по умолчанию; названная причина получает сценарий
    восстановления из каталога FMEA. `ask` — человек может подтвердить действие. `context` —
    подсказка модели, `notice` — сообщение человеку, `evidence` — путь к записи о находке."""

    message: str
    reason: str = ""
    ask: bool = False
    context: str = ""
    notice: str = ""
    evidence: str = ""


class Rule(NamedTuple):
    """Строка таблицы.

    Критичное правило при своём сбое запрещает действие, остальные разрешают с предупреждением.
    Совещательное (`advisory`) не запрещает никогда. Профиль `minimal` понижает запрет
    некритичного правила до предупреждения."""

    hook_id: str
    check: str
    on: Dict[str, Tuple[str, ...]]
    # Первая причина — по умолчанию.
    reasons: Tuple[str, ...] = (REASON_OK,)
    critical: bool = False
    advisory: bool = False
    profiles: Tuple[str, ...] = PROFILES
    # Проверка, которая защищает там, где ИИ не доставляет это действие; "" — её нет.
    out_of_hook: str = ""
    # ИИ, для которых правило имеет смысл; пусто — все.
    runtimes: Tuple[str, ...] = ()
    # Файл субагента, чей frontmatter запускает правило; "" — его запускает `guard.sh`.
    agent: str = ""

    @property
    def module(self) -> str:
        """Файл hooks, в котором лежит проверка."""
        return self.check.partition(":")[0] + ".py"

    @property
    def guards(self) -> bool:
        """Может ли правило запретить действие; остальные ведут учёт и подсказывают."""
        return not self.advisory and self.reasons != (REASON_OK,)


# Порядок — порядок проверки: сначала запреты, затем учёт и подсказки, которые нужны только
# разрешённому действию.
RULES: Tuple[Rule, ...] = (
    Rule(
        "protect-hook-policy",
        "protect_hook_policy:check",
        {"PreToolUse": SHELL + MODIFY, "PostToolUse": SHELL},
        (
            "hook-policy-protected",
            "hook-policy-changed",
            "hook-policy-unparseable",
            "agent-config-edit",
            "mcp-config-edit",
            "self-approval",
            "apply-patch-unparseable",
        ),
        critical=True,
        out_of_hook="hook_policy_sha256 в brief",
    ),
    Rule(
        "block-dangerous-git",
        "git_rules:check",
        {"PreToolUse": SHELL},
        ("dangerous-git", "branch-force-delete"),
        critical=True,
    ),
    Rule(
        "protect-files",
        "protect_files:check",
        {"PreToolUse": SHELL + MODIFY},
        ("outside-workspace", "project-loss"),
        critical=True,
        out_of_hook="песочница ИИ",
    ),
    Rule(
        "protect-secrets",
        "protect_secrets:check",
        {"PreToolUse": SHELL + MODIFY + READ + WEB + MCP},
        ("secret-access", "secret-leak", "secret-in-commit"),
        critical=True,
    ),
    Rule(
        "block-dangerous-commands",
        "dangerous_commands:check",
        {"PreToolUse": SHELL + MCP},
        (
            "system-change",
            "remote-code",
            "publication",
            "infrastructure-change",
            "data-loss",
            "unrestricted-agent",
        ),
        critical=True,
    ),
    Rule(
        "block-direct-master",
        "direct_commits:check",
        {"PreToolUse": SHELL},
        ("direct-commit", "direct-commit-unresolved"),
        critical=True,
        out_of_hook="dispatch publish пушит только ветку batch",
    ),
    Rule(
        "block-pr-merge",
        "pr_commands:check",
        {"PreToolUse": SHELL},
        ("pr-merge",),
        critical=True,
    ),
    Rule(
        "block-public-attribution",
        "public_attribution:check",
        {"PreToolUse": SHELL},
        ("public-attribution", "public-metadata-file-unreadable"),
        critical=True,
        out_of_hook="CI check_public_metadata.py",
    ),
    Rule(
        "check-branch-name",
        "branch_names:check_branches",
        {"PreToolUse": SHELL},
        ("branch-name",),
        critical=True,
        out_of_hook="batch create по branch_pattern",
    ),
    Rule(
        "check-worktree-branch-name",
        "branch_names:check_worktree",
        {"PreToolUse": ("worktree",)},
        ("worktree-branch-name",),
        critical=True,
        out_of_hook="batch create по branch_pattern",
    ),
    Rule(
        "require-qa-gate",
        "qa_gate_state:require",
        {"PreToolUse": SHELL},
        ("qa-gate-missing",),
        critical=True,
        out_of_hook="qa_evidence_verify",
    ),
    Rule(
        "block-scratch-outside-docs-tasks",
        "scratch_location:check",
        {"PreToolUse": MODIFY},
        ("scratch-location", "apply-patch-unparseable", "pr-body-location"),
        critical=True,
    ),
    Rule(
        "require-bounded-check",
        "bounded_check:check",
        {"PreToolUse": SHELL},
        ("unbounded-check", "hook-check-crashed"),
        out_of_hook="VerificationPlan",
    ),
    # Успех команды подтверждает только событие Claude Code: у остальных ИИ событие после команды
    # приходит и при ошибке.
    Rule(
        "mark-qa-gate-passed",
        "qa_gate_state:mark",
        {"PostToolUse": SHELL},
        runtimes=("claude",),
    ),
    Rule("count-skill-usage", "skill_usage:check", {"PreToolUse": ("skill",)}),
    Rule(
        "check-prompt-secrets",
        "prompt_secrets:check",
        {"UserPromptSubmit": ()},
        ("secret-in-prompt",),
        advisory=True,
    ),
    Rule(
        "check-edited-file",
        "edited_files:check",
        {"PostToolUse": MODIFY + SHELL},
        ("edited-file-broken",),
        advisory=True,
        profiles=("standard", "strict"),
        out_of_hook="qa_gate_commands",
    ),
    Rule(
        "impact-first-touch",
        "change_impact_hooks:impact_first_touch",
        {"PreToolUse": MODIFY},
        ("risky-path-first-touch",),
        advisory=True,
        profiles=("standard", "strict"),
        out_of_hook="ChangeImpact-gate по ADR 0023",
    ),
    Rule(
        "sensitive-path-recheck",
        "change_impact_hooks:sensitive_path_recheck",
        {"PreToolUse": MODIFY},
        ("sensitive-path-touched",),
        advisory=True,
        profiles=("strict",),
        out_of_hook="граница strict (dispatch propose, qa run, publish)",
    ),
    Rule(
        "targeted-check-reminder",
        "change_impact_hooks:targeted_check_reminder",
        {"PreToolUse": MODIFY, **TURN_END},
        ("targeted-checks-unreported",),
        advisory=True,
        profiles=("standard", "strict"),
        out_of_hook="сверка checks_run",
    ),
    Rule(
        "session-context",
        "session_context:check",
        {"SessionStart": (), "SubagentStart": (), "PreCompact": ()},
    ),
    # Файл с окружением сессии даёт hook-у только Claude Code.
    Rule(
        "session-start",
        "session_start:check",
        {"SessionStart": ()},
        runtimes=("claude",),
    ),
    # Автозапуск runtime (ADR 0031) опирается на переменные сессии Claude Code.
    Rule(
        "runtime-autostart",
        "runtime_autostart:check",
        {"PreToolUse": SHELL, **TURN_END},
        ("runtime-autostart-failed",),
        advisory=True,
        out_of_hook="remedy [runtime_unavailable]",
        runtimes=("claude",),
    ),
    # Граница субагента test-author (ADR 0035): отвечает своими причинами, без профиля проекта.
    Rule(
        "test-author-guard",
        "test-author-guard:main",
        {"PreToolUse": SHELL + MODIFY},
        critical=True,
        runtimes=("claude",),
        agent=".claude/agents/test-author.md",
    ),
)

# Отказы, которые человек может снять один раз (`approvals.py`). Остальные так не снять: слить PR,
# отправить коммит в защищённую ветку, изменить hooks или отправить секрет человек может только сам.
APPROVABLE: FrozenSet[str] = frozenset(
    {
        "branch-force-delete",
        "branch-name",
        "dangerous-git",
        "data-loss",
        "hook-check-crashed",
        "infrastructure-change",
        "mcp-config-edit",
        "outside-workspace",
        "pr-body-location",
        "project-loss",
        "public-attribution",
        "public-metadata-file-unreadable",
        "publication",
        "qa-gate-missing",
        "remote-code",
        "scratch-location",
        "secret-access",
        "secret-in-commit",
        "system-change",
        "unbounded-check",
        "unrestricted-agent",
        "worktree-branch-name",
    }
)

HOOK_IDS: Tuple[str, ...] = tuple(rule.hook_id for rule in RULES if not rule.agent)
REASON_CODES: Tuple[str, ...] = tuple(
    dict.fromkeys(
        [
            REASON_OK,
            REASON_INTERNAL_ERROR,
            *(reason for rule in RULES for reason in rule.reasons),
        ]
    )
)


def for_event(runtime: str, name: str, profile: str) -> Tuple[Rule, ...]:
    """Правила, которые проверяют это событие ИИ; `profile` — "" для события без инструмента."""
    return tuple(
        rule
        for rule in RULES
        if not rule.agent
        and name in rule.on
        and (profile in rule.on[name] if rule.on[name] else True)
        and (not rule.runtimes or runtime in rule.runtimes)
    )


def wanted(runtime: str) -> Dict[str, Tuple[str, ...]]:
    """События и профили действий, которые правила просят у ИИ."""
    found: Dict[str, Tuple[str, ...]] = {}
    for rule in RULES:
        if rule.agent or (rule.runtimes and runtime not in rule.runtimes):
            continue
        for name, profiles in rule.on.items():
            found[name] = tuple(dict.fromkeys([*found.get(name, ()), *profiles]))
    return found
