"""Структура сайта: 12 вкладок, перевод меню, прежние якоря и блоки «Смотрите также»."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
DOCS = SITE / "docs"
TABS = [
    "Главная",
    "Начало",
    "Руководства",
    "Flow",
    "Оркестрация",
    "QA и тесты",
    "Контекст",
    "Скиллы",
    "Hooks",
    "Справочник",
    "Проект и релизы",
    "Веб-консоль",
]
# Anchors of the former single page about flows: external links keep opening the right section.
FLOW_ANCHORS = [
    "parts",
    "requirements",
    "skill",
    "role",
    "assignment",
    "flow",
    "mutation-qa",
    "validate",
    "run",
    "frontend",
    "two-flows",
    "troubleshooting",
    "next",
]
# The home page and the card directories are lists of links themselves.
WITHOUT_SEE_ALSO = {"index.md", "guides/index.md", "reference/index.md"}
SEE_ALSO = {
    "ru": "\n## Смотрите также {#see-also}\n",
    "en": "\n## See also {#see-also}\n",
}
LINK = re.compile(r"\]\(([^)\s]+)\)")
CYRILLIC = re.compile("[а-яё]", re.IGNORECASE)
NAV_ITEM = re.compile(
    r"""(?P<indent> *)- (?:(?P<label>"[^"]+"|[^":]+):)? ?(?P<page>\S+\.md)?"""
)


def _block(name: str) -> list[str]:
    """Непустые строки под ключом `name:` файла mkdocs.yml: всё с большим отступом."""
    lines = (SITE / "mkdocs.yml").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == f"{name}:")
    outer = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= outer:
            break
        if line.strip():
            block.append(line)
    return block


def _navigation() -> list[tuple[tuple[str, ...], str]]:
    """Подписи от вкладки до страницы и файл страницы.

    PyYAML не входит в dev-зависимости, поэтому меню читается построчно.
    """
    entries = []
    open_groups: list[tuple[int, str]] = []
    for line in _block("nav"):
        item = NAV_ITEM.fullmatch(line)
        assert item, line
        indent = len(item["indent"])
        while open_groups and open_groups[-1][0] >= indent:
            open_groups.pop()
        label = (item["label"] or "").strip('"')
        path = tuple(name for _, name in open_groups) + ((label,) if label else ())
        if item["page"]:
            entries.append((path, item["page"]))
        else:
            open_groups.append((indent, label))
    return entries


def _english(page: str) -> str:
    return page.removesuffix(".md") + ".en.md"


def _pages() -> list[str]:
    return [page for _, page in _navigation()]


def _see_also(page: str, language: str) -> list[str] | None:
    """Цели ссылок последнего раздела страницы относительно `site/docs`; None — раздела нет."""
    name = page if language == "ru" else _english(page)
    text = (DOCS / name).read_text(encoding="utf-8")
    _, heading, section = text.partition(SEE_ALSO[language])
    if not heading or re.search(r"^## ", section, re.MULTILINE):
        return None
    folder = posixpath.dirname(page)
    return [
        posixpath.normpath(posixpath.join(folder, target.split("#")[0]))
        for target in LINK.findall(section)
        if not target.startswith(("http://", "https://"))
    ]


def test_navigation_has_the_twelve_tabs_in_order() -> None:
    assert list(dict.fromkeys(labels[0] for labels, _ in _navigation())) == TABS


def test_every_page_is_listed_once_and_has_both_languages() -> None:
    pages = _pages()

    assert len(pages) == len(set(pages))
    for page in pages:
        assert (DOCS / page).is_file(), page
        assert (DOCS / _english(page)).is_file(), page


def test_a_page_is_at_most_three_levels_below_its_tab() -> None:
    for labels, page in _navigation():
        assert len(labels) <= 4, page


def test_navigation_labels_are_translated_and_no_translation_is_stale() -> None:
    labels = {label for path, _ in _navigation() for label in path}
    translated = {
        line.strip().rpartition(": ")[0].strip('"')
        for line in _block("nav_translations")
    }

    assert {label for label in labels if CYRILLIC.search(label)} <= translated
    assert translated <= labels


def test_former_flow_page_keeps_its_anchors() -> None:
    for name in ("custom-flows.md", "custom-flows.en.md"):
        text = (DOCS / "guides" / name).read_text(encoding="utf-8")
        for anchor in FLOW_ANCHORS:
            assert f"{{#{anchor}}}" in text, (name, anchor)


def test_every_page_ends_with_links_to_related_pages() -> None:
    problems = []
    for page in _pages():
        if page in WITHOUT_SEE_ALSO:
            continue
        for language in SEE_ALSO:
            targets = _see_also(page, language)
            if targets is None:
                problems.append(f"{language} {page}: the last section is not See also")
                continue
            if not 3 <= len(targets) <= 6 or len(set(targets)) != len(targets):
                problems.append(f"{language} {page}: {len(targets)} links {targets}")
            missing = [t for t in targets if not (DOCS / t).is_file()]
            if missing or page in targets:
                problems.append(f"{language} {page}: bad targets {missing or page}")
    assert not problems, "\n".join(problems)


def test_related_links_match_in_both_languages() -> None:
    for page in _pages():
        if page not in WITHOUT_SEE_ALSO:
            assert _see_also(page, "ru") == _see_also(page, "en"), page


def test_delivery_stats_is_linked_from_daily_work_and_from_review() -> None:
    for page in ("guides/workflow.md", "guides/code-review.md"):
        for name in (page, _english(page)):
            assert "skills/delivery-stats.md" in (DOCS / name).read_text(
                encoding="utf-8"
            )
