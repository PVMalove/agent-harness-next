"""Слияние managed hook-записей файла настроек runtime с записями пользователя.

Модуль чистый: без файлового ввода-вывода и печати, только стандартная библиотека. Он
поставляется вместе с пакетом `harness/health/`, поэтому из остального `harness` импортирует
только `harness.json_types`.
Чтение и запись файлов, шаблоны и отчёт установки остаются в `harness/bin/harness.py`.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from harness.json_types import JsonObject

from .runtime_contract import (
    ANTIGRAVITY_HOOK_BLOCK,
    ANTIGRAVITY_SUPPORT as ANTIGRAVITY_HOOK_SUPPORT,
    CODEX_HOOK_SUPPORT,
    GEMINI_SUPPORT as GEMINI_HOOK_SUPPORT,
    RUNTIME_HOOK_DRIVER_BY_RUNTIME,
    RUNTIME_HOOK_DRIVERS,
    EventTool,
)

_FLAT_ANTIGRAVITY_EVENTS = frozenset(
    {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}
)


HOOKS_DIR = ".claude/hooks"
HOOKS_PATH_KEY = "core.hookspath"
_GIT_SETTING = re.compile(r"GIT_CONFIG_(?:COUNT|KEY_\d+|VALUE_\d+)")


def render_settings(template: bytes, repo: Path) -> bytes:
    """Шаблон настроек runtime с абсолютным путём hooks проекта вместо `{{HOOKS_DIR}}`.

    Относительный `core.hooksPath` Git считал бы от каждого чужого репозитория, а не от проекта."""
    path = (repo.resolve() / HOOKS_DIR).as_posix()
    return template.replace(b"{{HOOKS_DIR}}", json.dumps(path)[1:-1].encode("ascii"))


def git_settings(env: JsonObject) -> list[tuple[str, str]] | None:
    """Пары `GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` в порядке Git; None — набор повреждён."""
    present = {name for name in env if _GIT_SETTING.fullmatch(name)}
    if not present:
        return []
    count = env.get("GIT_CONFIG_COUNT")
    if not isinstance(count, str) or not count.isdecimal():
        return None
    names = [
        (f"GIT_CONFIG_KEY_{n}", f"GIT_CONFIG_VALUE_{n}") for n in range(int(count))
    ]
    if present != {"GIT_CONFIG_COUNT", *(name for pair in names for name in pair)}:
        return None
    pairs = [(env[key], env[value]) for key, value in names]
    return [(str(key), str(value)) for key, value in pairs]


def merge_git_settings(env: JsonObject, template: JsonObject) -> JsonObject | None:
    """`env` проекта с настройками Git из шаблона; None — набор проекта повреждён.

    Значения проекта остаются. `core.hooksPath` харнесса стоит последним, потому что Git берёт
    последнее значение, а `git_hook.py` сам запускает hook из предыдущего. Прежний путь харнесса
    (относительный или до переноса проекта) заменяется."""
    own, wanted = git_settings(env), git_settings(template)
    if own is None or not wanted:
        return None
    pairs = [
        (key, value)
        for key, value in own
        if key.lower() != HOOKS_PATH_KEY
        or not value.replace("\\", "/").rstrip("/").endswith(HOOKS_DIR)
    ]
    present = {key.lower() for key, _ in pairs}
    pairs += [
        (key, value)
        for key, value in wanted
        if key.lower() == HOOKS_PATH_KEY or key.lower() not in present
    ]
    merged: JsonObject = {
        name: value for name, value in env.items() if not _GIT_SETTING.fullmatch(name)
    }
    merged["GIT_CONFIG_COUNT"] = str(len(pairs))
    for index, (key, value) in enumerate(pairs):
        merged[f"GIT_CONFIG_KEY_{index}"] = key
        merged[f"GIT_CONFIG_VALUE_{index}"] = value
    return merged


def _container_key(document: JsonObject) -> str:
    if "hooks" not in document and ANTIGRAVITY_HOOK_BLOCK in document:
        return ANTIGRAVITY_HOOK_BLOCK
    return "hooks"


def _is_flat_event(root_key: str, event: str) -> bool:
    return root_key == ANTIGRAVITY_HOOK_BLOCK and event in _FLAT_ANTIGRAVITY_EVENTS


def entry_digest(event: str, matcher: str, handler: JsonObject) -> str:
    """Отпечаток тройки (событие, matcher, handler): sha256 канонического JSON."""
    canonical = json.dumps(
        {"event": event, "matcher": matcher, "hook": handler},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# Путь managed-скрипта в команде handler: первый `.claude/hooks/<имя>` после разделителя.
_SCRIPT_PATH = re.compile(
    r"(?:^|[\s\"'/=])\.claude/hooks/([A-Za-z0-9][A-Za-z0-9._-]*)(?=[\"'\s]|$)"
)

Triple = tuple[str, str, JsonObject]


@dataclass(frozen=True)
class HookConflict:
    """Managed handler, изменённый пользователем: остаётся без изменений."""

    event: str
    matcher: str
    script: str


@dataclass(frozen=True)
class HookMerge:
    """Итог слияния: новый документ и счётчики по единицам (событие, скрипт).

    `problem` не пуст, когда документ нельзя слить; тогда `document` равен None.
    """

    document: JsonObject | None
    changed: bool
    added: int = 0
    replaced: int = 0
    current: int = 0
    user: int = 0
    conflicts: tuple[HookConflict, ...] = ()
    problem: str | None = None


def script_name(handler: object) -> str | None:
    """Имя hook-скрипта из `command` handler; None, если команда не ссылается на `.claude/hooks/`."""
    if not isinstance(handler, dict):
        return None
    command = handler.get("command")
    match = _SCRIPT_PATH.search(command) if isinstance(command, str) else None
    return match.group(1) if match else None


# hook_id, который скрипт передаёт конверту: `hook_response.py" run <hook_id> ` или, через общий
# фрагмент, `. "$(dirname "$0")/hook-envelope.sh" <hook_id>` в конце строки.
_ENVELOPE_RUN = re.compile(
    r'hook_response\.py" run ([a-z][a-z0-9-]*) '
    r'|hook-envelope\.sh" ([a-z][a-z0-9-]*)(?=\s|$)'
)


def envelope_hook_ids(source: str) -> frozenset[str] | None:
    """Ключи-строки верхнеуровневого `HOOKS` модуля конверта; код модуля не исполняется.

    None — модуль не разбирается или `HOOKS` со словарём в нём нет."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        else:
            continue
        if "HOOKS" in names and isinstance(node.value, ast.Dict):
            return frozenset(
                key.value
                for key in node.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            )
    return None


def script_envelope_id(source: str) -> str | None:
    """hook_id, с которым hook-скрипт вызывает конверт; None — скрипт конверт не вызывает."""
    match = _ENVELOPE_RUN.search(source)
    return (match.group(1) or match.group(2)) if match else None


def without_scripts(template: JsonObject, scripts: Collection[str]) -> JsonObject:
    """Копия шаблона без handler-ов скриптов `scripts`; опустевшие группы и события удаляются."""
    result = copy.deepcopy(template)
    root_key = _container_key(result)
    hooks = result.get(root_key)
    if not scripts or not isinstance(hooks, dict):
        return result
    for event in list(hooks):
        if root_key == ANTIGRAVITY_HOOK_BLOCK and event == "enabled":
            continue
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        if _is_flat_event(root_key, event):
            kept_flat = [
                handler for handler in groups if script_name(handler) not in scripts
            ]
            if kept_flat:
                hooks[event] = kept_flat
            else:
                del hooks[event]
            continue
        kept: list[object] = []
        for group in groups:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                group["hooks"] = [
                    handler
                    for handler in group["hooks"]
                    if script_name(handler) not in scripts
                ]
                if not group["hooks"]:
                    continue
            kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    return result


def _groups(
    document: JsonObject, *, root_key: str | None = None
) -> dict[str, list[JsonObject]] | str:
    """Событие -> группы документа; строка — причина, по которой форма `hooks` не подходит."""
    key = root_key if root_key is not None else _container_key(document)
    hooks = document.get(key, {})
    if not isinstance(hooks, dict):
        return f"`{key}` must be an object"
    result: dict[str, list[JsonObject]] = {}
    for event, groups in hooks.items():
        if key == ANTIGRAVITY_HOOK_BLOCK and event == "enabled":
            if not isinstance(groups, bool):
                return f"`{key}.enabled` must be a boolean"
            continue
        if not isinstance(groups, list):
            return f"`{key}.{event}` must be a list"
        if _is_flat_event(key, event):
            for handler in groups:
                if not isinstance(handler, dict):
                    return f"`{key}.{event}` handlers must be objects"
        else:
            for group in groups:
                if not isinstance(group, dict) or not isinstance(
                    group.get("hooks"), list
                ):
                    return f"`{key}.{event}` groups must be objects with a `hooks` list"
                if not isinstance(group.get("matcher", ""), str):
                    return f"`{key}.{event}` matcher must be a string"
        result[event] = groups
    return result


def _triples(
    groups: dict[str, list[JsonObject]], *, root_key: str = "hooks"
) -> list[tuple[str, str, JsonObject]]:
    """Все handler-ы документа как (событие, matcher, handler) в порядке файла."""
    triples: list[tuple[str, str, JsonObject]] = []
    for event, event_groups in groups.items():
        if _is_flat_event(root_key, event):
            for handler in event_groups:
                if isinstance(handler, dict):
                    triples.append((event, "", handler))
        else:
            for group in event_groups:
                for handler in group["hooks"]:
                    if isinstance(handler, dict):
                        triples.append((event, str(group.get("matcher", "")), handler))
    return triples


def template_digests(template: JsonObject) -> tuple[str, ...]:
    """Отпечатки всех managed-троек шаблона: их harness пишет в файл и добавляет к базе."""
    root_key = _container_key(template)
    groups = _groups(template, root_key=root_key)
    if isinstance(groups, str):
        raise ValueError(f"hook template is invalid: {groups}")
    return tuple(
        sorted(
            {
                entry_digest(*triple)
                for triple in _triples(groups, root_key=root_key)
                if script_name(triple[2]) is not None
            }
        )
    )


def merge_hooks(
    document: object, template: JsonObject, baseline: Collection[str]
) -> HookMerge:
    """Слить managed hook-записи шаблона в документ, не трогая записи пользователя.

    Единица слияния — (событие, скрипт) из шаблона. Если handler-ы документа в единице равны
    шаблону, она актуальна. Если каждый из них входит в шаблон или в `baseline` (отпечатки
    всего, что harness когда-либо записал), единица заменяется шаблонной. Иначе пользователь
    изменил managed-запись: это конфликт, единица остаётся как есть.
    """
    if not isinstance(document, dict):
        return HookMerge(None, False, problem="settings must be a JSON object")
    root_key = _container_key(template)
    existing = _groups(document, root_key=root_key)
    if isinstance(existing, str):
        return HookMerge(None, False, problem=existing)
    wanted = _groups(template, root_key=root_key)
    if isinstance(wanted, str):
        raise ValueError(f"hook template is invalid: {wanted}")

    units: dict[tuple[str, str], list[Triple]] = {}
    for event, matcher, handler in _triples(wanted, root_key=root_key):
        script = script_name(handler)
        if script is not None:
            units.setdefault((event, script), []).append((event, matcher, handler))
    allowed = set(baseline) | set(template_digests(template))

    result = copy.deepcopy(document)
    result_groups = _groups(result, root_key=root_key)
    assert isinstance(result_groups, dict)
    present: dict[tuple[str, str], list[Triple]] = {}
    for event, matcher, handler in _triples(result_groups, root_key=root_key):
        script = script_name(handler)
        if (event, script) in units and script is not None:
            present.setdefault((event, script), []).append((event, matcher, handler))
    user = sum(
        1
        for event, _, handler in _triples(result_groups, root_key=root_key)
        if (event, script_name(handler)) not in units
    )

    counts = {"added": 0, "replaced": 0, "current": 0}
    conflicts: list[HookConflict] = []
    inserts: list[tuple[str, str, JsonObject]] = []
    removals: list[JsonObject] = []
    for key, template_triples in units.items():
        found = present.get(key, [])
        found_digests = Counter(entry_digest(*triple) for triple in found)
        if found_digests == Counter(entry_digest(*t) for t in template_triples):
            counts["current"] += 1
        elif all(digest in allowed for digest in found_digests):
            counts["replaced" if found else "added"] += 1
            removals.extend(handler for _, _, handler in found)
            inserts.extend(template_triples)
        else:
            for event, matcher, handler in found:
                if entry_digest(event, matcher, handler) not in allowed:
                    conflict = HookConflict(event, matcher, key[1])
                    if conflict not in conflicts:
                        conflicts.append(conflict)

    container = result.get(root_key)
    for event in list(result_groups):
        if _is_flat_event(root_key, event):
            kept_handlers = [
                handler
                for handler in result_groups[event]
                if not any(handler is removed for removed in removals)
            ]
            if kept_handlers or not result_groups[event]:
                result_groups[event] = kept_handlers
                if isinstance(container, dict):
                    container[event] = kept_handlers
            else:
                del result_groups[event]
                if isinstance(container, dict):
                    container.pop(event, None)
            continue
        kept_groups = []
        for group in result_groups[event]:
            before = len(group["hooks"])
            group["hooks"] = [
                handler
                for handler in group["hooks"]
                if not any(handler is removed for removed in removals)
            ]
            if group["hooks"] or len(group["hooks"]) == before:
                kept_groups.append(group)
        if kept_groups or not result_groups[event]:
            result_groups[event] = kept_groups
            if isinstance(container, dict):
                container[event] = kept_groups
        else:
            del result_groups[event]
            if isinstance(container, dict):
                container.pop(event, None)
    for event, matcher, handler in inserts:
        event_groups = result_groups.get(event)
        if event_groups is None:
            event_groups = []
            hooks_value = result.setdefault(root_key, {})
            assert isinstance(hooks_value, dict)
            hooks_value[event] = event_groups
            result_groups[event] = event_groups
        if _is_flat_event(root_key, event):
            event_groups.append(copy.deepcopy(handler))
            continue
        target = next(
            (g for g in event_groups if str(g.get("matcher", "")) == matcher), None
        )
        if target is None:
            target = _template_group(wanted, event, matcher)
            event_groups.append(target)
        target["hooks"].append(copy.deepcopy(handler))

    return HookMerge(
        document=result,
        changed=result != document,
        added=counts["added"],
        replaced=counts["replaced"],
        current=counts["current"],
        user=user,
        conflicts=tuple(conflicts),
    )


def _template_group(
    wanted: dict[str, list[JsonObject]], event: str, matcher: str
) -> JsonObject:
    """Пустая группа с теми же ключами, что у группы шаблона для (событие, matcher)."""
    for group in wanted.get(event, []):
        if str(group.get("matcher", "")) == matcher:
            return {
                key: copy.deepcopy(value)
                for key, value in group.items()
                if key != "hooks"
            } | {"hooks": []}
    return {"matcher": matcher, "hooks": []}


@dataclass(frozen=True)
class HookSpec:
    """Строка матрицы hooks (ADR 0024, раздел 2a): какой скрипт, на каком событии и инструментах.

    `out_of_hook` — проверка вне hook, которая защищает, если runtime не доставляет событие;
    None — столбец «Проверка вне hook» равен «нет». `wiring` — где hook подключён: в файле
    настроек runtime или во frontmatter агента. `apply_patch` — hook понимает payload
    `apply_patch` (адаптер `apply_patch_payload.py`), поэтому runtime, который доставляет только
    `apply_patch`, доставляет ему и Write/Edit (`PATCH_TOOLS`). `runtimes` — runtime, которым hook
    поставляется: `runtime-autostart` (ADR 0031) только у Claude Code, остальные — у обоих.
    """

    hook_id: str
    script: str
    event: str
    tools: tuple[str, ...]
    critical: bool
    out_of_hook: str | None = None
    wiring: Literal["settings", "agent"] = "settings"
    apply_patch: bool = False
    runtimes: tuple[str, ...] = ("claude", "codex", "gemini", "antigravity")


# Инструменты первого runtime, которые второй runtime присылает одним `apply_patch`.
PATCH_TOOLS = ("Write", "Edit")
# Критичность каждой строки сверяет tests/health/test_hooks_policy_check.py
# (test_hook_catalog_agrees_with_the_response_envelope) с `HOOKS` из
# harness/project/hooks/hook_response.py; проводку и состав второго runtime —
# test_hook_catalog_agrees_with_the_templates с шаблонами и `CODEX_SUPPORT`.
HOOK_CATALOG: tuple[HookSpec, ...] = (
    HookSpec(
        "protect-hook-policy",
        "protect-hook-policy.sh",
        "PreToolUse",
        ("Bash", "Write", "Edit", "MultiEdit", "NotebookEdit"),
        True,
        "hook_policy_sha256 в brief",
        apply_patch=True,
    ),
    # Сравнение защищённых настроек после команды; в других runtime его делает следующая команда.
    HookSpec(
        "protect-hook-policy",
        "protect-hook-policy.sh",
        "PostToolUse",
        ("Bash",),
        True,
        "hook_policy_sha256 в brief",
        runtimes=("claude",),
    ),
    HookSpec(
        "block-public-attribution",
        "block-public-attribution.sh",
        "PreToolUse",
        ("Bash",),
        True,
        "CI check_public_metadata.py",
    ),
    HookSpec(
        "block-direct-master",
        "block-direct-master.sh",
        "PreToolUse",
        ("Bash",),
        True,
        "dispatch publish пушит только ветку batch",
    ),
    HookSpec("block-pr-merge", "block-pr-merge.sh", "PreToolUse", ("Bash",), True),
    HookSpec(
        "check-branch-name",
        "check-branch-name.sh",
        "PreToolUse",
        ("Bash",),
        True,
        "batch create по branch_pattern",
    ),
    HookSpec(
        "require-qa-gate",
        "require-qa-gate.sh",
        "PreToolUse",
        ("Bash",),
        True,
        "qa_evidence_verify",
    ),
    HookSpec(
        "block-dangerous-git",
        "block-dangerous-git.sh",
        "PreToolUse",
        ("Bash",),
        True,
    ),
    HookSpec(
        "block-scratch-outside-docs-tasks",
        "block-scratch-outside-docs-tasks.sh",
        "PreToolUse",
        ("Write", "Edit"),
        True,
        apply_patch=True,
    ),
    HookSpec(
        "check-worktree-branch-name",
        "check-worktree-branch-name.sh",
        "PreToolUse",
        ("EnterWorktree",),
        True,
        "batch create по branch_pattern",
    ),
    HookSpec(
        "test-author-guard",
        "test-author-guard.py",
        "PreToolUse",
        ("Write", "Edit", "Bash"),
        True,
        wiring="agent",
        apply_patch=True,
    ),
    HookSpec(
        "require-bounded-check",
        "require-bounded-check.sh",
        "PreToolUse",
        ("Bash",),
        False,
        "VerificationPlan",
    ),
    HookSpec(
        "count-skill-usage", "count-skill-usage.sh", "PreToolUse", ("Skill",), False
    ),
    HookSpec(
        "mark-qa-gate-passed", "mark-qa-gate-passed.sh", "PostToolUse", ("Bash",), False
    ),
    # Advisory-hooks ChangeImpact (ADR 0024, раздел 2a). Инструмент `*` обозначает событие без
    # инструмента (Stop, SubagentStop): его покрывает группа без matcher.
    HookSpec(
        "impact-first-touch",
        "impact-first-touch.sh",
        "PreToolUse",
        ("Write", "Edit", "MultiEdit", "NotebookEdit"),
        False,
        "ChangeImpact-gate по ADR 0023",
        apply_patch=True,
    ),
    HookSpec(
        "sensitive-path-recheck",
        "sensitive-path-recheck.sh",
        "PreToolUse",
        ("Write", "Edit", "MultiEdit", "NotebookEdit"),
        False,
        "граница strict (dispatch propose, qa run, publish)",
        apply_patch=True,
    ),
    HookSpec(
        "targeted-check-reminder",
        "targeted-check-reminder.sh",
        "PreToolUse",
        ("Write", "Edit", "MultiEdit", "NotebookEdit"),
        False,
        "сверка checks_run",
        apply_patch=True,
    ),
    HookSpec(
        "targeted-check-reminder",
        "targeted-check-reminder.sh",
        "Stop",
        ("*",),
        False,
        "сверка checks_run",
    ),
    HookSpec(
        "targeted-check-reminder",
        "targeted-check-reminder.sh",
        "SubagentStop",
        ("*",),
        False,
        "сверка checks_run",
    ),
    # Автозапуск runtime (ADR 0031): только Claude Code; вне hook — remedy `[runtime_unavailable]`.
    *(
        HookSpec(
            "runtime-autostart",
            "runtime-autostart.sh",
            event,
            tools,
            False,
            "remedy [runtime_unavailable]",
            runtimes=("claude",),
        )
        for event, tools in (
            ("PreToolUse", ("Bash",)),
            ("Stop", ("*",)),
            ("SubagentStop", ("*",)),
        )
    ),
)

# События и инструменты, которые доставляет runtime: все строки каталога.
CLAUDE_SUPPORT: frozenset[EventTool] = frozenset(
    (spec.event, tool) for spec in HOOK_CATALOG for tool in spec.tools
)
CODEX_SUPPORT: frozenset[EventTool] = CODEX_HOOK_SUPPORT
GEMINI_SUPPORT: frozenset[EventTool] = GEMINI_HOOK_SUPPORT
ANTIGRAVITY_SUPPORT: frozenset[EventTool] = ANTIGRAVITY_HOOK_SUPPORT


@dataclass(frozen=True)
class RuntimeAdapter:
    """Адаптер runtime: файл hooks, его шаблон и запись в каталоге интеграций.

    `support` — пары (событие, инструмент), которые runtime доставляет hooks; None — не
    подтверждено по первичному источнику.
    """

    runtime: str
    config: str
    template: str
    integration_id: str
    verify: str
    support: frozenset[EventTool] | None


ADAPTERS: tuple[RuntimeAdapter, ...] = tuple(
    RuntimeAdapter(
        runtime=driver.runtime,
        config=driver.config,
        template=driver.template,
        integration_id=driver.integration_id,
        verify=driver.verify,
        support=CLAUDE_SUPPORT if driver.runtime == "claude" else driver.support,
    )
    for driver in RUNTIME_HOOK_DRIVERS
)


def matcher_covers(matcher: str, tool: str) -> bool:
    """Покрывает ли matcher группы инструмент: пустой и `*` — все, иначе regex целиком."""
    if matcher in ("", "*"):
        return True
    try:
        return re.fullmatch(matcher, tool) is not None
    except re.error:
        return False


def is_wired(
    document: JsonObject,
    spec: HookSpec,
    tool: str,
    runtime: str | None = None,
) -> bool:
    """Подключён ли скрипт `spec` на событии для инструмента `tool` в документе настроек."""
    root_key = (
        ANTIGRAVITY_HOOK_BLOCK if runtime == "antigravity" else _container_key(document)
    )
    groups = _groups(document, root_key=root_key)
    if isinstance(groups, str):
        return False
    expected_event, expected_tool = (spec.event, tool)
    if runtime is not None and runtime in RUNTIME_HOOK_DRIVER_BY_RUNTIME:
        expected_event, expected_tool = RUNTIME_HOOK_DRIVER_BY_RUNTIME[
            runtime
        ].native_event_tool(spec.event, tool)
    return any(
        matcher_covers(matcher, expected_tool) and script_name(handler) == spec.script
        for event, matcher, handler in _triples(groups, root_key=root_key)
        if event == expected_event
    )


def installed_bindings(document: JsonObject, script: str) -> list[tuple[str, str, str]]:
    """Return event, matcher and managed-entry digest for the configured script."""
    root_key = _container_key(document)
    groups = _groups(document, root_key=root_key)
    if isinstance(groups, str):
        raise ValueError(groups)
    return [
        (event, matcher, entry_digest(event, matcher, handler))
        for event, matcher, handler in _triples(groups, root_key=root_key)
        if script_name(handler) == script
    ]


def supported_tools(
    spec: HookSpec,
    support: frozenset[EventTool] | None,
    runtime: str | None = None,
) -> tuple[str, ...]:
    """Инструменты `spec`, на которых runtime доставляет событие hook-а.

    Write и Edit считаются доставленными и тогда, когда runtime доставляет `apply_patch`, а hook
    понимает его payload (`spec.apply_patch`). Runtime `runtime`, которому hook не поставляется
    (`spec.runtimes`), не получает ни одного инструмента.
    """
    if support is None or (runtime is not None and runtime not in spec.runtimes):
        return ()
    patch = spec.apply_patch and (spec.event, "apply_patch") in support
    return tuple(
        tool
        for tool in spec.tools
        if (spec.event, tool) in support or (patch and tool in PATCH_TOOLS)
    )


def critical_wiring(
    document: JsonObject,
    support: frozenset[EventTool] | None,
    runtime: str | None = None,
) -> tuple[int, int, tuple[str, ...]]:
    """(подключено, всего, id неподключённых) среди критических hooks файла настроек.

    Считаются критические hooks, подключаемые в файле настроек, у которых runtime доставляет
    хотя бы один инструмент. Hook подключён, когда покрыт каждый такой инструмент каждого его
    события.
    """
    specs = [
        (spec, tools)
        for spec in HOOK_CATALOG
        if spec.critical
        and spec.wiring == "settings"
        and (tools := supported_tools(spec, support, runtime))
    ]
    hook_ids = {spec.hook_id for spec, _ in specs}
    missing = tuple(
        dict.fromkeys(
            spec.hook_id
            for spec, tools in specs
            if not all(
                is_wired(document, spec, tool, runtime=runtime) for tool in tools
            )
        )
    )
    return len(hook_ids) - len(missing), len(hook_ids), missing
