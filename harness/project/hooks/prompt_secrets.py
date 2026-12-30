"""Секрет в запросе человека: правило `check-prompt-secrets`.

Правило не останавливает запрос, а предупреждает: человеку советует сменить ключ, а модели — не
повторять его в ответах, командах и файлах. Пароль без узнаваемого формата видно по словам рядом:
«пароль от базы: …», `DB_PASSWORD=…`.

Об одном запросе за сессию правило говорит один раз: Antigravity присылает его перед каждым вызовом
модели. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    from harness.project.hooks import change_impact_hooks, secret_patterns
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.secret_patterns import Secret
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import change_impact_hooks  # sibling in the installed hooks directory (sys.path[0])
    import secret_patterns
    from guard_rules import Finding
    from secret_patterns import Secret

HOOK_ID = "check-prompt-secrets"
SHOWN_CHARS = 80
# Так секрет называют в разговоре, а не в коде.
SPOKEN_NAME = r"парол\w*|токен\w*|секретн\w+ ключ\w*|ключ\w* (?:api|доступа)|(?:access|api|secret) key"
VALUE = r"[\"'`«]?([^\s,;\"'`«»]+)"
SAID = (
    # Между именем и значением — двоеточие, равенство или «это»: «пароль от базы: …».
    re.compile(
        rf"(?i)(?<![\w.-])(?:[\w.-]{{0,100}}?(?:{secret_patterns.SECRET_NAME})[\w-]{{0,100}}"
        rf"|{SPOKEN_NAME})[\"'`]?(?:[^\S\n]+[\w-]{{1,30}}){{0,4}}?[^\S\n]*(?:[:=—–]|\bis\b|\bэто\b)"
        rf"[^\S\n]*(?:(?:bearer|basic)\s+)?{VALUE}"
    ),
    # Значение стоит сразу после слова «пароль».
    re.compile(
        rf"(?i)(?<![\w-])(?:парол\w*|password|passwd|pwd|passphrase)[^\S\n]+{VALUE}"
    ),
)
# Имя или ссылка, а не само значение: `settings.db.password1`, `db-secret-v2`, `getToken2()`.
REFERENCE = re.compile(
    r"[\w-]+(?:[./:][\w-]+)+|[a-z]+(?:[-_][a-z0-9]+)+|[A-Z]+(?:_[A-Z0-9]+)+|.*[(){}\[\]<>$].*"
)
MIXED = re.compile(r"(?=.*[^\W\d_])(?=.*\d).{8,}")
NOTICE = (
    "В запросе есть секрет: `{shown}`. Модель его уже получила, и он остался в журнале сессии: смените "
    "его. В следующий раз запишите значение в `.env` и назовите только имя переменной."
)
CONTEXT = (
    "В запросе человека есть секрет. Не повторяй его в ответах, командах, файлах и коммитах: бери "
    "значение из `.env` или переменной окружения. Если его там нет, попроси человека записать его туда."
)


def _said(text: str) -> List[Secret]:
    """Пароли, которые названы словами."""
    found = []
    for pattern in SAID:
        for match in pattern.finditer(text):
            value = match.group(1).rstrip(".)")
            named = REFERENCE.fullmatch(value) or secret_patterns.PLACEHOLDER.fullmatch(
                value
            )
            if MIXED.fullmatch(value) and not named:
                found.append(Secret(match.group(), value))
    return found


def _repeated(event: Event, prompt: str) -> bool:
    """Предупреждало ли уже правило об этом запросе."""
    if not event.text("session_id"):
        return False
    notice = change_impact_hooks.Notice("", prompt, "")
    try:
        return not change_impact_hooks.notify(event, HOOK_ID, notice)
    except change_impact_hooks.StoreFull:
        return True


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: предупредить о секрете в запросе."""
    prompt = event.text("prompt")
    found = secret_patterns.evident(prompt) or _said(prompt)
    if not found or _repeated(event, prompt):
        return None
    line, value = found[0]
    masked = secret_patterns.mask(line.replace(value, secret_patterns.MASK)).strip()
    notice = NOTICE.format(shown=masked[:SHOWN_CHARS])
    return Finding(notice, context=CONTEXT, notice=notice)
