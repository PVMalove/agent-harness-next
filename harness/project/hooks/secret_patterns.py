"""Секреты в тексте: известные форматы ключей и значения, которые названы секретными.

`mask` прячет секреты перед записью и показом: лишняя замена там не мешает. `find` ищет строки с
настоящими секретами: заглушку вида `your-api-key` она секретом не считает. Только стандартная
библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from typing import List, NamedTuple

MASK = "<секрет>"
# Форматы, которые издатель ключа сделал узнаваемыми: совпадение почти никогда не случайно.
KEY = (
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----)?"
    r"|(?<![A-Za-z0-9_-])(?:"
    r"gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{40,}"
    r"|gl(?:pat|dt|rt|ptt|cbt|oas)-[A-Za-z0-9_-]{20,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|AIza[A-Za-z0-9_-]{35}"
    r"|GOCSPX-[A-Za-z0-9_-]{20,}"
    r"|sk-(?:ant-|proj-|svcacct-|or-v1-)?[A-Za-z0-9_-]{32,}"
    r"|[rs]k_(?:live|test)_[A-Za-z0-9]{20,}"
    r"|xox[abeoprs]-[A-Za-z0-9-]{20,}"
    r"|xapp-\d-[A-Za-z0-9-]{20,}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|pypi-[A-Za-z0-9_-]{50,}"
    r"|hf_[A-Za-z0-9]{30,}"
    r"|hvs\.[A-Za-z0-9_-]{24,}"
    r"|dop_v1_[a-f0-9]{64}"
    r"|ATATT3[A-Za-z0-9_=-]{50,}"
    r"|SG\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{30,}"
    r"|\d{8,10}:AA[A-Za-z0-9_-]{33}"
    r")(?![A-Za-z0-9])"
)
ISSUED = re.compile(KEY)
# JWT живёт недолго и часто встречается в примерах: его прячут, но сам по себе он ничего не запрещает.
TOKEN = re.compile(
    KEY
    + r"|(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
# Адрес с паролем: `scheme://user:password@host`.
URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,30}://[^\s/:@]*:)([^\s/@]+)(?=@)")
SECRET_NAME = (
    r"token|secret|password|passwd|pwd|passphrase|api[_-]?key|access[_-]?key|private[_-]?key"
    r"|key[_-]?data|credential|authorization|(?<![\w-])auth(?![\w-])"
)
# Имя ищется с начала слова и ограничено: иначе длинная строка без пробелов (base64, сжатый код)
# проверялась бы минутами.
NAMED = re.compile(
    rf"(?i)(?<![\w.-])([\w.-]{{0,100}}?(?:{SECRET_NAME})[\w-]{{0,100}}"
    r"[\"']?\s*[:=]\s*(?:(?:bearer|basic|token)\s+)?[\"']?)([^\s,;&\"'}]+)"
)
# Значение, которое не секрет: заглушка, ссылка на переменную, путь, адрес, число, признак.
PLACEHOLDER = re.compile(
    r"(?i).{0,5}|[<$%{\[(].*|(.)\1*|(?:your|my|change|replace|insert|example|sample|placeholder|dummy"
    r"|fake|test|todo|redacted).*|.*(?:example|placeholder|changeme|here)|secret|password|postgres"
    r"|default|disabled|enabled|required|optional|[\d.:_-]+[smhd]?|[~.]{0,2}/.*|https?:.*"
)


class Secret(NamedTuple):
    """Строка текста и секрет в ней."""

    line: str
    value: str


def mask(text: str) -> str:
    """Текст, в котором секреты заменены на `MASK`."""
    text = TOKEN.sub(MASK, text)
    text = URL_PASSWORD.sub(rf"\1{MASK}", text)
    return NAMED.sub(rf"\1{MASK}", text)


def find(text: str) -> List[Secret]:
    """Настоящие секреты текста; у ключа из нескольких строк секретна каждая."""
    found: List[Secret] = []
    for match in ISSUED.finditer(text):
        rows = match.group().splitlines()
        if len(rows) > 1:
            found += [Secret(row, row) for row in rows if row]
        else:
            found.append(Secret(_line(text, match.start()), match.group()))
    for pattern in (URL_PASSWORD, NAMED):
        for match in pattern.finditer(text):
            if not PLACEHOLDER.fullmatch(match.group(2)):
                found.append(Secret(_line(text, match.start(2)), match.group(2)))
    return found


def _line(text: str, index: int) -> str:
    end = text.find("\n", index)
    return text[text.rfind("\n", 0, index) + 1 : len(text) if end < 0 else end]
