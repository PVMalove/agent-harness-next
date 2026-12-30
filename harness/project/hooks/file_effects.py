#!/usr/bin/env python3
"""Что действие делает с файлами: читает, пишет, удаляет или меняет права.

Инструмент ИИ называет файл сам, а команда оболочки — программой, операндами и перенаправлениями.
Модуль сводит и то и другое к списку `Effect` с абсолютными путями, поэтому правила о файлах вне
проекта, секретах и настройках ИИ команду не разбирают. Программы описывает таблица `PROGRAMS`: новая
программа — новая строка.

Путь, который оболочка вычислит при запуске (`$(…)`, переменная без известного значения), и операнды
из stdin неизвестны, поэтому в список не попадают; исключение — `find … | xargs rm`. Файлов
контейнера (`docker exec … rm`) на этой машине нет.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
import sys
from itertools import chain, takewhile
from typing import (
    TYPE_CHECKING,
    Callable,
    Dict,
    FrozenSet,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload
    from harness.project.hooks.adapters.base import MODIFY, READ, SHELL, Event
    from harness.project.hooks.shell_parser import Place, Simple, program, runs
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    from adapters.base import MODIFY, READ, SHELL
    from shell_parser import Place, Simple, program, runs

READS = "read"
WRITES = "write"
# Прежнее содержимое остаётся: `>>`, `tee -a`.
ADDS = "add"
DELETES = "delete"
MODE = "mode"

WINDOWS = os.name == "nt"
# Запускают программу, которую называют их аргументы.
WRAPPERS = frozenset(
    "builtin bunx busybox caffeinate command doas env exec flock ionice nice nohup npx parallel"
    " pnpx setsid stdbuf sudo time timeout uvx watch xargs".split()
)
REFERENCE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
# Если переменная пуста, это корень диска: `rm -rf "$DIR/"*`.
EMPTY_ROOT = re.compile(r"\$\{?([A-Za-z_]\w*)\}?/+\*?")
# Путь на другой машине: `host:/path`, `https://…`. Одна буква — диск Windows.
ELSEWHERE = re.compile(r"[^/\\:\s]{2,}:|[a-z][a-z0-9+.-]+://", re.I)
# Адрес этой машины: `localhost:5000/image`, `http://127.0.0.1`.
LOCAL = re.compile(
    r"(?i)(?:https?://)?(?:[^/@]*@)?(?:localhost|127\.[\d.]+|0\.0\.0\.0|\[?::1\]?|host\.docker\.internal"
    r"|[\w.-]+\.(?:local|localhost|test))(?::\d+)?(?:/.*)?"
)
SWITCH = re.compile(r"/[A-Za-z]{1,2}(?::\S*)?")
# Диск в Git Bash: `/d/work`. Дальше в пути каталог из одной буквы — просто каталог.
DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")
DESCRIPTOR = re.compile(r"\d+-?|-")
EVERYTHING = frozenset({"*", ".*", "**", "*.*"})
# Условия `find`, по которым он выбирает файлы; остальные ничего не отсеивают.
FIND_FILTERS = re.compile(
    r"-(?:i?name|i?path|i?wholename|i?regex|i?lname|newer.*|[acm](?:time|min)|size|empty|user|group"
    r"|perm|links|inum|samefile)"
)
FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
RECURSIVE = re.compile(r"-[a-zA-Z]*[rR][a-zA-Z]*|--(?:dereference-)?recursive")


class Effect(NamedTuple):
    """Действие с одним файлом или каталогом."""

    kind: str
    path: str
    # Программа; "" — в файл пишет сама оболочка: `> file`.
    by: str = ""
    # Сам каталог остаётся, затронуто всё, что в нём лежит: `dir/*`.
    inside: bool = False
    # Куда попадает содержимое: путь копии или адрес другой машины.
    to: str = ""
    # Файл лежит на сервере: команду отправили по ssh или файл туда копируют.
    server: bool = False
    # Имя задало условие `find`: файл может лежать в любом подкаталоге.
    deep: bool = False


class Step(NamedTuple):
    """Простая команда и то, что она делает с файлами."""

    found: Simple
    effects: Tuple[Effect, ...]


class Program(NamedTuple):
    """Что программа делает с операндами: `each` — с каждым, `last` — с последним вместо этого.

    `lead` — сколько первых операндов не файлы: права, шаблон поиска, выражение sed. Опция из `leads`
    задаёт их сама, и тогда файлы идут сразу. После опции из `values` стоит её значение, а не файл,
    после опции из `into` — куда программа пишет. С опцией `edits` она меняет сами файлы, с опцией
    `adds` дописывает их."""

    each: str = ""
    last: str = ""
    lead: int = 0
    leads: FrozenSet[str] = frozenset()
    values: FrozenSet[str] = frozenset()
    into: FrozenSet[str] = frozenset()
    edits: str = "(?!)"
    adds: str = "(?!)"


def _set(options: str) -> FrozenSet[str]:
    return frozenset(options.split())


_ROWS: Dict[str, Program] = {
    "rm unlink shred srm rimraf rmdir rd del erase ri remove-item": Program(
        DELETES, values=_set("-exclude -filter -include")
    ),
    "mv move mi move-item ren rename-item rni": Program(
        DELETES, WRITES, into=_set("-t --target-directory -destination -newname")
    ),
    "cp copy cpi copy-item install xcopy robocopy": Program(
        READS, WRITES, into=_set("-t --target-directory -destination")
    ),
    "rsync scp": Program(
        READS, WRITES, values=_set("-e --rsh -i -F -J --exclude --include --filter")
    ),
    "ln mklink": Program("", WRITES, into=_set("-t --target-directory")),
    "tee sponge truncate clc clear-content set-content out-file": Program(
        WRITES, values=_set("-r --reference -value"), adds="(?i:-a|--append|-append)"
    ),
    "add-content ac": Program(ADDS, values=_set("-value")),
    "chmod chown chgrp": Program(
        MODE, lead=1, leads=_set("--reference -w -x -X -s -t -rw -rx -wx -rwx")
    ),
    "icacls takeown": Program(MODE),
    "curl": Program(into=_set("-o --output --output-dir")),
    "wget": Program(into=_set("-O --output-document -P --directory-prefix")),
    "unzip": Program(READS, into=_set("-d")),
    "zip 7z": Program(READS, values=_set("-x --exclude")),
    "sort": Program(READS, into=_set("-o --output")),
    "cat tac nl less more head tail bat batcat strings xxd hexdump hd od base64 base32 uniq cut"
    " paste fold column diff gzip type gc get-content": Program(READS),
    "grep egrep fgrep zgrep rg ag ack": Program(
        READS,
        lead=1,
        leads=_set("-e --regexp -f --file"),
        values=_set(
            "-e --regexp -f --file -g --glob --include --exclude --exclude-dir"
        ),
    ),
    "select-string sls": Program(
        READS, lead=1, leads=_set("-pattern"), values=_set("-pattern")
    ),
    "sed gsed": Program(
        READS,
        lead=1,
        leads=_set("-e --expression -f --file"),
        values=_set("-e --expression -f --file"),
        edits=r"-[nErsuz]*i.*|--in-place(?:=.*)?",
    ),
    "awk gawk mawk nawk": Program(
        READS,
        lead=1,
        leads=_set("-f --file"),
        values=_set("-f --file -v --assign -F --field-separator"),
    ),
    "jq yq": Program(
        READS,
        lead=1,
        leads=_set("-f --from-file"),
        values=_set("-f --from-file"),
        edits=r"-i|--inplace|--in-place",
    ),
}
PROGRAMS: Dict[str, Program] = {
    name: row for names, row in _ROWS.items() for name in names.split()
}


class Unknown(Exception):
    """Значение слова станет известно только при запуске."""


class Shell:
    """Пути одной команды: переменные с известным значением и каталоги после `cd`."""

    def __init__(self, command: str, cwd: str) -> None:
        self.command = command
        self.cwd = cwd

    def _sets(self, name: str) -> bool:
        """Меняет ли переменную сама команда: `NAME=…`, `read NAME`, `for NAME in …`."""
        return bool(re.search(rf"(?<![\w$])(?<!\$\{{){name}\b", self.command))

    def _expand(self, word: str, folder: Optional[str]) -> str:
        def value(match: "re.Match[str]") -> str:
            name = match.group(1) or match.group(2)
            if name == "PWD" and folder is not None:
                return folder
            if name not in os.environ or self._sets(name):
                raise Unknown
            return os.environ[name]

        text = REFERENCE.sub(value, word)
        if "$" in text or "`" in text or not text:
            raise Unknown
        return os.path.expanduser(text)

    def path(self, word: str, folder: Optional[str]) -> str:
        """Абсолютный путь слова команды, которая работает в каталоге `folder`."""
        text = self._expand(word, folder)
        if WINDOWS:
            text = DRIVE.sub(r"\1:", text)
        if os.path.isabs(text) or (WINDOWS and text[:1] in ("/", "\\")):
            return text
        if folder is None:
            raise Unknown
        return os.path.join(folder, text)

    def folder(self, moves: Optional[Tuple[str, ...]]) -> Optional[str]:
        """Каталог команды после переходов `moves`; None — неизвестен."""
        if moves is None or "-" in moves:
            return None
        found = self.cwd
        try:
            for word in moves:
                found = self.path(word, found)
        except Unknown:
            return None
        return found

    def effect(
        self, kind: str, word: str, folder: Optional[str], by: str, to: str = ""
    ) -> Iterator[Effect]:
        """Действие со словом команды, если его путь известен."""
        try:
            path = self.path(word, folder)
        except Unknown:
            empty = kind == DELETES and EMPTY_ROOT.fullmatch(word)
            if (
                empty
                and empty.group(1) not in os.environ
                and not self._sets(empty.group(1))
            ):
                yield Effect(DELETES, os.path.abspath(os.sep), by, True)
            return
        parent, name = os.path.split(path)
        inside = name in EVERYTHING
        yield Effect(kind, parent if inside else path, by, inside, to)

    def target(self, word: str, source: str, folder: Optional[str]) -> str:
        """Куда `cp` и `mv` кладут `source`: в каталоге `word` имя остаётся прежним."""
        if ELSEWHERE.match(word):
            return word
        try:
            path = self.path(word, folder)
        except Unknown:
            return ""
        folds = path.endswith(("/", os.sep)) or os.path.isdir(path)
        path = path.rstrip("/\\") or path
        return os.path.join(path, os.path.basename(source)) if folds else path

    # --- команда ---

    def simple(self, found: Simple, before: List[str]) -> Iterator[Effect]:
        """Что делает с файлами простая команда; `before` — предыдущая в том же конвейере."""
        folder = self.folder(found.place.moves)
        by = program(found.argv[0]) if found.argv else ""
        for operator, target in found.redirects:
            if operator.endswith("<"):
                yield from self.effect(READS, target, folder, by)
            elif ">" in operator and not (
                operator.endswith("&") and DESCRIPTOR.fullmatch(target)
            ):
                kind = ADDS if operator.endswith(">>") else WRITES
                yield from self.effect(kind, target, folder, "")
        argv = found.argv
        if by == "xargs" and before and program(before[0]) == "find":
            # `find … | xargs rm` делает то же, что `find … -exec rm {}`.
            argv = [*before, "-exec", *argv, "{}"]
        if argv:
            yield from self.run(argv, folder)

    def run(self, argv: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """Что делает программа и программы, которые она запускает."""
        name, args = program(argv[0]), argv[1:]
        if name in WRAPPERS:
            for index, word in enumerate(args):
                if program(word) in PROGRAMS or program(word) in SPECIAL:
                    yield from self.run(args[index:], folder)
                    return
        elif name in SPECIAL:
            yield from SPECIAL[name](self, args, folder)
        elif name in PROGRAMS:
            yield from self.table(name, PROGRAMS[name], args, folder)

    def table(
        self, name: str, row: Program, args: List[str], folder: Optional[str]
    ) -> Iterator[Effect]:
        """Операнды программы, которую описывает строка `row`."""
        operands: List[str] = []
        into: List[str] = []
        led = False
        words = iter(args)
        for word in words:
            option, _, value = word.partition("=")
            names = {word, word.lower(), *([option] if word[:2] == "--" else [])}
            if word == "--":
                operands += words
            elif word in (";", "+"):
                break  # the end of `find -exec`
            elif names & row.into:
                into.append(value or next(words, ""))
            elif len(word) > 1 and word.startswith("-"):
                led = led or bool(names & row.leads)
                if not value and names & row.values:
                    next(words, None)
            elif word and not (WINDOWS and SWITCH.fullmatch(word)):
                operands.append(word)
        operands = operands if led else operands[row.lead :]
        kind = row.each
        if any(re.fullmatch(row.edits, word) for word in args):
            kind = WRITES
        elif any(re.fullmatch(row.adds, word) for word in args):
            kind = ADDS
        if row.last and not into and operands[1 if kind else 0 :]:
            into = [operands.pop()]
        into = [word for word in into if word not in ("", "-")]
        for word in operands if kind else ():
            if word not in ("-", "{}") and not ELSEWHERE.match(word):
                to = self.target(into[0], word, folder) if into else ""
                yield from self.effect(kind, word, folder, name, to)
        for word in into:
            if far := ELSEWHERE.match(word):
                if not LOCAL.match(word):
                    # `scp x host:/srv`: файл появится на сервере.
                    yield Effect(WRITES, word[far.end() :] or "~", name, server=True)
                continue
            for source in operands or [""]:
                if target := self.target(word, source, folder):
                    yield Effect(WRITES, target, name)

    def find(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """`find <каталоги> <условия> -delete` и `-exec <программа> {}`."""
        starts = list(takewhile(lambda word: word[:1] not in ("-", "(", "!"), args))
        tests = args[len(starts) :]
        chosen = ""
        for index, word in enumerate(tests):
            if FIND_FILTERS.fullmatch(word) and tests[index - 1] not in ("!", "-not"):
                # Имя из условия показывает, какие файлы затронуты: `-name .env`.
                named = word in ("-name", "-iname") and "".join(tests[index + 1 :][:1])
                chosen = chosen or named or "<файлы>"
        for start in starts or ["."]:
            # Без условия затронут весь каталог.
            found = os.path.join(start, chosen) if chosen else start
            done = [self.effect(DELETES, found, folder, "find")] * ("-delete" in tests)
            for index, word in enumerate(tests):
                if word in FIND_RUNS and tests[index + 1 :]:
                    argv = [part.replace("{}", found) for part in tests[index + 1 :]]
                    done.append(self.run(argv, folder))
            for effect in chain.from_iterable(done):
                yield effect._replace(deep=bool(chosen))

    def grep(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """`grep -r` без файлов читает текущий каталог."""
        found = list(self.table("grep", PROGRAMS["grep"], args, folder))
        if not found and any(RECURSIVE.fullmatch(word) for word in args):
            found = list(self.effect(READS, ".", folder, "grep"))
        yield from found

    def dd(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        for kind, option in ((READS, "if="), (WRITES, "of=")):
            for word in args:
                if word.startswith(option):
                    yield from self.effect(kind, word[len(option) :], folder, "dd")

    def tar(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """Упаковка читает операнды и пишет архив, распаковка пишет в каталог из `-C`."""
        flags = args[:1] + [w for w in args[1:] if re.fullmatch(r"-[A-Za-z]+", w)]
        letters = "".join(flags)
        unpacks = "x" in letters or "--extract" in args
        packs = not unpacks and "t" not in letters and "--list" not in args
        archive = next(
            (
                following
                for word, following in zip(args, args[1:])
                if word == "--file" or (word in flags and word.endswith("f"))
            ),
            "",
        )
        row = Program(
            READS if packs else "",
            values=_set("--exclude -T -X"),
            into=_set("-C --directory"),
        )
        operands = [word for word in args[1:] if word != archive]
        for effect in self.table("tar", row, operands, folder):
            if packs == (effect.kind == READS):
                yield effect._replace(to=archive if packs else "")
        if packs and archive not in ("", "-"):
            yield from self.effect(WRITES, archive, folder, "tar")

    def perl(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """Однострочник `perl -ne`, `ruby -pi -e` читает или меняет файлы; скрипт — нет."""
        codes = [word for word in args if re.fullmatch(r"-\w*[eE]", word)]
        if codes:
            row = Program(READS, values=frozenset(codes), edits=r"-\w*i.*")
            yield from self.table("perl", row, args, folder)


SPECIAL: Dict[str, Callable[[Shell, List[str], Optional[str]], Iterator[Effect]]] = {
    "find": Shell.find,
    "grep": Shell.grep,
    "dd": Shell.dd,
    "tar": Shell.tar,
    "perl": Shell.perl,
    "ruby": Shell.perl,
}


def steps(command: str, cwd: str) -> List[Step]:
    """Простые команды и то, что каждая делает с файлами; `cwd` — каталог всей команды."""
    found: List[Step] = []
    before = Simple([], [], -1, Place())
    for simple in runs(command).simple:
        machine = simple.place.machine
        shell = Shell(command, os.path.expanduser("~") if machine else cwd)
        piped = before.argv if before.pipeline == simple.pipeline else []
        effects = shell.simple(simple, piped) if machine != "container" else ()
        if machine:
            effects = (effect._replace(server=True) for effect in effects)
        found.append(Step(simple, tuple(effects)))
        before = simple
    return found


def _of_patch(event: Event) -> Iterator[Effect]:
    for op in apply_patch_payload.operations(event.payload):
        if op.kind == "delete" or op.move_to is not None:
            yield Effect(DELETES, op.path, event.tool, to=op.move_to or "")
        if op.kind != "delete":
            yield Effect(WRITES, op.move_to or op.path, event.tool)


def of(event: Event) -> List[Effect]:
    """Что действие делает с файлами; патч, который не разобрать, — `PatchError`."""
    cwd = event.text("cwd")
    if event.profile == SHELL:
        found = steps(event.field("command"), cwd)
        return [effect for step in found for effect in step.effects]
    if event.tool == "apply_patch":
        return list(_of_patch(event))
    kind = {MODIFY: WRITES, READ: READS}.get(event.profile)
    fields = event.payload.get("tool_input")
    if kind is None or not isinstance(fields, dict):
        return []
    named = [fields.get(key) for key in ("file_path", "notebook_path")]
    listed = fields.get("file_paths")
    named += listed if isinstance(listed, list) else []
    return [
        Effect(kind, os.path.join(cwd, os.path.expanduser(name)), event.tool)
        for name in named
        if isinstance(name, str) and name
    ]


def real(effect: Effect) -> str:
    """Настоящий путь файла; удаляют саму ссылку, а не то, на что она указывает."""
    if effect.kind == DELETES and not effect.inside:
        parent, name = os.path.split(effect.path.rstrip("/\\") or effect.path)
        if name not in ("", ".", ".."):
            return os.path.join(os.path.realpath(parent), name)
    return os.path.realpath(effect.path)
