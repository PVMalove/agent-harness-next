"""Файл настроек ИИ: слияние записей harness с записями пользователя и проверка подключения.

Модуль чистый: без файлового ввода-вывода и печати, только стандартная библиотека. Он
поставляется вместе с пакетом `harness/health/`, поэтому из остального `harness` импортирует
только `harness.json_types`. Что подключать, говорят правила и адаптеры ИИ (`hook_catalog.py`),
чтение и запись файлов и отчёт установки остаются в `harness/bin/harness.py`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from harness.json_types import JsonObject

from .hook_catalog import HOOKS_DIR, RETIRED_HOOKS, rules

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter
    from harness.project.hooks.guard_rules import Rule

HOOKS_PATH_KEY = "core.hookspath"
_GIT_SETTING = re.compile(r"GIT_CONFIG_(?:COUNT|KEY_\d+|VALUE_\d+)")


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
# Вызов единого входа: `guard.sh <ИИ> <событие>`.
_GUARD_CALL = re.compile(
    r"\.claude/hooks/guard\.sh[\"']?\s+([a-z0-9_-]+)\s+([A-Za-z]+)(?=[\s;\"']|$)"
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

    `retired` — сколько записей о выбывших скриптах убрано. `problem` не пуст, когда документ
    нельзя слить; тогда `document` равен None.
    """

    document: JsonObject | None
    changed: bool
    added: int = 0
    replaced: int = 0
    current: int = 0
    user: int = 0
    retired: int = 0
    conflicts: tuple[HookConflict, ...] = ()
    problem: str | None = None


def _command(handler: object) -> str:
    command = handler.get("command") if isinstance(handler, dict) else None
    return command if isinstance(command, str) else ""


def script_name(handler: object) -> str | None:
    """Имя hook-скрипта из `command` handler; None, если команда не ссылается на `.claude/hooks/`."""
    match = _SCRIPT_PATH.search(_command(handler))
    return match.group(1) if match else None


def guard_call(handler: object) -> tuple[str, str] | None:
    """(ИИ, событие), с которыми handler вызывает `guard.sh`; None — команда другая."""
    match = _GUARD_CALL.search(_command(handler))
    return (match.group(1), match.group(2)) if match else None


def _groups(
    document: JsonObject, adapter: Adapter
) -> dict[str, list[JsonObject]] | str:
    """Событие -> записи документа; строка — причина, по которой раздел hooks не подходит."""
    key = adapter.hooks_key
    hooks = document.get(key, {})
    if not isinstance(hooks, dict):
        return f"`{key}` must be an object"
    result: dict[str, list[JsonObject]] = {}
    for event, groups in hooks.items():
        # Именованный блок hooks (Antigravity) выключается своим `enabled`; это не событие.
        if key != "hooks" and event == "enabled":
            if not isinstance(groups, bool):
                return f"`{key}.enabled` must be a boolean"
            continue
        if not isinstance(groups, list):
            return f"`{key}.{event}` must be a list"
        for group in groups:
            flat = event in adapter.flat_events
            if flat and not isinstance(group, dict):
                return f"`{key}.{event}` handlers must be objects"
            if not flat and not (
                isinstance(group, dict) and isinstance(group.get("hooks"), list)
            ):
                return f"`{key}.{event}` groups must be objects with a `hooks` list"
            if not isinstance(group.get("matcher", ""), str):
                return f"`{key}.{event}` matcher must be a string"
        result[event] = groups
    return result


def _triples(groups: dict[str, list[JsonObject]], adapter: Adapter) -> list[Triple]:
    """Все handler-ы документа как (событие, matcher, handler) в порядке файла."""
    triples: list[Triple] = []
    for event, event_groups in groups.items():
        if event in adapter.flat_events:
            triples += [
                (event, str(handler.get("matcher", "")), handler)
                for handler in event_groups
            ]
            continue
        triples += [
            (event, str(group.get("matcher", "")), handler)
            for group in event_groups
            for handler in group["hooks"]
            if isinstance(handler, dict)
        ]
    return triples


def _template_groups(
    template: JsonObject, adapter: Adapter
) -> dict[str, list[JsonObject]]:
    groups = _groups(template, adapter)
    if isinstance(groups, str):
        raise ValueError(f"hook settings of {adapter.runtime} are invalid: {groups}")
    return groups


def template_digests(template: JsonObject, adapter: Adapter) -> tuple[str, ...]:
    """Отпечатки всех managed-записей harness: он пишет их в файл и добавляет к базе."""
    return tuple(
        sorted(
            {
                entry_digest(*triple)
                for triple in _triples(_template_groups(template, adapter), adapter)
                if script_name(triple[2]) is not None
            }
        )
    )


def merge_hooks(
    document: object, adapter: Adapter, template: JsonObject, baseline: Collection[str]
) -> HookMerge:
    """Слить записи harness в документ, не трогая записи пользователя.

    Единица слияния — (событие, скрипт) из `template`. Если handler-ы документа в единице равны
    шаблону, она актуальна. Если каждый из них входит в шаблон или в `baseline` (отпечатки
    всего, что harness когда-либо записал), единица заменяется шаблонной. Иначе пользователь
    изменил managed-запись: это конфликт, единица остаётся как есть.

    Записи о выбывших скриптах (`RETIRED_HOOKS`) удаляются всегда: файлов этих скриптов больше нет,
    их правила выполняет `guard.sh`.
    """
    if not isinstance(document, dict):
        return HookMerge(None, False, problem="settings must be a JSON object")
    existing = _groups(document, adapter)
    if isinstance(existing, str):
        return HookMerge(None, False, problem=existing)
    wanted = _template_groups(template, adapter)

    units: dict[tuple[str, str], list[Triple]] = {}
    for event, matcher, handler in _triples(wanted, adapter):
        script = script_name(handler)
        if script is not None:
            units.setdefault((event, script), []).append((event, matcher, handler))
    allowed = set(baseline) | set(template_digests(template, adapter))

    result = copy.deepcopy(document)
    if "version" in template:
        # Файл без версии формата Cursor не читает.
        result.setdefault("version", template["version"])
    result_groups = _groups(result, adapter)
    assert isinstance(result_groups, dict)
    present: dict[tuple[str, str], list[Triple]] = {}
    retired: list[JsonObject] = []
    user = 0
    for event, matcher, handler in _triples(result_groups, adapter):
        script = script_name(handler)
        if script in RETIRED_HOOKS:
            retired.append(handler)
        elif script is not None and (event, script) in units:
            present.setdefault((event, script), []).append((event, matcher, handler))
        else:
            user += 1

    counts = {"added": 0, "replaced": 0, "current": 0}
    conflicts: list[HookConflict] = []
    inserts: list[Triple] = []
    removals = list(retired)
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

    container = result.setdefault(adapter.hooks_key, {}) if units else {}
    _remove(result_groups, container, removals, adapter)
    for event, matcher, handler in inserts:
        event_groups = result_groups.get(event)
        if event_groups is None:
            event_groups = result_groups[event] = container[event] = []
        if event in adapter.flat_events:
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
        retired=len(retired),
        conflicts=tuple(conflicts),
    )


def _remove(
    groups: dict[str, list[JsonObject]],
    container: JsonObject,
    removals: list[JsonObject],
    adapter: Adapter,
) -> None:
    """Убрать handler-ы `removals` из групп; опустевшие от этого группы и события удаляются."""

    def kept(handlers: list[JsonObject]) -> list[JsonObject]:
        return [h for h in handlers if not any(h is removed for removed in removals)]

    for event in list(groups):
        before = groups[event]
        if event in adapter.flat_events:
            after = kept(before)
        else:
            after = []
            for group in before:
                count = len(group["hooks"])
                group["hooks"] = kept(group["hooks"])
                if group["hooks"] or not count:
                    after.append(group)
        if after or not before:
            groups[event] = container[event] = after
        else:
            del groups[event], container[event]


def _template_group(
    wanted: dict[str, list[JsonObject]], event: str, matcher: str
) -> JsonObject:
    """Пустая группа с теми же ключами, что у группы шаблона для (событие, matcher)."""
    group = next(g for g in wanted[event] if str(g.get("matcher", "")) == matcher)
    return {
        key: copy.deepcopy(value) for key, value in group.items() if key != "hooks"
    } | {"hooks": []}


# --- подключение ---


def matcher_covers(matcher: str, tool: str) -> bool:
    """Покрывает ли matcher группы инструмент: пустой и `*` — все, иначе regex целиком."""
    if matcher in ("", "*") or tool in matcher.split("|"):
        return True
    try:
        return re.fullmatch(matcher, tool) is not None
    except re.error:
        return False


def _applies(rule: Rule, adapter: Adapter) -> bool:
    return not rule.agent and (not rule.runtimes or adapter.runtime in rule.runtimes)


def delivered(rule: Rule, adapter: Adapter) -> dict[str, tuple[str, ...]]:
    """Событие правила -> инструменты ИИ, о которых он сообщает hook-у.

    У события без инструмента кортеж пуст. Событий, которых у ИИ нет, в словаре нет."""
    found: dict[str, tuple[str, ...]] = {}
    for name, profiles in rule.on.items() if _applies(rule, adapter) else ():
        tools = tuple(tool.native for tool in adapter.tools_for(name, profiles))
        if name in adapter.events and (tools or not profiles):
            found[name] = tools
    return found


def undelivered(rule: Rule, adapter: Adapter) -> list[str]:
    """События и действия правила, о которых ИИ не сообщает hook-у вовсе."""
    lacking: list[str] = []
    for name, profiles in rule.on.items() if _applies(rule, adapter) else ():
        if name not in adapter.events:
            lacking.append(name)
            continue
        known = {tool.profile for tool in adapter.tools}
        lacking += [profile for profile in profiles if profile not in known]
    return lacking


def bindings(document: JsonObject, adapter: Adapter) -> list[Triple]:
    """Записи файла настроек, которые вызывают `guard.sh` на своём событии этого ИИ.

    Событие названо именем правил; негодный раздел hooks даёт `ValueError`."""
    groups = _groups(document, adapter)
    if isinstance(groups, str):
        raise ValueError(groups)
    names = {native: name for name, native in adapter.events.items()}
    called = adapter.launched_as or adapter.runtime
    return [
        (names[event], matcher, handler)
        for event, matcher, handler in _triples(groups, adapter)
        if event in names and guard_call(handler) == (called, names[event])
    ]


def unwired(
    document: JsonObject, adapter: Adapter, rule: Rule
) -> dict[str, tuple[str, ...]]:
    """Чего не хватает правилу: событие -> инструменты, о которых `guard.sh` не узнает."""
    try:
        present = bindings(document, adapter)
    except ValueError:
        present = []
    missing: dict[str, tuple[str, ...]] = {}
    for name, tools in delivered(rule, adapter).items():
        matchers = [matcher for event, matcher, _ in present if event == name]
        lost = tuple(
            tool
            for tool in tools
            if not any(matcher_covers(matcher, tool) for matcher in matchers)
        )
        # Событие без инструмента слышит только запись без отбора по инструменту.
        if lost or (not tools and not any(m in ("", "*") for m in matchers)):
            missing[name] = lost
    return missing


def critical_wiring(
    document: JsonObject, adapter: Adapter
) -> tuple[int, int, tuple[str, ...]]:
    """(подключено, всего, id неподключённых) среди критичных правил, доступных этому ИИ."""
    critical = [rule for rule in rules() if rule.critical and delivered(rule, adapter)]
    missing = tuple(
        rule.hook_id for rule in critical if unwired(document, adapter, rule)
    )
    return len(critical) - len(missing), len(critical), missing
