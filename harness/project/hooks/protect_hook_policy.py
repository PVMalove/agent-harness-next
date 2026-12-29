#!/usr/bin/env python3
"""protect-hook-policy: критичный guard политики hooks и конфигурации hooks (issue #794).

`python protect_hook_policy.py < payload.json` печатает `allow` и завершается с кодом 0 либо пишет
причину в stderr с префиксом `[reason_code]` и завершается с кодом 2. Единственное исключение —
запись в `.harness/project.json` через shell: отказ `project-json-shell-write` завершается кодом 3,
а конверт `hook_response.py` превращает его в вердикт `ask` (ручное подтверждение человека) там, где
runtime это понимает, и в блок в остальных случаях; жёсткий отказ той же команды всегда сильнее.
Решение не зависит ни от профиля, ни от роли: guard защищает во всех профилях.

Инструменты файлов (Write, Edit, MultiEdit, NotebookEdit):
- `.claude/settings*.json`, `.codex/hooks.json` и всё внутри каталогов `.claude/hooks` и
  `.codex/hooks` — блок;
- `.harness/project.json` — правка разрешена, только если разобранные ключи `hook_policy` и
  `quality_metrics.mutation` (issue #1636) до и после неё совпадают; JSON, который не разбирается до
  или после правки, и правка, результат которой нельзя вычислить, — блок;
- `.harness/mutation-waivers.json` — блок: подтверждённые эквивалентные мутанты ведёт человек.

Bash, настройки и каталоги hooks: блок, если `.claude/settings*.json`, `.codex/hooks.json`,
`.claude/hooks`, `.codex/hooks` или весь каталог `.claude`/`.codex` меняет перенаправление, программа
из `CONFIG_WRITERS`, подкоманда git из `GIT_CONFIG_WRITES`, `sed -i` или `find` с `-delete` либо с
запуском такой программы, а также если код `python -c`/`perl -e` называет их и пишет файлы. Команды
heredoc оболочки (`bash <<EOF`) проверяются так же, а в heredoc Python (`python - <<EOF`) — вызовы,
которые пишут в названный буквально путь (`_python_writes`). Чтение, запуск hook, копирование из
этих каталогов, индекс git (`restore --staged`) и исключающие фильтры (`rsync --exclude`,
`find … -prune`) разрешены. Путь под переменной (`$ROOT/.claude/hooks`) защищён по хвосту; копия в
системном temp вне проекта — нет.

Bash: запись в `.harness/mutation-waivers.json` — жёсткий отказ (код 2), запись в
`.harness/project.json` — отказ с кодом 3. Правила распознавания у обоих файлов одни. Записью
считается перенаправление в файл (цели перенаправлений записывает строгий лексер `pr_commands`) и
упоминание файла аргументом любой программы, кроме читающих (`cat`, `grep`, `sed` без `-i`, `find`
без действий, `gh`, `glab`, безопасных подкоманд git и т. п.; источник `cp` тоже только читается):
`tee`, `cp` в файл, `mv`, `dd of=`, `sed -i`, `git checkout --`, код интерпретатора. Запись — это и
файл команды `w` у `sed`, файл опции `--output` у git, и имя файла в команде с heredoc или `<<<`,
код которых исполняет интерпретатор. За обёрткой `command`, `env`, `sudo`, `timeout` решает
запущенная ею программа; обёртка с опцией не из `WRAPPERS` — пишущая программа. Слово, указывающее
на каталог `.harness`, для пишущей программы тоже упоминание:
`git checkout <ref> -- .harness`, `git restore --source=<ref> .harness`,
`cp -r <каталог>/. .harness/`, `cp -r <проект>/.harness .`, `tar -C .harness -xf <архив>` заменяют
`.harness/project.json` вместе с защищёнными ключами, поэтому для них действует отказ с кодом 3.
Команда вне строгого подмножества разбирается общим разбором `pr_commands.parse`; цель
перенаправления в ней ищется по тексту.

Пути сравниваются после `realpath` по хвосту (`.harness/<файл>`), поэтому symlink на защищённый
файл и другой checkout или worktree решение не меняют. Остаточные ограничения: запись через скрипт в
файле, косвенность через переменные, программы, в аргументах которых файл не назван (`find -delete`,
`xargs`, `echo … | bash`), раскрытие скобок и glob вместе с подстановкой `$`; для настроек и
каталогов hooks — ещё и вычисляемый путь в heredoc Python и heredoc других интерпретаторов.
"""

from __future__ import annotations

import ast
import fnmatch
import glob
import importlib
import json
import os
import re
import shlex
import sys
import tempfile
import warnings
from pathlib import Path
from types import ModuleType
from typing import (
    TYPE_CHECKING,
    Dict,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload, pr_commands
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import pr_commands  # sibling in the installed hooks directory (sys.path[0])

    if getattr(pr_commands, "MODULE_COMPLETE", False) is not True:
        raise ImportError("pr_commands.py is truncated")

PROJECT = "project"
CONFIG = "config"
WAIVERS = "waivers"
HARNESS_DIR = "harness-dir"
DEFAULT_REASON = "hook-policy-protected"
PATH_FIELDS = ("file_path", "notebook_path")
# Redirection operators that open the target for writing.
WRITE_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", "<>", ">&"})
# Programs that only read their file arguments; `sed` and `git` are decided by their options.
READERS = frozenset(
    {
        ":",
        "[",
        "basename",
        "cat",
        "cd",
        "cksum",
        "cmp",
        "comm",
        "cut",
        "diff",
        "dirname",
        "echo",
        "egrep",
        "fgrep",
        "file",
        "grep",
        "head",
        "jq",
        "less",
        "ls",
        "md5sum",
        "more",
        "nl",
        "od",
        "paste",
        "popd",
        "printf",
        "pushd",
        "pwd",
        "readlink",
        "realpath",
        "rg",
        "sha256sum",
        "stat",
        "tail",
        "test",
        "true",
        "wc",
    }
)
GIT_READ = frozenset(
    {
        "add",
        "blame",
        "cat-file",
        "check-ignore",
        "commit",
        "diff",
        "diff-index",
        "diff-tree",
        "grep",
        "log",
        "ls-files",
        "ls-tree",
        "rev-parse",
        "show",
        "show-ref",
        "status",
    }
)
GIT_VALUE_OPTIONS = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--attr-source",
        "--config-env",
    }
)


class Wrapper(NamedTuple):
    """Опции обёртки, которая запускает программу из остатка argv."""

    flags: str  # short options without a value
    values: str  # short options with a value: the rest of the word or the next word
    long: Dict[str, bool]  # long option -> whether it takes the next word as its value
    assignments: bool  # NAME=VALUE words before the program
    operands: int  # positional words before the program (`timeout DURATION`)


# An option missing here (`env -C|-S`, `sudo -D|-e`) keeps the wrapper as the program.
WRAPPERS = {
    "command": Wrapper(flags="pvV", values="", long={}, assignments=False, operands=0),
    "env": Wrapper(
        flags="i0v",
        values="u",
        long={
            "ignore-environment": False,
            "null": False,
            "debug": False,
            "unset": True,
        },
        assignments=True,
        operands=0,
    ),
    "sudo": Wrapper(
        flags="AbEHknPS",
        values="Cgpu",
        long={
            "askpass": False,
            "background": False,
            "preserve-env": False,
            "set-home": False,
            "non-interactive": False,
            "preserve-groups": False,
            "stdin": False,
            "close-from": True,
            "group": True,
            "prompt": True,
            "user": True,
        },
        assignments=True,
        operands=0,
    ),
    "timeout": Wrapper(
        flags="v",
        values="ks",
        long={
            "foreground": False,
            "preserve-status": False,
            "verbose": False,
            "kill-after": True,
            "signal": True,
        },
        assignments=False,
        operands=1,
    ),
}
# `find` actions that change files or start a program; without them it only lists names.
FIND_ACTIONS = frozenset(
    {
        "-delete",
        "-exec",
        "-execdir",
        "-fls",
        "-fprint",
        "-fprint0",
        "-fprintf",
        "-ok",
        "-okdir",
    }
)
# Tracker CLIs send the named text; only these subcommands write files of the working directory.
TRACKER_CLIS = frozenset({"gh", "glab"})
TRACKER_WRITES = frozenset({"clone", "download"})
# Programs that read their sources and write the last word, and the options that keep it so.
COPIERS = frozenset({"cp", "install", "rsync"})
COPY_OPTION = re.compile(r"-[aDfhHLnpPrRTuvxz]+|--(?:archive|force|recursive|verbose)")
# Programs that change the files named in their arguments.
CONFIG_WRITERS = COPIERS | {
    "chmod",
    "chown",
    "dd",
    "ln",
    "mv",
    "patch",
    "rm",
    "rmdir",
    "shred",
    "tar",
    "tee",
    "touch",
    "truncate",
    "unlink",
    "unzip",
}
TAR_EXTRACT = re.compile(r"-?[A-Za-z]*x[A-Za-z]*|--extract|--get")
GIT_CONFIG_WRITES = frozenset({"checkout", "clean", "mv", "restore", "rm", "stash"})
CONFIG_DIRS = frozenset({".claude", ".codex"})
# Options whose value is a filter or another source: the program does not write to it.
FILTER_OPTIONS = {
    "git": frozenset({"-e", "--exclude"}),
    "rsync": frozenset(
        {"-e", "-f", "--compare-dest", "--copy-dest", "--exclude", "--exclude-from"}
        | {"--files-from", "--filter", "--include", "--include-from", "--link-dest"}
        | {"--rsh"}
    ),
    "tar": frozenset({"-X", "--exclude", "--exclude-from"}),
}
FIND_PATH_TESTS = frozenset({"-ipath", "-iwholename", "-path", "-wholename"})
FIND_STARTS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
CONFIG_TEXT = (
    r"(?:\.claude[\\/]+(?:settings[\w.-]*\.json|hooks\b)|\.codex[\\/]+hooks\b)"
)
CONFIG_IN_CODE = re.compile(CONFIG_TEXT, re.IGNORECASE)
CODE_WRITE = re.compile(
    # `sys.stdout.write(…)` changes no file.
    r"""["'][wax]b?\+?["']|(?<!stdout\.)(?<!stderr\.)write|unlink|remove|rmtree|rename"""
    r"""|replace|chmod|copy|move|dump\("""
)
# `text.replace("a", "b")` changes a string, `os.replace("a", "b")` a file.
TEXT_REPLACE = re.compile(
    r"""(?<!\bos)\.replace\(\s*(["'])[^"']*\1\s*,\s*(["'])[^"']*\2\s*\)"""
)
# A redirection in a text that the shell parser cannot read.
RAW_CONFIG_REDIRECT = re.compile(
    rf">[>|]?\s*[\"']?([^\s;&|<>\"']*{CONFIG_TEXT})", re.IGNORECASE
)
HEREDOC_OPERATOR = re.compile(r"(?<!<)<<-?[ \t]*\\?(['\"]?)([\w.-]+)\1(?![\w.-])")
# Python calls that change a file: methods of a path, functions that take it, and functions that
# only read every argument but the last one.
PATH_WRITES = frozenset(
    {"chmod", "rename", "replace", "rmdir", "touch", "unlink", "write_bytes"}
    | {"write_text"}
)
FILE_WRITES = frozenset(
    {"chmod", "move", "remove", "removedirs", "rename", "replace", "rmdir", "rmtree"}
    | {"truncate", "unlink"}
)
FILE_COPIES = frozenset({"copy", "copy2", "copyfile", "copytree"})
FILE_MODULES = frozenset({"os", "shutil"})
PATH_CLASSES = frozenset({"Path", "PosixPath", "PurePath"})
LEADING_VARIABLE = re.compile(r"\$(?=\{?(\w+))(?:\{\w+(?::?[-=][^{}]*)?\}|\w+)")
# A directory a command creates for itself: `D=$(mktemp -d)`.
MKTEMP = re.compile(r"(?:\$\(|`)\s*mktemp\b")
VARIABLE_VALUE = re.compile(r"(?<![\w$-])([A-Za-z_]\w*)=[\"']?([^\s;&|\"']*)")
TEMP_VARIABLES = ("TMPDIR", "TMP", "TEMP")
SED_IN_PLACE = re.compile(r"-[A-Za-z]*i.*|--in-place(?:=.*)?")
# `perl -0777pi`, `ruby -pi`; `-M`, `-I` and `-r` take the rest of the word as a module or a path.
SCRIPT_IN_PLACE = re.compile(r"-(?![MmIr])[A-Za-z0-9]*i.*")
# The file of a sed `w` command or flag: `w FILE`, `s/a/b/w FILE`, `w./FILE`.
SED_WRITE = re.compile(r"[wW]\s+(\S+)|(?:^|[^A-Za-z_.-])[wW]([./]\S*)")
GLOB_CHARACTERS = re.compile(r"[*?\[]")
# Files protected from shell writes: the name in a word or in the text of a command.
PROTECTED_NAME_PATTERNS = {
    PROJECT: r"project\.json",
    WAIVERS: r"mutation-waivers\.json",
}
PROTECTED_NAMES = {
    kind: re.compile(name, re.IGNORECASE)
    for kind, name in PROTECTED_NAME_PATTERNS.items()
}
PYTHON_NAME = re.compile(r"python(?:\d+(?:\.\d+)*)?$", re.IGNORECASE)
INTERPRETERS = frozenset(
    {"bash", "dash", "ksh", "node", "perl", "php", "ruby", "sh", "zsh"}
)
PYTHON_FLAGS = frozenset("bBdEOPqsSuvx")
PYTHON_VALUE_OPTIONS = frozenset("WX")
COORDINATOR_VALUE_OPTIONS = frozenset({"--repo", "--state-dir"})
COORDINATOR_SAFE_GROUPS = frozenset(
    {
        "batch",
        "config",
        "context-package",
        "integration",
        "ledger",
        "qa",
        "recovery",
        "report",
        "risk",
        "runtime",
    }
)
COORDINATOR_SAFE_DISPATCH = frozenset(
    {
        "cancel",
        "checkpoint",
        "create",
        "heartbeat",
        "logs",
        "observe",
        "preflight",
        "publish",
        "resume",
        "runtime-probe",
        "self-report",
        "status",
        "wait",
    }
)
COORDINATOR_SAFE_WORKTREE = frozenset(
    {"check", "commit", "create", "merge", "prepare", "rebase", "remove"}
)
# Outside the strict subset the redirection targets are not recorded: look for them in the text.
RAW_WRITES = {
    kind: re.compile(
        rf">[>|&]?\s*[\"']?[^\s;&|<>]*{name}|\b[A-Za-z_][A-Za-z0-9_]*=\S*{name}",
        re.IGNORECASE,
    )
    for kind, name in PROTECTED_NAME_PATTERNS.items()
}


class Refusal(Exception):
    """Отказ с зарегистрированным reason_code и сообщением для агента."""

    def __init__(self, code: str, message: str, ask: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Отказ, который человек может снять ручным подтверждением (код возврата 3).
        self.ask = ask


def classify(real: str) -> Optional[str]:
    """Класс защищаемого пути по хвосту уже разрешённого пути (регистр не различается)."""
    parts = [part.casefold() for part in Path(real).parts]
    if parts[-2:] == [".harness", "project.json"]:
        return PROJECT
    if parts[-2:] == [".harness", "mutation-waivers.json"]:
        return WAIVERS
    if len(parts) >= 2 and parts[-2] == ".claude":
        if fnmatch.fnmatchcase(parts[-1], "settings*.json"):
            return CONFIG
    if parts[-2:] in ([".codex", "hooks.json"], [".agents", "hooks.json"]):
        return CONFIG
    for index in range(len(parts) - 1):
        if parts[index] in (".claude", ".codex") and parts[index + 1] == "hooks":
            return CONFIG
    if parts and parts[-1] == ".harness":
        return HARNESS_DIR
    return None


def _waivers_refusal() -> Refusal:
    return Refusal(
        DEFAULT_REASON,
        "файл .harness/mutation-waivers.json создаёт, меняет и удаляет только человек: запись "
        "подтверждает эквивалентность мутанта. Усиль тест или передай обоснование человеку. Если "
        "команда только упоминает файл, передай текст через --body-file, а сам файл читай "
        "инструментом Read или cat.",
    )


def _config_refusal(real: str) -> Refusal:
    return Refusal(
        "agent-config-edit",
        "настройки hooks (.claude/settings*.json, .codex/hooks.json) и каталоги hooks "
        f"агент не правит: {real}. Такие изменения делает человек.",
    )


def _refuse_human_only(real: str) -> None:
    """Отказ для пути, который агент не меняет ни при каком содержимом правки."""
    kind = classify(real)
    if kind == CONFIG:
        raise _config_refusal(real)
    if kind == WAIVERS:
        raise _waivers_refusal()


def _real(path: str, cwd: str) -> str:
    return os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))


class Policies(NamedTuple):
    """Канонические значения защищённых ключей `.harness/project.json` (None — ключа нет)."""

    hook_policy: Optional[str]
    mutation: Optional[str]  # quality_metrics.mutation


def _canonical(container: object, key: str) -> Optional[str]:
    if not isinstance(container, dict) or key not in container:
        return None
    return json.dumps(container[key], sort_keys=True, ensure_ascii=True)


def _policies(text: Optional[str], when: str) -> Policies:
    """Защищённые ключи текста; неразбираемое — отказ."""

    def pairs(items: List[Tuple[str, object]]) -> Dict[str, object]:
        keys = [key for key, _ in items]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate key")
        return dict(items)

    if text is None:
        return Policies(None, None)
    try:
        data = json.loads(text, object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise Refusal(
            "hook-policy-unparseable",
            f".harness/project.json {when} не разбирается как JSON-объект без повторяющихся "
            "ключей: ключи hook_policy и quality_metrics.mutation нельзя сравнить. Исправь файл "
            "вручную.",
        )
    return Policies(
        _canonical(data, "hook_policy"),
        _canonical(data.get("quality_metrics"), "mutation"),
    )


def _check_policies(before_text: Optional[str], after_text: Optional[str]) -> None:
    """Отказ, если правка `.harness/project.json` меняет защищённый ключ."""
    before = _policies(before_text, "до правки")
    after = _policies(after_text, "после правки")
    if before.hook_policy != after.hook_policy:
        raise Refusal(
            "hook-policy-changed",
            "правка меняет ключ hook_policy в .harness/project.json: политику hooks меняет "
            "только человек. Правка незащищённых ключей файла разрешена.",
        )
    if before.mutation != after.mutation:
        raise Refusal(
            DEFAULT_REASON,
            "правка меняет ключ quality_metrics.mutation в .harness/project.json: политику "
            "мутационного QA меняет только человек. Правка незащищённых ключей файла разрешена.",
        )


def _edited(
    tool: str, tool_input: Dict[str, object], text: Optional[str]
) -> Optional[str]:
    """Содержимое файла после правки; если вычислить его нельзя — отказ."""
    unknown = Refusal(
        "hook-policy-unparseable",
        "результат правки .harness/project.json нельзя вычислить заранее: перечитай файл и "
        "задай old_string, который встречается ровно один раз, либо правь файл вручную.",
    )
    if tool == "Write":
        content = tool_input.get("content")
        if not isinstance(content, str):
            raise unknown
        return content
    if tool == "Edit":
        edits: object = [tool_input]
    elif tool == "MultiEdit":
        edits = tool_input.get("edits")
    else:
        raise unknown
    if not isinstance(edits, list) or not edits:
        raise unknown
    for edit in edits:
        if not isinstance(edit, dict):
            raise unknown
        old, new = edit.get("old_string"), edit.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str):
            raise unknown
        if old == "" and not text:
            text = new
            continue
        if text is None or old == "":
            raise unknown
        count = text.count(old)
        if count == 0 or (count > 1 and not edit.get("replace_all")):
            raise unknown
        text = (
            text.replace(old, new)
            if edit.get("replace_all")
            else text.replace(old, new, 1)
        )
    return text


def check_file_tool(tool: str, tool_input: Dict[str, object], cwd: str) -> None:
    """Правка файла инструментом агента: отказ, если она трогает защищаемый путь."""
    raw = next(
        (tool_input[f] for f in PATH_FIELDS if isinstance(tool_input.get(f), str)), None
    )
    if not isinstance(raw, str) or not raw:
        raise Refusal(
            DEFAULT_REASON, "в вызове нет пути файла: правку нельзя проверить."
        )
    real = _real(raw, cwd)
    _refuse_human_only(real)
    if classify(real) == PROJECT:
        before_text = _read_text(real)
        _check_policies(before_text, _edited(tool, tool_input, before_text))


def _git_subcommand(argv: Sequence[str]) -> Optional[str]:
    index = 1
    while index < len(argv):
        word = argv[index]
        if word in GIT_VALUE_OPTIONS:
            index += 2
        elif word.startswith("-"):
            index += 1
        else:
            return word
    return None


def _after_options(words: Sequence[str], wrapper: Wrapper) -> Optional[Sequence[str]]:
    """argv программы после опций обёртки; None — опция обёртки неизвестна."""
    index = 0
    while index < len(words) and words[index].startswith("-") and words[index] != "-":
        word = words[index]
        if word == "--":
            index += 1
            break
        if word.startswith("--"):
            name, equals, _ = word[2:].partition("=")
            if name not in wrapper.long:
                return None
            index += 2 if wrapper.long[name] and not equals else 1
            continue
        letters = word[1:]
        valued = next(
            (at for at, letter in enumerate(letters) if letter not in wrapper.flags),
            None,
        )
        if valued is None:
            index += 1
        elif letters[valued] in wrapper.values:
            index += 1 if valued + 1 < len(letters) else 2
        else:
            return None
    while (
        wrapper.assignments
        and index < len(words)
        and pr_commands.ASSIGNMENT.fullmatch(words[index])
    ):
        index += 1
    return words[index + wrapper.operands :]


def _unwrapped(argv: Sequence[str]) -> Sequence[str]:
    """argv программы, которую запускают обёртки (`command`, `env`, `sudo`, `timeout`)."""
    while argv:
        wrapper = WRAPPERS.get(pr_commands.program(argv[0]))
        inner = None if wrapper is None else _after_options(argv[1:], wrapper)
        if inner is None:
            return argv
        argv = inner
    return argv


def _allowed_coordinators(root: str) -> Tuple[str, ...]:
    """Канонические пути `.harness/orchestration/coordinator.py` проекта и его основного checkout."""
    real_root = os.path.realpath(root)
    allowed = [os.path.join(real_root, ".harness", "orchestration", "coordinator.py")]
    git_marker = os.path.join(real_root, ".git")
    if os.path.isfile(git_marker):
        try:
            first_line = Path(git_marker).read_text(encoding="utf-8").splitlines()[0]
        except (OSError, UnicodeError, IndexError):
            first_line = ""
        if first_line.startswith("gitdir:"):
            raw_gitdir = first_line[len("gitdir:") :].strip()
            if raw_gitdir:
                gitdir = Path(_real(raw_gitdir, real_root))
                if (
                    gitdir.parent.name == "worktrees"
                    and gitdir.parent.parent.name == ".git"
                ):
                    main_root = os.path.realpath(str(gitdir.parent.parent.parent))
                    allowed.append(
                        os.path.join(
                            main_root, ".harness", "orchestration", "coordinator.py"
                        )
                    )
    return tuple(dict.fromkeys(allowed))


def _python_script(argv: Sequence[str]) -> Optional[Tuple[str, Sequence[str]]]:
    """Путь скрипта и остаток аргументов для `python [безопасные опции] <script> ...`."""
    index = 1
    while index < len(argv):
        word = argv[index]
        if word == "-":
            return None
        if word.startswith("--"):
            return None
        if word.startswith("-") and len(word) > 1:
            letters = word[1:]
            pos = 0
            while pos < len(letters):
                letter = letters[pos]
                if letter in PYTHON_FLAGS:
                    pos += 1
                    continue
                if letter in PYTHON_VALUE_OPTIONS:
                    if pos + 1 < len(letters):
                        index += 1
                    else:
                        index += 2
                    break
                return None
            else:
                index += 1
            continue
        return word, argv[index + 1 :]
    return None


def _coordinator_next_word(
    args: Sequence[str], start: int
) -> Optional[Tuple[Optional[str], int]]:
    """Следующее позиционное слово coordinator.py после `--repo`/`--state-dir`; None при неизвестной опции."""
    index = start
    while index < len(args):
        word = args[index]
        if word in ("-h", "--help"):
            return None, index
        if word in COORDINATOR_VALUE_OPTIONS:
            if index + 1 >= len(args):
                return None
            index += 2
            continue
        if any(word.startswith(f"{opt}=") for opt in COORDINATOR_VALUE_OPTIONS):
            index += 1
            continue
        if word.startswith("-"):
            return None
        return word, index + 1
    return None


def _is_safe_coordinator_subcommand(args: Sequence[str]) -> bool:
    """Подкоманда coordinator.py, которая не пишет `.harness/project.json` и не запускает произвольный адаптер."""
    first = _coordinator_next_word(args, 0)
    if first is None:
        return False
    group, next_index = first
    if group is None:
        return True
    if group in COORDINATOR_SAFE_GROUPS:
        return True
    if group in ("dispatch", "worktree"):
        second = _coordinator_next_word(args, next_index)
        if second is None:
            return False
        action, _ = second
        if action is None:
            return True
        allowed_actions = (
            COORDINATOR_SAFE_DISPATCH
            if group == "dispatch"
            else COORDINATOR_SAFE_WORKTREE
        )
        return action in allowed_actions
    return False


def _is_safe_coordinator(
    argv: Sequence[str], step_cwds: Sequence[str], root: str
) -> bool:
    """Является ли команда прямым вызовом проверенного `.harness/orchestration/coordinator.py`."""
    if not PYTHON_NAME.fullmatch(pr_commands.program(argv[0])):
        return False
    parsed = _python_script(argv)
    if parsed is None:
        return False
    script, rest = parsed
    if not _is_safe_coordinator_subcommand(rest):
        return False
    allowed = _allowed_coordinators(root)
    return bool(step_cwds) and all(_real(script, base) in allowed for base in step_cwds)


def _written_words(
    argv: Sequence[str], step_cwds: Sequence[str] = (), root: str = ""
) -> Sequence[str]:
    """Слова команды, которые её программа может изменить как файлы."""
    program = _unwrapped(argv)
    if not program:
        return ()
    name = pr_commands.program(program[0])
    if name in READERS:
        return ()
    if name == "sed":
        if any(SED_IN_PLACE.fullmatch(word) for word in program[1:]):
            return argv[1:]
        found = [match for word in program[1:] for match in SED_WRITE.findall(word)]
        return [spaced or glued for spaced, glued in found]
    if name == "find" and FIND_ACTIONS.isdisjoint(program):
        return ()
    if name in TRACKER_CLIS and TRACKER_WRITES.isdisjoint(program):
        return ()
    if name == "git" and _git_subcommand(program) in GIT_READ | {None}:
        return _git_output(program)
    if root and _is_safe_coordinator(program, step_cwds, root):
        return ()
    sources = _sources(argv)
    return [word for word in argv[1:] if word not in sources]


def _git_output(argv: Sequence[str]) -> List[str]:
    """Файлы опции `--output`, в которые пишут `git diff`, `git log` и `git show`."""
    targets = [
        word[len("--output=") :] for word in argv if word.startswith("--output=")
    ]
    targets += [after for word, after in zip(argv, argv[1:]) if word == "--output"]
    return targets


def _runs_stdin(argv: Sequence[str]) -> bool:
    """Может ли команда исполнить stdin как код: интерпретатор без файла скрипта, в том числе за
    обёрткой или запускающей программой (`uv run python -`)."""
    argv = _unwrapped(argv)
    if not argv or pr_commands.program(argv[0]) in READERS | {"git"}:
        return False
    for index, word in enumerate(argv):
        name = pr_commands.program(word)
        if name in INTERPRETERS:
            return True
        if PYTHON_NAME.fullmatch(name):
            return _python_script(argv[index:]) is None
    return False


def _sources(argv: Sequence[str]) -> Sequence[str]:
    """Слова, которые программа только читает: источники `cp a b` и файл `python -m json.tool a`.

    Источник известен, только если опции из `COPY_OPTION` стоят перед путями: с `cp -t <каталог>`,
    `cp -l` или `rsync <пути> --exclude <шаблон>` целью остаётся каждое слово.
    """
    argv = _unwrapped(argv)
    name = pr_commands.program(argv[0]) if argv else ""
    if PYTHON_NAME.fullmatch(name) and list(argv[1:3]) == ["-m", "json.tool"]:
        files = [word for word in argv[3:] if not word.startswith("-")]
        return files if len(files) == 1 else []
    if name not in COPIERS:
        return []
    index = 1
    while index < len(argv) and COPY_OPTION.fullmatch(argv[index]):
        index += 1
    paths = argv[index:]
    if any(word.startswith("-") for word in paths):
        return []
    return [word for word in paths[:-1] if word != paths[-1]]


def _mentions(word: str, bases: Sequence[str]) -> Set[str]:
    """Какие защищаемые файлы (`PROJECT`, `WAIVERS`) называет слово: по имени, по пути после realpath
    или по glob. Каталог `.harness` считается упоминанием `.harness/project.json` для любой пишущей
    программы: `git checkout|restore`, `cp -r`, `tar -C`, `mv`, `rm`, `rsync` заменяют файл вместе с
    защищёнными ключами."""
    kinds = {kind for kind, name in PROTECTED_NAMES.items() if name.search(word)}
    for base in bases:
        candidate = os.path.join(base, word)
        hits = glob.glob(candidate) if GLOB_CHARACTERS.search(word) else [candidate]
        for hit in hits:
            kind = classify(os.path.realpath(hit))
            if kind in (PROJECT, HARNESS_DIR):
                kinds.add(PROJECT)
            elif kind == WAIVERS:
                kinds.add(WAIVERS)
    return kinds


def _bases(argvs: Sequence[Sequence[str]], cwd: str, root: str) -> List[str]:
    """Каталоги, от которых слово команды может читаться как путь (cwd, корень, цели `cd`)."""
    bases = [cwd, root]
    for argv in map(_unwrapped, argvs):
        if len(argv) > 1 and pr_commands.program(argv[0]) in ("cd", "pushd"):
            bases.append(os.path.join(cwd, argv[1]))
    return list(dict.fromkeys(bases))


def _git_changes_files(argv: Sequence[str]) -> bool:
    """Меняет ли подкоманда git названные файлы: не индекс (`restore --staged`) и не пробный запуск."""
    action = _git_subcommand(argv)
    if action not in GIT_CONFIG_WRITES:
        return False
    rest = list(argv)[list(argv).index(action) + 1 :]
    options = set(rest)
    for word in rest:
        if re.fullmatch(r"-[A-Za-z]+", word):
            options.update(word[1:])
    if action == "restore":
        return not options & {"S", "--staged"} or bool(options & {"W", "--worktree"})
    if action == "clean":
        return not options & {"n", "--dry-run"}
    if action == "stash":
        return rest[:1] not in (["show"], ["list"])
    return action != "rm" or "--cached" not in options


def _changes_named_files(argv: Sequence[str]) -> bool:
    """Меняет ли программа файлы из своих аргументов — для настроек и каталогов hooks."""
    argv = _unwrapped(argv)
    if not argv:
        return False
    name = pr_commands.program(argv[0])
    if name == "git":
        return _git_changes_files(argv)
    if name == "sed":
        return any(SED_IN_PLACE.fullmatch(word) for word in argv[1:])
    if name in ("perl", "ruby"):
        return any(SCRIPT_IN_PLACE.fullmatch(word) for word in argv[1:])
    if name == "tar":
        return any(TAR_EXTRACT.fullmatch(word) for word in argv[1:])
    return name in CONFIG_WRITERS


def _find_commands(argv: Sequence[str]) -> List[List[str]]:
    """Команды, которые `find` выполнит над найденным: `-delete` как `rm` и argv после `-exec`.

    Найденное — начальные каталоги и образцы `-path`; образец после `!` и перед `-prune` исключает.
    """
    words = [word for word in argv[1:] if word not in ("-H", "-L", "-P")]
    first = next(
        (i for i, word in enumerate(words) if word[:1] == "-" or word in ("(", "!")),
        len(words),
    )
    found = words[:first] or ["."]
    found += [
        value
        for before, test, value, after in zip(
            words, words[1:], words[2:], [*words[3:], ""]
        )
        if test in FIND_PATH_TESTS and before not in ("!", "-not") and after != "-prune"
    ]
    commands = [["rm", *found]] if "-delete" in words else []
    for index, word in enumerate(words):
        if word in FIND_STARTS:
            run = words[index + 1 :]
            end = next((i for i, w in enumerate(run) if w in (";", "+")), len(run))
            commands += [[w.replace("{}", p) for w in run[:end]] for p in found]
    return [command for command in commands if command]


def _operands(argv: Sequence[str]) -> List[str]:
    """Аргументы программы без значений `FILTER_OPTIONS`."""
    filters = FILTER_OPTIONS.get(pr_commands.program(argv[0]), frozenset())
    words: List[str] = []
    value = False
    for word in argv[1:]:
        if value or word in filters:
            value = not value
        elif word.partition("=")[0] not in filters:
            words.append(word)
    return words


def _copied_names(argv: Sequence[str], places: Sequence[str]) -> List[str]:
    """Имена, которые источники `cp`, `install`, `rsync` и `mv` получают в каталоге назначения.

    `cp -r ../main/.claude .` меняет `./.claude`, хотя назначение — весь каталог. Имя вне каталогов
    `.claude`, `.codex` и `.harness` учитывается, только если такой файл уже есть.
    """
    name = pr_commands.program(argv[0]) if argv else ""
    if name not in COPIERS | {"mv"}:
        return []
    paths = [word for word in _operands(argv) if not word.startswith("-")]
    if len(paths) < 2:
        return []
    target = paths[-1]
    names = [
        os.path.basename(path.rstrip("/"))
        for path in paths[:-1]
        # The content of the directory is copied, not the directory itself.
        if not path.endswith("/." if name != "rsync" else ("/", "/."))
    ]
    if os.path.basename(target.rstrip("/")).casefold() in CONFIG_DIRS | {".harness"}:
        return [os.path.join(target, copied) for copied in names]
    inside = [os.path.join(p, target, copied) for p in places for copied in names]
    return [path for path in inside if os.path.lexists(path)]


def _changed_words(argv: Sequence[str], places: Sequence[str]) -> List[str]:
    """Слова команды, по которым она изменит файлы: без источников копирования и фильтров."""
    inner = _unwrapped(argv)
    name = pr_commands.program(inner[0]) if inner else ""
    if name == "find":
        found = _find_commands(inner)
        return [word for run in found for word in _changed_words(run, places)]
    if not _changes_named_files(inner):
        return []
    words = _operands(inner)
    paths = [word for word in words if not word.startswith("-")]
    if name == "rsync" and "--remove-source-files" not in words:
        words = [word for word in words if word.startswith("-")] + paths[-1:]
    else:
        sources = _sources(argv)
        words = [word for word in words if word not in sources]
    copied = _copied_names(inner, places)
    if (
        len(copied) == len(paths) - 1 > 0
        and os.path.basename(paths[-1].rstrip("/")).casefold() in CONFIG_DIRS
    ):
        # `cp settings.json .claude/` changes the file inside the directory, not all of it.
        words = [word for word in words if word != paths[-1]]
    return words + copied


def _temporary(path: str, root: str) -> bool:
    """Лежит ли путь в системном temp вне проекта: там копия, а не настройки проекта."""
    real, top = os.path.realpath(path), os.path.realpath(root) + os.sep
    # Joined with the path, `/tmp` gets the drive of the path on Windows.
    temps = tuple(
        os.path.realpath(os.path.join(real, temp)) + os.sep
        for temp in (tempfile.gettempdir(), "/tmp")
    )
    return real.startswith(temps) and not (real + os.sep).startswith(top)


def _temp_word(word: str, temp_names: Sequence[str]) -> bool:
    """Путь под переменной с временным каталогом (`$TMPDIR/x`) или под `$(mktemp -d)`."""
    variable = LEADING_VARIABLE.match(word)
    if variable:
        return variable.group(1) in temp_names
    return bool(MKTEMP.match(word))


def _temp_names(command: str, root: str) -> List[str]:
    """Переменные с временным каталогом: из окружения и `D=$(mktemp -d)`, `W=$TMPDIR/x`, `T=/tmp/x`."""
    names = set(TEMP_VARIABLES)
    top = os.path.realpath(root) + os.sep
    for name, value in VARIABLE_VALUE.findall(command):
        literal = (
            value.startswith("/")
            and _temporary(value, root)
            and not top.startswith(os.path.realpath(value) + os.sep)
        )
        if literal or _temp_word(value, sorted(names)):
            names.add(name)
        else:
            names.discard(name)
    return sorted(names)


def _moved(
    argv: Sequence[str],
    places: Sequence[str],
    unknown: Sequence[str],
    temp_names: Sequence[str],
) -> Sequence[str]:
    """Каталоги, где может работать команда после argv: `cd` и `pushd` меняют их.

    `cd -`, `popd` и `cd` в неизвестную переменную возвращают к `unknown` — каталогу запуска и корню.
    """
    argv = _unwrapped(argv)
    name = pr_commands.program(argv[0]) if argv else ""
    if name == "popd":
        return unknown
    if name not in ("cd", "pushd"):
        return places
    targets = [word for word in argv[1:] if word == "-" or not word.startswith("-")]
    target = targets[0] if targets else "-"
    if _temp_word(target, temp_names):
        return [os.path.join(tempfile.gettempdir(), "unknown")]
    if target == "-" or target[:1] in ("$", "`", "~"):
        return unknown
    return [os.path.join(place, target) for place in places]


def _config_path(
    word: str, bases: Sequence[str], root: str, temp_names: Sequence[str]
) -> Optional[str]:
    """Путь к настройкам или каталогу hooks, который называет слово; None — другой путь.

    Каталог `.claude` или `.codex` целиком тоже цель: вместе с ним меняются настройки и hooks.
    Значение переменной неизвестно, поэтому `$ROOT/.claude/hooks` защищает хвост пути; путь под
    переменной с временным каталогом (`temp_names`) — не цель.
    """
    if _temp_word(word, temp_names):
        return None
    variable = LEADING_VARIABLE.match(word)
    if variable and variable.group(1) == "PWD":
        word = "." + word[variable.end() :]
    name = word[len("of=") :] if word.startswith("of=") else word
    if word.startswith("-"):
        # An option is a path only with an attached value: `--target-directory=.claude`.
        if not any(directory in word for directory in CONFIG_DIRS):
            return None
        name = word.partition("=")[2] or word[2:]
    for candidate in (os.path.join(base, name) for base in bases):
        hits = glob.glob(candidate) if GLOB_CHARACTERS.search(name) else []
        for hit in [candidate, *hits]:
            for path in (os.path.normpath(hit), os.path.realpath(hit)):
                if (
                    classify(path) == CONFIG
                    or os.path.basename(path).casefold() in CONFIG_DIRS
                ) and not _temporary(path, root):
                    return path
    return None


def _stdin_code(command: str) -> List[str]:
    """Тела heredoc, которые исполняет интерпретатор (`python3 - <<EOF`)."""
    lines = command.split("\n")
    last = {line.lstrip("\t"): number for number, line in enumerate(lines)}
    bodies: List[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        found: List[str] = []
        for _, delimiter in HEREDOC_OPERATOR.findall(line):
            if last.get(delimiter, -1) < index:
                break  # no such line below: `std::cout << x` is not a heredoc
            start = index
            while lines[index].lstrip("\t") != delimiter:
                index += 1
            found.append("\n".join(lines[start:index]))
            index += 1
        if found and any(
            map(
                _runs_stdin,
                pr_commands.parse(HEREDOC_OPERATOR.sub(" ", line)).commands,
            )
        ):
            bodies += found
    return bodies


def _call_name(node: ast.Call) -> str:
    """Имя вызванной функции или метода без объекта."""
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return node.func.id if isinstance(node.func, ast.Name) else ""


def _python_writes(code: str) -> List[str]:
    """Буквальные пути, которые меняют вызовы кода Python; код, который не разобрать, не запустится.

    Путь — строка, `Path("…")` или переменная, которой они присвоены. Строка с тем же текстом
    (данные, документация, тест) вызовом не считается.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    names: Dict[str, str] = {}

    def literal(node: Optional[ast.AST]) -> Optional[str]:
        if isinstance(node, ast.Call) and _call_name(node) in PATH_CLASSES:
            node = node.args[0] if len(node.args) == 1 else None
        if isinstance(node, ast.Name):
            return names.get(node.id)
        value = node.value if isinstance(node, ast.Constant) else None
        return value if isinstance(value, str) else None

    for node in nodes:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            value = literal(node.value)
            if value is not None:
                names[node.targets[0].id] = value
    written: List[Optional[str]] = []
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        path = literal(owner)
        # `text.replace(…)` and `names.remove(…)` have the names of file functions but no file.
        function = owner is None or (
            isinstance(owner, ast.Name) and owner.id in FILE_MODULES
        )
        if name == "open":
            # `open(path, mode)`, `Path(path).open(mode)`.
            arguments = [ast.Constant(path), *node.args] if path else node.args
            modes = [
                *arguments[1:2],
                *(k.value for k in node.keywords if k.arg == "mode"),
            ]
            if any(set(literal(mode) or "") & set("wax+") for mode in modes):
                written += map(literal, arguments[:1])
        elif name in FILE_WRITES and function:
            written += map(literal, node.args)
        elif name in ("rename", "replace"):
            # `Path.replace` takes one argument, `str.replace` two.
            written += [path, *map(literal, node.args)] if len(node.args) == 1 else []
        elif name in PATH_WRITES:
            written.append(path)
        elif name in FILE_COPIES and function:
            written += map(literal, node.args[-1:])
    return [path for path in written if path is not None]


def _shell_scripts(argv: Sequence[str]) -> List[str]:
    """Команды из аргумента оболочки: `bash -c '…'`, `eval …`."""
    argv = _unwrapped(argv)
    name = pr_commands.program(argv[0]) if argv else ""
    if name == "eval":
        return [" ".join(argv[1:])]
    if name not in pr_commands.SHELLS:
        return []
    options = zip(argv[1:], argv[2:])
    return [text for option, text in options if re.fullmatch(r"-[a-z]*c", option)][:1]


def check_bash_config(command: str, cwd: str, root: str) -> None:
    """Shell-запись в настройки и каталоги hooks — отказ: их меняет только человек."""
    for code in pr_commands.parse(command).code:
        named = CONFIG_IN_CODE.search(code)
        if named and CODE_WRITE.search(TEXT_REPLACE.sub("", code)):
            raise _config_refusal(named.group())
    unknown = list(dict.fromkeys([cwd, root]))
    _check_config(command, [cwd], unknown, root, _temp_names(command, root))


def _check_config(
    command: str,
    places: Sequence[str],
    unknown: Sequence[str],
    root: str,
    temp_names: Sequence[str],
    depth: int = 0,
) -> None:
    """Проверить команды текста по порядку; `places` — каталоги, от которых читаются их слова."""

    def refuse(words: Sequence[str], bases: Sequence[str]) -> None:
        for word in words:
            path = _config_path(word, bases, root, temp_names)
            if path is not None:
                raise _config_refusal(path)

    parsed = pr_commands.parse(command)
    # The strict lexer skips heredoc bodies, and a shell runs them as commands.
    shell_heredoc = "<<" in command and bool(parsed.stdin_shells)
    simple = depth < pr_commands.MAX_DEPTH and not shell_heredoc
    steps = pr_commands.variable_steps(command) if simple else None
    if steps is None:
        # `parse` has already read the nested commands, but not where `cd` leads.
        places = _bases(parsed.commands, places[0], root)
        refuse(parsed.writes, places)
        for argv in parsed.commands:
            refuse(_changed_words(argv, places), places)
        for text in parsed.opaque:
            if text not in parsed.code and text not in parsed.stdin_shells:
                refuse(RAW_CONFIG_REDIRECT.findall(text), places)
    for step in steps or []:
        refuse(
            [word for op, word, _ in step.redirects if op in WRITE_REDIRECTS], places
        )
        scripts = _shell_scripts(step.argv)
        for script in [*scripts, *step.substitutions]:
            _check_config(script, places, unknown, root, temp_names, depth + 1)
        # Other programs that run a text: `ssh host '…'`, `watch '…'`.
        nested = pr_commands.parse("" if scripts else shlex.join(step.argv))
        refuse(nested.writes, places)
        for argv in nested.commands:
            refuse(_changed_words(argv, places), places)
        places = _moved(step.argv, places, unknown, temp_names)
    for code in _stdin_code(command) if "<<" in command else []:
        refuse(_python_writes(code), places)


def check_bash(command: str, cwd: str, root: str) -> None:
    """Shell-запись в `.harness/project.json` или `.harness/mutation-waivers.json` — отказ.

    Жёсткий отказ для waivers сильнее вопроса о `.harness/project.json` в той же команде.
    """
    written = _shell_writes(command, cwd, root)
    if WAIVERS in written:
        raise _waivers_refusal()
    if PROJECT in written:
        raise Refusal(
            "project-json-shell-write",
            "запись в .harness/project.json через shell (перенаправление, tee, sed -i, cp, mv, dd, "
            "git checkout и подобные) требует ручного подтверждения человека: результат нельзя "
            "вычислить до исполнения. Команда над каталогом .harness затрагивает и "
            ".harness/mutation-waivers.json. Укажи в description команды, что именно и зачем меняется. "
            "Без подтверждения правь файл инструментом Edit/Write без изменения ключей hook_policy "
            "и quality_metrics.mutation.",
            ask=True,
        )


def _shell_writes(command: str, cwd: str, root: str) -> Set[str]:
    """Защищаемые файлы (`PROJECT`, `WAIVERS`), в которые может писать команда."""
    written: Set[str] = set()
    steps = pr_commands.strict_steps(command)
    redirects = pr_commands.strict_redirections(command)
    if steps is not None and redirects is not None:
        argvs = [argv for _, argv in steps]
        opaque: List[str] = []
    else:
        parsed = pr_commands.parse(command)
        argvs, opaque, redirects = parsed.commands, parsed.opaque, []
        for kind, name in PROTECTED_NAMES.items():
            if RAW_WRITES[kind].search(command) or any(map(name.search, opaque)):
                written.add(kind)
    if "<<" in command and any(map(_runs_stdin, argvs)):
        # The parsers drop the heredoc body: the code in it is searched for by the text.
        written |= {
            kind for kind, name in PROTECTED_NAMES.items() if name.search(command)
        }
    bases = _bases(argvs, cwd, root)
    for operator, target in redirects or []:
        if operator in WRITE_REDIRECTS:
            written |= _mentions(target, bases)
    current_cwd: Optional[str] = cwd if steps is not None else None
    for argv in argvs:
        unwrapped = _unwrapped(argv)
        step_cwds: Sequence[str] = (current_cwd,) if current_cwd is not None else bases
        for word in _written_words(argv, step_cwds, root):
            written |= _mentions(word, bases)
        for word in _copied_names(unwrapped, bases):
            # A copy in another directory keeps the name but is not the file of a project.
            kinds = {classify(_real(word, base)) for base in bases}
            written |= {WAIVERS} if WAIVERS in kinds else set()
            written |= {PROJECT} if kinds & {PROJECT, HARNESS_DIR} else set()
        if current_cwd is not None and unwrapped:
            prog = pr_commands.program(unwrapped[0])
            if prog in ("cd", "pushd"):
                if (
                    len(unwrapped) == 2
                    and unwrapped[1] != "-"
                    and not unwrapped[1].startswith("-")
                ):
                    current_cwd = os.path.join(current_cwd, unwrapped[1])
                else:
                    current_cwd = None
            elif prog == "popd":
                current_cwd = None
    return written


def _read_text(real: str) -> Optional[str]:
    """Текст файла в UTF-8; None — файла нет; иначе отказ."""
    try:
        with open(real, "rb") as handle:
            return handle.read().decode("utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise Refusal(
            "hook-policy-unparseable",
            f".harness/project.json не читается как UTF-8 ({type(exc).__name__}): защищённые "
            "ключи нельзя сравнить.",
        ) from exc


def _patch_adapter() -> ModuleType:
    """Адаптер apply_patch: импортируется только для патча, первый runtime его не требует."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    return importlib.import_module(
        "apply_patch_payload"
    )  # sibling in the hooks directory


def check_patch_op(op: "apply_patch_payload.FileOp") -> None:
    """Операция патча с абсолютными путями: то же решение, что для Write/Edit по каждому пути.

    Для `.harness/project.json` защищённые ключи до и после вычисляются по семантике runtime:
    Add — содержимое патча, Delete и Move с файла — файла нет, Update — применённые чанки.
    """
    adapter = _patch_adapter()
    source = os.path.realpath(op.path)
    target = None if op.move_to is None else os.path.realpath(op.move_to)
    for real in (source, target):
        if real is not None:
            _refuse_human_only(real)
    unknown = Refusal(
        "hook-policy-unparseable",
        "результат патча .harness/project.json нельзя вычислить заранее: перечитай файл и "
        "пришли патч, строки которого есть в файле, либо правь файл вручную.",
    )
    if classify(source) == PROJECT:
        before_text = _read_text(source)
        if op.kind == "add":
            after_text: Optional[str] = op.content
        elif op.kind == "delete" or target is not None and target != source:
            after_text = None
        else:
            after_text = (
                None
                if before_text is None
                else adapter.apply_update(before_text, op.chunks)
            )
            if after_text is None:
                raise unknown
        _check_policies(before_text, after_text)
    if target is not None and target != source and classify(target) == PROJECT:
        source_text = _read_text(source)
        moved = (
            None
            if source_text is None
            else adapter.apply_update(source_text, op.chunks)
        )
        if moved is None:
            raise unknown
        _check_policies(_read_text(target), moved)


def check_apply_patch(payload: Dict[str, object]) -> None:
    """Payload apply_patch второго runtime: каждая операция патча проверяется отдельно."""
    adapter = _patch_adapter()
    try:
        ops = adapter.operations(payload)
    except adapter.PatchError as error:
        raise Refusal(adapter.REASON, adapter.detail(error)) from None
    for op in ops:
        check_patch_op(op)


def check_bash_patch(payload: object, command: str, cwd: str, root: str) -> None:
    """Тело apply_patch внутри Bash: только добавляет отказы к решению `check_bash`."""
    if "apply_patch" not in command and "applypatch" not in command:
        return
    adapter = _patch_adapter()
    if not adapter.mentions_patch(command):
        return
    try:
        ops = adapter.bash_operations(payload)
    except adapter.PatchError as error:
        raise Refusal(adapter.REASON, adapter.detail(error)) from None
    if ops is not None:
        for op in ops:
            check_patch_op(op)
        return
    bases = _bases(pr_commands.parse(command).commands, cwd, root)
    for path in adapter.header_paths(command):
        for base in bases:
            real = _real(path, base)
            _refuse_human_only(real)
            if classify(real) == PROJECT:
                raise Refusal(
                    "hook-policy-unparseable",
                    "патч apply_patch в команде Bash трогает .harness/project.json, но команду "
                    "нельзя разобрать как вызов apply_patch: результат нельзя вычислить. Правь "
                    "файл инструментом без изменения ключей hook_policy и quality_metrics.mutation.",
                )


def decide(payload: object, root: str) -> None:
    """Проверить payload PreToolUse; отказ — `Refusal`."""
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    if not isinstance(tool_input, dict):
        raise Refusal(
            DEFAULT_REASON,
            "payload hook не содержит tool_input: вызов нельзя проверить.",
        )
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    cwd = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    if isinstance(payload, dict) and payload.get("tool_name") == "apply_patch":
        check_apply_patch(payload)
        return
    command = tool_input.get("command")
    if isinstance(command, str):
        # A refusal a person may lift never hides a hard one: the hard checks run as well.
        check_bash_config(pr_commands.expand_literals(command), cwd, root)
        asked: Optional[Refusal] = None
        try:
            check_bash(command, cwd, root)
        except Refusal as refusal:
            if not refusal.ask:
                raise
            asked = refusal
        check_bash_patch(payload, command, cwd, root)
        if asked is not None:
            raise asked
    elif any(isinstance(tool_input.get(field), str) for field in PATH_FIELDS):
        tool = payload.get("tool_name") if isinstance(payload, dict) else None
        check_file_tool(tool if isinstance(tool, str) else "Write", tool_input, cwd)
    else:
        raise Refusal(
            DEFAULT_REASON,
            "в вызове нет ни command, ни пути файла: вызов нельзя проверить.",
        )


def main() -> int:
    """Прочитать payload из stdin и вынести решение: код 0 и `allow` либо код 2 и причина."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except ValueError:
        payload = None
    root = str(Path(__file__).resolve().parents[2])
    try:
        decide(payload, root)
    except Refusal as refusal:
        print(
            f"[{refusal.code}] protect-hook-policy: {refusal.message}", file=sys.stderr
        )
        return 3 if refusal.ask else 2
    print("allow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
