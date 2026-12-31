"""Чтение `.harness/project.json`: файла нет, он повреждён или вот его ключи.

Модуль читает файл заново на каждый вызов: hook живёт одно действие. Только стандартная библиотека,
Python 3.9+.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional

NAME = ".harness/project.json"


def read(project: Path) -> Optional[Dict[str, object]]:
    """Конфигурация проекта; None — файла нет, `ValueError` — он не читается как JSON-объект."""
    try:
        found: object = json.loads((project / NAME).read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"не удалось прочитать {NAME}: {exc}") from exc
    if not isinstance(found, dict):
        raise ValueError(f"{NAME} должен содержать JSON-объект")
    return found
