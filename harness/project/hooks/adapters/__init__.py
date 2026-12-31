"""Адаптеры ИИ: один файл описывает один ИИ — события, инструменты, настройки, ответы.

Чтобы поддержать новый ИИ, положите рядом файл `<имя>.py` с объектом `ADAPTER`. Ядро, установка,
`harness health` и Console находят его сами, а списки ИИ, которые остались ручными, назовут тесты
(ADR 0059 §2). Если новый ИИ читает и настройки уже описанного,
назовите в `signature` поля, по которым его события отличаются.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Mapping, Tuple

from .base import Adapter

_SERVICE = frozenset({"__init__", "base"})


def names() -> Tuple[str, ...]:
    """ИИ, для которых есть адаптер."""
    files = Path(__file__).parent.glob("*.py")
    return tuple(sorted(file.stem for file in files if file.stem not in _SERVICE))


def get(name: str) -> Adapter:
    """Адаптер ИИ; незнакомое имя — `KeyError`."""
    if name not in names():
        raise KeyError(f"нет адаптера ИИ {name!r}; есть: {', '.join(names())}")
    module = importlib.import_module(f"{__name__}.{name}")
    adapter = module.ADAPTER
    assert isinstance(adapter, Adapter)
    return adapter


def sender(payload: Mapping[str, object], named: Adapter) -> Adapter:
    """Адаптер ИИ, который прислал событие; `named` — ИИ из команды запуска.

    Настройки Claude Code читают и другие ИИ: они запускают ту же команду, но событие присылают в
    своём виде и ответ ждут в своём. Окружению здесь верить нельзя: переменную мог бы задать сам
    агент."""
    for ai in map(get, names()):
        if ai.signature and all(key in payload for key in ai.signature):
            return ai
    return named


def settings_files() -> Tuple[str, ...]:
    """Настройки и hooks всех ИИ: шаблоны путей от корня проекта или домашнего каталога."""
    return tuple(path for name in names() for path in get(name).settings_files)


def mcp_files() -> Tuple[str, ...]:
    """Файлы со списком серверов MCP у всех ИИ."""
    return tuple(path for name in names() for path in get(name).mcp_files)


def session(env: Mapping[str, str]) -> str:
    """ИИ, который запустил процесс с таким окружением; "" — запустил человек."""
    for name in names():
        if any(env.get(variable) for variable in get(name).session_variables):
            return name
    return env.get("AI_AGENT", "")
