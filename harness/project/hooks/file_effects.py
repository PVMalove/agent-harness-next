#!/usr/bin/env python3
"""Что действие делает с файлами: читает, пишет, удаляет или меняет права.

Инструмент ИИ называет файл сам, а команда оболочки — программой, операндами и перенаправлениями.
Модуль сводит и то и другое к списку `Effect` с абсолютными путями, поэтому правила о файлах вне
проекта, секретах и настройках ИИ команду не разбирают. Программы описывает таблица `PROGRAMS`: новая
программа — новая строка.

Путь, который оболочка вычислит при запуске (`$(…)`, переменная без известного значения), и операнды
из stdin неизвестны, поэтому в список не попадают; исключение — `find … | xargs rm`, `echo … | xargs`
и `Get-ChildItem … | Remove-Item`. Файлов контейнера (`docker exec … rm`) на этой машине нет.

`find`, `dir/*` и `.claude/hook*` называют не файл, а целый набор: затронут ли из него нужный файл,
отвечает `touches`.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
    Dict,
    FrozenSet,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload
    from harness.project.hooks.adapters.base import MODIFY, READ, SHELL, Event
    from harness.project.hooks.command_options import Args, options
    from harness.project.hooks.find_files import PRINTS, RUNS, SAVES, Search
    from harness.project.hooks.shell_parser import (
        CONTAINER,
        SAYS,
        SHELLS,
        Simple,
        calls,
        parse,
        program,
    )
    from harness.project.hooks.shell_paths import WINDOWS, Paths, Unknown
else:
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    from adapters.base import MODIFY, READ, SHELL
    from command_options import Args, options
    from find_files import PRINTS, RUNS, SAVES, Search
    from shell_parser import CONTAINER, SAYS, SHELLS, Simple, calls, parse, program
    from shell_paths import WINDOWS, Paths, Unknown

READS = "read"
WRITES = "write"
# Прежнее содержимое остаётся: `>>`, `tee -a`.
ADDS = "add"
DELETES = "delete"
MODE = "mode"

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
DESCRIPTOR = re.compile(r"\d+-?|-")
EVERYTHING = frozenset({"*", ".*", "**", "*.*"})
GLOB = re.compile(r"[*?\[]")
# Место файла, который выбрал find: в аргументах программы на нём стоит `{}`.
CHOSEN = "\ue010"
# Печатают список файлов каталога: PowerShell передаёт его дальше по конвейеру.
LISTS = frozenset({"dir", "get-childitem", "gci", "ls"})
EACH = frozenset({"%", "foreach-object"})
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
    # Какие файлы внутри `path` выбрал find; None — затронут сам `path`.
    selects: Optional[Callable[[str], bool]] = None

    @property
    def several(self) -> bool:
        """Названы ли файлы условием или шаблоном, а не путём."""
        return self.selects is not None or bool(GLOB.search(self.path))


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


_CURL = (
    "-A -b -c -C -d -D -e -E -F -H -K -m -P -Q -r -t -T -u -w -x -X -y -Y -z --data --data-binary"
    " --data-raw --form --header --cookie --cookie-jar --user --user-agent --referer --request --proxy"
    " --max-time --connect-timeout --retry --url --cacert --cert --key --config --write-out"
    " --upload-file --data-urlencode --json --resolve --range --dump-header"
)
_WGET = (
    "-a -A -e -B -D -G -i -I -l -Q -R -t -T -U -w -X --header --user --password --tries --timeout"
    " --user-agent --post-data --post-file --method --body-data --body-file --input-file --level"
)
_GREP = (
    "-A -B -C -D -d -e -f -g -m --after-context --before-context --color --context --exclude"
    " --exclude-dir --exclude-from --file --glob --include --label --max-count --regexp"
)
_ROWS: Dict[str, Program] = {
    "rm unlink shred srm rimraf rmdir rd del erase ri remove-item": Program(
        DELETES, values=options("-exclude -filter -include")
    ),
    "mv move mi move-item ren rename-item rni": Program(
        DELETES,
        WRITES,
        values=options("-S --suffix"),
        into=options("-t --target-directory -destination -newname"),
    ),
    "cp copy cpi copy-item install xcopy robocopy": Program(
        READS,
        WRITES,
        values=options(
            "-S --suffix -g -m -o --group --mode --owner -exclude -filter -include"
        ),
        into=options("-t --target-directory -destination"),
    ),
    "rsync": Program(
        READS,
        WRITES,
        values=options(
            "-B -e -f -M -T --rsh --exclude --exclude-from --include --files-from --filter --chmod"
            " --chown --log-file --port --bwlimit --max-size --min-size --backup-dir --suffix"
        ),
    ),
    "scp": Program(READS, WRITES, values=options("-c -D -F -i -J -l -o -P -S -X")),
    "ln mklink": Program("", WRITES, into=options("-t --target-directory")),
    "new-item ni": Program(WRITES, values=options("-itemtype -name -value -target")),
    "truncate": Program(WRITES, values=options("-r -s --reference --size")),
    "tee sponge clc clear-content set-content out-file": Program(
        WRITES, values=options("-value"), adds="(?i:-a|--append|-append)"
    ),
    "add-content ac": Program(ADDS, values=options("-value")),
    "chmod chown chgrp": Program(
        MODE, lead=1, leads=options("--reference -r -w -x -X -s -t")
    ),
    "icacls takeown": Program(MODE),
    "curl": Program(values=options(_CURL), into=options("-o --output --output-dir")),
    "wget": Program(
        values=options(_WGET),
        into=options("-O --output-document -P --directory-prefix -o --output-file"),
    ),
    "unzip": Program(READS, values=options("-P -x"), into=options("-d")),
    "zip 7z": Program(READS, values=options("-x --exclude")),
    "sort": Program(
        READS,
        values=options("-k -S -t -T --key --field-separator --buffer-size --parallel"),
        into=options("-o --output"),
    ),
    "head tail": Program(READS, values=options("-c -n -s --bytes --lines --pid")),
    "cut": Program(
        READS,
        values=options(
            "-b -c -d -f --bytes --characters --delimiter --fields --output-delimiter"
        ),
    ),
    "bat batcat": Program(
        READS,
        values=options("-l -r -m --language --line-range --style --theme --paging"),
    ),
    "xxd hexdump hd od": Program(
        READS, values=options("-A -c -e -g -j -l -n -N -o -s -t -w?")
    ),
    "cat tac nl less more strings base64 base32 uniq paste fold column diff gzip type gc"
    " get-content": Program(READS, values=options("-totalcount -tail -encoding")),
    "grep egrep fgrep zgrep ag ack": Program(
        READS,
        lead=1,
        leads=options("-e --regexp -f --file"),
        values=options(_GREP),
    ),
    "rg": Program(
        READS,
        lead=1,
        leads=options("-e --regexp -f --file --files"),
        values=options(
            f"{_GREP} -E -j -M -r -t -T --replace --type --type-not --iglob"
        ),
    ),
    "select-string sls": Program(
        READS, lead=1, leads=options("-pattern"), values=options("-pattern")
    ),
    "sed gsed": Program(
        READS,
        lead=1,
        leads=options("-e --expression -f --file"),
        values=options("-e --expression -f --file -l -i?"),
        edits=r"-[nErsuz]*i.*|--in-place(?:=.*)?",
    ),
    "awk gawk mawk nawk": Program(
        READS,
        lead=1,
        leads=options("-f --file"),
        values=options("-f --file -v --assign -F --field-separator"),
    ),
    "jq yq": Program(
        READS,
        lead=1,
        leads=options("-f --from-file"),
        values=options("-f --from-file --indent"),
        edits=r"-i|--inplace|--in-place",
    ),
}
PROGRAMS: Dict[str, Program] = {
    name: row for names, row in _ROWS.items() for name in names.split()
}


class Shell:
    """Что команды одного текста делают с файлами."""

    def __init__(self, command: str, cwd: str) -> None:
        self.paths = Paths(command, cwd)
        # Получает ли программа данные из конвейера.
        self.fed = False

    def effect(
        self, kind: str, word: str, folder: Optional[str], by: str, to: str = ""
    ) -> Iterator[Effect]:
        """Действие со словом команды, если его путь известен."""
        try:
            path = self.paths.path(word, folder)
        except Unknown:
            empty = kind == DELETES and EMPTY_ROOT.fullmatch(word)
            if (
                empty
                and empty.group(1) not in os.environ
                and not self.paths.sets(empty.group(1))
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
            path = self.paths.path(word, folder)
        except Unknown:
            return ""
        folds = path.endswith(("/", os.sep)) or os.path.isdir(path)
        path = path.rstrip("/\\") or path
        return os.path.join(path, os.path.basename(source)) if folds else path

    # --- команда ---

    def simple(self, found: Simple, before: List[List[str]]) -> Iterator[Effect]:
        """Что делает с файлами простая команда; `before` — предыдущая в том же конвейере."""
        folder = self.paths.folder(found.place.moves)
        by = program(found.argv[0]) if found.argv else ""
        self.fed = bool(before)
        for operator, target in found.redirects:
            if operator.endswith("<"):
                yield from self.effect(READS, target, folder, by)
            elif ">" in operator and not (
                operator.endswith("&") and DESCRIPTOR.fullmatch(target)
            ):
                kind = ADDS if operator.endswith(">>") else WRITES
                yield from self.effect(kind, target, folder, "")
        for argv in _fed(found.argv, before):
            yield from self.run(argv, folder)

    def run(self, argv: Sequence[str], folder: Optional[str]) -> Iterator[Effect]:
        """Что делает программа и программы, которые она запускает."""
        for call in calls(argv):
            if call.machine == CONTAINER:
                return
            if call.name in SPECIAL:
                yield from SPECIAL[call.name](self, call.args, folder)
            elif call.name in PROGRAMS:
                yield from self.table(call.name, PROGRAMS[call.name], call.args, folder)
            if call.name in PROGRAMS or call.name == "find":
                return  # `find` запускает свои программы сам

    def table(
        self, name: str, row: Program, words: Sequence[str], folder: Optional[str]
    ) -> Iterator[Effect]:
        """Операнды программы, которую описывает строка `row`."""
        args = Args(words, row.values | row.into)
        operands = [
            word
            for word in args.operands
            if word and not (WINDOWS and SWITCH.fullmatch(word))
        ]
        if not row.leads & {option for option, _ in args.options}:
            operands = operands[row.lead :]
        kind = row.each
        if any(re.fullmatch(row.edits, word) for word in words):
            kind = WRITES
        elif any(re.fullmatch(row.adds, word) for word in words):
            kind = ADDS
        into = args.given(*row.into)
        if row.last and not into and operands[1 if kind else 0 :]:
            into = [operands.pop()]
        into = [word for word in into if word not in ("", "-")]
        # Без `-r` команда `rm *` удаляет только файлы, а каталоги внутри остаются.
        flat = name == "rm" and not any(map(RECURSIVE.fullmatch, words))
        for word in operands if kind else ():
            if word != "-" and not ELSEWHERE.match(word):
                to = self.target(into[0], word, folder) if into else ""
                for effect in self.effect(kind, word, folder, name, to):
                    if flat and effect.inside:
                        path = os.path.join(effect.path, "*")
                        effect = effect._replace(path=path, inside=False)
                    yield effect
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
        """`find <каталоги> <условия> -delete`, `-exec <программа> {}`, `-fprint <файл>`."""
        search = Search(args)
        for action in search.actions:
            if action[0] in SAVES:
                yield from self.effect(WRITES, action[1], folder, "find")
            if action[0] not in RUNS and action[0] != "-delete":
                continue
            for start in search.starts:
                try:
                    base = self.paths.path(start, folder)
                except Unknown:
                    continue
                marked = os.path.join(base, CHOSEN)
                found = [Effect(DELETES, marked, "find")]
                if action[0] in RUNS:
                    argv = [word.replace("{}", marked) for word in action[1:]]
                    found = list(self.run(argv, folder))
                    if any(call.name in SHELLS for call in calls(argv)):
                        # `-exec sh -c 'rm "$1"' _ {}`
                        for inner in parse(shlex.join(argv)).simple[1:]:
                            found += self.simple(inner, [])
                for effect in found:
                    if effect.path == marked:
                        whole = action[0] in RUNS and effect.kind in (DELETES, MODE)
                        selects = _selection(search, action, start, base, whole)
                        yield effect._replace(path=base, selects=selects)
                    else:
                        yield effect._replace(path=effect.path.replace(CHOSEN, "файл"))

    def grep(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """`grep -r` без файлов читает текущий каталог."""
        found = list(self.table("grep", PROGRAMS["grep"], args, folder))
        if not found and any(RECURSIVE.fullmatch(word) for word in args):
            found = list(self.effect(READS, ".", folder, "grep"))
        yield from found

    def rg(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """`rg` без файлов читает текущий каталог, если ему ничего не передал конвейер."""
        found = list(self.table("rg", PROGRAMS["rg"], args, folder))
        if not found and not self.fed:
            found = list(self.effect(READS, ".", folder, "rg"))
        yield from found

    def dd(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        for kind, option in ((READS, "if="), (WRITES, "of=")):
            for word in args:
                if word.startswith(option):
                    yield from self.effect(kind, word[len(option) :], folder, "dd")

    def new_item(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """`New-Item` создаёт файл; каталог ничего не перезаписывает."""
        kinds = Args(args, PROGRAMS["new-item"].values).given("-itemtype")
        if "directory" not in map(str.lower, kinds):
            yield from self.table("new-item", PROGRAMS["new-item"], args, folder)

    def tar(self, words: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """Упаковка читает операнды и пишет архив, распаковка пишет в каталог из `-C`."""
        args = Args(_dashed(words), TAR_VALUES)
        given = {name for name, _ in args.options}
        archive = "".join(args.given("-f", "--file")[-1:])
        folders = args.given("-C", "--directory")
        if given & {"-x", "--extract", "--get"}:
            for word in folders:
                yield from self.effect(WRITES, word, folder, "tar")
        elif not given & {"-t", "--list"}:
            try:
                inner = self.paths.path(folders[-1], folder) if folders else folder
            except Unknown:
                inner = None
            for word in args.operands:
                yield from self.effect(READS, word, inner, "tar", archive)
            if archive not in ("", "-"):
                yield from self.effect(WRITES, archive, folder, "tar")

    def perl(self, args: List[str], folder: Optional[str]) -> Iterator[Effect]:
        """Однострочник `perl -ne`, `ruby -pi -e` читает или меняет файлы; скрипт — нет."""
        row = Program(READS, values=options("-e -E -I -i?"), edits=r"-\w*i.*")
        if {"-e", "-E"} & {name for name, _ in Args(args, row.values).options}:
            yield from self.table("perl", row, args, folder)


TAR_VALUES = options(
    "-b -C -f -g -I -K -N -T -V -X --directory --exclude --exclude-from --file --files-from"
    " --transform --use-compress-program"
)


def _dashed(words: List[str]) -> List[str]:
    """`tar xzfC a.tar dir` в записи с опциями: `-x -z -f a.tar -C dir`."""
    if not words or words[0].startswith("-"):
        return words
    rest = iter(words[1:])
    found: List[str] = []
    for letter in words[0]:
        found.append(f"-{letter}")
        if f"-{letter}" in TAR_VALUES:
            found += [next(rest, "")]
    return [*found, *rest]


def _listing(argv: Sequence[str]) -> List[str]:
    """Файлы, которые перечислит `Get-ChildItem`; [] — это другая команда."""
    if not argv or program(argv[0]) not in LISTS:
        return []
    args = Args(argv[1:], options("-exclude -filter -include -depth"))
    name = "".join(args.given("-filter", "-include")[:1]) or "*"
    return [
        word if GLOB.search(word) else f"{word.rstrip('/')}/{name}"
        for word in args.operands or ["."]
    ]


def _fed(argv: List[str], before: List[List[str]]) -> Iterator[List[str]]:
    """Команда вместе со словами, которые ей передаст конвейер: `find … | xargs rm`."""
    launched = list(calls(argv)) if argv else []
    xargs = next((c for c in launched if c.name == "xargs"), None)
    if launched and "-" in launched[-1].name:
        listed = [word for other in before for word in _listing(other)]
        yield [*argv, *listed]
    elif launched and xargs is None:
        listed = [word for other in before for word in _listing(other)]
        # Псевдонимы PowerShell: `gci … | ri`.
        yield [*argv, *listed] if launched[-1].name in ALIASES else argv
    elif xargs is not None and launched[-1] is not xargs:
        given = Args(xargs.args, options("-I -i? --replace -L -n -P -s -d -a -E"))
        mark = "".join(given.given("-I")) or "{}"
        inner = argv[launched[launched.index(xargs) + 1].start :]
        named = any(mark in word for word in inner) and given.has("--replace", "-I")
        template = inner if named else [*inner, mark]
        for other in before:
            yield from _xargs(other, template, mark)
        if not before:
            yield inner


# Псевдонимы команд PowerShell, которые удаляют или переносят файлы из конвейера.
ALIASES = frozenset({"ri", "mi", "clc", "rni"})


def _xargs(before: List[str], template: List[str], mark: str) -> Iterator[List[str]]:
    """Команда `xargs` со словами, которые напечатала команда `before`."""
    name = program(before[0])
    if name in SAYS:
        for word in " ".join(before[1:]).split():
            yield [part.replace(mark, word) for part in template]
    elif name == "find":
        search = Search(before[1:])
        runs = ["-exec", *(part.replace(mark, "{}") for part in template), ";"]
        tests = [word for word in search.tests if word not in PRINTS]
        if len(tests) == len(search.tests):
            tests = ["(", *tests, ")", *runs] if tests else runs
        else:
            tests = []
            for word in search.tests:
                tests += runs if word in PRINTS else [word]
        yield ["find", *search.starts, *tests]


SPECIAL: Dict[str, Callable[[Shell, List[str], Optional[str]], Iterator[Effect]]] = {
    "find": Shell.find,
    "grep": Shell.grep,
    "rg": Shell.rg,
    "new-item": Shell.new_item,
    "ni": Shell.new_item,
    "dd": Shell.dd,
    "tar": Shell.tar,
    "perl": Shell.perl,
    "ruby": Shell.perl,
}


def _selection(
    search: Search, action: Tuple[str, ...], start: str, base: str, whole: bool
) -> Callable[[str], bool]:
    """Дойдёт ли действие find до файла; с `whole` — и до каталога над ним (`-exec rm -rf`)."""
    root = os.path.realpath(base)

    def selects(path: str) -> bool:
        relative = os.path.relpath(path, root).replace(os.sep, "/")
        if relative == ".." or relative.startswith("../"):
            return False
        steps = [] if relative == "." else relative.split("/")
        sizes = range(len(steps), -1 if whole else len(steps) - 1, -1)
        return any(
            search.reaches(
                action,
                start,
                "/".join(steps[:size]) or ".",
                os.path.join(root, *steps[:size]),
            )
            for size in sizes
        )

    return selects


def _loops(found: Simple, before: List[List[str]], fed: Dict[str, List[str]]) -> Simple:
    """Подставить файлы, которые перебирает цикл PowerShell: `gci x | % { ri $_ }`."""
    argv = found.argv
    if argv and program(argv[0]) in EACH:
        fed["_"] = [word for other in before for word in _listing(other)]
    elif argv[1:2] == ["in"] and argv[0].startswith("$"):
        fed[argv[0][1:]] = _listing(argv[2:])
    if not fed or not argv:
        return found
    words: List[str] = []
    for word in argv:
        named = re.fullmatch(r"\$\{?(\w+)\}?(?:\.\w+)?", word)
        words += (fed.get(named.group(1)) if named else None) or [word]
    return replace(found, argv=words)


def reads(found: Simple) -> List[str]:
    """Переменные, в которые команда `read` кладёт строку ввода."""
    if not found.argv or program(found.argv[0]) != "read":
        return []
    return Args(found.argv[1:], options("-d -i -n -N -p -t -u")).operands


def _each(
    found: Simple,
    readers: Dict[Tuple[int, int], List[str]],
    stages: Dict[Tuple[int, int], List[List[str]]],
) -> Iterator[List[str]]:
    """Команда цикла с файлами, которые он читает: `find … | while read f; do rm "$f"; done`."""
    for pipeline, stage in found.within:
        names = "|".join(map(re.escape, readers.get((pipeline, stage), [])))
        if not names:
            continue
        line = re.compile(rf"\$(?:(?:{names})\b|\{{(?:{names})\}})")
        template = [line.sub("{}", word) for word in found.argv]
        if template != found.argv:
            for other in stages.get((pipeline, stage - 1), []):
                yield from _xargs(other, template, "{}")


def steps(command: str, cwd: str) -> List[Step]:
    """Простые команды и то, что каждая делает с файлами; `cwd` — каталог всей команды."""
    commands = parse(command).simple
    stages: Dict[Tuple[int, int], List[List[str]]] = {}
    for simple in commands:
        if simple.argv:
            stages.setdefault((simple.pipeline, simple.stage), []).append(simple.argv)
    found: List[Step] = []
    fed: Dict[str, List[str]] = {}
    readers: Dict[Tuple[int, int], List[str]] = {}
    for simple in commands:
        machine = simple.place.machine
        before = stages.get((simple.pipeline, simple.stage - 1), [])
        effects: Tuple[Effect, ...] = ()
        if machine != CONTAINER:
            shell = Shell(command, os.path.expanduser("~") if machine else cwd)
            made = list(shell.simple(_loops(simple, before, fed), before))
            for place in simple.within:
                readers.setdefault(place, []).extend(reads(simple))
            for argv in _each(simple, readers, stages):
                made += shell.run(argv, shell.paths.folder(simple.place.moves))
            effects = tuple(made)
        if machine:
            effects = tuple(effect._replace(server=True) for effect in effects)
        found.append(Step(simple, effects))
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


def _same(part: str, pattern: str) -> bool:
    """Подходит ли имя под шаблон оболочки: `*` не совпадает с точкой в начале имени."""
    part, pattern = os.path.normcase(part), os.path.normcase(pattern)
    if part == pattern:
        return True
    hidden = part.startswith(".") and not pattern.startswith(".")
    return bool(GLOB.search(pattern)) and not hidden and fnmatchcase(part, pattern)


def touches(effect: Effect, file: Path) -> bool:
    """Затронет ли действие этот файл: по точному пути, вместе с каталогом, по шаблону или условию."""
    if effect.selects is not None:
        return effect.selects(str(file))
    parts = Path(real(effect)).parts
    own = file.parts
    if effect.inside and len(parts) == len(own):
        return False
    return len(parts) <= len(own) and all(map(_same, own, parts))
