"""Окружение тестов hooks: без настроек сессии ИИ и личных настроек git."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from .support import Site, make_site

SESSION_VARIABLES = ("CLAUDE", "GEMINI_", "GIT_", "HARNESS_", "HOOK_", "SANDBOX_")


@pytest.fixture(scope="package", autouse=True)
def environment() -> Iterator[None]:
    """Hooks и git видят только то, что задал тест."""
    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith(SESSION_VARIABLES):
                patch.delenv(name)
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
