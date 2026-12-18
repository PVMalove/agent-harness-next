"""Read-only diagnostics and `--fix` index rebuild for the normative standards library (ADR 0052)."""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType

from .. import project_files
from ..context import HealthContext
from ..model import CheckResult, Fix

_GROUP = "standards"
_STANDARDS_DIR_REL = project_files.STANDARDS_INDEX_REL.parent


@dataclass(frozen=True)
class _StandardsModules:
    config: ModuleType
    index: ModuleType
    local_lock: ModuleType
    validate: ModuleType


def _import_standards() -> _StandardsModules | None:
    """Import `harness.standards.*` lazily so standalone `.harness/health/` degrades to `skipped`."""
    try:
        from harness.standards import config as config_mod
        from harness.standards import index as index_mod
        from harness.standards import local_lock as local_lock_mod
        from harness.standards import validate as validate_mod
    except ImportError:
        return None
    return _StandardsModules(
        config=config_mod,
        index=index_mod,
        local_lock=local_lock_mod,
        validate=validate_mod,
    )


def _standards_active(context: HealthContext) -> tuple[bool, str]:
    if context.lock is None:
        return False, "harness.lock отсутствует — проверки стандартов пропущены"
    raw_caps = context.lock.get("capabilities")
    caps = (
        [item for item in raw_caps if isinstance(item, str)]
        if isinstance(raw_caps, list)
        else []
    )
    has_cap = any(cap in project_files.STANDARDS_CAPABILITIES for cap in caps)
    has_dir = (context.repo / _STANDARDS_DIR_REL).is_dir()
    has_cfg = (context.repo / project_files.STANDARDS_CONFIG_REL).exists()
    if not (has_cap or has_dir or has_cfg):
        return False, "стандарты проекта не подключены (capability стандартов не выбрана)"
    return True, ""


def _skipped(check_id: str, reason: str) -> CheckResult:
    return CheckResult(id=check_id, group=_GROUP, status="skipped", message=reason)


def check_config(context: HealthContext) -> CheckResult:
    """Проверить `.harness/standards.json` без записи на диск."""
    active, reason = _standards_active(context)
    if not active:
        return _skipped("standards.config", reason)

    standards_mod = _import_standards()
    if standards_mod is None:
        return _skipped(
            "standards.config",
            "пакет harness.standards недоступен в автономной копии health",
        )

    raw, problems = standards_mod.config.load_raw_config(context.repo)
    if raw is None and not problems:
        return CheckResult(
            id="standards.config",
            group=_GROUP,
            status="warn",
            message=(
                "файл .harness/standards.json отсутствует "
                "(используется профиль по умолчанию core/any)"
            ),
            fix=Fix(
                "Создайте .harness/standards.json по схеме .harness/standards.schema.json, "
                "чтобы задать языки, технологии и scale_profile."
            ),
        )
    if problems:
        preview = "; ".join(problems[:3])
        extra = f" (ещё {len(problems) - 3})" if len(problems) > 3 else ""
        return CheckResult(
            id="standards.config",
            group=_GROUP,
            status="fail",
            message=f"ошибки .harness/standards.json: {preview}{extra}",
            fix=Fix(
                "Исправьте .harness/standards.json по схеме .harness/standards.schema.json.",
                context.harness_command("standards", "validate", str(context.repo)),
            ),
        )

    cfg = standards_mod.config.parse_config(raw)
    langs = ", ".join(cfg.languages)
    return CheckResult(
        id="standards.config",
        group=_GROUP,
        status="ok",
        message=(
            f".harness/standards.json валиден "
            f"(scale_profile={cfg.scale_profile}, languages={langs})"
        ),
    )


def check_catalog(context: HealthContext) -> CheckResult:
    """Проверить каталог стандартов и `.harness/overlays/standards-local.lock` без записи."""
    active, reason = _standards_active(context)
    if not active:
        return _skipped("standards.catalog", reason)

    standards_mod = _import_standards()
    if standards_mod is None:
        return _skipped(
            "standards.catalog",
            "пакет harness.standards недоступен в автономной копии health",
        )

    _, resolved, report = standards_mod.validate.load_and_validate_catalog(context.repo)
    lock_issues = standards_mod.local_lock.validate_local_lock(context.repo, resolved)

    errors = [
        *report.errors,
        *(issue for issue in lock_issues if issue.severity == "error"),
    ]
    warnings = [
        *report.warnings,
        *(issue for issue in lock_issues if issue.severity == "warning"),
    ]

    if errors:
        preview = "; ".join(
            f"{issue.code} ({issue.path or '<config>'}): {issue.message}"
            for issue in errors[:3]
        )
        extra = f" (ещё {len(errors) - 3})" if len(errors) > 3 else ""
        lock_codes = {"missing_local_lock", "invalid_local_lock", "local_lock_drift"}
        if all(issue.code in lock_codes for issue in errors):
            fix = Fix(
                "Зафиксируйте локальные стандарты в .harness/overlays/standards-local.lock.",
                context.harness_command("standards", "lock-local", str(context.repo)),
            )
        else:
            fix = Fix(
                "Исправьте ошибки каталога стандартов и повторите проверку.",
                context.harness_command("standards", "validate", str(context.repo)),
            )
        return CheckResult(
            id="standards.catalog",
            group=_GROUP,
            status="fail",
            message=f"ошибки каталога стандартов: {preview}{extra}",
            fix=fix,
        )

    if warnings:
        stale = [issue for issue in warnings if issue.code == "stale_extension"]
        preview = "; ".join(
            f"{issue.code} ({issue.standard_id or issue.path or '<catalog>'}): {issue.message}"
            for issue in warnings[:3]
        )
        extra = f" (ещё {len(warnings) - 3})" if len(warnings) > 3 else ""
        if stale:
            target_id = stale[0].standard_id or ""
            verify_cmd = context.harness_command(
                "standards", "verify-local", str(context.repo), target_id
            )
            fix = Fix(
                f"Проверьте совместимость локального оверлея {target_id} с обновлённым базовым "
                "стандартом и обновите base_sha256.",
                verify_cmd,
            )
        else:
            fix = Fix(
                "Проверьте предупреждения каталога стандартов.",
                context.harness_command("standards", "validate", str(context.repo)),
            )
        return CheckResult(
            id="standards.catalog",
            group=_GROUP,
            status="warn",
            message=f"предупреждения каталога стандартов: {preview}{extra}",
            fix=fix,
        )

    return CheckResult(
        id="standards.catalog",
        group=_GROUP,
        status="ok",
        message=f"каталог стандартов и локальный lock валидны ({len(resolved)} стандартов)",
    )


def check_index(context: HealthContext) -> CheckResult:
    """Сверить `.harness/standards/INDEX.md` с эталонным выводом `render_index` без записи."""
    active, reason = _standards_active(context)
    if not active:
        return _skipped("standards.index", reason)

    standards_mod = _import_standards()
    if standards_mod is None:
        return _skipped(
            "standards.index",
            "пакет harness.standards недоступен в автономной копии health",
        )

    effective_config, resolved, report = (
        standards_mod.validate.load_and_validate_catalog(context.repo)
    )
    if not report.ok:
        return CheckResult(
            id="standards.index",
            group=_GROUP,
            status="fail",
            message=(
                "невозможно сверить .harness/standards/INDEX.md из-за ошибок "
                "каталога или конфигурации стандартов"
            ),
            fix=Fix(
                "Сначала исправьте ошибки стандартов, затем пересоберите индекс.",
                context.harness_command("standards", "validate", str(context.repo)),
            ),
        )

    expected = standards_mod.index.render_index(resolved, effective_config)
    index_path = context.repo / project_files.STANDARDS_INDEX_REL
    remedy = Fix(
        "Пересоберите .harness/standards/INDEX.md командой harness standards index "
        "или harness health --fix.",
        context.harness_command("standards", "index", str(context.repo)),
    )
    if not index_path.is_file():
        return CheckResult(
            id="standards.index",
            group=_GROUP,
            status="fail",
            message="файл .harness/standards/INDEX.md отсутствует",
            fix=remedy,
        )
    try:
        actual = index_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return CheckResult(
            id="standards.index",
            group=_GROUP,
            status="fail",
            message=f"не удалось прочитать .harness/standards/INDEX.md: {exc}",
            fix=remedy,
        )
    if actual != expected:
        return CheckResult(
            id="standards.index",
            group=_GROUP,
            status="fail",
            message=".harness/standards/INDEX.md устарел и расходится с каталогом стандартов",
            fix=remedy,
        )
    return CheckResult(
        id="standards.index",
        group=_GROUP,
        status="ok",
        message=".harness/standards/INDEX.md актуален",
    )


def fix_standards_index(context: HealthContext, result: CheckResult) -> str | None:
    """Пересобрать `.harness/standards/INDEX.md` при `--fix`, если каталог валиден."""
    if result.status != "fail":
        return None
    standards_mod = _import_standards()
    if standards_mod is None:
        return None
    _, _, report = standards_mod.validate.load_and_validate_catalog(context.repo)
    if not report.ok:
        return None
    standards_mod.index.generate_index(context.repo)
    return "пересобран .harness/standards/INDEX.md"
