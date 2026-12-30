"""Решения по причинам блокировки hooks целевого проекта (ADR 0041, issue #1036).

Каждая причина правил из ``harness/project/hooks/guard_rules.py`` записана ровно в одной таблице:
``HOOK_FAILURE_MODES`` связывает проанализированный режим отказа с записью каталога FMEA, у
которой есть сценарий восстановления и автоматический тест; ``NO_RECOVERY`` называет причину,
по которой сценария восстановления нет и блокировка остаётся без remedy-шага.

Хуки работают на stdlib Python 3.9 и этот пакет не импортируют: из ``HOOK_FAILURE_MODES`` и
каталога ``scripts/fmea_catalog.py generate`` строит модуль
``harness/project/hooks/hook_fmea.py``.
"""

from __future__ import annotations

from harness.fmea.ids import FmeaId

# reason_code -> режим отказа каталога; порядок задаёт порядок ``HOOK_FMEA``.
HOOK_FAILURE_MODES: dict[str, FmeaId] = {
    "branch-name": FmeaId.HOOK_BRANCH_NAME,
    "worktree-branch-name": FmeaId.HOOK_WORKTREE_BRANCH_NAME,
    "scratch-location": FmeaId.HOOK_SCRATCH_LOCATION,
    "qa-gate-missing": FmeaId.HOOK_QA_GATE_MISSING,
    "unbounded-check": FmeaId.HOOK_UNBOUNDED_CHECK,
    "public-attribution": FmeaId.HOOK_PUBLIC_ATTRIBUTION,
    "direct-commit": FmeaId.HOOK_DIRECT_COMMIT,
    "pr-body-location": FmeaId.HOOK_PR_BODY_LOCATION,
    "public-metadata-file-unreadable": FmeaId.HOOK_PUBLIC_METADATA_FILE_UNREADABLE,
    "direct-commit-unresolved": FmeaId.HOOK_DIRECT_COMMIT_UNRESOLVED,
    "branch-force-delete": FmeaId.HOOK_BRANCH_FORCE_DELETE,
    "hook-check-crashed": FmeaId.HOOK_CHECK_CRASHED,
}

_HUMAN_CONFIG = "the protected configuration belongs to the human; an agent retry would bypass the guard"
_ADVISORY = "advisory: the hook never blocks, so its hint stays informational"
_HUMAN_CONSENT = "git cannot undo the action; a person allows it once or the agent takes the safe variant"

# reason_code -> why the block has no recovery scenario.
NO_RECOVERY: dict[str, str] = {
    "ok": "not a block",
    "internal-error": (
        "the hook could not decide; the failure is terminal and leads to root cause analysis"
    ),
    "dangerous-git": (
        "the destructive command is forbidden by design; retrying an equivalent would bypass the guard"
    ),
    "pr-merge": "only a human merges a pull request",
    "hook-policy-protected": _HUMAN_CONFIG,
    "hook-policy-changed": _HUMAN_CONFIG,
    "hook-policy-unparseable": _HUMAN_CONFIG,
    "agent-config-edit": _HUMAN_CONFIG,
    "mcp-config-edit": _HUMAN_CONSENT,
    "self-approval": "only a human answers the approval request of a hook",
    "outside-workspace": _HUMAN_CONSENT,
    "project-loss": _HUMAN_CONSENT,
    "secret-access": _HUMAN_CONSENT,
    "secret-leak": "only a human sends a secret out of the project",
    "secret-in-commit": _HUMAN_CONSENT,
    "system-change": _HUMAN_CONSENT,
    "remote-code": _HUMAN_CONSENT,
    "publication": _HUMAN_CONSENT,
    "infrastructure-change": _HUMAN_CONSENT,
    "data-loss": _HUMAN_CONSENT,
    "unrestricted-agent": _HUMAN_CONSENT,
    "apply-patch-unparseable": (
        "a reinstalled adapter or another runtime payload is needed; "
        "that is an infrastructure or human action"
    ),
    "secret-in-prompt": _ADVISORY,
    "edited-file-broken": _ADVISORY,
    "risky-path-first-touch": _ADVISORY,
    "targeted-checks-unreported": _ADVISORY,
    "sensitive-path-touched": _ADVISORY,
    "runtime-autostart-failed": _ADVISORY,
}
