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
import re
import subprocess
from typing import (
    TYPE_CHECKING,
    Dict,
    Iterable,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import secret_patterns
    from harness.project.hooks.command_options import Args
    from harness.project.hooks.git_calls import VALUES
else:
    import secret_patterns  # sibling in the installed hooks directory (sys.path[0])
    from command_options import Args
    from git_calls import VALUES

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
# Большой файл проверяется частями по столько символов: коммит целиком в памяти не лежит.
PART_CHARS = 8 * 1024 * 1024
# С этих строк прежней части начинается следующая: ключ занимает несколько строк.
REPEATED_LINES = 8
SHOWN = 3
SHOWN_CHARS = 80
HUNK = re.compile(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@")
FILE = re.compile(r'\+\+\+ "?b/(.+?)"?\t?')
BINARY = re.compile(r'Binary files .* and "?b/(.+?)"? differ')
# Образец файла с секретами: `.env.example`. Значений в нём нет.
TEMPLATE = re.compile(r"(?i).+\.(?:dist|example|sample|template|tmpl)")


class Found(NamedTuple):
    """Секрет в файле коммита; строка 0 — секретен весь файл."""

    path: str
    number: int
    line: str
    value: str


def compared(args: Sequence[str]) -> List[str]:
    """Что сравнить, чтобы увидеть коммит `git commit <args>`: индекс или сами файлы."""
    given = Args(args, VALUES["commit"])
    every, paths = given.has("--all", "-a"), given.operands
    return ["HEAD", "--", *paths] if every or paths else ["--cached"]


def _git(location: Sequence[str], *args: str) -> "subprocess.Popen[bytes]":
    return subprocess.Popen(
        ["git", *location, *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def _added(diff: Iterable[bytes]) -> Iterator[Tuple[str, List[Tuple[int, str]]]]:
    """Файлы diff и строки, которые в них появились; у двоичного файла строк нет.

    Большой файл приходит несколько раз, по частям."""
    path = ""
    lines: List[Tuple[int, str]] = []
    # Сколько новых строк осталось в части diff: строка файла может выглядеть и как заголовок.
    left = number = size = 0
    for raw in diff:
        line = raw.decode("utf-8", "replace").rstrip("\n")
        if left:
            if line.startswith("+"):
                lines.append((number, line[1:]))
                number, left, size = number + 1, left - 1, size + len(line)
                if size > PART_CHARS:
                    yield path, lines
                    lines, size = lines[-REPEATED_LINES:], 0
        elif hunk := HUNK.match(line):
            number, left = int(hunk[1]), int(hunk[2] or 1)
        elif named := FILE.fullmatch(line) or BINARY.fullmatch(line):
            if path:
                yield path, lines
            path, lines, size = named[1], [], 0
    if path:
        yield path, lines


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
) -> Optional[List[Found]]:
    """Секреты, которые попадут в коммит; None — git его не показал, и проверить нельзя.

    `location` — опции git, которые выбирают репозиторий."""
    found: List[Found] = []
    try:
        with _git(location, *DIFF, *changes) as diff:
            for path, lines in _added(diff.stdout or ()):
                found += _in_file(path, lines)
        if not found:
            return None if diff.returncode else []
        with _git(location, "rev-parse", "--quiet", "--verify", "MERGE_HEAD") as merge:
            merge.communicate()
    except OSError:
        return None
    return found if merge.returncode else []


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
