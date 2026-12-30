"""Правила hooks и описания ИИ для установки, `harness health` и Console.

Источник один — модули рядом с самими hooks: `guard_rules.py` (что проверяется и насколько это
важно) и `adapters/` (какие события, инструменты и настройки есть у ИИ). В репозитории harness это
`harness/project/hooks/`. Копия пакета в `.harness/health/` такого каталога не имеет, поэтому читает
hooks, установленные в проекте.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from harness.json_types import JsonObject

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter
    from harness.project.hooks.guard_rules import Rule

HOOKS_DIR = ".claude/hooks"
# Обёртки `git`, `gh` и `glab`: в PATH сессии ИИ этот каталог стоит первым.
WRAPPERS_DIR = f"{HOOKS_DIR}/wrappers"
_PACKAGES = ("harness.project", "harness.project.hooks")

# Файлы `.claude/hooks/`, которые harness ставил до единого входа `guard.sh`: по скрипту на правило и
# их общий конверт. Обновление проекта убирает их и записи о них в настройках ИИ.
RETIRED_HOOKS = frozenset(
    {
        "block-dangerous-git.sh",
        "block-direct-master.sh",
        "block-pr-merge.sh",
        "block-public-attribution.sh",
        "block-scratch-outside-docs-tasks.sh",
        "check-branch-name.sh",
        "check-worktree-branch-name.sh",
        "count-skill-usage.sh",
        "hook-envelope.sh",
        "hook_drivers.py",
        "hook_response.py",
        "impact-first-touch.sh",
        "mark-qa-gate-passed.sh",
        "protect-hook-policy.sh",
        "qa-gate-state.py",
        "require-bounded-check.sh",
        "require-qa-gate.sh",
        "runtime-autostart.sh",
        "sensitive-path-recheck.sh",
        "targeted-check-reminder.sh",
        "tracker-issue.py",
    }
)


def call_programs_directly(env: MutableMapping[str, str]) -> None:
    """Убрать обёртки из PATH: свои вызовы `git`, `gh` и `glab` harness проверяет сам."""
    path = env.get("PATH", "").split(os.pathsep)
    own = [item for item in path if Path(item).as_posix().endswith(f"/{WRAPPERS_DIR}")]
    if own:
        env["PATH"] = os.pathsep.join(item for item in path if item not in own)


class HooksUnavailable(RuntimeError):
    """Таблицу правил или описания ИИ нельзя загрузить: hooks не установлены или повреждены."""


def _expose_installed_hooks() -> None:
    """Открыть hooks проекта под именем пакета, если рядом нет самого harness."""
    if importlib.util.find_spec(_PACKAGES[0]) is not None:
        return
    hooks = Path(__file__).resolve().parents[2] / HOOKS_DIR
    for name, location in zip(_PACKAGES, (hooks.parent, hooks), strict=True):
        spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
        spec.submodule_search_locations = [str(location)]
        sys.modules[name] = importlib.util.module_from_spec(spec)


@contextmanager
def project_hooks() -> Iterator[None]:
    """Внутри модули hooks импортируются из `harness.project.hooks`, где бы они ни лежали;
    `HooksUnavailable` — импорт не удался."""
    # `.claude/hooks` проекта остаётся без `__pycache__`: иначе удаление harness его не уберёт.
    bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        _expose_installed_hooks()
        yield
    except (ImportError, AttributeError, SyntaxError) as exc:
        raise HooksUnavailable(
            f"{HOOKS_DIR} не читается ({type(exc).__name__}: {exc})"
        ) from exc
    finally:
        sys.dont_write_bytecode = bytecode


@lru_cache(maxsize=1)
def _load() -> tuple[tuple[Rule, ...], tuple[Adapter, ...]]:
    with project_hooks():
        from harness.project.hooks import adapters, guard_rules

        return guard_rules.RULES, tuple(adapters.get(name) for name in adapters.names())


def rules() -> tuple[Rule, ...]:
    """Все правила hooks в порядке проверки."""
    return _load()[0]


def runtimes() -> tuple[Adapter, ...]:
    """Описания всех ИИ, для которых есть адаптер."""
    return _load()[1]


def rule(hook_id: str) -> Rule:
    """Правило по его `hook_id`; незнакомое имя — `ValueError`."""
    found = next((item for item in rules() if item.hook_id == hook_id), None)
    if found is None:
        raise ValueError(f"неизвестный hook_id: {hook_id}")
    return found


def settings(adapter: Adapter, repo: Path) -> JsonObject:
    """Настройки ИИ, которые ставит harness, с абсолютным путём hooks этого проекта.

    Относительный `core.hooksPath` Git считал бы от каждого чужого репозитория, а не от проекта."""
    from harness.project.hooks import guard_rules

    return dict(
        adapter.settings(
            guard_rules.wanted(adapter.runtime),
            (repo.resolve() / HOOKS_DIR).as_posix(),
        )
    )


def settings_bytes(adapter: Adapter, repo: Path) -> bytes:
    """Файл настроек ИИ байтами: таким его пишет установка."""
    return to_bytes(settings(adapter, repo))


def to_bytes(document: JsonObject) -> bytes:
    """JSON настроек с отступом 2 и переводом строки в конце."""
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
