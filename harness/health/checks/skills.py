"""Проверка `files.skill_profiles`: корректность `.harness/skill-profiles.json` и сборки профилей (ADR 0044).

Файл необязателен: без него и без артефактов сборки проверка возвращает `ok`. Ошибки схемы,
неустановленный скилл, жёсткая зависимость вне профиля и неизвестная роль дают `fail`; мягкое
упоминание вне профиля, раздел `worker` без backend-orchestration и расхождение каталогов
`.harness/skill-profiles/` или `.harness/skill-profiles.lock.json` с конфигурацией дают `warn`.
Расхождение исправляют `harness update` и `harness health --fix` одной функцией сборки.
Заданный профиль даёт `warn` «изоляция не гарантирована» для каждого runtime, который
`runtime_contract.py` помечает `not_guaranteed`.

Проверка `files.context_budget` сравнивает оценку стартового контекста (`harness.context_budget`)
с бюджетом из того же файла: без бюджета `ok` с итогами, превышение порога — `warn` с итогом,
порогом и тремя крупнейшими источниками, некорректная конфигурация — `warn`. `fail` она не даёт.
"""

from __future__ import annotations

from harness import context_budget, skill_profiles
from harness.token_estimator import TOKEN_ESTIMATOR_VERSION

from ..context import HealthContext
from ..model import CheckResult, Fix
from ..runtime_contract import ISOLATION_NOT_GUARANTEED, NATIVE_ADAPTERS

CHECK_ID = "files.skill_profiles"
BUDGET_CHECK_ID = "files.context_budget"
BUDGET_FIX_TEXT = (
    "сократите крупнейшие источники или поднимите порог в .harness/skill-profiles.json"
)
FIX_TEXT = "исправьте перечисленные проблемы в .harness/skill-profiles.json и повторите harness health"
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


def _totals(
    cells: tuple[context_budget.Cell, ...], *, with_budget: bool = False
) -> str:
    parts = []
    for cell in cells:
        part = f"{cell.label()} {cell.total_tokens}"
        if with_budget and cell.budget_tokens is not None:
            part += f" (порог {cell.budget_tokens})"
        parts.append(part)
    return f"оценщик {TOKEN_ESTIMATOR_VERSION}: " + ", ".join(parts)


def _overrun(cell: context_budget.Cell) -> str:
    largest = ", ".join(f"{source.path} {source.tokens}" for source in cell.largest())
    return (
        f"{cell.label()}: итог {cell.total_tokens} > порог {cell.budget_tokens}; "
        f"крупнейшие: {largest}"
    )


def check_context_budget(context: HealthContext) -> CheckResult:
    """Сравнить оценку стартового контекста с бюджетом `.harness/skill-profiles.json`; никогда не `fail`.

    Домашний каталог не читается: глобальный профиль пользователя в итог не входит.
    """
    measurement = context_budget.measure(
        context.repo, orchestration_enabled=context.orchestration_enabled(), home=None
    )
    cells = measurement.cells
    if measurement.config_problems:
        return CheckResult(
            id=BUDGET_CHECK_ID,
            group="files",
            status="warn",
            message="бюджет стартового контекста не проверен: .harness/skill-profiles.json "
            "некорректен (см. files.skill_profiles); итоги " + _totals(cells),
        )
    if all(cell.budget_tokens is None for cell in cells):
        return CheckResult(
            id=BUDGET_CHECK_ID,
            group="files",
            status="ok",
            message="итоги стартового контекста, "
            + _totals(cells)
            + "; бюджет не задан: задайте budget.total_tokens или budget.profiles "
            "в .harness/skill-profiles.json",
        )
    exceeded = context_budget.over_budget(measurement)
    if exceeded:
        return CheckResult(
            id=BUDGET_CHECK_ID,
            group="files",
            status="warn",
            message="стартовый контекст превышает бюджет: "
            + "; ".join(_overrun(cell) for cell in exceeded),
            fix=Fix(text=BUDGET_FIX_TEXT),
        )
    return CheckResult(
        id=BUDGET_CHECK_ID,
        group="files",
        status="ok",
        message="стартовый контекст в пределах бюджета, "
        + _totals(cells, with_budget=True),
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
