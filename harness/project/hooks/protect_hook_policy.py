#!/usr/bin/env python3
"""Настройки, от которых зависит защита: правило `protect-hook-policy`.

Решение не зависит ни от профиля, ни от роли. Защищённые файлы (`GUARDED`) узнаются по хвосту пути, в
любом checkout и в домашнем каталоге. Исключение — чужой для сессии проект во временном каталоге: его
создаёт сам агент.

- настройки и hooks всех ИИ (их называют адаптеры), `.git/config` и `.git/hooks`, события runtime
  harness и файл субагента, чей frontmatter запускает правило: агент их не меняет;
- `.harness/mutation-waivers.json` — подтверждённые эквивалентные мутанты ведёт человек;
- `.harness/project.json` — правка разрешена, если ключи `hook_policy` и `quality_metrics.mutation`
  (issue #1636) до и после неё совпадают; если результат правки не вычислить — отказ;
- журнал решений (`journal.py`) — его ведут сами hooks;
- список серверов MCP — человек может одобрить правку один раз;
- каталог запросов на одобрение (`approvals.py`) — на запрос отвечает только человек.

Инструменты правки файлов называют путь и содержимое, команда оболочки — файлы, которые она пишет,
удаляет или меняет их права (`file_effects.py`): и то и другое проверяется до запуска. Команда,
которая отвечает на запрос вместо человека, меняет `core.hooksPath` или удаляет harness из проекта,
тоже запрещена заранее.

Скрипт меняет файлы незаметно для разбора команды, поэтому у сессии есть снимок защищённых значений
(`_snapshot`) корня проекта и каждого checkout, из которого она запускала команды. Перед командой и
после неё hook сравнивает его с файлами. Изменение после команды — отказ, который получает агент;
следующая команда один раз спрашивает человека (`ask`), и дальше исходным считается новое состояние.
Файлы hook не откатывает.

Остаточные ограничения: то, что сделал скрипт, видно только после команды; команда может удалить сам
снимок (он лежит в каталоге git, `_state_dir`); если снимок нельзя записать, сравнивать нечего, и
команда разрешена.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import sys
import time
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Iterator, List, NamedTuple, Optional, Tuple

if TYPE_CHECKING:
    from harness.project.hooks import (
        adapters,
        apply_patch_payload,
        approvals,
        checkouts,
        file_effects,
        journal,
    )
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.git_calls import GitCall, git_calls
    from harness.project.hooks.guard_rules import RULES, Finding
    from harness.project.hooks.shell_parser import parse, positions, program
else:
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import apply_patch_payload
    import approvals
    import checkouts
    import file_effects
    import journal
    from git_calls import GitCall, git_calls
    from guard_rules import RULES, Finding
    from shell_parser import parse, positions, program

PROJECT = "project"
CONFIG = "config"
WAIVERS = "waivers"
SERVERS = "servers"
JOURNAL = "journal"
# Защищённые файлы по классам: шаблон сравнивается с хвостом пути, `*` совпадает и с `/`.
GUARDED: Dict[str, Tuple[str, ...]] = {
    PROJECT: (".harness/project.json",),
    WAIVERS: (".harness/mutation-waivers.json",),
    CONFIG: (
        *adapters.settings_files(),
        *(rule.agent for rule in RULES if rule.agent),
        ".harness/runtime-events.json",
        ".git/config",
        ".git/config.worktree",
        ".git/hooks/*",
        ".git/modules/*/config",
        ".git/modules/*/hooks/*",
        ".git/worktrees/*/config.worktree",
    ),
    SERVERS: adapters.mcp_files(),
    JOURNAL: (f"{journal.DECISIONS}*",),
}
# За ними следит снимок сессии. Настройки Git меняет он сам, список серверов — программы установки.
WATCHED = tuple(
    pattern
    for kind in (WAIVERS, CONFIG)
    for pattern in GUARDED[kind]
    if not pattern.startswith(".git/")
)
# Скомпилированные hooks: их Python читает вместо исходников.
COMPILED = f"**/__pycache__/*.{sys.implementation.cache_tag}.pyc"
DEFAULT_REASON = "hook-policy-protected"
PATH_FIELDS = ("file_path", "notebook_path")
# `harness allow <код>` под любым именем CLI и скрипт, которым отвечает Console.
HARNESS = re.compile(r"harness(?:\.py)?|harness\.bin\.harness")
CONSOLE_ANSWER = re.compile(r"(?:.+\.)?native_permission(?:\.py)?")
# The last known protected values of a session: `<session>.json`.
STATE_NAME = "harness-hook-state"
STATE_MAX_AGE_SECONDS = 24 * 3600
# Settings keys that decide which hooks run; the runtime itself writes the others (`permissions`).
SETTINGS_KEYS = ("disableAllHooks", "env", "hooks", "hooksConfig")
HOOKS_PATH = "core.hookspath"

Snapshot = Dict[str, str]  # protected value -> digest; an absent value has no entry


class Refusal(Exception):
    """Отказ с зарегистрированным reason_code и сообщением для агента."""

    def __init__(self, code: str, message: str, ask: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Отказ, который человек может снять ручным подтверждением.
        self.ask = ask


def classify(real: str) -> Optional[str]:
    """Класс защищаемого пути по хвосту уже разрешённого пути (регистр не различается)."""
    parts = [part.casefold() for part in Path(real).parts]
    for index, part in enumerate(parts):
        if not part.startswith("."):
            continue
        tail = "/".join(parts[index:])
        for kind, patterns in GUARDED.items():
            for pattern in map(str.casefold, patterns):
                # `dir/` совпадает с `dir/*`: каталог защищён вместе с содержимым.
                if fnmatchcase(tail, pattern) or fnmatchcase(f"{tail}/", pattern):
                    return kind
    return None


def _guarded(real: str, folders: List[Path]) -> Optional[str]:
    """Класс файла, который сессия с checkout-ами `folders` не меняет свободно."""
    path = Path(real)
    mine = any(folder in (path, *path.parents) for folder in folders)
    return classify(real) if mine or not checkouts.temporary(path) else None


def _files(root: Path, patterns: Tuple[str, ...]) -> Iterator[Path]:
    """Файлы checkout, которые совпадают с шаблонами."""
    for pattern in patterns:
        folder, _, name = pattern.rpartition("/")
        found = (root / folder).rglob("*") if name == "*" else root.glob(pattern)
        yield from (p for p in found if p.is_file() and "__pycache__" not in p.parts)


def _waivers_refusal() -> Refusal:
    return Refusal(
        DEFAULT_REASON,
        "файл .harness/mutation-waivers.json создаёт, меняет и удаляет только человек: запись "
        "подтверждает эквивалентность мутанта. Усиль тест или передай обоснование человеку.",
    )


def _config_refusal(real: str) -> Refusal:
    return Refusal(
        "agent-config-edit",
        f"настройки ИИ, Git и каталоги hooks агент не правит: {real}. Такие изменения делает человек.",
    )


def _servers_refusal(real: str) -> Refusal:
    return Refusal(
        "mcp-config-edit",
        f"файл называет программы, которые ИИ запустит сам, без проверки: {real}. Покажи человеку "
        "строку, которую нужно добавить, и для чего нужен этот сервер.",
    )


def _journal_refusal(real: str) -> Refusal:
    return Refusal(
        DEFAULT_REASON,
        f"журнал решений ведут сами hooks: {real}. Читать его можно, а изменить или удалить "
        "может только человек.",
    )


def _approval_refusal() -> Refusal:
    return Refusal(
        "self-approval",
        "на запрос hook-а отвечает только человек: в своём терминале (`harness allow <код>`), в "
        "Console или в вопросе самого ИИ. Назови ему код запроса и дождись ответа.",
    )


# Что бы они ни записали в файл настроек, прежних настроек в нём не останется.
SPOILS = frozenset({"find", "truncate"})


def _refuse_human_only(real: str, folders: List[Path]) -> None:
    """Отказ для пути, который агент не меняет ни при каком содержимом правки."""
    requests = approvals.directory(os.environ)
    if requests and Path(os.path.realpath(requests)) in (
        Path(real),
        *Path(real).parents,
    ):
        raise _approval_refusal()
    kind = _guarded(real, folders)
    if kind == CONFIG:
        raise _config_refusal(real)
    if kind == WAIVERS:
        raise _waivers_refusal()
    if kind == SERVERS:
        raise _servers_refusal(real)
    if kind == JOURNAL:
        raise _journal_refusal(real)


def _sets_hooks_path(call: GitCall) -> bool:
    """Меняет ли вызов git настройку `core.hooksPath`; чтение разрешено."""
    if call.action != "config" or call.idle:
        return False
    rest = [word.casefold() for word in call.words]
    if HOOKS_PATH not in rest or any(word.startswith("--get") for word in rest):
        return False
    value = rest[rest.index(HOOKS_PATH) + 1 :]
    return bool(value) or any(word.lstrip("-").startswith("unset") for word in rest)


def check_command(command: str, folders: List[Path], cwd: str) -> None:
    """Отказ, если команда отвечает на запрос вместо человека или отключает hooks проекта."""
    if any(map(_sets_hooks_path, git_calls(command))):
        raise _config_refusal("core.hooksPath")
    for argv in parse(command).commands:
        for index in positions(argv):
            name, rest = program(argv[index]), argv[index + 1 :]
            allows = HARNESS.fullmatch(name) and rest[:1] == ["allow"]
            answers = CONSOLE_ANSWER.fullmatch(name) and any(
                word.startswith("--request-") for word in rest
            )
            if allows or answers:
                raise _approval_refusal()
            if HARNESS.fullmatch(name) and rest[:1] == ["uninstall"]:
                named = [word for word in rest[1:] if not word.startswith("-")] or ["."]
                if Path(_real(named[0], cwd)) in folders:
                    raise _config_refusal("harness uninstall")


def check_shell_files(event: Event, folders: List[Path]) -> None:
    """Отказ, если команда сама пишет, удаляет защищённый файл или меняет его права."""
    requests = approvals.directory(os.environ)
    guarded: Optional[List[Tuple[Path, bool]]] = None
    for effect in file_effects.of(event):
        if effect.kind == file_effects.READS or effect.server:
            continue
        deletes = effect.kind == file_effects.DELETES or effect.by in SPOILS
        if effect.selects is None:
            _refuse_human_only(file_effects.real(effect), folders)
        elif requests and file_effects.touches(
            effect, Path(os.path.realpath(requests), "запрос")
        ):
            raise _approval_refusal()
        if not deletes and not effect.several:
            continue  # Что стало с `.harness/project.json`, покажет снимок.
        if guarded is None:
            guarded = [
                (file, patterns is GUARDED[PROJECT])
                for folder in folders
                for patterns in (GUARDED[PROJECT], WATCHED, GUARDED[SERVERS])
                for file in _files(folder, patterns)
            ]
        for file, project in guarded:
            if (deletes or not project) and file_effects.touches(effect, file):
                raise _config_refusal(str(file))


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
        return (text or "") + content if tool_input.get("append") else content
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


def check_file_tool(
    tool: str, tool_input: Dict[str, object], cwd: str, folders: List[Path]
) -> None:
    """Правка файла инструментом агента: отказ, если она трогает защищаемый путь."""
    raw = next(
        (tool_input[f] for f in PATH_FIELDS if isinstance(tool_input.get(f), str)), None
    )
    if not isinstance(raw, str) or not raw:
        raise Refusal(
            DEFAULT_REASON, "в вызове нет пути файла: правку нельзя проверить."
        )
    real = _real(raw, cwd)
    _refuse_human_only(real, folders)
    if _guarded(real, folders) == PROJECT:
        before_text = _read_text(real)
        _check_policies(before_text, _edited(tool, tool_input, before_text))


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


def check_patch_op(op: apply_patch_payload.FileOp, folders: List[Path]) -> None:
    """Операция патча с абсолютными путями: то же решение, что для Write/Edit по каждому пути.

    Для `.harness/project.json` защищённые ключи до и после вычисляются по семантике runtime:
    Add — содержимое патча, Delete и Move с файла — файла нет, Update — применённые чанки.
    """
    source = os.path.realpath(op.path)
    target = None if op.move_to is None else os.path.realpath(op.move_to)
    for real in (source, target):
        if real is not None:
            _refuse_human_only(real, folders)
    unknown = Refusal(
        "hook-policy-unparseable",
        "результат патча .harness/project.json нельзя вычислить заранее: перечитай файл и "
        "пришли патч, строки которого есть в файле, либо правь файл вручную.",
    )
    if _guarded(source, folders) == PROJECT:
        before_text = _read_text(source)
        if op.kind == "add":
            after_text: Optional[str] = op.content
        elif op.kind == "delete" or target is not None and target != source:
            after_text = None
        else:
            after_text = (
                None
                if before_text is None
                else apply_patch_payload.apply_update(before_text, op.chunks)
            )
            if after_text is None:
                raise unknown
        _check_policies(before_text, after_text)
    if target not in (None, source) and _guarded(str(target), folders) == PROJECT:
        source_text = _read_text(source)
        moved = (
            None
            if source_text is None
            else apply_patch_payload.apply_update(source_text, op.chunks)
        )
        if moved is None:
            raise unknown
        _check_policies(_read_text(str(target)), moved)


def check_apply_patch(payload: Dict[str, object], folders: List[Path]) -> None:
    """Payload apply_patch второго runtime: каждая операция патча проверяется отдельно."""
    try:
        ops = apply_patch_payload.operations(payload)
    except apply_patch_payload.PatchError as error:
        raise Refusal(
            apply_patch_payload.REASON, apply_patch_payload.detail(error)
        ) from None
    for op in ops:
        check_patch_op(op, folders)


def check_bash_patch(payload: object, command: str, folders: List[Path]) -> None:
    """Вызов apply_patch внутри Bash: его пути известны до запуска, как у инструмента файлов."""
    if "apply_patch" not in command and "applypatch" not in command:
        return
    if not apply_patch_payload.mentions_patch(command):
        return
    try:
        ops = apply_patch_payload.bash_operations(payload)
    except apply_patch_payload.PatchError as error:
        raise Refusal(
            apply_patch_payload.REASON, apply_patch_payload.detail(error)
        ) from None
    for op in ops or ():
        check_patch_op(op, folders)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest() if data else ""


def _executable(path: str) -> str:
    """Отметка бита исполнения: без него Git пропускает hook. В Windows бита нет."""
    return ":x" if os.name != "nt" and os.access(path, os.X_OK) else ""


def _file_bytes(path: str) -> bytes:
    """Содержимое обычного файла; пусто — файла нет, он пуст или это заглушка песочницы."""
    try:
        if not os.path.isfile(path):
            return b""
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return b"unreadable"


def _settings_digest(data: bytes) -> str:
    """Отпечаток ключей настроек, от которых зависит запуск hooks."""
    try:
        document = json.loads(data.decode("utf-8")) if data.strip() else {}
    except (ValueError, RecursionError):
        return _digest(data)
    if not isinstance(document, dict):
        return _digest(data)
    kept = {key: document[key] for key in SETTINGS_KEYS if key in document}
    return _digest(json.dumps(kept, sort_keys=True).encode("utf-8")) if kept else ""


def _snapshot(root: str) -> Snapshot:
    """Отпечатки защищённых значений checkout `root`."""
    found: Snapshot = {}
    config = _file_bytes(os.path.join(root, ".harness", "project.json"))
    if config:
        try:
            policies = _policies(config.decode("utf-8", "replace"), "сейчас")
        except Refusal:
            found[".harness/project.json"] = _digest(config)
        else:
            found["ключ hook_policy в .harness/project.json"] = _digest(
                (policies.hook_policy or "").encode("utf-8")
            )
            found["ключ quality_metrics.mutation в .harness/project.json"] = _digest(
                (policies.mutation or "").encode("utf-8")
            )
    compiled = Path(root, ".claude/hooks").glob(COMPILED)
    for path in (*_files(Path(root), WATCHED), *compiled):
        data = _file_bytes(str(path))
        if fnmatchcase(path.name, "settings*.json"):
            value = _settings_digest(data)
        else:
            value = _digest(data) + _executable(str(path))
        found[path.relative_to(root).as_posix()] = value
    return {name: value for name, value in found.items() if value}


def _own_bytecode(path: Path) -> bool:
    """Скомпилированный hook, который Python сам получил из исходника, или его больше нет."""
    if path.suffix != ".pyc":
        return False
    util, marshal = map(importlib.import_module, ("importlib.util", "marshal"))
    try:
        source = Path(util.source_from_cache(path))
        code = compile(source.read_bytes(), str(source), "exec", dont_inherit=True)
        return bool(marshal.loads(path.read_bytes()[16:]) == code)
    except FileNotFoundError:
        return True
    except (EOFError, OSError, SyntaxError, TypeError, ValueError):
        return False


def _state_dir(root: str) -> Path:
    """Каталог снимков: в каталоге git проекта, чтобы удаление `.harness` тоже было видно."""
    git = checkouts.git_dir(Path(root))
    if git is not None and git.is_dir():
        return git / STATE_NAME
    return Path(root) / ".harness" / ".sandboxes" / STATE_NAME


def _read_state(record: Path) -> Optional[Dict[str, Snapshot]]:
    """Снимок сессии по checkout; None — его нет или он не читается."""
    try:
        state = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    valid = isinstance(state, dict) and all(
        isinstance(values, dict) for values in state.values()
    )
    return state if valid else None


def _write_state(record: Path, state: Dict[str, Snapshot]) -> None:
    """Записать снимок сессии целиком и удалить давно не менявшиеся снимки других сессий."""
    temporary = record.with_name(f"{record.name}.{os.getpid()}.tmp")
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, record)
        for other in record.parent.iterdir():
            if time.time() - other.stat().st_mtime > STATE_MAX_AGE_SECONDS:
                other.unlink()
    except OSError:
        pass  # nothing to compare with: the file tools still refuse a direct edit


def _state_refusal(names: List[str], ask: bool) -> Refusal:
    listed = ", ".join(names[:5]) + (f" и ещё {len(names) - 5}" if names[5:] else "")
    advice = (
        "Если изменение нужное, подтверди команду (без запроса — повтори её), иначе верни файлы."
        if ask
        else "Останови работу и назови человеку это изменение и команду."
    )
    return Refusal(
        "hook-policy-changed",
        f"во время работы агента изменились защищённые настройки: {listed}. Их меняет только "
        f"человек. {advice}",
        ask=ask,
    )


def check_shell_state(payload: Dict[str, object], root: str, cwd: str) -> None:
    """Изменились ли защищённые значения с прошлой команды Bash этой сессии."""
    session = payload.get("session_id")
    name = re.sub(r"[^\w-]", "_", session)[:80] if isinstance(session, str) else "none"
    record = _state_dir(root) / f"{name}.json"
    before = _read_state(record)
    if before is None and not os.path.isdir(os.path.join(root, ".harness")):
        return
    known = before or {}
    after = payload.get("hook_event_name") == "PostToolUse"
    current = [] if after else map(str, checkouts.working(root, cwd))
    roots = dict.fromkeys([*known, *current])
    # A removed worktree has nothing left to protect.
    now = {path: _snapshot(path) for path in roots if os.path.isdir(path)}
    names = [
        value
        for path, values in now.items()
        if path in known
        for value in sorted({*known[path], *values})
        if known[path].get(value) != values.get(value)
        and not _own_bytecode(Path(path, value))
    ]
    if not after:
        _write_state(record, now)
    if names:
        raise _state_refusal(list(dict.fromkeys(names)), ask=not after)


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: агент не меняет настройки, от которых зависит защита."""
    payload = event.payload
    tool_input = payload["tool_input"]
    assert isinstance(tool_input, dict)
    cwd = event.text("cwd")
    own = checkouts.working(event.project, cwd)
    # Worktree задачи и основной checkout живут на одних hooks.
    folders = list(dict.fromkeys([*own, *map(checkouts.main, own)]))
    try:
        if event.tool == "apply_patch":
            check_apply_patch(payload, folders)
        elif event.profile == "shell":
            if event.name == "PreToolUse":
                command = event.field("command")
                check_command(command, folders, cwd)
                check_bash_patch(payload, command, folders)
                check_shell_files(event, folders)
            check_shell_state(payload, event.root, cwd)
        else:
            check_file_tool(event.tool, tool_input, cwd, folders)
    except Refusal as refusal:
        return Finding(refusal.message, refusal.code, refusal.ask)
    return None
