"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from harness.console.kernel import brand
from harness.console.kernel.help_text import HELP_MARKDOWN, HELP_MARKDOWN_EN


def test_logo_rows_are_one_width_and_the_banner_has_a_line_per_row() -> None:
    assert len({len(row) for row in brand.LOGO}) == 1
    info = brand.BannerInfo(
        version="9.9.9", capabilities=(), repo="~/repo", branch=None
    )
    assert len(brand.banner_lines(info)) == len(brand.LOGO)


def test_banner_names_version_capabilities_path_and_branch() -> None:
    info = brand.BannerInfo(
        version="1.0.0",
        capabilities=("engineering-suite", "backend-orchestration"),
        repo="~/work/app",
        branch="feature/issue-1-x",
        console_commit="f4ad855d",
        installed_version="0.9.0",
        installed_commit="7ac099a2",
    )
    lines = brand.banner_lines(info)
    assert f"{brand.PRODUCT} 1.0.0 · commit f4ad855d" in lines
    assert "Installed Harness 0.9.0 · commit 7ac099a2" in lines[2]
    assert "engineering-suite · backend-orchestration" in lines[2]
    assert "~/work/app" in lines
    assert "ветка feature/issue-1-x · commit не определён" in lines


def test_banner_explains_a_missing_harness_and_branch() -> None:
    info = brand.BannerInfo(
        version="1.0.0", capabilities=(), repo="/srv/app", branch=None
    )
    lines = brand.banner_lines(info)
    assert "харнесс не установлен" in lines
    assert "ветка не определена · commit не определён" in lines
    assert "commit не определён" in lines[1]


def test_display_path_shortens_home(tmp_path: Path) -> None:
    repo = tmp_path / "projects" / "app"
    repo.mkdir(parents=True)
    assert brand.display_path(repo, home=tmp_path) == "~/projects/app"
    assert brand.display_path(repo, home=tmp_path / "elsewhere") == repo.as_posix()


def test_capabilities_come_from_the_lock_and_tolerate_a_broken_one(
    tmp_path: Path,
) -> None:
    assert brand.installed_capabilities(tmp_path) == ()
    lock = tmp_path / ".harness" / "harness.lock"
    lock.parent.mkdir()
    lock.write_text("{not json", encoding="utf-8")
    assert brand.installed_capabilities(tmp_path) == ()
    lock.write_text(
        json.dumps({"capabilities": ["engineering-suite"]}), encoding="utf-8"
    )
    assert brand.installed_capabilities(tmp_path) == ("engineering-suite",)


def test_banner_reads_installed_revision_from_lock_for_selected_project(
    tmp_path: Path,
    fixed_git_metadata: None,
) -> None:
    lock = tmp_path / ".harness" / "harness.lock"
    lock.parent.mkdir()
    lock.write_text(
        json.dumps(
            {
                "package_version": "1.3.2",
                "source_revision": "7ac099a252d20743a8af4c4af52f48f40381e5e9",
                "capabilities": ["backend-orchestration"],
            }
        ),
        encoding="utf-8",
    )
    info = brand.collect_banner(tmp_path, "1.4.0")
    assert info.version == "1.4.0"
    assert info.installed_version == "1.3.2"
    assert info.installed_commit == "7ac099a2"
    other = tmp_path / "other-project"
    other.mkdir()
    assert brand.collect_banner(other, "1.4.0").installed_commit is None


@pytest.mark.parametrize("revision", [None, "uncommitted", "not a commit", 42])
def test_banner_does_not_invent_a_revision_for_legacy_or_invalid_lock(
    tmp_path: Path, revision: object, fixed_git_metadata: None
) -> None:
    lock = tmp_path / ".harness" / "harness.lock"
    lock.parent.mkdir()
    lock.write_text(
        json.dumps({"package_version": "1.3.2", "source_revision": revision}),
        encoding="utf-8",
    )
    info = brand.collect_banner(tmp_path, "1.4.0")
    assert info.installed_commit is None
    assert (
        "Installed Harness 1.3.2 · commit не определён" in brand.banner_lines(info)[2]
    )
    lock.write_text("{broken", encoding="utf-8")
    assert brand.collect_banner(tmp_path, "1.4.0").installed_commit is None


@pytest.mark.parametrize(
    ("guide", "sections"),
    [
        (
            HELP_MARKDOWN,
            (
                "Главная",
                "Открыть проект",
                "Обновить Harness",
                "Диагностика",
                "Harness",
                "Оркестрация",
                "Отчёты",
                "Repo Map",
                "Настройка",
                "Справка",
            ),
        ),
        (
            HELP_MARKDOWN_EN,
            (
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
            ),
        ),
    ],
    ids=["ru", "en"],
)
def test_help_describes_all_ten_menu_numbers_with_their_visible_names(
    guide: str, sections: tuple[str, ...]
) -> None:
    for number, section in enumerate(sections):
        assert f"| `{number}` | {section} |" in guide
    assert "`Ctrl+Q`" in guide and "`F1`" in guide
    for symbol in ("✔", "▶", "Ⅱ", "○", "✖", "⚠"):
        assert f"| {symbol} |" in guide


@pytest.mark.parametrize("guide", [HELP_MARKDOWN, HELP_MARKDOWN_EN], ids=["ru", "en"])
def test_help_matches_the_current_interface(guide: str) -> None:
    assert "project.json" in guide
    assert "Open project" in guide or "«Открыть проект»" in guide
    assert "commit" in guide
    assert ".harness/config_versions/" in guide
    assert "config-versions" not in guide


@pytest.mark.parametrize(
    "error", [OSError("no git"), subprocess.TimeoutExpired("git", 5)]
)
def test_an_unavailable_git_never_breaks_the_banner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def broken(*_args: object, **_kwargs: object) -> object:
        raise error

    monkeypatch.setattr(subprocess, "run", broken)
    assert brand.project_commit(tmp_path) is None
    assert brand.collect_banner(tmp_path, "1.4.0").project_commit is None


def test_screens_take_colours_from_the_theme_not_from_hex_literals() -> None:
    console = Path(brand.__file__).parent
    allowed = {"brand.py"}
    offenders = [
        f"{path.relative_to(console)}: {match}"
        for path in console.rglob("*.py")
        if path.name not in allowed
        for match in re.findall(
            r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6})\b", path.read_text(encoding="utf-8")
        )
    ]
    assert offenders == []


def test_shell_tokens_do_not_shadow_the_palette() -> None:
    assert not set(brand.SHELL_TOKENS) & set(brand.PALETTE)


def test_the_palette_carries_the_approved_web_roles() -> None:
    palette = {
        "background": "#1b1f26",
        "surface": "#232830",
        "panel": "#2a303a",
        "primary": "#6fa8dc",
        "foreground": "#e8ebef",
        "muted": "#9aa3af",
        "success": "#8fbf7f",
        "warning": "#e0a458",
        "error": "#e67d7d",
    }
    tokens = {
        "border-subtle": "#353d49",
        "component-border": "#6b7a8c",
        "selection-background": "#263243",
        "selection-foreground": "#cfe2f5",
        "row-highlight": "#303743",
        "scrollbar-thumb": "#e8ebef",
        "scrollbar-track": "#6b7a8c",
    }
    assert {key: brand.PALETTE[key] for key in palette} == palette
    assert {key: brand.SHELL_TOKENS[key] for key in tokens} == tokens


def test_shell_css_resolves_only_the_shell_tokens() -> None:
    css = "A { border: solid $border-subtle; color: $text; background: $selection-background; }"
    assert brand.shell_css(css) == (
        "A { border: solid #353d49; color: $text; background: #263243; }"
    )


def test_log_levels_have_palette_colors_unique_glyphs_and_bold_errors() -> None:
    assert brand.LOG_LEVELS == (
        "Verbose",
        "Debug",
        "Information",
        "Warning",
        "Error",
        "Fatal",
    )
    assert brand.LOG_LEVEL_COLORS == {
        "Verbose": brand.PALETTE["muted"],
        "Debug": brand.PALETTE["muted"],
        "Information": brand.PALETTE["primary"],
        "Warning": brand.PALETTE["warning"],
        "Error": brand.PALETTE["error"],
        "Fatal": brand.PALETTE["error"],
    }
    assert brand.LOG_LEVEL_ICONS == {
        "Verbose": "·",
        "Debug": "D",
        "Information": "i",
        "Warning": "⚠",
        "Error": "✖",
        "Fatal": "‼",
    }
    assert len(set(brand.LOG_LEVEL_ICONS.values())) == 6
    assert brand.LOG_LEVEL_BOLD == frozenset({"Error", "Fatal"})
    for level in brand.LOG_LEVELS:
        glyph, color, is_bold = brand.log_level_style(level)
        assert glyph == brand.LOG_LEVEL_ICONS[level]
        assert color == brand.LOG_LEVEL_COLORS[level]
        assert is_bold is (level in {"Error", "Fatal"})
    assert brand.log_level_style("info") == ("i", brand.PALETTE["primary"], False)
    assert brand.log_level_style("warn") == ("⚠", brand.PALETTE["warning"], False)
    assert brand.log_level_style("critical") == ("‼", brand.PALETTE["error"], True)
    assert brand.log_level_style("unknown-level") == (
        "·",
        brand.PALETTE["muted"],
        False,
    )


def test_role_color_maps_known_roles_review_alias_and_unknown_fallback() -> None:
    assert set(brand.ROLE_COLORS) == {
        "architect",
        "diagnostician",
        "developer",
        "code-review",
        "qa",
        "publish",
        "verification",
    }
    for role, color in brand.ROLE_COLORS.items():
        assert brand.role_color(role) == color
    assert brand.role_color("review") == brand.ROLE_COLORS["code-review"]
    assert brand.role_color("unknown-role") == brand.PALETTE["muted"]
    assert brand.role_color(None) == brand.PALETTE["muted"]
    assert brand.role_color("") == brand.PALETTE["muted"]


def test_brand_module_stays_stdlib_only() -> None:
    source = Path(brand.__file__).read_text(encoding="utf-8")
    assert not re.search(
        r"^\s*(?:from|import)\s+(?:textual|rich)\b", source, re.MULTILINE
    )


@pytest.fixture
def fixed_git_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brand, "current_branch", lambda _repo: "main")
    monkeypatch.setattr(brand, "project_commit", lambda _repo: "12345678")
    monkeypatch.setattr(brand, "source_commit", lambda: "87654321")
