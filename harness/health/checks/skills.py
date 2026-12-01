"""Проверка `files.skill_profiles`: корректность `.harness/skill-profiles.json` (ADR 0044).

Файл необязателен: без него проверка возвращает `ok`. Ошибки схемы, неустановленный скилл,
жёсткая зависимость вне профиля и неизвестная роль дают `fail`; мягкое упоминание вне профиля и
раздел `worker` без backend-orchestration дают `warn`.
"""

from __future__ import annotations

from harness import skill_profiles

from ..context import HealthContext
from ..model import CheckResult, Fix

CHECK_ID = "files.skill_profiles"
FIX_TEXT = (
    "исправьте .harness/skill-profiles.json по схеме "
    "harness/project/skill-profiles.schema.json и повторите harness health"
)


def check_skill_profiles(context: HealthContext) -> CheckResult:
    """Проверить профили скиллов против установленных скиллов и ролей проекта."""
    resolution = skill_profiles.check(
        context.repo, orchestration_enabled=context.orchestration_enabled()
    )
    if resolution is None:
        return CheckResult(
            id=CHECK_ID,
            group="files",
            status="ok",
            message="профили скиллов не настроены: .harness/skill-profiles.json отсутствует",
        )
    problems = [*resolution.errors, *resolution.warnings]
    if resolution.errors:
        return CheckResult(
            id=CHECK_ID,
            group="files",
            status="fail",
            message="; ".join(problems),
            fix=Fix(text=FIX_TEXT),
        )
    if resolution.warnings:
        return CheckResult(
            id=CHECK_ID, group="files", status="warn", message="; ".join(problems)
        )
    count = len(resolution.resolved.get("profiles") or {})
    return CheckResult(
        id=CHECK_ID,
        group="files",
        status="ok",
        message=f"профили скиллов корректны: {count} профилей",
    )
