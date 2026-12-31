"""Начало сессии Claude Code: правило `session-start`.

Команды сессии должны находить в PATH сначала обёртки `git`, `gh` и `glab` (`call_guard.py`), а потом
сами программы. Окружение команд Claude Code берёт из файла `CLAUDE_ENV_FILE`: его строки он выполняет
перед каждой командой Bash. В Windows обёрток нет: там программы ищут по расширению `.exe`.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import WINDOWS, Event
    from harness.project.hooks.guard_rules import Finding
else:
    from adapters.base import WINDOWS

WRAPPERS = Path(__file__).resolve().parent / "wrappers"


def check(event: Event) -> Optional[Finding]:
    """Учёт: дописать каталог обёрток в окружение сессии, если его там ещё нет."""
    named = os.environ.get("CLAUDE_ENV_FILE")
    if named and not WINDOWS:
        path = Path(named)
        line = f'export PATH={shlex.quote(str(WRAPPERS))}:"$PATH"\n'
        if not path.is_file() or line not in path.read_text(encoding="utf-8"):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
    return None
