"""Согласованность документации с каталогом capability, инструкциями агентов, CLI и версией.

Каждая проверка ловит расхождение, которое уже однажды попадало в релиз: текст, продублированный
вручную в нескольких документах, расходится с источником правды.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from harness.bin.harness import parser
from scripts.verification.paths import (
    CAPABILITIES,
    INSTRUCTION_TEMPLATES,
    MANAGED_INSTRUCTIONS,
    ROOT,
    SITE_DOCS,
    SITE_MKDOCS,
    SITE_PROJECT_STRUCTURE,
    SITE_REFERENCE_CLI,
    SITE_REFERENCE_SKILLS,
)
from scripts.verification.text_checks import normalized_text

RETIRED_PATH_INVENTORY_TERM = re.compile(r"filtered\s+Repo\s+Map", re.IGNORECASE)
DIAGRAM_PREVIEW_LINK = re.compile(r"\]\(([^)]*diagrams/previews/[^)]+\.png)\)")
HAND_WRITTEN_SITE_VERSION = re.compile(r"Agent Harness Next · (\d[\d.]*)")
STATIC_IMAGE_ROOTS = (ROOT / "docs", ROOT / "site" / "docs")
PATH_INVENTORY_ROOTS = (
    ROOT / "skills" / "first-party" / "engineering" / "to-tickets",
    INSTRUCTION_TEMPLATES,
    ROOT / "site" / "docs",
    ROOT / "README.md",
)


@dataclass(frozen=True)
class EngineeringSuite:
    """Состав engineering-suite из CAPABILITIES.json: переопределённые и добавленные скиллы."""

    overrides: frozenset[str]
    additions: frozenset[str]


def load_engineering_suite() -> EngineeringSuite:
    """Прочитать состав engineering-suite из CAPABILITIES.json — источника правды для документации."""
    suite = json.loads(CAPABILITIES.read_text(encoding="utf-8"))["engineering-suite"]
    return EngineeringSuite(
        overrides=frozenset(suite["overrides"].keys()),
        additions=frozenset(
            entry.removeprefix("first-party/engineering/")
            for entry in suite["additions"]
        ),
    )


def _documented(pattern: str, text: str) -> set[str]:
    """Имена в обратных кавычках, найденные в тексте по шаблону строки таблицы или списка."""
    return set(re.findall(pattern, text, re.MULTILINE))


def check_diagram_previews() -> None:
    """Проверить, что каждая ссылка на превью диаграммы ведёт на существующий PNG.

    Превью лежат в site/docs/diagrams/previews/. Проверка покрывает и корневой docs/, и site/docs:
    битая картинка ловится там, где она появилась.
    """
    for base in STATIC_IMAGE_ROOTS:
        for path in sorted(base.rglob("*.md")) if base.is_dir() else []:
            for link in DIAGRAM_PREVIEW_LINK.findall(
                path.read_text(encoding="utf-8", errors="replace")
            ):
                if "://" in link:
                    continue
                if not (path.parent / link).resolve().is_file():
                    sys.exit(f"{path}: diagram preview link is broken: {link}")


def check_no_retired_path_inventory_term() -> None:
    """Не допустить возврата термина «filtered Repo Map».

    Артефакт /to-tickets только с путями называется «Path inventory»; «Repo Map» — только
    семантическая карта (CONTEXT.md).
    """
    for base in PATH_INVENTORY_ROOTS:
        for path in sorted(base.rglob("*") if base.is_dir() else [base]):
            if path.is_file() and RETIRED_PATH_INVENTORY_TERM.search(
                path.read_text(encoding="utf-8", errors="replace")
            ):
                sys.exit(
                    f'{path}: retired term "filtered Repo Map"; use "Path inventory"'
                )


def check_instructions_enumeration() -> None:
    """Проверить перечисление .harness/instructions/{...}.md на странице структуры сайта.

    Страница вручную перечисляет файлы, которые разворачивает scaffold_engineering_extras.
    Однажды список в документе разошёлся с шаблонами.
    """
    names = {
        path.stem
        for path in INSTRUCTION_TEMPLATES.glob("*.md")
        if path.name not in MANAGED_INSTRUCTIONS
    }
    for doc in (SITE_PROJECT_STRUCTURE,):
        match = re.search(
            r"\.harness/instructions/\{([a-z0-9,-]+)\}\.md", normalized_text(doc)
        )
        if not match:
            sys.exit(f"{doc}: no .harness/instructions/{{...}}.md enumeration found")
        listed = set(match.group(1).split(","))
        if listed != names:
            sys.exit(
                f"{doc}: .harness/instructions/{{...}}.md enumeration {sorted(listed)} does not match "
                f"harness/project/instructions/*.md seeds {sorted(names)}"
            )


def _site_section(path: Path, pattern: str, missing: str) -> str:
    """Раздел страницы сайта по регулярному выражению или завершение с ошибкой."""
    section = re.search(pattern, normalized_text(path), re.DOTALL)
    if not section:
        sys.exit(missing)
    return section.group(1)


def check_engineering_override_docs_sync() -> None:
    """Сверить таблицу переопределений на сайте с engineering-suite.overrides.

    Однажды wayfinder попал в overrides без строки в таблице.
    """
    expected = set(load_engineering_suite().overrides)
    section = _site_section(
        SITE_REFERENCE_SKILLS,
        r"\n## Проектные переопределения\n(.*?)\n## ",
        f"{SITE_REFERENCE_SKILLS}: could not find the 'Проектные переопределения' section",
    )
    documented = _documented(r"^\| `([a-z0-9-]+)` \|", section)
    if documented != expected:
        sys.exit(
            f"{SITE_REFERENCE_SKILLS}: overrides table is out of sync with engineering-suite "
            f"overrides in CAPABILITIES.json: missing={sorted(expected - documented)} "
            f"extra={sorted(documented - expected)}"
        )


def check_engineering_additions_docs_sync() -> None:
    """Сверить таблицу проектных скиллов на сайте с engineering-suite.additions.

    Однажды setup-labels попал в additions без строки в таблице.
    """
    expected = set(load_engineering_suite().additions)
    section = _site_section(
        SITE_REFERENCE_SKILLS,
        r"\n### Проектные скиллы \(first-party\)\n(.*?)\n## ",
        f"{SITE_REFERENCE_SKILLS}: could not find the first-party skill catalog table",
    )
    documented = _documented(r"^\| `([a-z0-9-]+)` \(skill\) \|", section)
    if documented != expected:
        sys.exit(
            f"{SITE_REFERENCE_SKILLS}: first-party skill table is out of sync with "
            f"engineering-suite additions in CAPABILITIES.json: "
            f"missing={sorted(expected - documented)} extra={sorted(documented - expected)}"
        )


def _check_listed(
    doc: Path, text: str, pattern: str, kind: str, expected: frozenset[str]
) -> None:
    """Сверить список имён в прозе документа с ожидаемым набором из CAPABILITIES.json."""
    match = re.search(pattern, text)
    if not match:
        sys.exit(f"{doc}: no engineering-suite {kind} list found")
    documented = set(re.findall(r"`([a-z0-9-]+)`", match.group(1)))
    if documented != expected:
        sys.exit(
            f"{doc}: {kind} list {sorted(documented)} does not match "
            f"CAPABILITIES.json {kind} {sorted(expected)}"
        )


def check_engineering_suite_summary_sync() -> None:
    """Сверить списки переопределений и дополнений в прозе CONTEXT.md.

    Однажды устаревшие счётчики «5 overrides, 1 addition» прожили три дня после правки только
    таблицы переопределений.
    """
    suite = load_engineering_suite()
    for doc in (ROOT / "CONTEXT.md",):
        text = normalized_text(doc)
        _check_listed(
            doc,
            text,
            r"переопределены в `skills/first-party/engineering/`:\s*(.+?);",
            "overrides",
            suite.overrides,
        )
        _check_listed(
            doc, text, r"доп\. скиллы:\s*(.+?)\.", "additions", suite.additions
        )


def cli_commands() -> set[str]:
    """Команды верхнего уровня из парсера `harness/bin/harness.py`."""
    return {
        name
        for action in parser()._actions
        if isinstance(action, argparse._SubParsersAction)
        for name in action.choices
    }


def cli_reference_drift(text: str, commands: set[str]) -> tuple[list[str], list[str]]:
    """Команды без строки в таблице раздела «Команды» и строки без команды парсера.

    Имя команды — первое слово первого столбца: `memory build/search` описывает `memory`.
    """
    section = re.search(r"\n## (?:Команды|Commands)\n(.*?)\n## ", text, re.DOTALL)
    documented = _documented(
        r"^\| `([a-z-]+)[^`]*` \|", section.group(1) if section else ""
    )
    return sorted(commands - documented), sorted(documented - commands)


def check_cli_reference_sync() -> None:
    """Сверить таблицы команд `reference/cli` с парсером CLI на обоих языках.

    Однажды семь команд вышли в релиз без строки в справочнике.
    """
    commands = cli_commands()
    for page in SITE_REFERENCE_CLI:
        missing, extra = cli_reference_drift(normalized_text(page), commands)
        if missing or extra:
            sys.exit(
                f"{page}: command table is out of sync with the harness/bin/harness.py parser: "
                f"missing={missing} extra={extra}"
            )


def site_version_problems(sources: dict[str, str]) -> list[str]:
    """Места, где сайт показал бы не ту версию, что записана в `harness/VERSION`.

    Версию подставляет при сборке `site/hooks/version.py`: выпуск релиза не умеет менять её в YAML
    и Markdown, поэтому вписанная вручную версия устаревает.
    """
    problems = [
        f"{name}: hand-written site version {version}"
        for name, text in sources.items()
        for version in HAND_WRITTEN_SITE_VERSION.findall(text)
    ]
    config = sources[SITE_MKDOCS.name]
    if not re.search(r"^hooks:\n(?:  - .*\n)*?  - hooks/version\.py$", config, re.M):
        problems.append(f"{SITE_MKDOCS.name}: hooks/version.py is not connected")
    if re.search(r"^\s+site_name:", config, re.M):
        problems.append(
            f"{SITE_MKDOCS.name}: a language overrides site_name and hides the version"
        )
    return problems


def check_site_version_sync() -> None:
    """Проверить, что версию сайта задаёт только `harness/VERSION`.

    Однажды сайт показывал 2.0 после выпуска 2.5.0.
    """
    pages = (SITE_MKDOCS, SITE_DOCS / "index.md", SITE_DOCS / "index.en.md")
    problems = site_version_problems(
        {path.name: normalized_text(path) for path in pages}
    )
    if problems:
        sys.exit("site: version is out of sync:\n" + "\n".join(problems))
