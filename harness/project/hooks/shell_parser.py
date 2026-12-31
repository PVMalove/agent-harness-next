#!/usr/bin/env python3
"""Какие команды выполнит строка Bash: общий разбор всех правил hooks.

Слова читает `shell_lexer.py`, а этот модуль идёт по ним в том порядке, в котором их выполнит bash:
подставляет переменные с известным значением, следит за каталогом после `cd` и разбирает текст,
который команда передаёт другой оболочке (`bash -c`, `eval`, `ssh host …`, heredoc, `echo … | sh`).
Какую программу запускает обёртка (`sudo`, `timeout`, `uv run`, `docker exec`), решает тоже он:
таблица `WRAPPERS` одна на все правила.

Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import islice, product
from typing import (
    TYPE_CHECKING,
    Dict,
    FrozenSet,
    Iterable,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks.shell_lexer import (
        MODULE_COMPLETE as _LEXER_COMPLETE,
        SEPARATORS,
        Data,
        Loop,
        Mark,
        Redirect,
        Run,
        Token,
        Word,
        read,
    )
else:
    from shell_lexer import (  # sibling in the installed hooks directory (sys.path[0])
        MODULE_COMPLETE as _LEXER_COMPLETE,
        SEPARATORS,
        Data,
        Loop,
        Mark,
        Redirect,
        Run,
        Token,
        Word,
        read,
    )

assert _LEXER_COMPLETE

SHELLS = frozenset({"bash", "dash", "ksh", "sh", "zsh"})
POWERSHELLS = frozenset({"powershell", "pwsh"})
# Эти команды выполняют текст, который получают словами или из конвейера: `'…' | iex`.
PIPE_EVALUATORS = frozenset({"iex", "invoke-expression"})
# Выполняют команды со stdin: `echo 'make' | at now`.
SCHEDULERS = frozenset({"at", "batch"})
# Их аргументы — текст, который они печатают или ищут, а не программа.
PRINTERS = frozenset(
    "apropos cat diff echo egrep fgrep grep head jq ls man printf rg sed tail type wc whereis which"
    " select-string write-host write-output".split()
)
# Эти программы других не запускают: слово `git` у них — имя или текст.
LEAVES = frozenset(
    "add-content apt apt-get brew cp curl gh git glab ln mkdir mv pgrep pip pip3 pkill rm set-content"
    " touch wget".split()
)
INSTALLS = re.compile(
    r"(?:bun|cargo|conda|gem|go|mamba|npm|pdm|pipx|pnpm|poetry|uv|yarn)"
    r" (?:add|create|i|info|install|pip|remove|rm|show|uninstall|update|upgrade|view)"
)
# Одни печатают свои слова, а другие — то, что получили на stdin.
SAYS = frozenset({"echo", "printf", "write-host", "write-output"})
PASSES = frozenset({"cat", "envsubst", "tee"})
DIR_COMMANDS = frozenset(
    {"cd", "chdir", "pushd", "push-location", "set-location", "sl"}
)
DIR_RETURNS = frozenset({"popd", "pop-location"})
DECLARES = frozenset({"declare", "export", "local", "readonly", "typeset"})
# После них значение переменной неизвестно.
FORGETS = frozenset({"getopts", "mapfile", "read", "readarray", "unset"})
# Программы, которые запускают других внутри контейнера.
CONTAINERS = frozenset(
    {"docker", "docker-compose", "kubectl", "nerdctl", "oc", "podman"}
)
# Где работает команда: здесь, в контейнере или на сервере. Файлы там не наши.
CONTAINER = "container"
SERVER = "server"
# Программу они читают из stdin или файла, как и оболочка.
INTERPRETER = re.compile(r"(?:python|pypy|node|ruby|perl|php|lua)[\d.]*|deno|bun|pwsh")
# С такой опцией программа у интерпретатора уже есть или не нужна.
HAS_PROGRAM = re.compile(r"-\w*[cemEprhV]\w*|--(?:eval|print|help|version)(?:=.*)?")
CODE_OPTION = re.compile(r"-\w*[ceE]|--eval|--print")
# Куда идёт вывод команды, если его не печатают: в слово, оболочке или другому интерпретатору.
WORD = "word"
CODE = "code"
PROGRAM = "program"
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=.*", re.S)
STDIN = frozenset({"-", "/dev/stdin", "/dev/fd/0"})
# Эти переменные меняют поиск программ и файлов, а не только текст слова.
SHELL_STATE = re.compile(r"PATH|HOME|IFS|CDPATH|ENV|BASH_ENV|PWD|OLDPWD|GIT_\w*")
# Глобальные опции `git`, у которых значение — следующее слово (`git --help`).
GIT_VALUE_OPTIONS = frozenset(
    "-C -c --attr-source --config-env --git-dir --namespace --super-prefix --work-tree".split()
)
MAX_DEPTH = 8
# Сколько значений переменных проверять у одной команды: `for d in a b c`.
MAX_CHOICES = 32
MAX_COMMANDS = 4000
# Временная замена скобок в кавычках: такие `{a,b}` оболочка не раскрывает.
_HIDDEN = str.maketrans("{,}", "\ue000\ue001\ue002")
_SHOWN = str.maketrans("\ue000\ue001\ue002", "{,}")
BRACES = re.compile(r"\{([^{}\s]*,[^{}\s]*)\}")
SUBSTITUTION = re.compile(r"\$\([^()]*\)|`[^`]*`")


@dataclass(frozen=True)
class Place:
    """Где выполняется команда и куда идёт её вывод."""

    # Аргументы каждого `cd` до неё; None — каталог неизвестен.
    moves: Optional[Tuple[str, ...]] = ()
    # "" — эта машина, иначе CONTAINER или SERVER.
    machine: str = ""
    # "" — вывод печатается; WORD, CODE и PROGRAM — его получит другая команда.
    output: str = ""


@dataclass(frozen=True)
class Simple:
    """Простая команда и её окружение. Без программы argv пуст: `> file`, `A=1`."""

    argv: List[str]
    # (знак с номером дескриптора, цель): `>`, `2>>`, `<`, `>&`.
    redirects: List[Tuple[str, str]]
    # Конвейер и номер команды в нём; у варианта из цикла `for` номер тот же.
    pipeline: int
    place: Place
    stage: int = 0
    # Внешние конвейеры, командой которых стала скобка или цикл с этой командой: `(a; b) | c`.
    within: Tuple[Tuple[int, int], ...] = ()
    # Присваивания перед программой, а без программы — присваивания самой оболочки.
    assigned: Tuple[str, ...] = ()
    # Тексты heredoc и `<<<`, которые команда получит на stdin.
    stdin: Tuple[str, ...] = ()


class Parsed(NamedTuple):
    """Простые команды, которые выполнит bash, и что помешало прочитать остальное."""

    simple: List[Simple]
    unread: str = ""

    @property
    def commands(self) -> List[List[str]]:
        """argv каждой команды; перенаправление без программы (`> file`) сюда не входит."""
        return [found.argv for found in self.simple if found.argv]


class Call(NamedTuple):
    """Программа, которую запускает команда сама или через обёртку."""

    name: str
    args: List[str]
    machine: str
    # Индекс программы в argv команды.
    start: int


# --- какие программы запускает команда ---


class Wrapper(NamedTuple):
    """Обёртка: опции, у которых значение — следующее слово, и число своих слов до программы."""

    values: FrozenSet[str]
    own: int = 0


def _wrappers(rows: Dict[str, str], own: int = 0) -> Dict[str, Wrapper]:
    return {
        name: Wrapper(frozenset(options.split()), own)
        for names, options in rows.items()
        for name in names.split()
    }


# Новая обёртка — новая строка: её увидят все правила.
WRAPPERS: Dict[str, Wrapper] = {
    **_wrappers(
        {
            "builtin busybox command dbus-run-session nohup pkexec setsid winpty": "",
            "exec": "-a",
            "caffeinate": "-t -w",
            "env": "-u --unset -C --chdir -S --split-string",
            "sudo doas gsudo runas": "-u --user -g --group -h --host -p --prompt -C -D --chdir -R"
            " --chroot -r --role -t --type -T --command-timeout -U --other-user",
            "nice": "-n --adjustment",
            "ionice": "-c --class -n --classdata",
            "stdbuf": "-i --input -o --output -e --error",
            "time": "-f --format -o --output",
            "strace ltrace": "-o -e -p -s -E -P -u",
            "xvfb-run": "-e --error-file -f --auth-file -n --server-num -p -s --server-args -w",
            "cross-env dotenv": "-e -c -f -p",
            "xargs": "-I -L -n -P -s -d -a -E --arg-file --delimiter --max-args --max-chars"
            " --max-lines --max-procs --replace --process-slot-var",
            "parallel": "-j --jobs -a --arg-file -S --sshlogin -C --colsep -d --delimiter -N -n"
            " --delay --joblog --results --timeout --retries --tmpdir --workdir --wd -I",
            "npx pnpx bunx uvx": "-p --package -c --call --from --with -w --python --index",
            "systemd-run": "-p --property -u --unit --uid --gid -E --setenv --description --slice"
            " -M --machine --working-directory --on-active --on-boot --on-calendar --on-startup"
            " --timer-property --nice -H --host",
            "watch": "-n --interval",
            "screen": "-S -c -e -h -p -s -t -T",
            "xterm konsole alacritty kitty foot": "-T -title -geometry --title --workdir",
            "unshare nsenter": "-t --target -S -G",
        }
    ),
    **_wrappers(
        {
            "timeout": "-s --signal -k --kill-after",
            "flock": "-w --timeout --wait -E --conflict-exit-code",
            "chroot": "--userspec --groups",
            "faketime": "-f",
        },
        own=1,
    ),
}
BUILDERS = frozenset({"gmake", "just", "make", "rake", "task"})
SHOWN_ONLY = frozenset({"--dry", "--dry-run", "--just-print", "--recon", "-n"})
# Подкоманда, после которой идёт программа: `uv run`, `npm exec`.
RUNNERS = re.compile(
    r"(?:conda|hatch|mamba|micromamba|pdm|pipenv|pipx|pixi|poetry|rye|uv) run"
    r"|(?:bun|npm|pnpm|yarn) (?:dlx|exec|x)|(?:aws-vault|bundle|chamber|direnv|mise) (?:exec|x)"
    r"|(?:doppler|infisical|op) run"
)
RUNNER = Wrapper(
    frozenset(
        "-p -n -e --env --env-file --extra --from --group --index --name --only-group --package"
        " --prefix --project --python --directory --with --with-editable --with-requirements -w"
        " --workspace --config --spec".split()
    )
)
# Имя профиля или каталог, которые стоят у них перед программой.
RUNNER_OWN = {"aws-vault": 1, "chamber": 1, "direnv": 1}
CONTAINER_RUN = Wrapper(
    frozenset(
        "-a -c -e -h -l -m -n -p -u -v -w --add-host --cap-add --cap-drop --cidfile --container"
        " --cpus --context --device --dns --entrypoint --env --env-file --expose --file --gpus"
        " --group-add --health-cmd --hostname --image --index --ip --kubeconfig --label --link"
        " --log-driver --log-opt --memory --mount --name --namespace --network --network-alias"
        " --pid --pids-limit --platform --profile --project-directory --project-name --publish"
        " --pull --restart --runtime --security-opt --shm-size --stop-signal --tmpfs --ulimit"
        " --user --volume --volumes-from --workdir -f".split()
    ),
    1,
)
SSH_VALUES = frozenset(
    "-B -b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W -w".split()
)
# Их слово с пробелами — строка для оболочки: `xterm -e 'make test'`, `npx -c 'make test'`.
TEXT_WRAPPERS = frozenset(
    "alacritty bunx foot kitty konsole npx pnpx screen uvx xterm".split()
)
TMUX = re.compile(
    r"new(?:-session|-window|w)?|split(?:-window|w)|respawn(?:-pane|-window|p|w)|display-popup"
    r"|popup|run(?:-shell)?|if(?:-shell)?|send(?:-keys)?|pipe(?:-pane|p)"
)
TMUX_VALUES = Wrapper(frozenset("-c -e -F -h -l -n -s -t -w -x -y -L -S -f".split()))
VERSION = re.compile(r"(?<=.)@[^@/]*$")


def program(word: str) -> str:
    """Имя программы из слова команды: без каталога и расширения Windows, в нижнем регистре —
    Windows и macOS запускают `GIT` так же, как `git`."""
    name = re.split(r"[\\/]", word)[-1].lower()
    return name[:-4] if name.endswith((".exe", ".cmd", ".bat")) else name


def _after_options(args: Sequence[str], wrapper: Wrapper, start: int = 0) -> List[int]:
    """С каких слов начинается программа обёртки.

    Значение незнакомой длинной опции не отличить от программы (`--flag prog`, `--opt value prog`),
    поэтому тогда подходят оба слова."""
    found: List[int] = []
    index, own = start, wrapper.own
    while index < len(args):
        word = args[index]
        if word == "--":
            return [*found, index + 1 + own] if index + 1 + own < len(args) else found
        if word.startswith("-") and len(word) > 1:
            if word in wrapper.values:
                index += 1
            elif word.startswith("--") and "=" not in word and not own:
                following = "".join(args[index + 1 : index + 2])
                if following and not following.startswith("-"):
                    found.append(index + 1)
                    if known(program(following)):
                        return found
                    index += 1
        elif ASSIGNMENT.fullmatch(word):
            pass
        elif own:
            own -= 1
        else:
            return [*found, index]
        index += 1
    return found


def known(name: str) -> bool:
    """Точно ли это имя программы, а не значение опции."""
    return (
        name in PRINTERS
        or name in SHELLS
        or name in WRAPPERS
        or name in ("git", "rm", "node", "python", "python3", "make")
    )


def _started(name: str, args: List[str]) -> Tuple[List[int], bool]:
    """Индексы программ, которые запустит `name`, и работают ли они в контейнере."""
    if name == "find":
        return [
            i + 1 for i, word in enumerate(args) if word in ("-exec", "-execdir", "-ok")
        ], False
    if name in CONTAINERS:
        at = next((i for i, w in enumerate(args) if w in ("exec", "run")), len(args))
        return _after_options(args, CONTAINER_RUN, at + 1), True
    lead = " ".join([name, *args[:1]])
    if RUNNERS.fullmatch(lead):
        if "--" in args:
            return [args.index("--") + 1], False
        wrapper = RUNNER._replace(own=RUNNER_OWN.get(name, 0))
        return _after_options(args, wrapper, 1), False
    if name == "tmux":
        at = next((i for i, w in enumerate(args) if TMUX.fullmatch(w)), len(args))
        return _after_options(args, TMUX_VALUES, at + 1), False
    if name == "command" and any(re.fullmatch(r"-\w*[vV]", w) for w in args[:1]):
        return [], False  # `command -v prog` только ищет программу
    return (
        _after_options(args, WRAPPERS[name]) if name in WRAPPERS else [],
        False,
    )


def calls(argv: Sequence[str], machine: str = "", start: int = 0) -> Iterator[Call]:
    """Программа команды и программы, которые запускают её аргументы."""
    if start >= len(argv) or start < 0:
        return
    name, args = VERSION.sub("", program(argv[start])), list(argv[start + 1 :])
    starts, inside = _started(name, args)
    starts = [index for index in starts if index < len(args)]
    # Опции после программы — уже не опции обёртки.
    own = args[: starts[0] + 1] if starts and name in WRAPPERS else args
    yield Call(name, own, machine, start)
    for index in starts:
        there = CONTAINER if inside else machine
        yield from calls(argv, there, start + 1 + index)


def only_shows(name: str, args: Iterable[str]) -> bool:
    """Печатает ли сборщик команды, не выполняя их: `make -n deploy`."""
    return name in BUILDERS and not SHOWN_ONLY.isdisjoint(args)


def positions(argv: Sequence[str]) -> range:
    """Индексы argv, с которых может стартовать программа.

    Незнакомая обёртка может запустить любой свой аргумент, поэтому годится каждое слово. Аргументы
    программы, которая других не запускает, — данные."""
    for call in calls(argv):
        if (
            call.name in PRINTERS
            or call.name in LEAVES
            or INSTALLS.match(" ".join([call.name, *call.args[:1]]))
            or (call.name == "command" and call.args[:1] in (["-v"], ["-V"]))
            or call.args[:2] == ["-m", "pip"]
        ):
            return range(call.start + 1)
    return range(len(argv))


def git_action(words: Sequence[str]) -> int:
    """Индекс подкоманды в аргументах `git` после глобальных опций; `len(words)` — её нет."""
    index = 0
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in GIT_VALUE_OPTIONS else 1
    return min(index, len(words))


def solid(word: str) -> str:
    """Слово, в котором подстановка заменена одной буквой: её значение неизвестно, а остальное
    известно (`…/pulls/$(gh pr view)/merge`)."""
    before = ""
    while before != word:
        before, word = word, SUBSTITUTION.sub("X", word)
    return word


# --- какой текст выполнит команда ---


def _script(call: Call) -> Tuple[List[str], str]:
    """Текст, который программа выполнит как команды оболочки, и машина, где он выполнится."""
    name, args, machine = call.name, call.args, call.machine
    if name in SHELLS or name in ("su", "runuser", "script", "flock"):
        for index, word in enumerate(args):
            letters = "" if word.startswith("--") else word[1:]
            if word.startswith("--command="):
                return [word.partition("=")[2]], machine
            if word == "--command" or (word[:1] == "-" and "c" in letters):
                return args[index + 1 : index + 2], machine
            if name in SHELLS and word[:1] not in ("-", "+"):
                break  # файл скрипта, дальше его аргументы
    elif name in ("eval", "trap"):
        words = args[1:] if args[:1] == ["--"] else args
        return [" ".join(words) if name == "eval" else "".join(words[:1])], machine
    elif name in PIPE_EVALUATORS:
        return [" ".join(word for word in args if not word.startswith("-"))], machine
    elif name == "cmd":
        at = next((i for i, w in enumerate(args) if w.lower() in ("/c", "/k")), None)
        return [] if at is None else [" ".join(args[at + 1 :])], machine
    elif name in POWERSHELLS:
        at = next(
            (i for i, w in enumerate(args) if re.fullmatch(r"(?i)-c(?:ommand)?", w)),
            None,
        )
        return [] if at is None else [" ".join(args[at + 1 :])], machine
    elif name == "git":
        return [_git_script(args[git_action(args) :])], machine
    elif name == "ssh":
        host = _after_options(args, Wrapper(SSH_VALUES))
        rest = args[host[-1] + 1 :] if host else []
        return [" ".join(rest)], SERVER
    elif name == "watch":
        starts = _after_options(args, WRAPPERS[name])
        return [" ".join(args[index:]) for index in starts[-1:]], machine
    elif name in TEXT_WRAPPERS or (name == "tmux" and any(map(TMUX.fullmatch, args))):
        return [word for word in args if re.search(r"\s", word.strip())], machine
    return [], machine


def _git_script(words: List[str]) -> str:
    """Команды, которые выполнит сам git: `submodule foreach …`, `bisect run …`, `rebase -x …`."""
    if words[:2] in (["submodule", "foreach"], ["bisect", "run"]):
        rest = words[2:]
        while rest[:1] and rest[0].startswith("-"):
            rest = rest[1:]
        return " ".join(rest)
    if words[:1] == ["rebase"]:
        following = zip(words, words[1:])
        texts = [text for word, text in following if word in ("-x", "--exec")]
        texts += [w.partition("=")[2] for w in words if w.startswith("--exec=")]
        return "\n".join(texts)
    return ""


def _evaluates(argv: List[str], machine: str) -> Iterator[Tuple[str, str]]:
    """Тексты, которые команда выполнит как скрипты, и машины, где это случится."""
    seen = set()
    for call in calls(argv, machine):
        seen.add(call.start)
        texts, where = _script(call)
        yield from ((text, where) for text in texts if text)
        if call.name in PRINTERS:
            return
    for index in range(1, len(argv)):
        # За незнакомой обёрткой оболочку выдаёт её `-c`.
        if index not in seen and program(argv[index]) in SHELLS:
            texts, where = _script(
                Call(program(argv[index]), argv[index + 1 :], machine, index)
            )
            yield from ((text, where) for text in texts if text)


def _reads_script(argv: List[str], machine: str = "") -> Optional[str]:
    """Машина, где команда выполнит скрипт со stdin: `bash`, `sudo sh -s`, `ssh host`; None — нет."""
    found = list(calls(argv, machine))
    if not found:
        return None
    call = found[-1]
    operands = [word for word in call.args if word[:1] not in ("-", "+") or word == "-"]
    if call.name in SHELLS:
        if _script(call)[0] or any(re.fullmatch(r"-\w*n\w*", w) for w in call.args):
            return None  # `bash -n` только проверяет синтаксис
        stdin = not operands or operands[0] in STDIN or "-s" in call.args
        return call.machine if stdin else None
    if call.name in PIPE_EVALUATORS:
        return call.machine if not operands else None
    if call.name in (".", "source"):
        return call.machine if operands and operands[0] in STDIN else None
    if call.name in SCHEDULERS or (
        call.name in ("su", "runuser") and not _script(call)[0]
    ):
        return call.machine
    if call.name == "ssh":
        text = _script(call)[0][0]
        if not text:
            return SERVER
        inner = parse(text).simple
        return SERVER if any(_reads_script(s.argv) is not None for s in inner) else None
    return None


def reads_code(argv: List[str]) -> bool:
    """Выполнит ли программа то, что получит из stdin: `sudo bash -s`, `python3 -`."""
    if _reads_script(argv) is not None:
        return True
    last = list(calls(argv))[-1:]
    if not last or not INTERPRETER.fullmatch(last[0].name):
        return False
    for word in last[0].args:
        if word == "-":
            return True
        if not word.startswith("-") or HAS_PROGRAM.fullmatch(word):
            return False
    return True


# --- выполнение ---


@lru_cache(maxsize=32)
def parse(command: str) -> Parsed:
    """Простые команды текста Bash в порядке выполнения; исключения наружу не выходят.

    Об одной команде спрашивает каждое правило, поэтому разбор запоминается: менять его нельзя."""
    tokens, unread = read(command)
    found: List[Simple] = []
    _Walk(found, Place(), {}, 0).run(tokens)
    return Parsed(found, unread)


# Значения переменной: оболочка выберет одно из них. Пустой список — значение неизвестно.
Values = Dict[str, List[str]]


class _Group:
    """Открытая скобка, условие или цикл."""

    def __init__(self, sign: str, walk: "_Walk") -> None:
        self.sign = sign
        self.place = walk.place
        self.values = dict(walk.values)
        self.before = (walk.pipeline, walk.stage, walk.begin, walk.link, walk.listed)
        # Каталоги, в которых закончились ветви условия.
        self.ends: List[Optional[Tuple[str, ...]]] = []


class _Walk:
    """Проход по командам одного текста: каталог, переменные и конвейер."""

    count = 0

    def __init__(
        self,
        out: List[Simple],
        place: Place,
        values: Values,
        depth: int,
        within: Tuple[Tuple[int, int], ...] = (),
    ) -> None:
        self.out = out
        self.place = place
        self.values = values
        self.depth = depth
        self.outer = within
        self.groups: List[_Group] = []
        self.words: List[Word] = []
        self.redirects: List[Redirect] = []
        self.link = ""
        self.listed = place
        self._start_pipeline()

    def _start_pipeline(self) -> None:
        _Walk.count += 1
        self.pipeline, self.stage, self.begin = _Walk.count, 0, len(self.out)

    def run(self, tokens: Iterable[Token]) -> None:
        if self.depth > MAX_DEPTH:
            return
        for token in tokens:
            if isinstance(token, Word):
                self.words.append(token)
            elif isinstance(token, Redirect):
                self.redirects.append(token)
            elif isinstance(token, Data):
                for word in token.words:
                    self._substitute(word, WORD)
            elif isinstance(token, Loop):
                self._open("for")
                if token.name:
                    self._loop(token)
            else:
                self._mark(token.sign)
        self._mark("\n")
        while self.groups:
            self._close()

    def _mark(self, sign: str) -> None:
        if sign in ("if", "while", "until", "case", "{", "("):
            self._open(sign)
        elif sign in ("fi", "done", "esac", "}", ")"):
            self._mark("\n")
            self._close()
        elif sign in ("else", "elif", ";;"):
            if self.groups:
                self.groups[-1].ends.append(self.place.moves)
                self.place = replace(self.place, moves=self.groups[-1].place.moves)
        elif sign in SEPARATORS or sign == "\n":
            piped = sign in ("|", "|&")
            self._command(piped)
            if piped:
                self.stage += 1
                return
            self._finish()
            self._start_pipeline()
            if sign == "&":
                self.place = self.listed  # фоновая команда каталог оболочки не меняет
            self.link = sign if sign in ("&&", "||") else ""
            if not self.link:
                self.listed = self.place

    def _open(self, sign: str) -> None:
        self.groups.append(_Group(sign, self))
        self.link, self.listed = "", self.place
        self._start_pipeline()

    def _close(self) -> None:
        if not self.groups:
            return
        group = self.groups.pop()
        self.pipeline, self.stage, self.begin, self.link, self.listed = group.before
        if group.sign == "(":
            self.place, self.values = group.place, group.values
        elif group.ends:
            ends = {*group.ends[group.sign == "case" :], self.place.moves}
            moves = self.place.moves if len(ends) == 1 else None
            self.place = replace(self.place, moves=moves)

    def _within(self) -> Tuple[Tuple[int, int], ...]:
        return (*self.outer, *(group.before[:2] for group in self.groups))

    # --- переменные ---

    def _loop(self, loop: Loop) -> None:
        values = []
        if loop.items is None:  # `for f; do` перебирает параметры скрипта
            values += self.values.get("@", [])
        for word in loop.items or ():
            self._substitute(word, WORD)
            for choice in self._choices([word]):
                values += self._fields(word, choice)
        self.values[loop.name] = [value for value in values if "$(" not in value]

    def _choices(self, words: Iterable[Word]) -> Iterator[Dict[str, str]]:
        """Сочетания значений переменных, которые встретились в словах."""
        names = {part.name for word in words for part in word.parts if part.name}
        several = {name: self.values[name] for name in names if self.values.get(name)}
        kept = {n: v for n, v in several.items() if not n.endswith(("[@]", "@"))}
        for values in islice(product(*kept.values()), MAX_CHOICES):
            yield dict(zip(kept, values))

    def _fields(self, word: Word, choice: Dict[str, str]) -> List[str]:
        """Слова, на которые bash раскроет слово команды: переменные, `{a,b}`, массив."""
        fields, some = [""], False
        for part in word.parts:
            text = part.text
            if part.name.endswith(("[@]", "@")) and self.values.get(part.name):
                items = [item.translate(_HIDDEN) for item in self.values[part.name]]
                fields[-1] += items[0]
                fields += items[1:]
                some = True
                continue
            if part.dynamic and part.name in choice:
                text = choice[part.name]
                if not part.quoted:
                    pieces = re.split(r"[ \t\n]+", text)
                    fields[-1] += pieces[0]
                    fields += pieces[1:]
                    some = some or bool(text.strip())
                    continue
            # Неизвестное значение остаётся записью: `$NAME`, `$(…)`.
            fields[-1] += (
                text.translate(_HIDDEN) if part.quoted or part.dynamic else text
            )
            some = True
        if not some:
            return []
        if len(fields) > 1:
            fields = [field for field in fields if field]
        return [text.translate(_SHOWN) for field in fields for text in _braces(field)]

    def _assign(self, word: Word) -> str:
        """Запомнить присваивание и вернуть его текст."""
        name, _, _ = word.raw.partition("=")
        plus, name = name.endswith("+"), name.rstrip("+")
        if word.items is not None:
            items: List[str] = []
            for item in word.items:
                self._substitute(item, WORD)
                for choice in islice(self._choices([item]), 1):
                    items += self._fields(item, choice)
            old = self.values.get(f"{name}[@]", []) if plus else []
            self.values[f"{name}[@]"] = old + items
            return word.raw + "()"
        self._substitute(word, WORD)
        texts = []
        for choice in self._choices([word]):
            quoted = word._replace(
                parts=tuple(p._replace(quoted=True) for p in word.parts)
            )
            texts.append("".join(self._fields(quoted, choice)))
        values = [text.partition("=")[2] for text in texts]
        if SHELL_STATE.fullmatch(name):
            return texts[0]
        old = self.values.get(name, [])
        if plus:
            values = [a + b for a in old for b in values]
        elif self.link or any(g.sign in ("if", "case") for g in self.groups):
            values = [*old, *values]  # присваивание выполнится не всегда
        self.values[name] = list(dict.fromkeys(values))[:MAX_CHOICES]
        return texts[0]

    # --- команда ---

    def _command(self, piped: bool) -> None:
        """Добавить простую команду, её подстановки и то, что она выполнит сама."""
        words, redirects = self.words, self.redirects
        self.words, self.redirects = [], []
        if not (words or redirects) or len(self.out) > MAX_COMMANDS:
            return
        start = 0
        while start < len(words) and _is_assignment(words[start]):
            start += 1
        rest = words[start:]
        if rest:
            kept = dict(self.values)
            assigned = tuple(self._assign(word) for word in words[:start])
            self.values = kept  # действует только на саму команду
        else:
            assigned = tuple(map(self._assign, words))
        targets = [r.target for r in redirects if r.body is None]
        first = next(self._choices([*rest, *targets]), {})
        before: List[str] = []
        for word in rest:
            self._substitute(word, self._output(before), before)
            before += self._fields(word, first)
        for redirect in redirects:
            self._substitute(redirect.target, WORD)
            self._nested(redirect.runs, WORD)
        name = program(before[0]) if before else ""
        for choice in self._choices([*rest, *targets]):
            argv = [text for word in rest for text in self._fields(word, choice)]
            files, stdin = [], []
            for redirect in redirects:
                text = " ".join(self._fields(redirect.target, choice))
                if redirect.sign.endswith("<<<"):
                    stdin.append(text)
                elif redirect.body is not None:
                    stdin.append(redirect.body)
                else:
                    files.append((redirect.sign, text))
            found = Simple(
                argv,
                files,
                self.pipeline,
                self.place,
                self.stage,
                self._within(),
                assigned,
                tuple(stdin),
            )
            self.out.append(found)
            self._execute(found)
        if name in DECLARES:
            for word in rest[1:]:
                if _is_assignment(word):
                    self._assign(word)
        elif name in FORGETS:
            self.values.update(dict.fromkeys(before[1:], []))
        if not piped and not self.stage:
            self._move(before)

    def _move(self, argv: List[str]) -> None:
        """Каталог оболочки после команды `argv`."""
        while argv and program(argv[0]) in ("builtin", "command"):
            argv = argv[1:]
        name, moves = program(argv[0]) if argv else "", self.place.moves
        if name in DIR_RETURNS:
            moves = None
        elif name in DIR_COMMANDS and moves is not None:
            named = [word for word in argv[1:] if word == "-" or word[:1] != "-"]
            # `a || cd b`: перейдёт ли оболочка, неизвестно.
            moves = None if self.link == "||" else (*moves, named[0] if named else "~")
        self.place = replace(self.place, moves=moves)

    def _output(self, before: List[str]) -> str:
        """Куда идёт вывод подстановки, которая стоит в команде после слов `before`."""
        if not before:
            return CODE
        last = list(calls(before))[-1]
        if last.name == "eval" or last.name in PIPE_EVALUATORS:
            return CODE
        if not CODE_OPTION.fullmatch(before[-1]):
            return WORD
        if last.name in SHELLS or last.name in POWERSHELLS:
            return CODE
        return PROGRAM if INTERPRETER.fullmatch(last.name) else WORD

    def _substitute(
        self, word: Word, output: str, before: Optional[List[str]] = None
    ) -> None:
        """Команды подстановок слова; `output` — куда идёт их вывод."""
        for part in word.parts:
            for run in part.runs:
                where = output
                if run.opener == "(" and before:
                    names = {program(item) for item in before}
                    code = PIPE_EVALUATORS & names or "scriptblock" in min(names)
                    where = CODE if code else self.place.output
                elif run.opener == "<(" and before:
                    shell = _reads_script(before) is not None
                    code = shell or before[-1] in (".", "source")
                    where = CODE if code else PROGRAM if reads_code(before) else WORD
                elif run.opener == ">(":
                    where = self.place.output
                self._nested((run,), where)

    def _nested(self, runs: Iterable[Run], output: str) -> None:
        for run in runs:
            place = replace(self.place, output=output)
            _Walk(self.out, place, dict(self.values), self.depth + 1).run(run.tokens)

    def _text(
        self, text: str, place: Place, given: Optional[Sequence[str]] = None
    ) -> None:
        """Выполнить текст как скрипт с параметрами `given`: `$0`, `$1`…"""
        values = dict(self.values)
        if given:
            values.update({str(number): [word] for number, word in enumerate(given)})
            values["@"] = list(given[1:])
        walk = _Walk(
            self.out,
            place,
            values,
            self.depth + 1,
            (*self._within(), (self.pipeline, self.stage)),
        )
        walk.run(read(text)[0])

    def _execute(self, found: Simple) -> None:
        """Скрипты в аргументах команды: `bash -c '…'`, `ssh host …`."""
        for text, machine in _evaluates(found.argv, found.place.machine):
            given = (
                found.argv[found.argv.index(text) + 1 :] if text in found.argv else ()
            )
            self._text(text, replace(found.place, machine=machine), given)

    def _finish(self) -> None:
        """Скрипты, которые команда конвейера читает из stdin или печатает для оболочки."""
        told: List[Tuple[int, str]] = []
        for found in self.out[self.begin :]:
            own = found.pipeline == self.pipeline
            stage = found.stage if own else dict(found.within).get(self.pipeline, 0)
            # Свой stdin команда внутренней скобки уже получила.
            texts = [text for number, text in told if number < stage]
            texts += found.stdin if own else ()
            machine = _reads_script(found.argv, found.place.machine) if texts else None
            if machine is not None:
                for text in texts:
                    self._text(text, replace(found.place, machine=machine))
            told += [(stage, text) for text in _says(found)]
            if own and self.place.output == CODE:
                for text in _says(found):
                    self._text(text, replace(self.place, output=""))


def _is_assignment(word: Word) -> bool:
    return word.items is not None or bool(ASSIGNMENT.fullmatch(word.raw))


def _says(found: Simple) -> List[str]:
    """Что команда напечатает, если это известно из неё самой."""
    name = program(found.argv[0]) if found.argv else ""
    if name in PASSES:
        return list(found.stdin)
    if name == "printf":
        return found.argv[1:]
    return [" ".join(found.argv[1:])] if name in SAYS else []


def _braces(text: str) -> List[str]:
    """Раскрыть `{a,b}`: `rm {a,b}/x` получает два файла."""
    ready: List[str] = []
    waiting = [text]
    while waiting and len(ready) < MAX_CHOICES:
        item = waiting.pop(0)
        match = BRACES.search(item)
        if match is None:
            ready.append(item)
            continue
        head, tail = item[: match.start()], item[match.end() :]
        waiting = [head + part + tail for part in match.group(1).split(",")] + waiting
    return ready + waiting


# --- простая цепочка ---

RESERVED = frozenset({"[[", "]]", "case", "esac", "function", "in", "select", "time"})


def strict_steps(command: str) -> Optional[List[Tuple[str, List[str]]]]:
    """(разделители перед командой, argv) цепочки, в которой всё известно до запуска; None — в ней
    есть переменные, подстановки, присваивания или составные команды."""
    tokens, unread = read(command)
    if unread:
        return None
    steps: List[Tuple[str, List[str]]] = []
    link, argv = "", []  # type: str, List[str]
    for token in [*tokens, Mark("\n")]:
        if isinstance(token, Word):
            text = "".join(part.text for part in token.parts)
            starts = not argv and (_is_assignment(token) or text in RESERVED)
            if starts or any(part.dynamic for part in token.parts):
                return None
            argv.append(text)
        elif isinstance(token, Redirect):
            if token.runs or any(part.dynamic for part in token.target.parts):
                return None
        elif isinstance(token, Mark) and (
            token.sign in SEPARATORS or token.sign == "\n"
        ):
            if argv:
                steps.append((link, argv))
                link, argv = "", []
            link += token.sign
        else:
            return None
    return steps


# Стоит последней строкой: из оборванного файла имя не импортировать, и hook откажет.
MODULE_COMPLETE = True
