"""Файл после правки разбирается: правило `check-edited-file`.

Сразу после правки правило читает изменённый файл и, если в нём синтаксическая ошибка или остались
маркеры конфликта слияния, говорит об этом модели: ошибка находится до commit, а не в CI. Правило
только советует: правка может быть ещё не закончена.

Код проекта правило не выполняет и его команды не запускает. Python, JSON, TOML, YAML и XML разбирают
библиотеки Python, остальные языки — их собственные программы из таблицы `PROGRAMS`: новый язык — новая
строка. Программу правило берёт только из PATH и не из каталога, куда пишет ИИ, потому что hook
работает вне его песочницы.

Молчит правило и тогда, когда ошибки может не быть: файл так же не разбирается в последнем коммите,
это шаблон, идёт слияние, проект пишут на более новом Python, программы для языка нет.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
    Dict,
    Iterator,
    Mapping,
    Optional,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload, checkouts, file_effects
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    import checkouts
    import file_effects
    from guard_rules import Finding

REASON = "edited-file-broken"
MAX_BYTES = 512 * 1024
MAX_FILES = 10
SECONDS = 5
MESSAGE = (
    "Файл {path} после правки не разбирается: {problem}. Исправь его до commit. Если правка ещё не "
    "закончена или ошибка нужна нарочно, продолжай."
)
CONFLICT = "в нём остались маркеры конфликта слияния"
MARKERS = re.compile(rb"^<{7} [\s\S]*?^={7}\r?$[\s\S]*?^>{7} ", re.M)
# Пока идёт одна из этих операций, маркеры и ошибки в файлах — обычное дело.
IN_PROGRESS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
)
# Разметка Jinja, Helm, ERB: файлом своего языка он станет после подстановки.
TEMPLATE = re.compile(rb"\{%|<%|\{\{-?\s*[\w.$]+[^{}\n]*\}\}")
# На каком Python пишут проект: `.python-version`, `pyvenv.cfg`, `pyproject.toml`.
PYTHON_VERSION = re.compile(
    r"(?m)^(?:version(?:_info)?\s*=\s*|(?:requires-)?python\s*=\s*\"[^\d\"]*|[a-z-]*)(\d+)\.(\d+)"
)
VERSION_FILES = (
    ".python-version",
    ".venv/pyvenv.cfg",
    "venv/pyvenv.cfg",
    "pyproject.toml",
)
NEWEST_COMMON_PYTHON = (3, 12)
# Строка JSON или комментарий: в `tsconfig.json` и в настройках редакторов комментарии законны.
JSON_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/')
JSON_COMMA = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[\]}])')
WITH_COMMENTS = re.compile(r"[jt]sconfig[^/]*\.json|\.vscode/[^/]*\.json|\.jsonc$")
# Скрипт zsh или fish программа `bash` не проверит.
SHELLS = re.compile(rb"#!.*\b(?:ba|da)?sh\b|(?!#!)")
# JSX и декораторы разбирает сборщик проекта, а не сам Node.js.
JSX = re.compile(r"Unexpected token '<'|Invalid or unexpected token")
LINE = re.compile(r"(?:\bline |:)(\d+)")
# Всё, что программа пишет перед самой ошибкой: `bash: line 3: syntax error: `, `<input>:3:5: `.
BEFORE = re.compile(r".*rror:\s+|.*?:\s?(?:line )?\d+(?::\d+)?:\s+")

COMMON_JS = ("node", "--check", "--input-type=commonjs", "-")
MODULE_JS = ("node", "--check", "--input-type=module", "-")
YAML_RUBY = ("ruby", "--disable=gems", "-ryaml", "-e", "YAML.parse_stream(STDIN.read)")
# Команды проверяют текст из stdin и не выполняют его. Файл исправен, если его приняла хотя бы одна.
_ROWS: Dict[str, Tuple[Tuple[str, ...], ...]] = {
    # Скрипт мог включить `extglob` сам или получить от того, кто его подключает.
    ".bash .sh": (("bash", "-n"), ("bash", "-O", "extglob", "-n")),
    ".cjs": (COMMON_JS,),
    ".go": (("gofmt", "-e"),),
    ".js": (COMMON_JS, MODULE_JS),
    ".mjs": (MODULE_JS,),
    ".php": (("php", "-n", "-l"),),
    ".rb": (("ruby", "--disable=gems", "-c"),),
}
PROGRAMS = {name: row for names, row in _ROWS.items() for name in names.split()}


class Unknown(Exception):
    """Разобран ли файл, сказать нельзя: нет библиотеки, программы или версии."""


def _at(line: object, reason: str) -> str:
    return f"строка {line}: {reason}" if line else reason


# --- разбор в этом процессе: "" — ошибки нет ---


def _python_versions(checkout: Path) -> Iterator[Tuple[int, int]]:
    """Версии Python, которые называет проект."""
    for name in VERSION_FILES:
        try:
            found = PYTHON_VERSION.search((checkout / name).read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if found:
            yield int(found[1]), int(found[2])


def _python(data: bytes, path: Path, checkout: Path) -> str:
    wanted = max(_python_versions(checkout), default=NEWEST_COMMON_PYTHON)
    if sys.version_info[:2] < wanted:
        raise Unknown
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            compile(data, path.name, "exec", dont_inherit=True)
        except SyntaxError as error:
            running = ".".join(map(str, sys.version_info[:2]))
            return _at(error.lineno, f"{error.msg} (Python {running})")
    return ""


def _json(data: bytes, path: Path, checkout: Path) -> str:
    def plain(match: "re.Match[str]") -> str:
        return match.group() if match.group().startswith('"') else " "

    text = data.decode("utf-8-sig")
    bare = JSON_COMMENT.sub(plain, text)
    if bare != text or WITH_COMMENTS.search(path.as_posix()):
        text = JSON_COMMA.sub(plain, bare)
    try:
        json.loads(text)
    except json.JSONDecodeError as error:
        return _at(error.lineno, error.msg)
    return ""


def _toml(data: bytes, path: Path, checkout: Path) -> str:
    toml = importlib.import_module("tomllib")
    try:
        toml.loads(data.decode("utf-8"))
    except toml.TOMLDecodeError as error:
        return str(error)
    return ""


def _yaml(data: bytes, path: Path, checkout: Path) -> str:
    # `guard.sh` запускает Python без пакетов. Здесь нужны те, что установлены в него самого: пакеты
    # окружения проекта может переписать ИИ.
    installed = importlib.import_module("site").getsitepackages()
    sys.path += [folder for folder in installed if folder not in sys.path]
    try:
        yaml = importlib.import_module("yaml")
    except ImportError:
        return _external(data, (YAML_RUBY,), checkout)
    # События, а не значения: теги вроде `!Ref` законны.
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        for _ in yaml.parse(data.decode("utf-8"), Loader=loader):
            pass
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        reason = str(getattr(error, "problem", None) or error)
        return _at(mark and mark.line + 1, reason)
    return ""


def _xml(data: bytes, path: Path, checkout: Path) -> str:
    if not data.lstrip().startswith(b"<") or b"<!ENTITY" in data:
        raise Unknown
    expat = importlib.import_module("xml.parsers.expat")
    try:
        expat.ParserCreate().Parse(data, True)
    except expat.ExpatError as error:
        return _at(error.lineno, expat.errors.messages[error.code])
    return ""


Parser = Callable[[bytes, Path, Path], str]
_PARSERS: Dict[str, Parser] = {
    ".py .pyi": _python,
    ".ipynb .json .jsonc .webmanifest": _json,
    ".toml": _toml,
    ".yaml .yml": _yaml,
    ".config .csproj .nuspec .plist .props .resx .svg .targets .xaml .xml .xsd .xsl .xslt": _xml,
}
PARSERS = {name: row for names, row in _PARSERS.items() for name in names.split()}

# --- программа языка ---


def _external(
    data: bytes, commands: Tuple[Tuple[str, ...], ...], checkout: Path
) -> str:
    """Что сказала программа, которая не приняла текст; "" — его приняла хотя бы одна команда."""
    said = ""
    for name, *options in commands:
        found = shutil.which(name)
        real = Path(os.path.realpath(found or name))
        mine = {checkout, checkouts.main(checkout)} & {*real.parents}
        if found is None or mine or checkouts.temporary(real):
            raise Unknown
        try:
            done = subprocess.run(
                [found, *options],
                input=data,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                cwd=os.path.abspath(os.sep),
                # Переменные вроде `NODE_OPTIONS` и `BASH_ENV` могут запустить чужой код.
                env={
                    key: os.environ[key]
                    for key in ("PATH", "SYSTEMROOT")
                    if key in os.environ
                },
                timeout=SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise Unknown from None
        if not done.returncode:
            return ""
        text = done.stderr.decode("utf-8", "replace").strip()
        lines = text.splitlines()
        reason = next((line for line in lines if "rror" in line), "".join(lines[:1]))
        if not reason or JSX.search(reason):
            raise Unknown
        number = LINE.search(text)
        said = _at(number and number[1], BEFORE.sub("", reason, count=1))
    return said


# --- файл ---


def problem(data: bytes, path: Path, checkout: Path) -> str:
    """Почему файл не разбирается; "" — разбирается или этого не узнать."""
    if MARKERS.search(data) and path.suffix not in (".md", ".patch", ".rst"):
        return CONFLICT
    if not data.strip():
        return ""
    parse, commands = PARSERS.get(path.suffix), PROGRAMS.get(path.suffix, ())
    if path.suffix in (".bash", ".sh") and not SHELLS.match(data):
        return ""
    try:
        if parse:
            found = parse(data, path, checkout)
        else:
            found = _external(data, commands, checkout)
    except (Unknown, ImportError, ValueError, RecursionError, MemoryError):
        return ""
    return "" if found and TEMPLATE.search(data) else found


def _committed(path: Path, checkout: Path) -> bytes:
    """Файл в последнем коммите; пусто — его там нет."""
    name = path.relative_to(checkout).as_posix()
    try:
        done = subprocess.run(
            ["git", "-C", str(checkout), "show", f"HEAD:{name}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return b"" if done.returncode else done.stdout


def broken(path: Path) -> str:
    """Что не так с файлом checkout-а; "" — всё в порядке или так же было в последнем коммите."""
    checkout = checkouts.containing(path.parent)
    own = checkouts.git_dir(checkout) if checkout else None
    if checkout is None or own is None or any((own / n).exists() for n in IN_PROGRESS):
        return ""
    try:
        if path.stat().st_size > MAX_BYTES:
            return ""
        found = problem(path.read_bytes(), path, checkout)
    except OSError:
        return ""
    return (
        "" if found and problem(_committed(path, checkout), path, checkout) else found
    )


def findings(record: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    """Замечания этого правила в записи журнала."""
    found = record.get("findings")
    for item in found if isinstance(found, list) else ():
        if isinstance(item, dict) and item.get("reason_code") == REASON:
            yield item


def _written(event: Event) -> Dict[Path, str]:
    """Файлы проекта, которые записало действие, и их имена в проекте."""
    folders = checkouts.working(event.project, event.text("cwd"))
    kinds = (file_effects.WRITES, file_effects.ADDS)
    found = {}
    for effect in file_effects.of(event):
        path = Path(file_effects.real(effect))
        near = [folder for folder in folders if folder in path.parents]
        if effect.kind in kinds and not effect.server and near and path.is_file():
            found[path] = path.relative_to(near[-1]).as_posix()
    return found


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: сказать об ошибке в изменённых файлах."""
    try:
        written = list(_written(event).items())[:MAX_FILES]
    except apply_patch_payload.PatchError:
        return None
    lines, places = [], []
    for path, name in written:
        if text := broken(path):
            lines.append(MESSAGE.format(path=name, problem=text))
            places.append(path.as_posix())
    message = "\n".join(lines)
    return (
        Finding(message, context=message, evidence="\n".join(places)) if lines else None
    )
