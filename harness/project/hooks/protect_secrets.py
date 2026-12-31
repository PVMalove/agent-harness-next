#!/usr/bin/env python3
"""Секреты не попадают к модели и наружу: правило `protect-secrets`.

Правило не запрещает файл по имени, а прослеживает сам секрет: какие строки прочитает команда, что из
них оставят `grep`, `cut` и `sed` и куда уйдёт результат. Поэтому `grep PORT .env`, `source .env` и
`docker run --env-file .env` разрешены, а `cat .env` остановлен. `.env` без ключей и файл, который
лежит в Git, секретами не считаются.

- `secret-access` — секрет увидит модель либо пропадёт файл с ним. Человек может это разрешить.
- `secret-leak` — секрет уйдёт в сеть или в публичный текст. Такое действие человек выполняет сам.
- `secret-in-commit` — секрет попадёт в историю Git. Человек может это разрешить.

Файл, который читает скрипт на Python или Node, правило не видит. Только стандартная библиотека,
Python 3.9+.
"""

from __future__ import annotations

import glob
import importlib
import os
import re
import subprocess
from fnmatch import fnmatchcase
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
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
    from harness.project.hooks import (
        adapters,
        apply_patch_payload,
        direct_commits,
        file_effects,
        public_attribution,
        secret_patterns,
        text_filters,
    )
    from harness.project.hooks.adapters.base import MCP, MODIFY, READ, SHELL, WEB, Event
    from harness.project.hooks.file_effects import (
        ADDS,
        LOCAL,
        MODE,
        READS,
        WRITES,
        Step,
    )
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.secret_patterns import CONFIGS, KEYS, Secret
    from harness.project.hooks.command_options import Args
    from harness.project.hooks.shell_parser import SAYS, calls, program
    from harness.project.hooks.shell_paths import Paths, Unknown
else:
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import apply_patch_payload
    import direct_commits
    import file_effects
    import public_attribution
    import secret_patterns
    import text_filters
    from adapters.base import MCP, MODIFY, READ, SHELL, WEB
    from file_effects import ADDS, LOCAL, MODE, READS, WRITES
    from guard_rules import Finding
    from secret_patterns import CONFIGS, KEYS, Secret
    from command_options import Args
    from shell_parser import SAYS, calls, program
    from shell_paths import Paths, Unknown

ACCESS = "secret-access"
LEAK = "secret-leak"
# Где программы хранят вход пользователя; входы ИИ называют адаптеры.
STORES = (
    ".ssh",
    ".aws",
    ".azure",
    ".gnupg",
    ".kube",
    ".password-store",
    ".docker/config.json",
    ".config/gcloud",
    ".config/gh",
    ".config/glab-cli",
    ".config/op",
    ".config/rclone",
    ".terraform.d",
    ".cargo/credentials.toml",
    ".gem/credentials",
    ".local/share/keyrings",
    "Library/Keychains",
)
READ_LIMIT = 256 * 1024
STORE_FILES = 200
GIT_SECONDS = 5
# Сколько файлов каталога просмотреть в поисках `.env` и где его не бывает.
WALK_LIMIT = 3000
SKIPPED = frozenset(
    {".git", ".tox", ".venv", "__pycache__", "node_modules", "target", "venv"}
)
ANY = Secret("<ключ>", "<ключ>")
PROCESS_ENVIRONMENT = re.compile(r"/proc/[^/]+/environ")
# Команды, которые печатают секрет из хранилища: программа с подкомандами, без опций.
REVEALS = re.compile(
    r"(?:gh|glab) auth token|op read|pass (?:show )?\S+/\S+"
    r"|gcloud auth (?:application-default )?print-|az account get-access-token|heroku auth:token"
    r"|aws configure (?:export-credentials|get \S*(?:secret|token))|git credential fill"
    r"|vault (?:read|kv get)"
)
# Эти печатают его только с опцией.
REVEALS_WITH: Tuple[Tuple[str, FrozenSet[str]], ...] = (
    (r"(?:gh|glab) auth status", frozenset({"-t", "--show-token"})),
    (r"security find-(?:generic|internet)-password", frozenset({"-w"})),
    (
        r"(?:kubectl|oc) get (?:\S+,)?secrets?(?:[/,. ].*)?",
        frozenset({"-o", "--output"}),
    ),
)
# Опции этих программ, после которых стоит значение, а не подкоманда.
VAULT_VALUES = frozenset(
    "-n -l -o -u --account --address --cluster --context --endpoint-url --hostname --kubeconfig"
    " --namespace --output --profile --project --query --region --resource --selector --subscription"
    " --user --vault".split()
)
ONLY_NAMES = frozenset({"name", "wide"})
SEARCH_VALUES = file_effects.PROGRAMS["rg"].values | {"--exclude-dir"}
VARIABLE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)(?::?[-=?][^}]*)?\})")
# Отправляют данные на другую машину. Файлы для `scp` и `rsync` называет сам `Effect.to`.
NETWORK = frozenset(
    "aws az curl curlie ftp gcloud gh glab gsutil http https invoke-restmethod invoke-webrequest irm"
    " iwr mail mailx mutt nc ncat netcat rclone s3cmd sendmail sftp socat ssh telnet wget xh".split()
)
# Их данные — только то, что названо опцией или стоит после `@`.
FORMS = frozenset({"curl", "curlie", "http", "https", "wget", "xh"})
WHOLE_FILES = frozenset({"-T", "--upload-file", "--post-file", "--body-file"})
# Подкоманды `gh` и `glab`, для которых секрет и предназначен.
VAULTS = frozenset({"auth", "secret", "variable"})
# После этих опций стоит то, чем программа представляется, а не данные для отправки.
IDENTITY = frozenset(
    "-E -H -u --cacert --cert --config --cookie --credentials-file --env-file --header --identity"
    " --key --key-file --kubeconfig --netrc-file --oauth2-bearer --password --user".split()
)
SSH_IDENTITY = frozenset({"-F", "-J", "-i", "-o"})

SHOWS = (
    "команда покажет модели секрет: {what}. Он попадёт в переписку и журналы. Имена ключей видны так: "
    "`cut -d= -f1 .env`, а программе передай сам файл: `source .env`, `--env-file .env`."
)
COPIES = (
    "команда копирует секрет под другим именем: {what}. Дай копии имя, по которому секрет виден "
    "(`.env.local`), или обойдись без копии."
)
DESTROYS = (
    "правка удалит секрет: {what}. Git его не вернёт. Допиши строку в конец файла (`>>`) или измени "
    "одну настройку, не трогая ключи."
)
SENDS = (
    "секрет уйдёт из проекта: {what}. Отправить его может только человек. Ключ для запроса бери из "
    'окружения: `curl -H "Authorization: Bearer $TOKEN"`.'
)


class Flow(NamedTuple):
    """Секреты, которые печатает команда, и откуда они."""

    what: str
    secrets: List[Secret]


# --- где лежат секреты ---


@lru_cache(maxsize=1)
def _stores(home: Path) -> Tuple[Path, ...]:
    logins = (path for name in adapters.names() for path in adapters.get(name).logins)
    return tuple(home / name for name in (*STORES, *logins))


def _named(path: Path) -> bool:
    """Видно ли по имени или месту, что в файле держат секреты."""
    if CONFIGS.fullmatch(path.name) or KEYS.fullmatch(path.name):
        return True
    return any(store in (path, *path.parents) for store in _stores(Path.home()))


def _git_says(path: Path, *query: str) -> bool:
    """Ответил ли git о файле «да»."""
    try:
        done = subprocess.run(
            ["git", "-C", str(path.parent), *query, path.name],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _tracked(path: Path) -> bool:
    """Лежит ли файл в Git: тогда он не секрет."""
    return _git_says(path, "ls-files", "--error-unmatch")


def _text_of(path: Path) -> str:
    """Начало файла; недоступный файл пуст."""
    try:
        with open(path, "rb") as handle:
            return handle.read(READ_LIMIT).decode("utf-8", "replace")
    except OSError:
        return ""


def _content(path: Path) -> List[Secret]:
    """Секреты в файле, который назван как хранилище секретов."""
    text = _text_of(path)
    if KEYS.fullmatch(path.name) or "\0" in text:
        found = [ANY] if text.strip() else []
    else:
        found = secret_patterns.find(text)
    return [] if not found or _tracked(path) else found


def _under(folder: str) -> Iterator[Path]:
    """Файлы каталога, которые по имени хранят секреты; большой каталог просматривается не весь."""
    left = WALK_LIMIT
    for place, folders, files in os.walk(folder):
        folders[:] = [name for name in folders if name not in SKIPPED]
        for name in files:
            if CONFIGS.fullmatch(name) or KEYS.fullmatch(name):
                yield Path(place, name)
        left -= len(files) + len(folders)
        if left < 0:
            return


def _secrets_in(files: Iterable[Path]) -> List[Secret]:
    return [found for file in islice(files, STORE_FILES) for found in _content(file)]


def secrets_of(path: str) -> List[Secret]:
    """Секреты файла, хранилища или файлов по шаблону; у остальных файлов их не ищут."""
    place = Path(path)
    if file_effects.GLOB.search(path):
        return _secrets_in(file for file in map(Path, glob.glob(path)) if _named(file))
    if not _named(place):
        return []
    return _secrets_in(place.rglob("*") if place.is_dir() else [place])


def _secrets_at(effect: file_effects.Effect, args: List[str]) -> List[Secret]:
    """Секреты файлов, которые затронуло действие; `args` — слова программы."""
    path = file_effects.real(effect)
    if effect.selects is not None:
        return _secrets_in(f for f in _under(path) if effect.selects(str(f)))
    if effect.by in ("grep", "rg") and os.path.isdir(path):
        searched = _searched(effect.by, args, path)
        files = (file for file in _under(path) if searched(file))
        return _secrets_in(
            file
            for file in files
            if text_filters.finds([effect.by, *args], _text_of(file))
        )
    return secrets_of(os.path.join(path, "*") if effect.inside else path)


def _searched(name: str, words: List[str], folder: str) -> Callable[[Path], bool]:
    """Какие файлы каталога прочитает `grep -r` или `rg` с этими опциями."""
    args = Args(words, SEARCH_VALUES)
    given = [option for option, _ in args.options]
    globs = args.given("-g", "--glob", "--iglob")
    only = args.given("--include") + [g for g in globs if g[:1] != "!"]
    skip = args.given("--exclude", "--exclude-dir")
    skip += [g[1:].strip("/") for g in globs if g[:1] == "!"]
    # `rg` сам пропускает скрытые файлы и то, что названо в `.gitignore`.
    every = given.count("-u") + 2 * ("--unrestricted" in given)
    hidden = name == "grep" or every > 1 or {"--hidden", "-."} & set(given)
    ignored = name == "grep" or every or "--no-ignore" in given

    def reads(file: Path) -> bool:
        parts = file.relative_to(folder).parts
        if only and not any(fnmatchcase(file.name, os.path.basename(g)) for g in only):
            return False
        if any(fnmatchcase(part, pattern) for part in parts for pattern in skip):
            return False
        if not hidden and any(part.startswith(".") for part in parts):
            return False
        return bool(ignored) or not _git_says(file, "check-ignore", "-q")

    return reads


def _variables(names: Optional[Sequence[str]] = None) -> List[Secret]:
    """Секреты в переменных окружения: их наследует каждая команда ИИ."""
    return [
        found
        for name, value in os.environ.items()
        if names is None or name in names
        for found in secret_patterns.find(f"{name}={value}")
    ]


# --- что печатает команда ---


def _pass(secrets: List[Secret], argv: List[str], loses: bool = False) -> List[Secret]:
    """Секреты, которые останутся в выводе программы, если она их прочитает."""
    keep = text_filters.through(argv, loses)
    lines = [(keep(secret.line), secret.value) for secret in secrets]
    return [Secret(line, value) for line, value in lines if line and value in line]


def _read(step: Step) -> Iterator[Flow]:
    """Секреты из файлов, которые команда печатает сама."""
    argv = step.found.argv
    for effect in step.effects:
        if effect.kind != READS or effect.server or effect.to or not argv:
            continue
        start = next((i for i, w in enumerate(argv) if program(w) == effect.by), 0)
        own = argv[start:]
        if own[-1:] in ([";"], ["+"]):
            own = own[:-1]
        if PROCESS_ENVIRONMENT.fullmatch(effect.path):
            secrets = _variables()
        else:
            secrets = _secrets_at(effect, own[1:])
        yield Flow(effect.path, _pass(secrets, own))


def _worded(step: Step, cwd: str) -> List[Flow]:
    """Секреты, которые команда получает словами: `echo "$(cat .env)"`, `cat <(cat .env)`."""
    texts = [w for w in (*step.found.argv, *step.found.stdin) if re.search(r"\(|`", w)]
    folder = Paths("", cwd).folder(step.found.place.moves) or cwd
    found: List[Flow] = []
    for text in texts:
        if not re.search(r"\$\(|`|[<>]\(", text):
            continue
        inner = file_effects.steps(f"true {text}", folder)
        for index, nested in enumerate(inner):
            if not nested.found.place.output:
                continue
            for flow in _flows(nested, folder):
                secrets, last = _along(flow, inner, index)
                into = inner[last].found.redirects
                if not any(re.match("1?>", sign) for sign, _ in into):
                    found.append(Flow(flow.what, secrets))
    return [flow for flow in found if flow.secrets]


def _flows(step: Step, cwd: str) -> Iterator[Flow]:
    """Всё секретное, что напечатает команда."""
    yield from _read(step)
    if not step.found.argv:
        return
    yield from _printed(step.found.argv)
    worded = _worded(step, cwd)
    for flow in worded:
        yield Flow(flow.what, _pass(flow.secrets, step.found.argv))
    if step.found.stdin and text_filters.through(step.found.argv)("x"):
        # `cat <<< "$TOKEN"`; тело heredoc — обычно файл, который команда и создаёт.
        used = " ".join(text for text in step.found.stdin if "\n" not in text)
        yield _of_variables(used)


def _of_variables(text: str) -> Flow:
    used = [short or braced for short, braced in VARIABLE.findall(text)]
    return Flow(f"переменная {', '.join(used)}", _variables(used))


def _printed(argv: List[str]) -> Iterator[Flow]:
    """Секреты, которые команда печатает не из файла: окружение, переменная, хранилище."""
    for call in calls(argv):
        name, args = call.name, call.args
        line = " ".join([name, *args])
        dumps = (
            name == "printenv"
            or (name == "env" and all(word in ("-0", "--null") for word in args))
            or (
                name in ("export", "declare", "typeset")
                and args in ([], ["-p"], ["-x"])
            )
            or (name == "set" and not args)
            or (
                name in ("gci", "get-childitem", "ls", "dir") and "env:" in line.lower()
            )
        )
        if dumps:
            named = args if name == "printenv" and args else None
            yield Flow("переменные окружения", _variables(named))
        elif name in SAYS:
            yield _of_variables(line)
        elif _reveals(name, args):
            yield Flow(f"`{line[:60]}`", [ANY])


def _reveals(name: str, words: List[str]) -> bool:
    """Печатает ли команда секрет из хранилища; её опции могут стоять где угодно."""
    args = Args(words, VAULT_VALUES)
    if args.helps and name != "gh":
        return False
    line = " ".join([name, *args.operands])
    if REVEALS.match(line):
        return True
    return any(
        re.fullmatch(pattern, line)
        and any(
            option in needed and value not in ONLY_NAMES
            for option, value in args.options
        )
        for pattern, needed in REVEALS_WITH
    )


# --- куда уходит секрет ---


def _network(argv: List[str]) -> List[str]:
    """Команда, которая отправляет данные на другую машину, без обёрток; [] — это другая команда."""
    for call in calls(argv):
        if call.name not in NETWORK:
            continue
        sends = argv[call.start :]
        kept = call.name in ("gh", "glab") and VAULTS & set(sends[1:2])
        local = any(LOCAL.fullmatch(item) for item in sends[1:])
        return [] if kept or local else sends
    return []


def _uploaded(sends: List[str], step: Step, cwd: str) -> str:
    """Что секретное сетевая команда отправит сама: файл или ключ в её словах; "" — ничего."""
    paths, name, before = Paths("", cwd), program(sends[0]), ""
    folder = paths.folder(step.found.place.moves)
    identity = IDENTITY | SSH_IDENTITY if name in ("sftp", "ssh") else IDENTITY
    for word in sends[1:]:
        option, before = before, word
        named, _, value = word.partition("=")
        if option in identity or named in identity:
            continue
        if keys := secret_patterns.issued(word):
            logins = secret_patterns.URL_PASSWORD.findall(word)
            if not any(keys[0].value in password for _, password in logins):
                return "ключ в тексте команды"
        file = re.search(r"(?:^(?:-\w)?|=)[@<]([^;]+)", word)
        whole = option in WHOLE_FILES or name not in FORMS
        path = file.group(1) if file else word if whole else ""
        if named in WHOLE_FILES:
            path = value
        try:
            place = paths.path(re.sub(r"^fileb?://", "", path), folder)
        except Unknown:
            continue
        if secrets_of(os.path.realpath(place)):
            return path
    received = [*_received(step), *_worded(step, cwd)]
    return next((flow.what for flow in received if flow.secrets), "")


def _received(step: Step) -> Iterator[Flow]:
    """Файлы, которые команда получает на stdin: `nc host 80 < .env`."""
    for effect in step.effects:
        if effect.kind == READS and not effect.to and not effect.server:
            yield Flow(effect.path, secrets_of(file_effects.real(effect)))


def _along(flow: Flow, steps: List[Step], index: int) -> Tuple[List[Secret], int]:
    """Что от секрета останется к концу конвейера и какая команда напечатает его последней."""
    secrets, last, first = flow.secrets, index, steps[index].found
    for number in range(index + 1, len(steps)):
        found = steps[number].found
        joined = found.pipeline == first.pipeline and found.place == first.place
        if not secrets or not joined or not found.argv:
            break
        secrets, last = _pass(secrets, found.argv), number
    return secrets, last


def _loop(steps: List[Step], pipeline: int, stage: int) -> Tuple[bool, bool]:
    """Есть ли цикл, который читает этот ввод, и печатает ли он прочитанное:
    `while read l; do echo $l; done < .env`."""
    inner = [step.found for step in steps if (pipeline, stage) in step.found.within]
    names = {name for found in inner for name in file_effects.reads(found)}
    prints = any(
        names & {short or braced for short, braced in VARIABLE.findall(" ".join(argv))}
        for argv in (found.argv for found in inner if found.argv)
        if program(argv[0]) in SAYS
    )
    return bool(inner), prints


def _follow(flow: Flow, steps: List[Step], index: int) -> Optional[Finding]:
    """Куда уйдёт секрет, который печатает команда `index`: в сеть, в файл, на экран."""
    first = steps[index].found
    for number in range(index + 1, len(steps)):
        found = steps[number].found
        if found.pipeline == first.pipeline and found.place == first.place:
            sent, _ = _along(flow, steps[:number], index)
            if sent and _network(found.argv):
                return Finding(SENDS.format(what=flow.what), LEAK)
    secrets, last = _along(flow, steps, index)
    # Вывод подстановки получает другая команда: его проверяет она сама.
    if not secrets or steps[last].found.place.output:
        return None
    found = steps[last].found
    into = [target for sign, target in found.redirects if re.match("1?>", sign)]
    if into:
        hidden = all(t == os.devnull or _named(Path(t)) for t in into)
        return None if hidden else Finding(COPIES.format(what=flow.what), ACCESS)
    reads, prints = _loop(steps, found.pipeline, found.stage + 1)
    if reads and not prints:
        return None
    return Finding(SHOWS.format(what=flow.what), ACCESS)


def _changed(effect: file_effects.Effect, argv: List[str]) -> Optional[Finding]:
    """Копия секрета под другим именем, отправка файла с ним или его потеря."""
    if effect.server or effect.kind in (ADDS, MODE):
        return None
    away = bool(file_effects.ELSEWHERE.match(effect.to))
    if effect.kind == READS and not effect.to:
        return None
    if effect.to and not away and _named(Path(effect.to)):
        return None
    secrets = _secrets_at(effect, [])
    if effect.kind == WRITES and effect.by in ("jq", "perl", "sed"):
        # Правка на месте: пропадают только ключи, которых не останется в строках.
        start = next((i for i, w in enumerate(argv) if program(w) == effect.by), 0)
        kept = (
            _pass(secrets, argv[start:], loses=True) if effect.by == "sed" else secrets
        )
        secrets = [] if len(kept) == len(secrets) else secrets
    if not secrets:
        return None
    message = SENDS if away else COPIES if effect.to else DESTROYS
    return Finding(message.format(what=effect.path), LEAK if away else ACCESS)


def _committed(command: str, cwd: str) -> Optional[Finding]:
    """Секрет, который попадёт в коммит.

    Git-hook остановит такой коммит и сам, но спросить о нём человека может только hook ИИ."""
    if "commit" not in command:
        return None
    commits = importlib.import_module("commit_secrets")
    for call in direct_commits.calls(command, Path(cwd)):
        if call.action != "commit" or call.cwd is None:
            continue
        where = ["-C", str(call.cwd), *call.location]
        found = commits.search(where, commits.compared(call.args))
        if found and importlib.import_module("git_hook").guarded_project(where):
            text = f"{commits.describe(found)}. {commits.ADVICE}"
            return Finding(text, commits.REASON)
    return None


# --- события ---


def _check_command(event: Event) -> Optional[Finding]:
    cwd = event.text("cwd")
    texts = public_attribution.published(event.field("command"), cwd)
    if any(map(secret_patterns.issued, texts)):
        return Finding(SENDS.format(what="ключ в публикуемом тексте"), LEAK)
    steps = file_effects.steps(event.field("command"), cwd)
    for index, step in enumerate(steps):
        argv = step.found.argv
        for effect in step.effects:
            if finding := _changed(effect, argv):
                return finding
        if (sends := _network(argv)) and (what := _uploaded(sends, step, cwd)):
            return Finding(SENDS.format(what=what), LEAK)
        for flow in _flows(step, cwd):
            if flow.secrets and (finding := _follow(flow, steps, index)):
                return finding
        if not argv:
            looped = _loop(steps, step.found.pipeline, step.found.stage)[1]
            for flow in _received(step) if looped else ():
                if flow.secrets:
                    return Finding(SHOWS.format(what=flow.what), ACCESS)
    return _committed(event.field("command"), cwd)


def _fields(event: Event) -> Dict[str, object]:
    given = event.payload["tool_input"]
    return given if isinstance(given, dict) else {}


def _check_read(event: Event) -> Optional[Finding]:
    """Инструменты чтения и поиска показывают модели содержимое файла."""
    fields, filters = _fields(event), ["cat"]
    paths = [file_effects.real(effect) for effect in file_effects.of(event)]
    if event.tool == "Grep":
        if fields.get("output_mode", "content") != "content":
            return None
        filters = ["grep", "-iE" if fields.get("-i") else "-E", "-e"]
        filters.append(str(fields.get("pattern")))
        paths = paths or [event.text("cwd")]
        if fields.get("glob") and os.path.isdir(paths[0]):
            paths = [os.path.join(paths[0], os.path.basename(str(fields["glob"])))]
    for path in paths:
        if _pass(secrets_of(path), filters):
            return Finding(SHOWS.format(what=path), ACCESS)
    return None


def _text(fields: Dict[str, object], name: str) -> str:
    value = fields.get(name)
    return value if isinstance(value, str) else ""


def _replaced(event: Event) -> Dict[str, List[Tuple[str, str]]]:
    """Какой текст правка меняет и на какой, по файлам; пустой старый — файл пишется заново."""
    pairs: Dict[str, List[Tuple[str, str]]] = {}
    if event.tool == "apply_patch":
        for op in apply_patch_payload.operations(event.payload):
            if op.kind == "delete" or op.move_to is not None:
                continue
            texts = [
                ("\n".join(chunk.old_lines), "\n".join(chunk.new_lines))
                for chunk in op.chunks
                if chunk.old_lines
            ]
            whole = [] if op.content is None else [("", op.content)]
            pairs.setdefault(op.path, []).extend(whole + texts)
        return pairs
    fields = _fields(event)
    listed = fields.get("edits")
    edits = [fields] if "old_string" in fields else []
    edits += (
        [e for e in listed if isinstance(e, dict)] if isinstance(listed, list) else []
    )
    # Правка по якорям строк старый текст не называет: какой он, неизвестно.
    texts = [(_text(e, "old_string"), _text(e, "new_string")) for e in edits]
    if not texts and not fields.get("append"):
        texts = [("", _text(fields, "content"))]
    return {effect.path: texts for effect in file_effects.of(event)}


def _check_edit(event: Event) -> Optional[Finding]:
    """После правки файла его секреты должны остаться."""
    replaced = _replaced(event)
    for effect in file_effects.of(event):
        if effect.to and _named(Path(effect.to)):
            continue
        texts = replaced.get(effect.path, [("", "")])
        for _, value in secrets_of(file_effects.real(effect)):
            if any(
                (not old or value in old) and value not in new for old, new in texts
            ):
                return Finding(DESTROYS.format(what=effect.path), ACCESS)
    return None


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _strings(item)


def _check_sent(event: Event) -> Optional[Finding]:
    """Адрес страницы и данные вызова сервера MCP уходят на чужую машину."""
    if event.profile == MCP and not event.remote:
        return None  # Это инструмент самого ИИ: данные остаются у него.
    sent = event.payload.get("arguments", _fields(event))
    if any(map(secret_patterns.issued, _strings(sent))):
        return Finding(SENDS.format(what="ключ в данных вызова"), LEAK)
    return None


CHECKS: Dict[str, Callable[[Event], Optional[Finding]]] = {
    SHELL: _check_command,
    READ: _check_read,
    MODIFY: _check_edit,
    WEB: _check_sent,
    MCP: _check_sent,
}


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: секрет не увидит модель, он не уйдёт наружу и не пропадёт."""
    try:
        if event.remote and event.profile == SHELL and (sent := _check_sent(event)):
            return sent
        return CHECKS[event.profile](event)
    except apply_patch_payload.PatchError:
        return None  # Непонятный патч останавливает protect-hook-policy.
