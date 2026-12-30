"""Секреты в тексте: известные форматы ключей и значения, которые названы секретными.

`mask` прячет секреты перед записью и показом: лишняя замена там не мешает, поэтому она скрывает и
значения полей вида `password=…`. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re

MASK = "<секрет>"
# Форматы, которые издатель ключа сделал узнаваемыми: совпадение почти никогда не случайно.
TOKEN = re.compile(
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
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")(?![A-Za-z0-9])"
)
# Адрес с паролем: `scheme://user:password@host`.
URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s/:@]*:)([^\s/@]+)(?=@)")
NAMED = re.compile(
    r"(?i)([\w-]*(?:token|secret|password|passwd|api[_-]?key|authorization)[\w-]*"
    r"[\"']?\s*[:=]\s*(?:(?:bearer|basic|token)\s+)?[\"']?)([^\s,;&\"'}]+)"
)


def mask(text: str) -> str:
    """Текст, в котором секреты заменены на `MASK`."""
    text = TOKEN.sub(MASK, text)
    text = URL_PASSWORD.sub(rf"\1{MASK}", text)
    return NAMED.sub(rf"\1{MASK}", text)
