"""Сверка справочника CLI и версии сайта с источниками правды (#1698)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from scripts.verification import docs_sync
from scripts.verification.docs_sync import (
    cli_commands,
    cli_reference_drift,
    site_version_problems,
)
from scripts.verification.paths import ROOT, SITE_REFERENCE_CLI, SITE_VERSION_HOOK

PAGE = """# CLI

## {heading}

| Command | What it does |
| --- | --- |
| `init` | First installation |
| `memory build/search` | Local memory |
| `fmea show` | One entry |

## Other

| `uninstall` | A table outside the section |
"""


@pytest.mark.parametrize("heading", ["Команды", "Commands"])
def test_a_command_is_the_first_word_of_a_row_in_the_section(heading: str) -> None:
    text = PAGE.format(heading=heading)

    assert cli_reference_drift(text, {"init", "memory", "fmea"}) == ([], [])
    assert cli_reference_drift(text, {"init", "memory", "fmea", "uninstall"}) == (
        ["uninstall"],
        [],
    )


def test_a_documented_command_without_a_parser_is_a_drift() -> None:
    text = PAGE.format(heading="Команды")

    assert cli_reference_drift(text, {"init", "memory"}) == ([], ["fmea"])


@pytest.mark.parametrize("page", SITE_REFERENCE_CLI, ids=lambda page: page.name)
def test_the_site_describes_every_command_of_the_parser(page: Path) -> None:
    assert cli_reference_drift(page.read_text(encoding="utf-8"), cli_commands()) == (
        [],
        [],
    )


def test_the_check_names_the_page_and_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = tmp_path / "cli.md"
    text = SITE_REFERENCE_CLI[0].read_text(encoding="utf-8")
    page.write_text(
        "".join(
            line
            for line in text.splitlines(keepends=True)
            if not line.startswith("| `uninstall` |")
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(docs_sync, "SITE_REFERENCE_CLI", (page,))

    with pytest.raises(SystemExit) as stopped:
        docs_sync.check_cli_reference_sync()

    assert str(page) in str(stopped.value)
    assert "missing=['uninstall']" in str(stopped.value)


CONFIG = """site_name: Agent Harness Next
hooks:
  - hooks/version.py
nav:
  - Миграция на 2.0: guides/upgrade-2-0.md
"""
HOME = "<span>Agent Harness Next · {{ harness_version }}</span>"


def _version_hook() -> ModuleType:
    spec = importlib.util.spec_from_file_location("site_version", SITE_VERSION_HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_version_filled_in_by_the_build_is_accepted() -> None:
    assert site_version_problems({"mkdocs.yml": CONFIG, "index.md": HOME}) == []


@pytest.mark.parametrize("version", ["2.0", "2.5.0"])
def test_a_version_written_by_hand_is_named_with_its_file(version: str) -> None:
    page = HOME.replace("{{ harness_version }}", version)

    assert site_version_problems({"mkdocs.yml": CONFIG, "index.md": page}) == [
        f"index.md: hand-written site version {version}"
    ]


def test_a_configuration_without_the_hook_is_a_problem() -> None:
    config = CONFIG.replace("  - hooks/version.py\n", "")

    assert site_version_problems({"mkdocs.yml": config}) == [
        "mkdocs.yml: hooks/version.py is not connected"
    ]


def test_a_language_must_not_override_the_site_name() -> None:
    config = CONFIG + "          site_name: Agent Harness Next\n"

    assert site_version_problems({"mkdocs.yml": config}) == [
        "mkdocs.yml: a language overrides site_name and hides the version"
    ]


def test_the_hook_takes_the_version_from_the_package() -> None:
    hook = _version_hook()
    version = (ROOT / "harness" / "VERSION").read_text(encoding="utf-8").strip()
    config = SimpleNamespace(site_name="Agent Harness Next")

    # mkdocs-static-i18n runs on_config once per language on the same configuration.
    hook.on_config(config)
    hook.on_config(config)

    assert config.site_name == f"Agent Harness Next · {version}"
    assert hook.on_page_markdown(HOME) == f"<span>Agent Harness Next · {version}</span>"


def test_the_site_takes_its_version_from_the_package() -> None:
    docs_sync.check_site_version_sync()
