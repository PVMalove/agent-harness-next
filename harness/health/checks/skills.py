"""Проверка `files.skill_profiles`: корректность `.harness/skill-profiles.json` и сборки профилей (ADR 0044).

Файл необязателен: без него и без артефактов сборки проверка возвращает `ok`. Ошибки схемы,
неустановленный скилл, жёсткая зависимость вне профиля и неизвестная роль дают `fail`; мягкое
упоминание вне профиля, раздел `worker` без backend-orchestration и расхождение каталогов
`.harness/skill-profiles/` или `.harness/skill-profiles.lock.json` с конфигурацией дают `warn`.
Расхождение исправляют `harness update` и `harness health --fix` одной функцией сборки.
Заданный профиль даёт `warn` «изоляция не гарантирована» для каждого runtime, который
`runtime_contract.py` помечает `not_guaranteed`.
"""

from __future__ import annotations

from harness import skill_profiles

from ..context import HealthContext
from ..model import CheckResult, Fix
from ..runtime_contract import ISOLATION_NOT_GUARANTEED, NATIVE_ADAPTERS

CHECK_ID = "files.skill_profiles"
FIX_TEXT = (
    "исправьте перечисленные проблемы в .harness/skill-profiles.json и повторите harness health"
)
DRIFT_FIX_TEXT = (
    "пересоберите каталоги профилей скиллов: harness update или harness health --fix"
)


def _drift_message(paths: list[str]) -> str:
    return "каталоги профилей скиллов расходятся с конфигурацией: " + ", ".join(paths)


def _drift_fix(context: HealthContext) -> Fix:
    return Fix(
        text=DRIFT_FIX_TEXT,
        command=context.harness_command("update", str(context.repo)),
    )


def _isolation_warnings() -> list[str]:
    return [
        f"изоляция не гарантирована для runtime {adapter.runtime}: "
        f"{adapter.profile_isolation.reason}"
        for adapter in NATIVE_ADAPTERS
        if adapter.profile_isolation is not None
        and adapter.profile_isolation.status == ISOLATION_NOT_GUARANTEED
    ]


def check_skill_profiles(context: HealthContext) -> CheckResult:
    """Проверить профили скиллов против установленных скиллов, ролей и собранных каталогов."""
    resolution = skill_profiles.check(
        context.repo, orchestration_enabled=context.orchestration_enabled()
    )
    if resolution is None:
        leftovers = skill_profiles.drift(context.repo, None)
        if leftovers:
            return CheckResult(
                id=CHECK_ID,
                group="files",
                status="warn",
                message="профили скиллов не настроены, но остались артефакты сборки: "
                + ", ".join(leftovers),
                fix=_drift_fix(context),
            )
        return CheckResult(
            id=CHECK_ID,
            group="files",
            status="ok",
            message="профили скиллов не настроены: .harness/skill-profiles.json отсутствует",
        )
    if resolution.errors:
        return CheckResult(
            id=CHECK_ID,
            group="files",
            status="fail",
            message="; ".join([*resolution.errors, *resolution.warnings]),
            fix=Fix(text=FIX_TEXT),
        )
    try:
        divergent = skill_profiles.drift(context.repo, resolution.resolved)
    except ValueError as exc:
        return CheckResult(id=CHECK_ID, group="files", status="fail", message=str(exc))
    problems = list(resolution.warnings)
    if divergent:
        problems.append(_drift_message(divergent))
    if resolution.resolved.get("profiles"):
        problems.extend(_isolation_warnings())
    if problems:
        return CheckResult(
            id=CHECK_ID,
            group="files",
            status="warn",
            message="; ".join(problems),
            fix=_drift_fix(context) if divergent else None,
        )
    count = len(resolution.resolved.get("profiles") or {})
    return CheckResult(
        id=CHECK_ID,
        group="files",
        status="ok",
        message=f"профили скиллов корректны, профилей: {count}",
    )


def fix_skill_profiles(context: HealthContext, result: CheckResult) -> str | None:
    """`harness health --fix`: пересобрать профили той же функцией, что `harness update`.

    Действует только на `warn` с расхождением сборки (только мягкие предупреждения сборкой не
    исправить); некорректная конфигурация остаётся `fail`. Возвращает описание действия или None.
    """
    if result.status != "warn" or result.fix is None or result.fix.command is None:
        return None
    try:
        built = skill_profiles.build(
            context.repo, orchestration_enabled=context.orchestration_enabled()
        )
    except skill_profiles.SkillProfileError:
        return None
    if not built.changed:
        return None
    return "пересобраны профили скиллов: " + ", ".join(built.changed)
