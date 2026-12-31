"""Окружение тестов hooks: без настроек сессии ИИ и личных настроек git."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from .support import RUNTIMES, Site, adapter, make_site

# Чем каждый ИИ помечает свою сессию.
SESSION_VARIABLES = tuple(
    name
    for ai in map(adapter, RUNTIMES)
    for name in (
        *ai.session_variables,
        *ai.project_variables,
        ai.session_id_variable,
    )
    if name
)
# Начало имён остальных настроек ИИ, git и самих hooks.
PREFIXES = (
    "AI_AGENT",
    "CLAUDE",
    "CURSOR_",
    "GEMINI_",
    "GIT_",
    "GROK_",
    "HARNESS_",
    "HOOK_",
    "SANDBOX_",
)
# В контейнере разработчика и рядом с локальным кластером правила разрешают больше.
PLACES = ("CODESPACES", "DEVCONTAINER", "KUBECONFIG", "REMOTE_CONTAINERS")


@pytest.fixture(scope="package", autouse=True)
def environment() -> Iterator[None]:
    """Hooks и git видят только то, что задал тест."""
    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith(SESSION_VARIABLES + PREFIXES + PLACES):
                patch.delenv(name)
        # Домашнего каталога нет: файлы в нём только называют. Временный каталог правила разрешают.
        for name in ("HOME", "USERPROFILE"):
            patch.setenv(name, os.path.abspath("/home/nobody-x"))
        patch.setenv("DEMO_API_TOKEN", "value-of-the-demo-token")
        patch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for role in ("AUTHOR", "COMMITTER"):
            patch.setenv(f"GIT_{role}_NAME", "t")
            patch.setenv(f"GIT_{role}_EMAIL", "t@example.invalid")
        yield


@pytest.fixture(scope="package")
def site(environment: None, tmp_path_factory: pytest.TempPathFactory) -> Site:
    """Общий проект таблицы действий: команды в нём только проверяются, а не выполняются."""
    return make_site(tmp_path_factory.mktemp("site"))
