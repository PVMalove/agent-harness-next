"""Targeted Diagnostics fix behavior in DiagnosticsScreen and ScreenService cache invalidation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from textual._context import active_app
from textual.widgets import Button, Static

from harness.console.backend.application.screens import ScreenService
from harness.console.tui.screens.diagnostics import DiagnosticsScreen
from harness.health.model import CheckResult, Fix, Report


def _stub_screen(tmp_path: Path) -> tuple[DiagnosticsScreen, dict[str, MagicMock]]:
    screen = DiagnosticsScreen(tmp_path, client=MagicMock())
    widgets: dict[str, MagicMock] = {
        "#fix-selected-check": MagicMock(spec=Button),
        "#apply-fixes": MagicMock(spec=Button),
        "#check-fix-status": MagicMock(spec=Static),
        "#copy-check-command": MagicMock(spec=Button),
        "#check-detail": MagicMock(spec=Static),
        "#check-remedy": MagicMock(spec=Static),
        "#check-command": MagicMock(spec=Static),
        "#check-jump": MagicMock(),
        "#diagnostics-confirmation": MagicMock(spec=Static),
        "#diagnostics-report": MagicMock(spec=Static),
        "#diagnostics-pair": MagicMock(),
    }

    def query_one(selector: str, *_args: object) -> MagicMock:
        return widgets[selector]

    screen.query_one = query_one  # type: ignore[method-assign,assignment]
    screen.query = lambda selector: [widgets[selector]] if selector in widgets else []  # type: ignore[method-assign,assignment]
    screen.notify = MagicMock()  # type: ignore[method-assign]
    return screen, widgets


def test_diagnostics_tui_blocks_manual_check_and_confirms_targeted_fix(
    tmp_path: Path,
) -> None:
    manual = CheckResult(
        "hooks.policy",
        "hooks",
        "fail",
        "Нет policy",
        Fix("Обновите вручную", "harness update ."),
        auto_fixable=False,
    )
    fixable = CheckResult(
        "files.skill_registry",
        "files",
        "warn",
        "Реестр устарел",
        Fix("Пересобрать реестр", None),
        auto_fixable=True,
    )
    screen, widgets = _stub_screen(tmp_path)
    screen._report = Report(1, str(tmp_path), False, [manual, fixable])
    screen._state = "ready"
    token = active_app.set(SimpleNamespace(language="ru"))  # type: ignore[arg-type]
    try:
        screen._show_check(manual)
        assert widgets["#fix-selected-check"].disabled is True
        assert "Автофикс недоступен" in str(
            widgets["#check-fix-status"].update.call_args[0][0]
        )

        captured: list[tuple[object, bool, bool]] = []

        def _fake_run_health(
            run: object, *, online: bool = False, fix_run: bool = False
        ) -> None:
            captured.append((run, online, fix_run))

        screen._run_health = _fake_run_health  # type: ignore[method-assign]

        screen._on_fix_selected_pressed()
        assert screen._confirming_check_id is None
        assert not captured
        assert screen.notify.call_count > 0  # type: ignore[attr-defined]

        screen._show_check(fixable)
        assert widgets["#fix-selected-check"].disabled is False
        screen._on_fix_selected_pressed()
        assert screen._confirming_check_id == "files.skill_registry"
        confirmation_text = str(
            widgets["#diagnostics-confirmation"].update.call_args[0][0]
        )
        assert "--fix --check files.skill_registry" in confirmation_text
        assert not captured

        screen._on_fix_selected_pressed()
        assert len(captured) == 1
        assert captured[0][1] is False and captured[0][2] is True
    finally:
        active_app.reset(token)


def test_diagnostics_tui_renders_fixes_errors_and_neutral_zero_change(
    tmp_path: Path,
) -> None:
    screen, widgets = _stub_screen(tmp_path)
    screen._state = "ready"
    screen._fix_ran = True
    screen._report = Report(
        1,
        str(tmp_path),
        False,
        [CheckResult("a.b", "core", "ok", "ok", auto_fixable=True)],
        fixes_applied=[],
        fix_errors=[],
    )
    screen._render_state()
    neutral = str(widgets["#diagnostics-report"].update.call_args[0][0])
    assert "Автофикс завершился без изменений" in neutral

    screen._report = Report(
        1,
        str(tmp_path),
        False,
        [CheckResult("a.b", "core", "ok", "ok", auto_fixable=True)],
        fixes_applied=["Создан каталог"],
        fix_errors=["files.skill_registry: OSError: denied"],
    )
    screen._render_state()
    rendered = str(widgets["#diagnostics-report"].update.call_args[0][0])
    assert "Создан каталог" in rendered
    assert "files.skill_registry: OSError: denied" in rendered


def test_screen_service_drops_health_cache_on_diagnostics_job(tmp_path: Path) -> None:
    calls = 0

    def health(_repo: Path, _online: bool) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"calls": calls}

    service = ScreenService(
        tmp_path,
        ttl=60.0,
        clock=lambda: 0.0,
        ledger=lambda _r: None,  # type: ignore[arg-type]
        ledger_online=lambda _r: None,  # type: ignore[arg-type]
        lock=lambda _r: None,  # type: ignore[arg-type]
        recovery=None,  # type: ignore[arg-type]
        route=None,  # type: ignore[arg-type]
        health=health,
    )

    async def run() -> None:
        first = await service.diagnostics(online=False)
        assert not first.cached and calls == 1
        second = await service.diagnostics(online=False)
        assert second.cached and calls == 1
        service.job_finished("diagnostics-fix-check")
        third = await service.diagnostics(online=False)
        assert not third.cached and calls == 2

    asyncio.run(run())
