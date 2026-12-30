"""Секреты в тексте: известные форматы ключей и значения, которые названы секретными.

`mask` прячет секреты перед записью и показом: лишняя замена там не мешает. Остальные функции ищут
настоящие секреты, а пример из документации и заглушку вида `your-api-key` пропускают:

- `issued` — ключи известных форматов;
- `evident` — ещё и пароли в адресах чужих машин: секрет в любом тексте, даже в коде;
- `find` — ещё и всё, что названо секретом: для файлов, в которых секреты и держат (`CONFIGS`).

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from typing import List, NamedTuple

MASK = "<секрет>"
# Файлы, в которых бывают секреты: есть ли они там, решает содержимое.
CONFIGS = re.compile(
    r"\.env(?:rc|\..+)?|.+\.env|\.?secrets?\.(?:ya?ml|json|toml|txt)|credentials(?:\.(?:json|toml))?"
    r"|client_secret.*\.json|.*service[-_]?account.*\.json|.+\.(?:pem|key|tfvars)|\.git-credentials"
    r"|\.npmrc|\.yarnrc\.yml|\.pypirc|\.my\.cnf|\.dockercfg",
    re.I,
)
# Файлы, которые секретны целиком. Ключ отладочной подписи Android одинаков у всех.
KEYS = re.compile(
    r"id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?|(?!debug\.keystore).+\.(?:p12|pfx|jks|keystore|kdbx|ppk)"
    r"|[._]netrc|\.pgpass|\.htpasswd|\.vault-token",
    re.I,
)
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
    # В настоящем ключе есть цифра, а в длинном имени класса CSS её обычно нет.
    r"|sk-(?=[A-Za-z_-]*\d)(?:ant-|proj-|svcacct-|or-v1-)?[A-Za-z0-9_-]{32,}"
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
# Пример ключа из документации: `AKIAIOSFODNN7EXAMPLE`, `ghp_xxxxxxxx`, `sk-1234567890abcdef`.
SAMPLE = re.compile(r"(?i)example|1234567|abcdef|x{6}")
SAMPLE_LETTERS = 5
# Тело приватного ключа: без него заголовок `-----BEGIN` — только слова о ключе.
BODY = re.compile(r"[A-Za-z0-9+/]{40}")
BODY_WITHIN = 100
# JWT живёт недолго и часто встречается в примерах: его прячут, но сам по себе он ничего не запрещает.
TOKEN = re.compile(
    KEY
    + r"|(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
# Адрес с паролем: `scheme://user:password@host`.
URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,30}://[^\s/:@]*:)([^\s/@]+)(?=@)")
HOST = re.compile(r"@([\w.-]*)")
# Машина разработчика, контейнер или пример: пароль к ним ничего чужого не открывает.
OWN_HOST = re.compile(
    r"(?i)[^.]*|127\..+|0\.0\.0\.0|(?:.+\.)?(?:local|localhost|internal|test|example|invalid)"
    r"|(?:.+\.)?example\.(?:com|net|org)"
)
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


def issued(text: str) -> List[Secret]:
    """Ключи известных форматов; ключ из нескольких строк — одна находка."""
    found = []
    for match in ISSUED.finditer(text):
        value = match.group()
        if value.startswith("-----"):
            real = bool(BODY.search(text, match.start(), match.end() + BODY_WITHIN))
        else:
            varied = len(set(value[-20:])) > SAMPLE_LETTERS
            real = varied and not SAMPLE.search(value)
        if real:
            found.append(Secret(_line(text, match.start()), value))
    return found


def evident(text: str) -> List[Secret]:
    """Секреты, которые видны без имени: ключи и пароли в адресах чужих машин."""
    found = issued(text)
    for match in URL_PASSWORD.finditer(text):
        login, value = match.group(1).rpartition("//")[2][:-1], match.group(2)
        host = HOST.match(text, match.end())
        own = host is None or OWN_HOST.fullmatch(host.group(1))
        if not own and value != login and not PLACEHOLDER.fullmatch(value):
            found.append(Secret(_line(text, match.start(2)), value))
    return found


def find(text: str) -> List[Secret]:
    """Все секреты текста; у ключа из нескольких строк секретна каждая."""
    found: List[Secret] = []
    for line, value in issued(text):
        rows = value.splitlines()
        whole = [Secret(row, row) for row in rows if row]
        found += whole if len(rows) > 1 else [Secret(line, value)]
    for pattern in (URL_PASSWORD, NAMED):
        for match in pattern.finditer(text):
            if not PLACEHOLDER.fullmatch(match.group(2)):
                found.append(Secret(_line(text, match.start(2)), match.group(2)))
    return found


def _line(text: str, index: int) -> str:
    end = text.find("\n", index)
    return text[text.rfind("\n", 0, index) + 1 : len(text) if end < 0 else end]
