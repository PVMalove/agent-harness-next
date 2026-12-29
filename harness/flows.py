"""Контракт `.harness/flows.json`: каталог ресурсов, профили и графы flow (тикет #1164).

Файл необязателен. Без него harness работает по встроенному pipeline, а `select_flow` и `check`
возвращают None. Harness файл не создаёт и не перезаписывает: `init`, `adopt` и `update` его не
сеют. Модуль только описывает и проверяет граф (формат v1); исполнение графа, сохранение причины
блокировки при отсутствии перехода `blocked` и безопасный повтор стадий живут в
`harness.orchestration.workflow.flow_execution`.

Модуль импортирует только stdlib, `harness.errors`, `harness.json_types` и `harness.skill_profiles`
и ставится ресурсом engineering-suite, поэтому `harness health` работает и без
`harness.orchestration`. JSON Schema для редакторов лежит в `harness/project/flows.schema.json`;
рукописный валидатор повторяет её, `tests/core/test_flows.py` держит их согласованными.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import AbstractSet
from urllib.parse import urlsplit

from harness import builtin_flows
from harness.errors import HarnessError
from harness.json_types import JsonObject
from harness.skill_profiles import NAME_PATTERN, parse_resource_dependency, role_inventory

CONFIG_REL = Path(".harness/flows.json")
SUPPORTED_VERSION = 1
TOP_LEVEL_KEYS = frozenset(
    {"$schema", "version", "default_flow", "resources", "profiles", "flows"}
)
RESOURCE_KINDS = frozenset({"skill", "rule", "agent"})
GATES = frozenset({"human-approval", "review-gate"})
ROLE_OUTCOMES = ("completed", "changes_requested", "blocked", "failed")
GATE_OUTCOMES = ("approved", "rejected")
REVIEW_GATE_OUTCOMES = (
    "approved",
    "changes_requested",
    "changes_requested_unslop",
    "blocked",
)
REVIEW_AXIS_ROLES = ("review-standards", "review-spec", "review-unslop")
PR_PREPARATION_ROLE = "pr-preparation"
SUCCESS_OUTCOME = {"role": "completed", "gate": "approved"}
TERMINALS = frozenset({"end", "halt"})
FLOW_KEYS = frozenset({"start", "stages"})
STAGE_PURPOSES = frozenset({"work", "publish"})
RESERVED_FLOW_NAMES = builtin_flows.BUILTIN_FLOW_NAMES
ROLE_STAGE_KEYS = frozenset({"kind", "role", "profile", "purpose", "on", "max_visits"})
GATE_STAGE_KEYS = frozenset({"kind", "gate", "on", "max_visits"})
MAX_STAGES = 64
MAX_VISITS = 100
NO_ROLES_PROBLEM = (
    "flows: role stages need the role manifests of backend-orchestration "
    "(.harness/orchestration/roles/*.md not found)"
)
REMEDY = "fix the listed problems in .harness/flows.json and repeat the command"

SOURCE_KEYS: Mapping[str, frozenset[str]] = {
    "local": frozenset({"type", "path"}),
    "installed": frozenset({"type", "name"}),
    "git": frozenset({"type", "url", "commit", "path"}),
}
COMMIT_PATTERN = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})$")
URL_SCHEMES = frozenset({"https", "ssh", "file"})
# scp-форма Git: `user@host:path`; пользователь и хост не начинаются с `-`, путь — не `//`.
_SCP_URL = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.-]*:(?!/)\S+$")

_ROOT = "flows.json"
_RESOURCE_KEYS = frozenset({"kind", "source"})
_PROFILE_KEYS = frozenset({"resources"})
_OUTCOMES = {"role": ROLE_OUTCOMES, "gate": GATE_OUTCOMES}
_STAGE_KEYS = {"role": ROLE_STAGE_KEYS, "gate": GATE_STAGE_KEYS}


class FlowConfigError(HarnessError):
    """Конфигурация flow некорректна или выбор flow невозможен; запуск не начинается."""


@dataclass(frozen=True)
class Selection:
    """Выбранный flow: имя, способ выбора (`explicit` | `default`), данные flow и источник."""

    name: str
    selected_by: str
    flow: JsonObject
    source: str = "file"


def load_config(repo: Path) -> tuple[JsonObject | None, list[str]]:
    """Прочитать `.harness/flows.json`: (None, []) без файла, иначе (данные, проблемы чтения)."""
    path = repo / CONFIG_REL
    if not path.exists() and not path.is_symlink():
        return None, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{_ROOT}: cannot read: {type(exc).__name__}: {exc}"]
    except (ValueError, RecursionError) as exc:
        return None, [f"{_ROOT}: invalid JSON: {exc}"]
    if not isinstance(data, dict):
        return None, [f"{_ROOT}: must be a JSON object"]
    return data, []


def _unexpected(where: str, value: Mapping[str, object], allowed: AbstractSet[str]) -> list[str]:
    return [f"{where}: unexpected key '{key}'" for key in sorted(set(value) - allowed)]


def _is_name(value: object) -> bool:
    return isinstance(value, str) and NAME_PATTERN.fullmatch(value) is not None


def _member(value: object, allowed: AbstractSet[str] | Mapping[str, object]) -> bool:
    """Строка из `allowed`; нестроковое значение — не член и не роняет проверку `in`."""
    return isinstance(value, str) and value in allowed


def _is_relative_path(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    posix = PurePosixPath(value.replace("\\", "/"))
    return (
        not posix.is_absolute()
        and not PureWindowsPath(value).anchor
        and ".." not in posix.parts
    )


def _named_objects(where: str, value: object) -> tuple[list[str], dict[str, dict[str, object]]]:
    """Проверить объект `{имя: объект}`: вернуть проблемы и записи с корректными именами."""
    if not isinstance(value, dict):
        return [f"{where}: must be an object"], {}
    problems: list[str] = []
    entries: dict[str, dict[str, object]] = {}
    for name, entry in value.items():
        if not _is_name(name):
            problems.append(f"{where}: invalid name {name!r}")
        elif not isinstance(entry, dict):
            problems.append(f"{where}.{name}: must be an object")
        else:
            entries[name] = entry
    return problems, entries


def _validate_resources(value: object) -> tuple[list[str], set[str]]:
    problems, entries = _named_objects("resources", value)
    for name, resource in entries.items():
        where = f"resources.{name}"
        problems.extend(_unexpected(where, resource, _RESOURCE_KEYS))
        if not _member(resource.get("kind"), RESOURCE_KINDS):
            problems.append(f"{where}.kind: must be one of {', '.join(sorted(RESOURCE_KINDS))}")
        source = resource.get("source")
        if not isinstance(source, dict):
            problems.append(f"{where}.source: must be an object")
            continue
        problems.extend(_validate_source(f"{where}.source", source))
    return problems, set(entries)


def _validate_source(where: str, source: dict[str, object]) -> list[str]:
    """Проверить источник ресурса по его `type`; сообщения не повторяют значение URL."""
    source_type = source.get("type")
    if not _member(source_type, SOURCE_KEYS):
        return [f"{where}.type: must be one of {', '.join(sorted(SOURCE_KEYS))}"]
    problems = _unexpected(where, source, SOURCE_KEYS[str(source_type)])
    if source_type == "local":
        if not _is_relative_path(source.get("path")):
            problems.append(f"{where}.path: must be a relative path inside the project")
    elif source_type == "installed":
        if not _is_name(source.get("name")):
            problems.append(f"{where}.name: must match {NAME_PATTERN.pattern}")
    else:
        commit = source.get("commit")
        if not isinstance(commit, str) or COMMIT_PATTERN.fullmatch(commit) is None:
            problems.append(
                f"{where}.commit: must be a full 40- or 64-character lowercase hex commit ID"
            )
        path = source.get("path")
        if not _is_relative_path(path) or not PurePosixPath(str(path)).parts:
            problems.append(f"{where}.path: must be a relative path inside the repository")
        problems.extend(f"{where}.url: {problem}" for problem in url_problems(source.get("url")))
    return problems


def url_problems(url: object) -> list[str]:
    """Нарушения URL Git-источника: схема, учётные данные, query и fragment.

    Сообщения называют только нарушение и никогда не повторяют URL: в нём может быть секрет.
    """
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return ["must use https://, ssh://, file:// or user@host:path"]
    if "://" not in url:
        return [] if _SCP_URL.fullmatch(url) else [
            "must use https://, ssh://, file:// or user@host:path"
        ]
    try:
        parts = urlsplit(url)
        password = parts.password
    except ValueError:
        return ["must use https://, ssh://, file:// or user@host:path"]
    if parts.scheme not in URL_SCHEMES or (parts.scheme != "file" and not parts.hostname):
        return ["must use https://, ssh://, file:// or user@host:path"]
    problems: list[str] = []
    has_userinfo = "@" in parts.netloc
    if password is not None or (has_userinfo and parts.scheme != "ssh"):
        problems.append("credentials are not allowed in the URL")
    if parts.query or parts.fragment or "?" in url or "#" in url:
        problems.append("query and fragment are not allowed in the URL")
    return problems


def _validate_profiles(value: object, resources: AbstractSet[str]) -> tuple[list[str], set[str]]:
    problems, entries = _named_objects("profiles", value)
    for name, profile in entries.items():
        where = f"profiles.{name}"
        problems.extend(_unexpected(where, profile, _PROFILE_KEYS))
        items = profile.get("resources")
        if not isinstance(items, list):
            problems.append(f"{where}.resources: must be an array of resource ids")
            continue
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, str):
                problems.append(f"{where}.resources: invalid name {item!r}")
                continue
            if item in seen:
                problems.append(f"{where}.resources: duplicate '{item}'")
            elif item not in resources:
                problems.append(f"{where}.resources: unknown resource '{item}'")
            seen.add(item)
    return problems, set(entries)


def _validate_version(data: Mapping[str, object]) -> list[str]:
    if "version" not in data:
        return [f"version: missing (supported: {SUPPORTED_VERSION})"]
    value = data["version"]
    if isinstance(value, bool) or value != SUPPORTED_VERSION or not isinstance(value, int):
        return [
            f"version: unsupported version {json.dumps(value)} (supported: {SUPPORTED_VERSION})"
        ]
    return []


def _validate_stage(
    where: str,
    stage: dict[str, object],
    stage_ids: AbstractSet[str],
    roles: AbstractSet[str],
    profiles: AbstractSet[str],
    *,
    profile_resources: Mapping[str, AbstractSet[str]] | None = None,
    resource_kinds: Mapping[str, str] | None = None,
    role_dependencies: Mapping[str, tuple[str, ...]] | None = None,
) -> tuple[list[str], list[str], bool]:
    """Проверить стадию: (проблемы, цели-стадии переходов, есть ли корректный `max_visits`)."""
    kind = stage.get("kind")
    if not isinstance(kind, str) or kind not in _OUTCOMES:
        return [f"{where}.kind: must be one of gate, role"], [], False
    problems = _unexpected(where, stage, _STAGE_KEYS[kind])
    if kind == "role":
        role_name = stage.get("role")
        if not _member(role_name, roles):
            problems.append(f"{where}.role: unknown role {_quoted(role_name)}")
        profile_name = stage.get("profile")
        if "profile" in stage and not _member(profile_name, profiles):
            problems.append(f"{where}.profile: unknown profile {_quoted(profile_name)}")
        if "purpose" in stage and not _member(stage.get("purpose"), STAGE_PURPOSES):
            problems.append(
                f"{where}.purpose: must be one of {', '.join(sorted(STAGE_PURPOSES))}"
            )
        if isinstance(role_name, str) and role_dependencies is not None:
            deps = role_dependencies.get(role_name, ())
            if deps:
                if "profile" not in stage or not isinstance(profile_name, str):
                    problems.append(
                        f"{where}.profile: role '{role_name}' declares required_resources and requires a profile"
                    )
                elif profile_resources is not None and profile_name in profile_resources:
                    members = profile_resources[profile_name]
                    for spec in deps:
                        try:
                            req_kind, req_id = parse_resource_dependency(spec)
                        except ValueError as exc:
                            problems.append(f"{where}.role: {exc}")
                            continue
                        if req_id not in members:
                            problems.append(
                                f"{where}.profile: role '{role_name}' requires resource '{spec}', "
                                f"which profile '{profile_name}' does not include"
                            )
                        elif (
                            req_kind is not None
                            and resource_kinds is not None
                            and resource_kinds.get(req_id) != req_kind
                        ):
                            problems.append(
                                f"{where}.profile: role '{role_name}' requires resource '{spec}' "
                                f"(kind '{req_kind}'), but resource '{req_id}' has kind "
                                f"'{resource_kinds.get(req_id)}'"
                            )
    elif not _member(stage.get("gate"), GATES):
        problems.append(
            f"{where}.gate: unknown gate {_quoted(stage.get('gate'))} "
            f"(allowed: {', '.join(sorted(GATES))})"
        )
    has_limit = "max_visits" in stage
    if has_limit:
        limit = stage["max_visits"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_VISITS:
            problems.append(
                f"{where}.max_visits: max_visits must be an integer 1..{MAX_VISITS}"
            )
    transitions = stage.get("on", {})
    if not isinstance(transitions, dict):
        return [*problems, f"{where}.on: must be an object"], [], has_limit
    allowed = (
        REVIEW_GATE_OUTCOMES
        if kind == "gate" and stage.get("gate") == "review-gate"
        else _OUTCOMES[kind]
    )
    targets: list[str] = []
    for outcome, target in transitions.items():
        if outcome not in allowed:
            problems.append(
                f"{where}.on: invalid transition {_quoted(outcome)} "
                f"(allowed: {', '.join(sorted(allowed))})"
            )
        elif _member(target, stage_ids):
            targets.append(str(target))
        elif not _member(target, TERMINALS):
            problems.append(f"{where}.on.{outcome}: invalid transition target {_quoted(target)}")
    success = SUCCESS_OUTCOME[kind]
    if success not in transitions:
        problems.append(f"{where}.on: success outcome '{success}' requires a transition")
    return problems, targets, has_limit


def _quoted(value: object) -> str:
    return f"'{value}'" if isinstance(value, str) else json.dumps(value)


def _reachable(start: str, edges: Mapping[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    queue = list(edges.get(start, []))
    while queue:
        node = queue.pop()
        if node in seen:
            continue
        seen.add(node)
        queue.extend(edges.get(node, []))
    return seen


def is_on_cycle(stage_id: str, stages: Mapping[str, Mapping[str, object]]) -> bool:
    """Может ли flow вернуться в стадию по переходам графа."""
    edges: dict[str, list[str]] = {}
    for source, stage in stages.items():
        transitions = stage.get("on")
        if isinstance(transitions, Mapping):
            edges[source] = [str(target) for target in transitions.values()]
    return stage_id in _reachable(stage_id, edges)


def unguarded_publish_stages(
    start: str,
    stages: Mapping[str, Mapping[str, object]],
    guard_role: str,
    write_roles: AbstractSet[str],
) -> list[str]:
    """Стадии `purpose: publish`, до которых кандидат доходит без принятого отчёта роли `guard_role`.

    Новый кандидат появляется в начале flow и на каждой стадии роли с записью, поэтому обход идёт
    от них: проверка прежнего кандидата новый не покрывает. Переход `completed` стадии `guard_role`
    обход не продолжает, потому что только он означает принятый отчёт.
    """
    published = {
        stage_id for stage_id, stage in stages.items() if stage.get("purpose") == "publish"
    }
    guards = {
        stage_id for stage_id, stage in stages.items() if stage.get("role") == guard_role
    }
    edges: dict[str, list[str]] = {}
    for stage_id, stage in stages.items():
        transitions = stage.get("on")
        if isinstance(transitions, Mapping):
            edges[stage_id] = [
                str(target)
                for outcome, target in transitions.items()
                if stage_id not in guards or outcome != "completed"
            ]
    sources = {start} | {
        stage_id
        for stage_id, stage in stages.items()
        if stage.get("role") in write_roles and stage_id not in published
    }
    reached = sources.union(*(_reachable(source, edges) for source in sources))
    return sorted(published & reached)


def _profile_has_skill(
    profile_name: object,
    skill_name: str,
    profile_resources: Mapping[str, AbstractSet[str]] | None,
    resource_kinds: Mapping[str, str] | None,
) -> bool:
    if (
        not isinstance(profile_name, str)
        or profile_resources is None
        or resource_kinds is None
    ):
        return False
    members = profile_resources.get(profile_name)
    if not members:
        return False
    return any(
        rid == skill_name and resource_kinds.get(rid) == "skill"
        for rid in members
    )


def _validate_review_gate_unslop_profiles(
    where: str,
    gate_where: str,
    start: object,
    gate_on: Mapping[str, object],
    stages: Mapping[str, dict[str, object]],
    *,
    has_unslop: bool,
    profile_resources: Mapping[str, AbstractSet[str]] | None,
    resource_kinds: Mapping[str, str] | None,
) -> list[str]:
    problems: list[str] = []
    cr_target = gate_on.get("changes_requested")
    cru_target = gate_on.get("changes_requested_unslop")
    if "changes_requested_unslop" in gate_on and not has_unslop:
        return [
            f"{gate_where}.on.changes_requested_unslop: "
            "requires a review-unslop stage in the flow"
        ]
    if not has_unslop:
        return problems
    cr_is_stage = isinstance(cr_target, str) and cr_target in stages
    if cr_is_stage and "changes_requested_unslop" not in gate_on:
        return [
            f"{gate_where}.on.changes_requested_unslop: "
            "is required when review-unslop is present and changes_requested targets a stage"
        ]
    if "changes_requested_unslop" not in gate_on:
        return problems
    if not isinstance(cru_target, str) or cru_target not in stages:
        if cr_is_stage:
            problems.append(
                f"{gate_where}.on.changes_requested_unslop: "
                "must target a separate role stage"
            )
        return problems
    cru_stage = stages[cru_target]
    if cru_stage.get("kind") != "role":
        return [
            f"{gate_where}.on.changes_requested_unslop: "
            f"target '{cru_target}' must be a role stage"
        ]
    if cr_is_stage and cru_target == cr_target:
        return [
            f"{gate_where}.on.changes_requested_unslop: "
            f"must target a separate stage from changes_requested ('{cr_target}')"
        ]
    if profile_resources is None or resource_kinds is None:
        return problems
    cru_profile = cru_stage.get("profile")
    if not _profile_has_skill(cru_profile, "unslop", profile_resources, resource_kinds):
        problems.append(
            f"{where}.stages.{cru_target}.profile: "
            "changes_requested_unslop target must assign a profile containing 'skill:unslop'"
        )
    regular_dev_ids: list[str] = []
    if isinstance(start, str) and start in stages and start != cru_target:
        if stages[start].get("kind") == "role" and stages[start].get("role") not in REVIEW_AXIS_ROLES:
            regular_dev_ids.append(start)
    if cr_is_stage and cr_target != cru_target and cr_target not in regular_dev_ids:
        regular_dev_ids.append(str(cr_target))
    cru_role = cru_stage.get("role")
    for sid, sdef in stages.items():
        if sid == cru_target or sid in regular_dev_ids:
            continue
        if sdef.get("kind") == "role" and sdef.get("role") == cru_role:
            regular_dev_ids.append(sid)
    for dev_id in regular_dev_ids:
        dev_profile = stages[dev_id].get("profile")
        if isinstance(cru_profile, str) and dev_profile == cru_profile:
            problems.append(
                f"{where}.stages.{cru_target}.profile: "
                f"must differ from regular development stage '{dev_id}' profile '{dev_profile}'"
            )
        elif _profile_has_skill(dev_profile, "unslop", profile_resources, resource_kinds):
            problems.append(
                f"{where}.stages.{dev_id}.profile: "
                "regular development stage must not include 'skill:unslop' when "
                "changes_requested_unslop uses a separate fix profile"
            )
    return problems


def _validate_review_gate_loop_axes(
    gate_id: str,
    gate_where: str,
    gate_on: Mapping[str, object],
    stages: Mapping[str, dict[str, object]],
    required_axes: AbstractSet[str],
) -> list[str]:
    problems: list[str] = []
    for outcome_key in ("changes_requested", "changes_requested_unslop"):
        loop_target = gate_on.get(outcome_key)
        if not isinstance(loop_target, str) or loop_target not in stages:
            continue
        seen_roles: set[str] = set()
        visited: set[str] = set()
        cursor: str | None = loop_target
        reached_gate = False
        while cursor is not None and cursor in stages and cursor not in visited:
            visited.add(cursor)
            cur_stage = stages[cursor]
            if cursor == gate_id:
                reached_gate = True
                break
            if cur_stage.get("kind") == "role" and isinstance(cur_stage.get("role"), str):
                seen_roles.add(str(cur_stage["role"]))
            cur_on = cur_stage.get("on")
            if isinstance(cur_on, dict):
                nxt = (
                    cur_on.get("completed")
                    if cur_stage.get("kind") == "role"
                    else cur_on.get("approved")
                )
            else:
                nxt = None
            cursor = str(nxt) if isinstance(nxt, str) and nxt in stages else None
        if not reached_gate:
            problems.append(
                f"{gate_where}.on.{outcome_key}: target '{loop_target}' must return to "
                f"'{gate_id}' through on.completed"
            )
        else:
            missing_axes = [
                role
                for role in REVIEW_AXIS_ROLES
                if role in required_axes and role not in seen_roles
            ]
            if missing_axes:
                problems.append(
                    f"{gate_where}.on.{outcome_key}: target '{loop_target}' skips required "
                    f"review axis stage(s): {', '.join(missing_axes)}"
                )
    return problems


def _validate_review_gate_topology(
    where: str,
    start: object,
    stages: Mapping[str, dict[str, object]],
    review_gates: list[tuple[str, dict[str, object]]],
    *,
    profile_resources: Mapping[str, AbstractSet[str]] | None,
    resource_kinds: Mapping[str, str] | None,
) -> list[str]:
    problems: list[str] = []
    stage_roles = {
        stage.get("role")
        for stage in stages.values()
        if stage.get("kind") == "role" and isinstance(stage.get("role"), str)
    }
    required_axes = {role for role in REVIEW_AXIS_ROLES if role in stage_roles}
    has_unslop = "review-unslop" in stage_roles

    for gate_id, gate_stage in review_gates:
        gate_where = f"{where}.stages.{gate_id}"
        if not required_axes:
            problems.append(
                f"{gate_where}: review-gate requires at least one "
                f"role stage from {', '.join(REVIEW_AXIS_ROLES)}"
            )
        gate_on = gate_stage.get("on")
        if not isinstance(gate_on, dict):
            continue
        problems.extend(
            _validate_review_gate_unslop_profiles(
                where,
                gate_where,
                start,
                gate_on,
                stages,
                has_unslop=has_unslop,
                profile_resources=profile_resources,
                resource_kinds=resource_kinds,
            )
        )
        problems.extend(
            _validate_review_gate_loop_axes(
                gate_id,
                gate_where,
                gate_on,
                stages,
                required_axes,
            )
        )
    return problems


def _validate_pr_preparation_topology(
    where: str,
    stages: Mapping[str, dict[str, object]],
) -> list[str]:
    problems: list[str] = []
    prep_stages = [
        (stage_id, stage)
        for stage_id, stage in stages.items()
        if stage.get("kind") == "role" and stage.get("role") == PR_PREPARATION_ROLE
    ]
    for stage_id, stage in prep_stages:
        stage_where = f"{where}.stages.{stage_id}"
        if stage.get("purpose") == "publish":
            problems.append(
                f"{stage_where}.purpose: role '{PR_PREPARATION_ROLE}' must not use purpose 'publish'"
            )
        # BFS/DFS from stage_id stopping at human-approval gates (absorbing barriers):
        # if terminal 'end' is reachable without crossing a human-approval gate, reject.
        stack: list[str] = [stage_id]
        visited: set[str] = set()
        bypasses_gate = False
        while stack:
            cursor = stack.pop()
            if cursor in visited:
                continue
            visited.add(cursor)
            cur_stage = stages.get(cursor)
            if cur_stage is None:
                continue
            if (
                cursor != stage_id
                and cur_stage.get("kind") == "gate"
                and cur_stage.get("gate") == "human-approval"
            ):
                continue
            cur_on = cur_stage.get("on")
            if not isinstance(cur_on, dict):
                continue
            for target in cur_on.values():
                if target == "end":
                    bypasses_gate = True
                    break
                if isinstance(target, str) and target in stages and target not in visited:
                    stack.append(target)
            if bypasses_gate:
                break
        if bypasses_gate:
            problems.append(
                f"{stage_where}: every path to 'end' must pass through a 'human-approval' gate"
            )
    return problems


def _validate_flow(
    name: str,
    flow: dict[str, object],
    roles: AbstractSet[str],
    profiles: AbstractSet[str],
    *,
    profile_resources: Mapping[str, AbstractSet[str]] | None = None,
    resource_kinds: Mapping[str, str] | None = None,
    role_dependencies: Mapping[str, tuple[str, ...]] | None = None,
) -> list[str]:
    where = f"flows.{name}"
    problems = _unexpected(where, flow, FLOW_KEYS)
    stage_problems, stages = _named_objects(f"{where}.stages", flow.get("stages"))
    problems.extend(stage_problems)
    raw_stages = flow.get("stages")
    if isinstance(raw_stages, dict):
        if not raw_stages:
            problems.append(f"{where}.stages: must not be empty")
        if len(raw_stages) > MAX_STAGES:
            problems.append(f"{where}.stages: at most {MAX_STAGES} stages")
    for reserved in sorted(TERMINALS & set(stages)):
        problems.append(f"{where}.stages: reserved name '{reserved}'")
        del stages[reserved]
    start = flow.get("start")
    if "start" not in flow:
        problems.append(f"{where}.start: missing")
    elif not _member(start, stages):
        problems.append(f"{where}.start: invalid start stage {_quoted(start)}")
    edges: dict[str, list[str]] = {}
    limited: set[str] = set()
    for stage_id, stage in stages.items():
        stage_where = f"{where}.stages.{stage_id}"
        found, targets, has_limit = _validate_stage(
            stage_where,
            stage,
            set(stages),
            roles,
            profiles,
            profile_resources=profile_resources,
            resource_kinds=resource_kinds,
            role_dependencies=role_dependencies,
        )
        problems.extend(found)
        edges[stage_id] = targets
        if has_limit:
            limited.add(stage_id)
    if isinstance(start, str) and start in stages:
        reachable = {start} | _reachable(start, edges)
        problems.extend(
            f"{where}.stages.{stage_id}: unreachable stage"
            for stage_id in stages
            if stage_id not in reachable
        )
    problems.extend(
        f"{where}.stages.{stage_id}: stage on a cycle requires max_visits"
        for stage_id in stages
        if stage_id not in limited and stage_id in _reachable(stage_id, edges)
    )
    review_gates = [
        (stage_id, stage)
        for stage_id, stage in stages.items()
        if stage.get("kind") == "gate" and stage.get("gate") == "review-gate"
    ]
    if review_gates:
        problems.extend(
            _validate_review_gate_topology(
                where,
                start,
                stages,
                review_gates,
                profile_resources=profile_resources,
                resource_kinds=resource_kinds,
            )
        )
    problems.extend(_validate_pr_preparation_topology(where, stages))
    return problems


def _has_role_stage(flows: Mapping[str, dict[str, object]]) -> bool:
    for flow in flows.values():
        stages = flow.get("stages")
        if isinstance(stages, dict) and any(
            isinstance(stage, dict) and stage.get("kind") == "role" for stage in stages.values()
        ):
            return True
    return False


def validate_config(
    data: object,
    roles: AbstractSet[str],
    *,
    role_dependencies: Mapping[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """Собрать все нарушения контракта `.harness/flows.json` сразу, без остановки на первом.

    `roles` — установленные роли (`skill_profiles.disk_roles`). Пустое множество при role-стадиях
    даёт одну явную ошибку об отсутствии role manifests и ошибку `unknown role` по каждой стадии.
    """
    if not isinstance(data, dict):
        return [f"{_ROOT}: must be a JSON object"]
    problems = _unexpected(_ROOT, data, TOP_LEVEL_KEYS)
    if "$schema" in data and not isinstance(data["$schema"], str):
        problems.append("$schema: must be a string")
    problems.extend(_validate_version(data))
    resource_problems, resources = _validate_resources(data.get("resources", {}))
    problems.extend(resource_problems)
    profile_problems, profiles = _validate_profiles(data.get("profiles", {}), resources)
    problems.extend(profile_problems)
    resource_kinds: dict[str, str] = {}
    raw_resources = data.get("resources", {})
    if isinstance(raw_resources, dict):
        for rid, entry in raw_resources.items():
            if isinstance(rid, str) and isinstance(entry, dict) and isinstance(entry.get("kind"), str):
                resource_kinds[rid] = entry["kind"]
    profile_resources: dict[str, AbstractSet[str]] = {}
    raw_profiles = data.get("profiles", {})
    if isinstance(raw_profiles, dict):
        for pname, entry in raw_profiles.items():
            if isinstance(pname, str) and isinstance(entry, dict) and isinstance(entry.get("resources"), list):
                profile_resources[pname] = {
                    item for item in entry["resources"] if isinstance(item, str)
                }
    flow_problems, flows = _named_objects("flows", data.get("flows"))
    problems.extend(flow_problems)
    if isinstance(data.get("flows"), dict) and not data["flows"]:
        problems.append("flows: must not be empty")
    for reserved in sorted(RESERVED_FLOW_NAMES & set(flows)):
        problems.append(f"flows: reserved built-in flow name '{reserved}'")
    if "default_flow" not in data:
        problems.append("default_flow: missing")
    elif not _member(data["default_flow"], flows) and not builtin_flows.is_builtin_flow_name(
        data["default_flow"]
    ):
        problems.append(f"default_flow: unknown flow {_quoted(data['default_flow'])}")
    if not roles and _has_role_stage(flows):
        problems.append(NO_ROLES_PROBLEM)
    for name, flow in flows.items():
        problems.extend(
            _validate_flow(
                name,
                flow,
                roles,
                profiles,
                profile_resources=profile_resources,
                resource_kinds=resource_kinds,
                role_dependencies=role_dependencies,
            )
        )
    return problems


def _raise(problems: list[str]) -> None:
    raise FlowConfigError(
        "invalid .harness/flows.json:\n  - " + "\n  - ".join(problems), remedy=REMEDY
    )


def builtin_default(config: JsonObject) -> str | None:
    """Имя встроенного flow, если его называет `default_flow`, иначе None."""
    name = config.get("default_flow")
    return name if isinstance(name, str) and builtin_flows.is_builtin_flow_name(name) else None


def check(repo: Path) -> list[str] | None:
    """Проблемы `.harness/flows.json` для `harness health`; None без файла."""
    config, problems = load_config(repo)
    if config is None and not problems:
        return None
    if problems:
        return problems
    roles, role_dependencies, role_problems = role_inventory(repo)
    problems = [*role_problems, *validate_config(config, roles, role_dependencies=role_dependencies)]
    default = builtin_default(config) if config is not None else None
    if default is not None:
        # Граф встроенного flow в файле не описан, поэтому `validate_config` его не видит.
        for problem in _builtin_flow_problems(
            default, builtin_flows.get_builtin_flow(default), roles, role_dependencies
        ):
            if problem not in problems:
                problems.append(problem)
    return problems


def _builtin_flow_problems(
    name: str,
    flow: JsonObject,
    roles: AbstractSet[str],
    role_dependencies: Mapping[str, tuple[str, ...]],
) -> list[str]:
    """Проверить граф встроенного flow по установленным ролям."""
    problems = [] if roles else [NO_ROLES_PROBLEM]
    problems.extend(
        _validate_flow(name, flow, roles, frozenset(), role_dependencies=role_dependencies)
    )
    return problems


def _select_builtin_flow(
    repo: Path, name: str, *, selected_by: str, mutation_qa: bool
) -> Selection:
    """Валидировать и вернуть встроенный flow по его зарезервированному имени."""
    flow = builtin_flows.get_builtin_flow(name, mutation_qa=mutation_qa)
    roles, role_dependencies, role_problems = role_inventory(repo)
    problems = [*role_problems, *_builtin_flow_problems(name, flow, roles, role_dependencies)]
    if problems:
        raise FlowConfigError(
            f"cannot select built-in flow '{name}':\n  - " + "\n  - ".join(problems),
            remedy="install backend-orchestration and the required built-in role manifests",
        )
    return Selection(name=name, selected_by=selected_by, flow=flow, source="builtin")


def select_flow(
    repo: Path, requested: str | None, *, mutation_qa: bool = False
) -> Selection | None:
    """Выбрать flow до запуска: явный `requested` важнее `default_flow`.

    Встроенный flow (`builtin-backend`) выбирается явно, с файлом `.harness/flows.json` и без
    него, либо как `default_flow` файла. Без файла и без `requested` возвращает None — действует
    встроенный pipeline. Иначе сначала валидирует весь файл, поэтому ни явный выбор flow из файла,
    ни встроенный `default_flow` не обходят его проверку. `mutation_qa` сообщает, что в проекте
    включена политика мутаций: от неё зависит граф встроенного flow.
    """
    if requested is not None and builtin_flows.is_builtin_flow_name(requested):
        return _select_builtin_flow(
            repo, requested, selected_by="explicit", mutation_qa=mutation_qa
        )
    config, problems = load_config(repo)
    if config is None and not problems:
        if requested is None:
            return None
        raise FlowConfigError(
            f"flow '{requested}' is requested, but .harness/flows.json does not exist",
            remedy="create .harness/flows.json with that flow or run without --flow",
        )
    if not problems:
        roles, role_dependencies, role_problems = role_inventory(repo)
        problems = [*role_problems, *validate_config(config, roles, role_dependencies=role_dependencies)]
    if problems or config is None:
        _raise(problems)
    assert config is not None
    flows: dict[str, JsonObject] = config["flows"]
    if requested is None:
        builtin = builtin_default(config)
        if builtin is not None:
            return _select_builtin_flow(
                repo, builtin, selected_by="default", mutation_qa=mutation_qa
            )
        name = str(config["default_flow"])
        return Selection(name=name, selected_by="default", flow=flows[name], source="file")
    if requested not in flows:
        known = ", ".join(sorted(flows))
        raise FlowConfigError(
            f"unknown flow '{requested}' (defined: {known})",
            remedy="pass a flow defined in .harness/flows.json",
        )
    return Selection(name=requested, selected_by="explicit", flow=flows[requested], source="file")
