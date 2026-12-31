"""Hook MkDocs: версия сайта берётся из `harness/VERSION` при сборке."""

from pathlib import Path

VERSION = (
    (Path(__file__).resolve().parents[2] / "harness" / "VERSION")
    .read_text(encoding="utf-8")
    .strip()
)


def on_config(config):
    """Задать название сайта с версией целиком.

    i18n вызывает hook для каждого языка, поэтому дописанная версия повторилась бы.
    """
    config.site_name = f"Agent Harness Next · {VERSION}"
    return config


def on_page_markdown(markdown, **_):
    """Подставить версию вместо `{{ harness_version }}` в тексте страниц."""
    return markdown.replace("{{ harness_version }}", VERSION)
