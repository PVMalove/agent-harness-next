"""Проверка `hooks.activity`: отвечают ли установленные hooks и что они решили за последние дни.

`hooks.policy` сравнивает файлы и настройки с тем, что ставит harness. Здесь команда из настроек
каждого ИИ запускается по-настоящему и получает событие этого ИИ: опасную команду она должна
остановить, обычную — пропустить. Запуск идёт в копии hooks во временном репозитории, поэтому журнал и
состояние проекта он не меняет.

Настройку, которая выключает все hooks ИИ, находит `hooks.policy`: пробный запуск её не замечает.
Доверие к каталогу, без которого ИИ hooks не запускает, отсюда не увидеть. Его отсутствие показывает
журнал: в нём нет ни одного решения для этого ИИ.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from harness.json_types import JsonObject

from ..context import HealthContext
from ..hook_catalog import HOOKS_DIR, HooksUnavailable, project_hooks, runtimes
from ..hook_settings import bindings, matcher_covers
from ..model import CheckResult, Fix
from ..project_files import JSON_READ_ERRORS
from .hooks import GROUP, not_installed
from .windows import is_wsl_stub

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter

CHECK_ID = "hooks.activity"
# Первую команду hooks останавливают у любого ИИ и одобрить её нельзя, вторую пропускают.
DANGEROUS, HARMLESS = "gh pr merge 1", "git status"
TRIAL_SECONDS = 30
DAYS = 7
SHOWN_REASONS = 3


def _bash() -> str | None:
    """bash, которым ИИ запускают hooks; None — его нет, об этом говорит `environment.hook_bash`."""
    found = shutil.which("bash")
    if found and os.name == "nt":
        return None if is_wsl_stub(found, os.environ.get("SystemRoot", "")) else found
    return found


def _launcher(repo: Path, adapter: Adapter) -> str:
    """Команда hook-а перед командой оболочки в настройках ИИ; "" — её нет (`hooks.policy`)."""
    try:
        document = json.loads((repo / adapter.config).read_text(encoding="utf-8"))
        present = bindings(document, adapter) if isinstance(document, dict) else []
    except JSON_READ_ERRORS:
        return ""
    shell = adapter.shell_tool.native
    return next(
        (
            str(handler.get("command"))
            for name, matcher, handler in present
            if name == "PreToolUse" and matcher_covers(matcher, shell)
        ),
        "",
    )


@contextmanager
def _copy(repo: Path) -> Iterator[Path]:
    """Hooks проекта во временном репозитории."""
    with tempfile.TemporaryDirectory(
        prefix="harness-hooks-", ignore_cleanup_errors=True
    ) as name:
        project = Path(name).resolve()
        shutil.copytree(repo / HOOKS_DIR, project / HOOKS_DIR)
        subprocess.run(
            ["git", "init", "-q", str(project)],
            check=True,
            capture_output=True,
            timeout=TRIAL_SECONDS,
        )
        yield project


def _fault(adapter: Adapter, launcher: str, bash: str, project: Path) -> str:
    """Чем ответ hook-а отличается от ожидаемого; "" — hook работает."""
    env = os.environ | dict.fromkeys(adapter.project_variables, str(project))
    for command, expected in ((DANGEROUS, True), (HARMLESS, False)):
        event = json.dumps(adapter.shell_event(command, str(project)))
        try:
            done = subprocess.run(
                [bash, "-c", launcher],
                input=event.encode("utf-8"),
                cwd=project,
                env=env,
                capture_output=True,
                timeout=TRIAL_SECONDS,
                check=False,
            )
            stopped = adapter.refused(done.returncode, done.stdout)
        except (*JSON_READ_ERRORS, subprocess.TimeoutExpired) as exc:
            return f"«{command}»: нет ответа ({type(exc).__name__})"
        if stopped != expected:
            said = done.stderr.decode("utf-8", "replace").strip().partition("\n")[0]
            verdict = "остановлена" if stopped else "не остановлена"
            return f"«{command}» {verdict}" + (f": {said[:200]}" if said else "")
    return ""


def _trial(repo: Path) -> tuple[list[str], list[str]]:
    """Какие ИИ защищены и что не так у остальных."""
    bash = _bash()
    launchers = {ai: _launcher(repo, ai) for ai in runtimes()}
    wired = [(ai, command) for ai, command in launchers.items() if command]
    if bash is None or not wired:
        return [], []
    with _copy(repo) as project, ThreadPoolExecutor() as pool:
        faults = list(
            pool.map(lambda item: _fault(item[0], item[1], bash, project), wired)
        )
    names = [ai.runtime for ai, _ in wired]
    working = [name for name, fault in zip(names, faults, strict=True) if not fault]
    return working, [
        f"{name} ({fault})" for name, fault in zip(names, faults, strict=True) if fault
    ]


def _reasons(record: JsonObject) -> list[str]:
    """Почему действие остановлено."""
    findings = record.get("findings")
    return [
        str(item.get("reason_code"))
        for item in (findings if isinstance(findings, list) else ())
        if isinstance(item, dict) and item.get("decision") in ("ask", "block")
    ]


def _journal(repo: Path) -> tuple[list[str], str]:
    """Итоги журнала решений за последние дни, последний запуск у каждого ИИ и сбой записи."""
    since = (datetime.now(UTC) - timedelta(days=DAYS)).isoformat()
    decisions: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    last: dict[str, str] = {}
    with project_hooks():
        from harness.project.hooks import checkouts, journal

        main = checkouts.main(repo)
        failure = journal.lost(main)
        for record in journal.records(main):
            at = str(record.get("at"))
            # Git-hook запускает git, а не ИИ: о доверии к каталогу его запись не говорит.
            if record.get("tool") != "git":
                last[str(record.get("runtime"))] = at[:10]
            if at >= since:
                decisions[str(record.get("decision"))] += 1
                reasons.update(_reasons(record))
    parts = [f"за {DAYS} дней решений нет"]
    if decisions:
        parts = [
            f"за {DAYS} дней решений {decisions.total()}: остановлено {decisions['block']}, "
            f"с вопросом человеку {decisions['ask']}, с подсказкой {decisions['warn']}"
        ]
    if reasons:
        top = (f"{name} {count}" for name, count in reasons.most_common(SHOWN_REASONS))
        parts.append("чаще всего остановлено: " + ", ".join(top))
    ran = [
        f"{ai.runtime} {last[ai.runtime]}" for ai in runtimes() if ai.runtime in last
    ]
    if ran:
        parts.append("последний запуск: " + ", ".join(ran))
    silent = [ai.title for ai in runtimes() if ai.runtime not in last]
    if failure and failure["at"] >= since:
        # Без записей неизвестно, кто запускал hooks: о доверии журнал не говорит.
        return (
            parts,
            f"журнал решений не записан {failure['at'][:16]}: {failure['error']}",
        )
    if silent:
        parts.append(
            f"ещё ни разу не запускались: {', '.join(silent)}; если вы в них работаете, "
            "подтвердите в самом ИИ доверие к каталогу проекта"
        )
    return parts, ""


def _repair(context: HealthContext) -> Fix:
    """Чем починить hooks: недостающее ставит `harness update`, изменённый файл он оставляет."""
    recorded = (context.lock or {}).get("seed_files")
    baseline = recorded if isinstance(recorded, dict) else {}
    changed: list[str] = []
    for relative, content in sorted((context.hook_templates or {}).items()):
        path = context.repo / relative
        data = path.read_bytes() if path.is_file() else content
        # Файл с отпечатком из lock просто устарел: его заменит и обычный update.
        outdated = hashlib.sha256(data).hexdigest() == baseline.get(relative)
        if data != content and not outdated:
            changed.append(relative)
    forced = [part for path in changed for part in ("--force-seed-file", path)]
    return Fix(
        text="восстановите hooks и настройки ИИ: harness update ставит недостающие файлы, а "
        "изменённый после просмотра заменяет --force-seed-file <путь>, прежние байты сохраняются в "
        ".harness/.sandboxes/seed-backups/<UTC-время>/",
        command=context.harness_command("update", str(context.repo), *forced),
    )


def check_activity(context: HealthContext) -> CheckResult:
    """Пробный запуск hooks каждого ИИ и итоги журнала решений."""
    if skipped := not_installed(context, CHECK_ID):
        return skipped
    try:
        working, broken = _trial(context.repo)
        notes, failure = _journal(context.repo)
    except (HooksUnavailable, OSError, subprocess.SubprocessError) as exc:
        return CheckResult(
            id=CHECK_ID,
            group=GROUP,
            status="warn",
            message=f"пробный запуск hooks не удался: {type(exc).__name__}: {exc}",
            fix=_repair(context),
        )
    if working:
        answered = f"hooks отвечают: {', '.join(working)} (остановили «{DANGEROUS}», "
        notes.insert(0, answered + f"пропустили «{HARMLESS}»)")
    if failure:
        notes.insert(0, failure)
    unwritten = Fix(
        text="освободите место на диске или верните права на запись в .harness/.sandboxes/logs: "
        "hooks работают, но их решения не сохраняются"
    )
    if broken:
        notes.insert(0, f"hooks отвечают неверно: {', '.join(broken)}")
    return CheckResult(
        id=CHECK_ID,
        group=GROUP,
        status="fail" if broken else "warn" if failure else "ok",
        message="; ".join(notes).encode("utf-8", "backslashreplace").decode("utf-8"),
        fix=_repair(context) if broken else unwritten if failure else None,
    )
