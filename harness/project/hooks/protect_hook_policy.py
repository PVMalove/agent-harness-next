#!/usr/bin/env python3
"""protect-hook-policy: критичный guard политики hooks и конфигурации hooks (issue #794).

Решение не зависит ни от профиля, ни от роли.

Инструменты файлов (Write, Edit, MultiEdit, NotebookEdit, apply_patch) называют путь и содержимое,
поэтому правка проверяется до записи:
- `.claude/settings*.json`, `.codex/hooks.json`, `.agents/hooks.json` и всё внутри каталогов
  `.claude/hooks` и `.codex/hooks` — блок;
- `.harness/project.json` — правка разрешена, только если разобранные ключи `hook_policy` и
  `quality_metrics.mutation` (issue #1636) до и после неё совпадают; JSON, который не разбирается до
  или после правки, и правка, результат которой нельзя вычислить, — блок;
- `.harness/mutation-waivers.json` — блок: подтверждённые эквивалентные мутанты ведёт человек;
- каталог запросов на одобрение (`approvals.py`) — блок: на запрос отвечает человек.

Bash: команда, которая отвечает на запрос вместо человека (`harness allow`, скрипт ответа Console),
запрещена до запуска. В остальном текст команды не разбирается, проверяется её результат. У сессии один снимок защищённых значений
(`_snapshot`) корня проекта и каждого checkout, из которого она запускала команды. После команды
(PostToolUse) hook сравнивает его с файлами. Изменение — отказ: команда уже выполнена, сообщение
получает агент. Следующая команда один раз спрашивает человека (`ask`), и дальше исходным считается
новое состояние. Перед каждой командой сравнение то же, поэтому изменение находится и после неудачной
или фоновой команды, и в runtime без PostToolUse. Файлы hook не откатывает.

Остаточные ограничения: изменение видно только после команды; команда может удалить сам снимок (он
лежит в каталоге git, `_state_dir`); если снимок нельзя записать, сравнивать нечего, и команда
разрешена.
"""

from __future__ import annotations

import fnmatch
import hashlib
import importlib
import json
import os
import re
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional, Tuple

# .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
sys.dont_write_bytecode = True
if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload, approvals, pr_commands
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    import approvals
    import pr_commands
    from guard_rules import Finding

PROJECT = "project"
CONFIG = "config"
WAIVERS = "waivers"
DEFAULT_REASON = "hook-policy-protected"
PATH_FIELDS = ("file_path", "notebook_path")
# `harness allow <код>` под любым именем CLI и скрипт, которым отвечает Console.
HARNESS = re.compile(r"harness(?:\.py)?|harness\.bin\.harness")
CONSOLE_ANSWER = re.compile(r"(?:.+\.)?native_permission(?:\.py)?")
# The last known protected values of a session: `<session>.json`.
STATE_NAME = "harness-hook-state"
STATE_MAX_AGE_SECONDS = 24 * 3600
# Settings keys that decide which hooks run; the runtime itself writes the others (`permissions`).
SETTINGS_KEYS = ("disableAllHooks", "env", "hooks")
HOOK_DIRS = (os.path.join(".claude", "hooks"), os.path.join(".codex", "hooks"))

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
    return None


def _waivers_refusal() -> Refusal:
    return Refusal(
        DEFAULT_REASON,
        "файл .harness/mutation-waivers.json создаёт, меняет и удаляет только человек: запись "
        "подтверждает эквивалентность мутанта. Усиль тест или передай обоснование человеку.",
    )


def _config_refusal(real: str) -> Refusal:
    return Refusal(
        "agent-config-edit",
        "настройки hooks (.claude/settings*.json, .codex/hooks.json) и каталоги hooks "
        f"агент не правит: {real}. Такие изменения делает человек.",
    )


def _approval_refusal() -> Refusal:
    return Refusal(
        "self-approval",
        "на запрос hook-а отвечает только человек: в своём терминале (`harness allow <код>`), в "
        "Console или в вопросе самого ИИ. Назови ему код запроса и дождись ответа.",
    )


def _refuse_human_only(real: str) -> None:
    """Отказ для пути, который агент не меняет ни при каком содержимом правки."""
    kind = classify(real)
    if kind == CONFIG:
        raise _config_refusal(real)
    if kind == WAIVERS:
        raise _waivers_refusal()
    requests = approvals.directory(os.environ)
    if requests and Path(os.path.realpath(requests)) in Path(real).parents:
        raise _approval_refusal()


def check_answer(command: str) -> None:
    """Отказ, если команда отвечает на запрос hook-а вместо человека."""
    for argv in pr_commands.runs(command).commands:
        for index in pr_commands.positions(argv):
            name, rest = pr_commands.program(argv[index]), argv[index + 1 :]
            allows = HARNESS.fullmatch(name) and rest[:1] == ["allow"]
            answers = CONSOLE_ANSWER.fullmatch(name) and any(
                word.startswith("--request-") for word in rest
            )
            if allows or answers:
                raise _approval_refusal()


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
    """Разбор apply_patch: импортируется только для патча, первый runtime его не требует."""
    return importlib.import_module("apply_patch_payload")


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


def check_bash_patch(payload: object, command: str) -> None:
    """Вызов apply_patch внутри Bash: его пути известны до запуска, как у инструмента файлов."""
    if "apply_patch" not in command and "applypatch" not in command:
        return
    adapter = _patch_adapter()
    if not adapter.mentions_patch(command):
        return
    try:
        ops = adapter.bash_operations(payload)
    except adapter.PatchError as error:
        raise Refusal(adapter.REASON, adapter.detail(error)) from None
    for op in ops or ():
        check_patch_op(op)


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
    for relative in (
        ".harness/mutation-waivers.json",
        ".codex/hooks.json",
        ".agents/hooks.json",
    ):
        found[relative] = _digest(_file_bytes(os.path.join(root, relative)))
    for settings in (Path(root) / ".claude").glob("settings*.json"):
        found[f".claude/{settings.name}"] = _settings_digest(_file_bytes(str(settings)))
    for directory in HOOK_DIRS:
        for folder, folders, names in os.walk(os.path.join(root, directory)):
            folders[:] = [name for name in folders if name != "__pycache__"]
            for name in names:
                path = os.path.join(folder, name)
                relative = os.path.relpath(path, root).replace(os.sep, "/")
                found[relative] = _digest(_file_bytes(path)) + _executable(path)
    return {name: value for name, value in found.items() if value}


def _roots(root: str, cwd: str) -> List[str]:
    """Корень проекта и checkout, в котором стоит `cwd` (например, worktree задачи)."""
    current = Path(os.path.realpath(cwd))
    checkout = next(
        (path for path in (current, *current.parents) if (path / ".git").exists()),
        None,
    )
    return list(dict.fromkeys([root] + ([str(checkout)] if checkout else [])))


def _state_dir(root: str) -> Path:
    """Каталог снимков: в каталоге git проекта, чтобы удаление `.harness` тоже было видно."""
    git = Path(root) / ".git"
    try:
        if git.is_file():  # a linked worktree
            git = git.parent / git.read_text(encoding="utf-8").split(":", 1)[1].strip()
    except (OSError, ValueError, IndexError):
        pass
    if git.is_dir():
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
    roots = list(known) if after else list(dict.fromkeys([*known, *_roots(root, cwd)]))
    # A removed worktree has nothing left to protect.
    now = {path: _snapshot(path) for path in roots if os.path.isdir(path)}
    names = [
        value
        for path, values in now.items()
        if path in known
        for value in sorted({*known[path], *values})
        if known[path].get(value) != values.get(value)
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
    try:
        if event.tool == "apply_patch":
            check_apply_patch(payload)
        elif event.profile == "shell":
            if event.name == "PreToolUse":
                check_answer(event.field("command"))
                check_bash_patch(payload, event.field("command"))
            check_shell_state(payload, event.root, event.text("cwd"))
        else:
            check_file_tool(event.tool, tool_input, event.text("cwd"))
    except Refusal as refusal:
        return Finding(refusal.message, refusal.code, refusal.ask)
    return None
