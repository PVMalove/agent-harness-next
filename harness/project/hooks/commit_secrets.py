"""Секреты в коммите: из истории Git их уже не убрать, а после push их увидят все.

Проверяются только строки, которые коммит добавляет. В обычном файле секрет — это ключ известного
формата или пароль в адресе чужой машины, а в файле, где секреты и держат (`.env`, `secrets.yaml`), —
всё, что так названо. Файл ключа (`id_rsa`, `*.p12`) секретен целиком. Слияние не проверяется: его
строки уже есть в истории другой ветки.

Модулем пользуются Git-hook `pre-commit`, который останавливает такой коммит, и правило
`protect-secrets`, которое спрашивает о нём человека. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import hashlib
import importlib
import re
import subprocess
import sys
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Sequence, Tuple

if TYPE_CHECKING:
    from harness.project.hooks import secret_patterns
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import secret_patterns  # sibling in the installed hooks directory (sys.path[0])

REASON = "secret-in-commit"
ADVICE = (
    "Из истории Git его не убрать, а после push его увидят все: перенеси значение в `.env`, которого нет "
    "в Git, или в переменную окружения и обнови индекс."
)
# Настройки пользователя не меняют вид diff: каждая его часть задана здесь.
DIFF = (
    "-c core.quotepath=off diff --unified=0 --inter-hunk-context=0 --no-color --no-ext-diff"
    " --no-textconv --find-renames --diff-filter=ACMR --submodule=short --src-prefix=a/"
    " --dst-prefix=b/"
).split()
# Больше из diff не читается: такой коммит состоит из созданных программой файлов.
LIMIT = 8 * 1024 * 1024
SHOWN = 3
SHOWN_CHARS = 80
HUNK = re.compile(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@")
FILE = re.compile(r'\+\+\+ "?b/(.+?)"?\t?')
BINARY = re.compile(r'Binary files .* and "?b/(.+?)"? differ')
# Образец файла с секретами: `.env.example`. Значений в нём нет.
TEMPLATE = re.compile(r"(?i).+\.(?:dist|example|sample|template|tmpl)")
# Опция `git commit`, с которой он берёт все изменённые файлы: `-a`, `-am`.
EVERY_FILE = re.compile(r"--all|-[eiopqsvz]*a.*")


class Found(NamedTuple):
    """Секрет в файле коммита; строка 0 — секретен весь файл."""

    path: str
    number: int
    line: str
    value: str


def compared(args: Sequence[str]) -> List[str]:
    """Что сравнить, чтобы увидеть коммит `git commit <args>`: индекс или сами файлы."""
    valued = importlib.import_module("git_rules").COMMIT_VALUE
    paths: List[str] = []
    every, words = False, iter(args)
    for word in words:
        if word == "--":
            paths += words
        elif word.startswith("-"):
            every = every or bool(EVERY_FILE.fullmatch(word))
            if valued.fullmatch(word):
                next(words, None)
        else:
            paths.append(word)
    return ["HEAD", "--", *paths] if every or paths else ["--cached"]


def _git(location: Sequence[str], *args: str) -> str:
    """Начало вывода git; "" — он не запустился."""
    try:
        with subprocess.Popen(
            ["git", *location, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as git:
            assert git.stdout is not None
            data: bytes = git.stdout.read(LIMIT)
            git.kill()
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def _added(diff: str) -> List[Tuple[str, List[Tuple[int, str]]]]:
    """Файлы diff и строки, которые в них появились; у двоичного файла строк нет."""
    files: List[Tuple[str, List[Tuple[int, str]]]] = []
    # Сколько новых строк осталось в части: строка файла может выглядеть и как заголовок.
    left = number = 0
    for line in diff.split("\n"):
        if left:
            if line.startswith("+"):
                files[-1][1].append((number, line[1:]))
                number, left = number + 1, left - 1
        elif hunk := HUNK.match(line):
            number, left = int(hunk[1]), int(hunk[2] or 1)
        elif named := FILE.fullmatch(line) or BINARY.fullmatch(line):
            files.append((named[1], []))
    return files


def _in_file(path: str, lines: List[Tuple[int, str]]) -> List[Found]:
    name = path.rpartition("/")[2]
    if secret_patterns.KEYS.fullmatch(name):
        return [Found(path, 0, "", path)]
    holds = secret_patterns.CONFIGS.fullmatch(name) and not TEMPLATE.fullmatch(name)
    search = secret_patterns.find if holds else secret_patterns.evident
    numbers = {line: number for number, line in reversed(lines)}
    return [
        Found(path, numbers.get(secret.line, 0), secret.line, secret.value)
        for secret in search("\n".join(line for _, line in lines))
    ]


def search(
    location: Sequence[str] = (), changes: Sequence[str] = ("--cached",)
) -> List[Found]:
    """Секреты, которые попадут в коммит; `location` — опции git, которые выбирают репозиторий."""
    files = _added(_git(location, *DIFF, *changes))
    found = [secret for path, lines in files for secret in _in_file(path, lines)]
    merges = found and _git(location, "rev-parse", "--quiet", "--verify", "MERGE_HEAD")
    return [] if merges else found


def describe(found: Sequence[Found]) -> str:
    """Где лежат секреты, без самих секретов: «в коммит попадёт секрет: …»."""
    places: Dict[Tuple[str, int], str] = {}
    for path, number, line, value in found:
        masked = secret_patterns.mask(line.replace(value, secret_patterns.MASK))
        text = masked.strip()[:SHOWN_CHARS]
        where = f"{path}, строка {number}: `{text}`" if number else path
        places.setdefault((path, number), where)
    shown = "; ".join(list(places.values())[:SHOWN])
    rest = len(places) - SHOWN
    return f"в коммит попадёт секрет: {shown}" + (f" и ещё {rest}" if rest > 0 else "")


def digest(found: Sequence[Found]) -> str:
    """Отпечаток этих секретов: согласие человека относится только к ним."""
    values = "\0".join(sorted({secret.value for secret in found}))
    return hashlib.sha256(values.encode("utf-8", "replace")).hexdigest()[:16]
