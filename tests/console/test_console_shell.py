"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

# ruff: noqa: E402 — optional Textual imports follow importorskip.
from pathlib import Path

import pytest

pytest.importorskip("textual")

from textual.binding import Binding

from harness.console.kernel.data import DashboardData
from harness.console.tui.screens.dashboard import DashboardScreen
from harness.console.tui.shell import (
    SECTIONS,
    ConsoleShell,
)


def _home_data() -> DashboardData:
    return DashboardData(
        ok=5,
        warn=0,
        fail=2,
        skipped=1,
        repo_map_tier="Repo Map: tier=full (offline parser bundle detected)",
        harness_version="9.9.9",
        drift_state="drift",
        active_batches=3,
        problems=(
            ("fail", "files.skill_snapshot", "snapshot differs"),
            ("fail", "files.integrations", "integrations need a check"),
        ),
    )


LONG_BRANCH = "feature/issue-721-console-design-system-with-a-long-tail"


def test_where_text_never_leaves_a_dangling_separator() -> None:
    from harness.console.tui.chrome import where_text

    assert where_text("project", None, 160) == "project"
    assert where_text("project", "", 80) == "project"
    assert where_text("project", "main", 160) == "project · ◦ main"
    assert where_text("project", "main", 80) == "◦ main"
    assert len(where_text("project", LONG_BRANCH, 80)) <= (80 - 4) // 2


def test_the_shell_css_has_no_default_text_token() -> None:
    import re

    from harness.console.kernel import brand
    from harness.console.tui.chrome import WorkspaceHeader
    from harness.console.tui.shell import SHELL_CSS

    for css in (SHELL_CSS, WorkspaceHeader.DEFAULT_CSS, DashboardScreen.CSS):
        assert not re.search(r"\$text(?![\w-])", brand.shell_css(css))


def test_the_shell_draws_one_window_background_and_no_block_fill() -> None:
    import re

    from harness.console.kernel import brand
    from harness.console.tui.chrome import WorkspaceHeader
    from harness.console.tui.shell import SHELL_CSS

    border = brand.SHELL_TOKENS["border-subtle"]
    header = brand.shell_css(WorkspaceHeader.DEFAULT_CSS)
    shell = brand.shell_css(SHELL_CSS)
    assert "background: transparent" in header
    assert f"border-bottom: solid {border}" in header
    # Panels, buttons and fields are told apart by their frame and dividers, never by a fill.
    for selector in (
        "ShellSidebar",
        "Footer",
        r"\.section-card",
        r"\.fold",
        "Button",
        "Input",
    ):
        assert re.search(
            rf"{selector}[^\{{]*\{{[^}}]*background: transparent", shell
        ), selector
    assert re.search(
        rf"\.section-head[^\{{]*\{{[^}}]*border-bottom: solid {border}", shell
    )
    assert not re.search(r"\.section-(card|head)[^\{]*\{[^}]*background: \$", shell)


def test_a_menu_entry_shows_its_key_and_takes_the_colour_of_its_badge() -> None:
    from rich.text import Text

    from harness.console.tui.shell import menu_label

    label = menu_label("Update Harness", ("⚠", "#E5A04B"))
    name, badge = (column._cells[0] for column in label.columns)
    assert isinstance(name, Text) and name.plain == "2  Обновить Harness"
    assert not name.style and not name.spans
    assert isinstance(badge, Text) and badge.plain.strip() == "⚠"


def test_section_badges_come_from_the_health_facts() -> None:
    from harness.console.kernel import brand
    from harness.console.tui.shell import section_badges

    badges = section_badges(_home_data())
    assert badges == {
        "Diagnostics": ("■ 2", brand.STATUS_COLORS["fail"]),
        "Harness": ("▲", brand.STATUS_COLORS["warn"]),
        "Update Harness": ("▲", brand.STATUS_COLORS["warn"]),
        "Orchestration": ("3", brand.PALETTE["muted"]),
        "Repo Map": ("full", brand.STATUS_COLORS["ok"]),
    }
    clean = DashboardData(
        ok=1,
        warn=1,
        fail=0,
        skipped=0,
        repo_map_tier="Repo Map не установлен в проект",
        harness_version="9.9.9",
        drift_state="clean",
        active_batches=None,
    )
    assert section_badges(clean) == {
        "Diagnostics": ("▲ 1", brand.STATUS_COLORS["warn"]),
        "Harness": ("●", brand.STATUS_COLORS["ok"]),
    }


def test_a_section_title_keeps_its_case_and_note() -> None:
    from harness.console.kernel import brand

    assert brand.section_title("Требует внимания", "2") == " Требует внимания  2 "
    assert brand.section_title(" Действия ") == " Действия "
    assert brand.section_title("HEALTH-ОТЧЁТ") == " HEALTH-ОТЧЁТ "


def test_every_health_check_has_a_readable_title_and_a_menu_section() -> None:
    from harness.console.kernel.check_rationale import TITLES
    from harness.console.tui.shell import CHECK_SECTIONS, check_route
    from harness.health.registry import REGISTRY

    ids = [check_id for check_id, _check in REGISTRY]
    assert set(ids) == set(CHECK_SECTIONS)
    for check_id in ids:
        route = check_route(check_id)
        assert route.section in SECTIONS and route.section != "Home", check_id
        # One title source with Diagnostics and the web console.
        assert route.title == TITLES[check_id][0] != check_id
        assert check_route(check_id, "en").title == TITLES[check_id][1] != route.title
    assert check_route("files.skill_snapshot").section == "Update Harness"
    assert check_route("files.integrations").section == "Configuration"
    unknown = check_route("net.something")
    assert (unknown.title, unknown.section) == ("net.something", "Diagnostics")


def test_a_jump_is_labelled_by_its_section_or_its_action() -> None:
    from harness.console.kernel import i18n

    assert i18n.jump_label("ru", "Update Harness") == "Обновить Harness"
    assert i18n.jump_label("en", "Update Harness") == "Update Harness"
    assert i18n.jump_label("ru", "Configuration") == "Открыть настройку"
    assert i18n.jump_label("en", "Configuration") == "Open setup"


def test_the_menu_is_a_flat_list_in_hotkey_order() -> None:
    from harness.console.tui.shell import SECTION_KEYS

    assert SECTIONS == (
        "Home",
        "Open project",
        "Update Harness",
        "Diagnostics",
        "Harness",
        "Orchestration",
        "Reports",
        "Repo Map",
        "Configuration",
        "Help",
        "Board",
        "Agent activity",
        "Publish",
    )
    actions = {
        binding.key: binding.action
        for binding in ConsoleShell.BINDINGS
        if isinstance(binding, Binding)
    }
    for name, key in SECTION_KEYS.items():
        assert actions[key] == f"section({SECTIONS.index(name)})"


def test_no_shell_screen_rebinds_a_section_key() -> None:
    """A section key opens its section from every screen: a shell screen binds `b`, `w`, `p` or a
    digit only to open that same section."""
    import importlib
    import pkgutil

    from harness.console.kernel.i18n import section_label
    from harness.console.tui import screens
    from harness.console.tui.shell import SECTION_KEYS

    for module in pkgutil.iter_modules(screens.__path__):
        importlib.import_module(f"{screens.__name__}.{module.name}")

    def subclasses(cls: type) -> list[type]:
        found = []
        for sub in cls.__subclasses__():
            found += [sub, *subclasses(sub)]
        return found

    sections = {key: section_label("ru", name) for name, key in SECTION_KEYS.items()}
    for screen_class in subclasses(ConsoleShell):
        for binding in screen_class.__dict__.get("BINDINGS", []):
            if not isinstance(binding, Binding) or binding.key not in sections:
                continue
            assert binding.description == sections[binding.key], (
                screen_class.__name__,
                binding.key,
                binding.description,
            )


def test_the_shell_screens_carry_no_local_colours_top_bar_or_number_keys() -> None:
    """The Home, Open project, Diagnostics, Harness, Reports, Repo Map and Configuration screens
    take colours, the top bar and the navigation from the shell: their sources hold none of their
    own, and the Configuration screens bind no Esc themselves (the shell's `action_back` is the
    only Esc binding)."""
    import re

    from harness.console.tui.screens.configuration import ConfigurationScreen
    from harness.console.tui.screens.configuration_versions import (
        ConfigurationVersionsScreen,
    )
    from harness.console.tui.screens.project_setup import ProjectSetupScreen
    from harness.console.tui.screens.update_harness import UpdateHarnessScreen

    for screen_class in (
        ConfigurationScreen,
        ConfigurationVersionsScreen,
        UpdateHarnessScreen,
        ProjectSetupScreen,
    ):
        assert issubclass(screen_class, ConsoleShell)
        own = screen_class.__dict__.get("BINDINGS", [])
        keys = [b.key if isinstance(b, Binding) else b[0] for b in own]
        assert "escape" not in keys, screen_class

    screens = (
        Path(__file__).resolve().parents[2] / "harness" / "console" / "tui" / "screens"
    )
    names = (
        "dashboard",
        "harness",
        "diagnostics",
        "project_setup",
        "commands",
        "reports",
        "repo_map",
        "repo_map_settings",
        "configuration",
        "configuration_versions",
        "update_harness",
    )
    for name in names:
        source = (screens / f"{name}.py").read_text(encoding="utf-8")
        assert not re.search(r"#[0-9A-Fa-f]{6}\b", source), f"{name}: a hex colour"
        assert not re.search(r"Binding\(\s*[\"']\d", source), f"{name}: a number key"
        if name != "commands":
            # `CommandMenuScreen.compose` is the one left-over of the old frame (no screen uses it).
            assert "TopBar(" not in source, f"{name}: a top bar of its own"
        # `configuration` is left out: its confirmation modal binds its own Esc (a modal has no frame).
        if name in ("configuration_versions", "update_harness", "project_setup"):
            assert not re.search(
                r"Binding\(\s*[\"']escape", source
            ), f"{name}: its own Esc binding"


def test_reports_and_repo_map_leave_back_and_breakpoints_to_the_shell() -> None:
    """Esc and the narrow layout belong to the shell: these screens add neither a back key nor
    breakpoints of their own (the build confirmation is a modal, with its own cancel)."""
    screens = (
        Path(__file__).resolve().parents[2] / "harness" / "console" / "tui" / "screens"
    )
    for name, modals in (("reports", 0), ("repo_map", 1), ("repo_map_settings", 0)):
        source = (screens / f"{name}.py").read_text(encoding="utf-8")
        assert source.count('Binding("escape"') == modals, f"{name}: an Esc binding"
        assert "HORIZONTAL_BREAKPOINTS" not in source, f"{name}: breakpoints of its own"
        assert "app.pop_screen" not in source, f"{name}: a back action of its own"


def test_reports_and_repo_map_show_no_demo_data_from_the_mockups() -> None:
    """The mockups' sample values (ids, commits, paths, counts) are not in the screens' sources."""
    screens = (
        Path(__file__).resolve().parents[2] / "harness" / "console" / "tui" / "screens"
    )
    demo = (
        "85abd57e",
        "generation-1e1684b3",
        "698fa45a",
        "555837f4",
        "issue-721-console-design-system",
        "cp312-linux_x86_64",
        "legacy_gen.py",
        "PVMalove",
        "tree-sitter",
    )
    for name in ("reports", "repo_map", "repo_map_settings"):
        source = (screens / f"{name}.py").read_text(encoding="utf-8")
        for value in demo:
            assert value not in source, f"{name}: the mockup's sample {value!r}"


def test_every_screen_that_opens_the_wizard_hands_it_the_console_server_client() -> (
    None
):
    """The wizard writes the served project through the server; only «Открыть проект» may open it
    without a client, for a project the server does not serve."""
    import ast

    screens = (
        Path(__file__).resolve().parents[2] / "harness" / "console" / "tui" / "screens"
    )
    for name in (
        "dashboard",
        "container_route",
        "recovery",
        "repo_map_settings",
        "project_setup",
    ):
        tree = ast.parse((screens / f"{name}.py").read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "ConfigurationScreen"
        ]
        assert calls, name
        for call in calls:
            assert "client" in {keyword.arg for keyword in call.keywords}, name


def test_the_footer_puts_esc_first_and_help_language_and_palette_last() -> None:
    from harness.console.tui.shell import footer_order

    keys = ["down", "enter", "escape", "r", "f1", "f3", "f2", "ctrl+p"]
    bindings = {key: key for key in keys}
    ordered = footer_order(bindings, "ctrl+p")
    assert list(ordered) == ["escape", "down", "enter", "r", "f3", "f1", "f2", "ctrl+p"]
    assert list(footer_order({"r": "r", "f2": "f2"}, "ctrl+p")) == ["r", "f2"]


def test_a_fact_value_wraps_at_its_separators_and_keeps_its_styles() -> None:
    from rich.console import Console
    from rich.text import Text

    from harness.console.tui.shell import SeparatorWrap

    def lines(value: Text | str, width: int) -> list[str]:
        console = Console(width=width, record=True, color_system=None)
        console.print(SeparatorWrap(value))
        return [line.rstrip() for line in console.export_text().splitlines()]

    branch = "feature/issue-1290-orkestraciya-proverki-i-instrukcii"
    shown = lines(branch, 26)
    assert "".join(shown) == branch
    assert all(line.endswith(("-", "/")) for line in shown[:-1])
    assert lines("короткое значение", 40) == ["короткое значение"]

    styled = Text()
    styled.append("worktrees/", style="bold")
    styled.append("feature-issue-887", style="blue")
    console = Console(width=14, color_system=None)
    segments = list(console.render(SeparatorWrap(styled), console.options))
    styles = {str(segment.style) for segment in segments if segment.text.strip()}
    assert {"bold", "blue"} <= styles


def test_the_palette_offers_only_keys_maximize_screenshot_restart_and_quit() -> None:
    from textual.app import SystemCommand

    from harness.console.kernel import i18n
    from harness.console.tui.app import palette_commands

    textual = [
        SystemCommand(title, "", lambda: None)
        for title in (
            "Theme",
            "Quit",
            "Keys",
            "Maximize",
            "Screenshot",
            "Language / Язык",
        )
    ]
    assert [command.title for command in palette_commands(textual)] == [
        "Quit",
        "Keys",
        "Maximize",
        "Screenshot",
    ]
    assert [
        i18n.palette_command("ru", title, "")[0]
        for title in ("Keys", "Maximize", "Screenshot", "Restart console", "Quit")
    ] == ["Клавиши", "Развернуть", "Снимок экрана", "Перезапустить консоль", "Выход"]
