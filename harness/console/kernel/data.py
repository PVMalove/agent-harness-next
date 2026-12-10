"""Сбор фактов средствами только стандартной библиотеки для экранов Dashboard и Diagnostics консоли.
Каждая функция здесь может импортироваться и выполняться без установленного пакета `textual` — экраны
`screens/*.py` только отрисовывают возвращаемые данные и не содержат собственной логики проверок health
или каталога сборщика.

Функция `harness.health.registry.run` вызывается внутри процесса через `run_health` с теми же
параметрами `snapshot_diff` и вызовом CLI, что и команда `cmd_health` в `harness/bin/harness.py`,
поэтому отчёт консоли в точности совпадает с отчётом CLI (включая дрейф снепшота скиллов). Статус дрейфа
и количество активных batch считываются через CLI сборщика и координатора с флагом `--json` в
подпроцессе, что исключает дублирование логики разрешения возможностей и журнала в консоли (оба факта
остаются опциональными: для проекта без `.harness/harness.lock` или без бэкенд-оркестрации отображается
«не подключено»).
"""

from __future__ import annotations

import difflib
import functools
import json
import runpy
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, cast

from ...health import registry as health_registry
from ...health.context import shell_join
from ...health.model import CheckResult, JsonObject, Report

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE = _PACKAGE_ROOT / "VERSION"
BIN_HARNESS_PATH = _PACKAGE_ROOT / "bin" / "harness.py"


@dataclass(frozen=True)
class DashboardData:
    """Факты для Dashboard: счётчики health, batch, Repo Map, memory, версия и дрейф."""

    ok: int
    warn: int
    fail: int
    skipped: int
    repo_map_tier: str
    harness_version: str
    drift_state: str
    active_batches: (
        int | None
    )  # None: backend-orchestration is not connected in this project
    # (status, check id, message) of every failed and then every warning check.
    problems: tuple[tuple[str, str, str], ...] = ()
    memory_index: CheckResult | None = None
    # (status, check id, message, area) of every check, in report order.
    checks: tuple[tuple[str, str, str, str], ...] = ()
    # The managed-file counts of `harness diff --json` by kind; None when it cannot be read.
    drift_counts: tuple[tuple[str, int], ...] | None = None


_DRIFT_KINDS = (
    "added",
    "missing",
    "package_changed",
    "local_changed",
    "conflict",
    "retired",
)


def drift_counts(payload: JsonObject | None) -> tuple[tuple[str, int], ...] | None:
    """The number of files of each drift kind in a `harness diff --json` result, or None."""
    if payload is None:
        return None
    return tuple(
        (kind, len(found) if isinstance(found := payload.get(kind), list) else 0)
        for kind in _DRIFT_KINDS
    )


def harness_version() -> str:
    """Считывает текущую версию харнесса из файла VERSION пакета."""
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def _repo_map_tier(report: Report) -> str:
    """Извлекает уровень готовности Repo Map (tier) из проверок отчёта health."""
    for check in report.checks:
        if check.id == "repo_map.tier":
            return check.message
    return "не установлен"


def drift_report(repo: Path, *, timeout: float = 30.0) -> JsonObject | None:
    """Результат `harness diff --json` в подпроцессе (состояние и счётчики дрейфа) либо None."""
    try:
        result = subprocess.run(
            [sys.executable, str(BIN_HARNESS_PATH), "diff", str(repo), "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    return cast(JsonObject, payload) if isinstance(payload, dict) else None


def drift_state(repo: Path, *, timeout: float = 30.0) -> str:
    """Вызывает `harness diff --json` в подпроцессе для определения состояния дрейфа управляемых файлов."""
    return _drift_state_of(drift_report(repo, timeout=timeout))


def _drift_state_of(payload: JsonObject | None) -> str:
    state = payload.get("state") if payload is not None else None
    return state if isinstance(state, str) else "неизвестно"


def active_batches(repo: Path, *, timeout: float = 30.0) -> int | None:
    """Возвращает количество открытых batch через `coordinator.py batch list --open`, либо None, если оркестрация не подключена."""
    coordinator = repo / ".harness" / "orchestration" / "coordinator.py"
    if not coordinator.is_file():
        return None
    try:
        result = subprocess.run(
            [
                sys.executable,
                str(coordinator),
                "--repo",
                str(repo),
                "batch",
                "list",
                "--open",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    batches = payload.get("batches") if isinstance(payload, dict) else None
    if not isinstance(batches, list):
        return None
    return len(batches)


@functools.cache
def _packager() -> dict[str, object]:
    """Кэширует пространство имён CLI сборщика харнесса для доступа к snapshot_diff и вызовам CLI."""
    return runpy.run_path(str(BIN_HARNESS_PATH))


def _update_targets(repo: Path) -> Callable[[str], bytes | None]:
    """What `harness update` would write at a project path: the package file for managed files,
    the template for seed files, None when the update writes nothing there. The package and the
    templates are read once for every path asked."""
    namespace = _packager()
    lock = namespace["load_lock"](repo)  # type: ignore[operator]
    package: dict[str, bytes] = {}
    if lock is not None:
        selected = namespace["selected_capabilities"](lock.get("capabilities"))  # type: ignore[operator]
        package = namespace["package_files"](selected)  # type: ignore[operator]
    templates: dict[str, bytes] | None = None

    def expected(relative: str) -> bytes | None:
        nonlocal templates
        found = package.get(relative)
        if found is None:
            if templates is None:
                templates = namespace["seed_template_files"](  # type: ignore[operator]
                    repo,
                    orchestration_enabled=(
                        repo / ".harness/orchestration.json"
                    ).exists(),
                )
            found = templates.get(relative)
        return found

    return expected


def _update_diff_lines(
    repo: Path, relative: str, expected: bytes | None
) -> list[str] | None:
    """The unified diff lines of `relative` against `expected`; None for a binary or unreadable
    file."""
    path = repo / relative
    try:
        local = path.read_bytes() if path.is_file() else b""
        before = local.decode("utf-8").splitlines(keepends=True)
        after = (expected or b"").decode("utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError):
        return None
    removed = expected is None and bool(local)
    return list(
        difflib.unified_diff(
            before,
            after,
            fromfile=f"проект/{relative}",
            tofile="(файл будет удалён)" if removed else f"после обновления/{relative}",
        )
    )


def update_diff_text(repo: Path, relative: str, *, max_lines: int = 600) -> str:
    """Unified diff of a project file against what `harness update` would write there: the package
    file for managed files, the template for seed files. Empty text means nothing would change."""
    lines = _update_diff_lines(repo, relative, _update_targets(repo)(relative))
    if lines is None:
        return "Бинарный или нечитаемый файл: diff недоступен."
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"… ещё {len(lines) - max_lines} строк\n"]
    return "".join(lines)


def update_diff_stats(repo: Path, paths: list[str]) -> dict[str, tuple[int, int]]:
    """The lines `harness update` would add and remove in each of `paths`, counted on the whole
    diff of `update_diff_text`; a binary or unreadable file has no counts."""
    expected = _update_targets(repo)
    stats: dict[str, tuple[int, int]] = {}
    for relative in paths:
        lines = _update_diff_lines(repo, relative, expected(relative))
        if lines is None:
            continue
        body = lines[2:]
        stats[relative] = (
            sum(1 for line in body if line.startswith("+")),
            sum(1 for line in body if line.startswith("-")),
        )
    return stats


def run_health(repo: Path, *, online: bool = False, fix: bool = False) -> Report:
    """Выполняет проверку состояния репозитория, аналогично вызову `harness health [--online] [--fix]`."""
    packager = _packager()
    return health_registry.run(
        repo,
        online=online,
        fix=fix,
        snapshot_diff=cast(Callable[[Path], JsonObject], packager["snapshot_diff"]),
        harness_cli=cast(tuple[str, ...], packager["HARNESS_CLI"]),
    )


def _runtime_unavailable(report: Report) -> bool:
    """Whether `orchestration.runtime` already proved the runtime did not answer in `report`."""
    return any(
        check.id == "orchestration.runtime" and check.status == "fail"
        for check in report.checks
    )


def collect_dashboard(repo: Path, *, online: bool = False) -> DashboardData:
    """Собирает сводные данные для экрана Dashboard. По умолчанию работает в режиме офлайн без ожидания сети."""
    # `harness diff --json` runs in its own process and reads only files, so it overlaps the
    # health checks instead of waiting for them.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending_drift = pool.submit(drift_report, repo)
        report = run_health(repo, online=online)
        drift = pending_drift.result()
    summary = report.summary()
    return DashboardData(
        ok=summary["ok"],
        warn=summary["warn"],
        fail=summary["fail"],
        skipped=summary["skipped"],
        repo_map_tier=_repo_map_tier(report),
        harness_version=harness_version(),
        drift_state=_drift_state_of(drift),
        drift_counts=drift_counts(drift),
        active_batches=None if _runtime_unavailable(report) else active_batches(repo),
        memory_index=next(
            (check for check in report.checks if check.id == "memory.index"), None
        ),
        problems=tuple(
            (check.status, check.id, check.message)
            for status in ("fail", "warn")
            for check in report.checks
            if check.status == status
        ),
        checks=tuple(
            (check.status, check.id, check.message, check.group)
            for check in report.checks
        ),
    )


def collect_diagnostics(repo: Path, *, online: bool = False) -> Report:
    """Формирует полный отчёт health для экрана Diagnostics, аналогичный запуску команды `harness health`."""
    return run_health(repo, online=online)


def apply_local_fixes(repo: Path, *, online: bool = False) -> Report:
    """Применяет локальные исправления проверок (создание директорий, обновление реестра) и повторно выполняет проверки."""
    return run_health(repo, online=online, fix=True)


def health_cli_line(repo: Path, *flags: str) -> str:
    """Формирует эквивалентную строковую команду CLI для запуска проверки health, например `harness health <repo> --online`."""
    return shell_join(["harness", "health", str(repo), *flags])
