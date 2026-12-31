#!/usr/bin/env python3
"""Сколько раз вызван каждый skill: учёт `count-skill-usage` для последующего анализа.

Счётчики лежат в `.claude/.skill-usage.json` проекта. Учёт ничего не запрещает.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Dict

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event

COUNTS = Path(".claude/.skill-usage.json")


def check(event: Event) -> None:
    """Прибавить единицу к счётчику skill-а; повреждённый файл начинается заново."""
    skill = event.field("skill")
    if not skill:
        return
    path = Path(event.project) / COUNTS
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = None
    counts: Dict[str, object] = found if isinstance(found, dict) else {}
    current = counts.get(skill)
    counts[skill] = (current if isinstance(current, int) else 0) + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(counts, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
