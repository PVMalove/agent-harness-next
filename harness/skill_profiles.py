"""Профили скиллов: валидатор `.harness/skill-profiles.json`, сканер зависимостей и resolver (ADR 0044).

Resolver работает только над данными: файлом конфигурации, деревом скиллов
`{имя: {путь внутри каталога скилла: bytes}}` и множеством ролей (или `None`, когда
backend-orchestration не установлен). Модуль импортирует только stdlib, `harness.errors`,
`harness.json_types` и `harness.health.project_files` и ставится в проект ресурсом
engineering-suite рядом с `.harness/health/`, поэтому работает и без `harness.orchestration`.
Resolver не читает окружение и не принимает параметр выбора профиля: результат зависит только
от файла и установленных скиллов.

`build` — единственная функция сборки `.harness/skill-profiles/<профиль>/` (ссылки на скиллы и
`REGISTRY.md`) и `.harness/skill-profiles.lock.json`; её вызывают `harness init|adopt|update` и
`harness health --fix`, поэтому их байты совпадают по построению.

JSON Schema для редакторов лежит в `harness/project/skill-profiles.schema.json`; рукописный
валидатор повторяет её, `tests/core/test_skill_profiles.py` держит их согласованными.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet

from harness.errors import HarnessError
from harness.health.project_files import native_link_target, profile_registry
from harness.json_types import JsonObject

CONFIG_REL = Path(".harness/skill-profiles.json")
LOCK_REL = Path(".harness/skill-profiles.lock.json")
PROFILES_REL = Path(".harness/skill-profiles")
SKILLS_LINK_TARGET = "../.harness/skills"
PROFILE_LINK_PREFIX = "../.harness/skill-profiles/"
SKILLS_REL = Path(".harness/skills")
ROLES_REL = Path(".harness/orchestration/roles")
PROJECT_ROLES_REL = Path(".harness/roles")
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
# Copy of harness.orchestration.contract.ROLE_CONTRACT_STEMS: the shared contract is not a role.
ROLE_CONTRACT_STEMS = frozenset({"common", "_common"})
ROLE_MODES = frozenset({"read-only", "write"})
RESOURCE_KINDS = frozenset({"skill", "rule", "agent"})
PROJECT_ROLE_WRITE_TOOLS = frozenset(
    {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "edit_file", "replace"}
)
PROJECT_ROLE_FIELDS = frozenset(
    {"name", "mode", "required_capabilities", "risk_triggers", "tools", "required_resources"}
)
TOP_LEVEL_KEYS = frozenset(
    {"$schema", "profiles", "interactive", "worker", "budget", "context_window_tokens"}
)
RESOLVED_SCHEMA = 1
SCHEMA_REMEDY = (
    "fix the listed problems in .harness/skill-profiles.json and repeat the command"
)

_ROOT = "skill-profiles.json"
_PROFILE_KEYS = frozenset({"skills", "ignore_mentions"})
_WORKER_KEYS = frozenset({"default", "roles"})
_BUDGET_KEYS = frozenset({"total_tokens", "profiles"})
_HARD_REFERENCE = re.compile(r"(?<![\w.])(?:\.\./)+([a-z0-9][a-z0-9_-]*)/")
_SOFT_MENTION = re.compile(r"(?<![\w./-])/([a-z0-9][a-z0-9_-]*)(?![\w/-])")

SkillTree = Mapping[str, Mapping[str, bytes]]


class SkillProfileError(HarnessError):
    """Конфигурация профилей скиллов некорректна; команда останавливается до первой записи."""


@dataclass(frozen=True)
class Resolution:
    """Результат resolver: resolved-структура (пустая при ошибках), ошибки и предупреждения."""

    resolved: JsonObject = field(default_factory=dict)
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def load_config(repo: Path) -> tuple[JsonObject | None, list[str]]:
    """Прочитать `.harness/skill-profiles.json`: (None, []) без файла, иначе (данные, проблемы чтения)."""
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


def _unexpected(
    where: str, value: Mapping[str, object], allowed: AbstractSet[str]
) -> list[str]:
    return [f"{where}: unexpected key '{key}'" for key in sorted(set(value) - allowed)]


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _name_list(where: str, value: object, *, non_empty: bool) -> list[str]:
    if not isinstance(value, list):
        return [f"{where}: must be an array of names"]
    problems: list[str] = []
    if non_empty and not value:
        problems.append(f"{where}: must not be empty")
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not NAME_PATTERN.fullmatch(item):
            problems.append(f"{where}: invalid name {item!r}")
        elif item in seen:
            problems.append(f"{where}: duplicate '{item}'")
        else:
            seen.add(item)
    return problems


def _profile_ref(where: str, value: object, profiles: AbstractSet[str]) -> list[str]:
    if not isinstance(value, str):
        return [f"{where}: must be a profile name"]
    if value not in profiles:
        return [f"{where}: unknown profile '{value}'"]
    return []


def _validate_profiles(value: object) -> tuple[list[str], set[str]]:
    if not isinstance(value, dict):
        return ["profiles: must be an object"], set()
    problems: list[str] = []
    names: set[str] = set()
    for name, profile in value.items():
        if not NAME_PATTERN.fullmatch(name):
            problems.append(f"profiles: invalid name {name!r}")
            continue
        names.add(name)
        where = f"profiles.{name}"
        if not isinstance(profile, dict):
            problems.append(f"{where}: must be an object")
            continue
        problems.extend(_unexpected(where, profile, _PROFILE_KEYS))
        if "skills" not in profile:
            problems.append(f"{where}: missing required key 'skills'")
        else:
            problems.extend(
                _name_list(f"{where}.skills", profile["skills"], non_empty=True)
            )
        if "ignore_mentions" in profile:
            problems.extend(
                _name_list(
                    f"{where}.ignore_mentions",
                    profile["ignore_mentions"],
                    non_empty=False,
                )
            )
    return problems, names


def _validate_worker(value: object, profiles: AbstractSet[str]) -> list[str]:
    if not isinstance(value, dict):
        return ["worker: must be an object"]
    problems = _unexpected("worker", value, _WORKER_KEYS)
    if "default" in value:
        problems.extend(_profile_ref("worker.default", value["default"], profiles))
    roles = value.get("roles", {})
    if not isinstance(roles, dict):
        problems.append("worker.roles: must be an object")
        return problems
    for role, profile in roles.items():
        if not NAME_PATTERN.fullmatch(role):
            problems.append(f"worker.roles: invalid name {role!r}")
            continue
        problems.extend(_profile_ref(f"worker.roles.{role}", profile, profiles))
    return problems


def _validate_budget(value: object, profiles: AbstractSet[str]) -> list[str]:
    if not isinstance(value, dict):
        return ["budget: must be an object"]
    problems = _unexpected("budget", value, _BUDGET_KEYS)
    if "total_tokens" in value and not _is_positive_int(value["total_tokens"]):
        problems.append("budget.total_tokens: must be an integer >= 1")
    limits = value.get("profiles", {})
    if not isinstance(limits, dict):
        problems.append("budget.profiles: must be an object")
        return problems
    for profile, limit in limits.items():
        if profile not in profiles:
            problems.append(f"budget.profiles: unknown profile '{profile}'")
        if not _is_positive_int(limit):
            problems.append(f"budget.profiles.{profile}: must be an integer >= 1")
    return problems


def validate_config(data: object) -> list[str]:
    """Собрать все нарушения схемы файла профилей сразу, без остановки на первом."""
    if not isinstance(data, dict):
        return [f"{_ROOT}: must be a JSON object"]
    problems = _unexpected(_ROOT, data, TOP_LEVEL_KEYS)
    if "$schema" in data and not isinstance(data["$schema"], str):
        problems.append("$schema: must be a string")
    profiles: set[str] = set()
    if "profiles" in data:
        profile_problems, profiles = _validate_profiles(data["profiles"])
        problems.extend(profile_problems)
    if "interactive" in data:
        problems.extend(_profile_ref("interactive", data["interactive"], profiles))
    if "worker" in data:
        problems.extend(_validate_worker(data["worker"], profiles))
    if "budget" in data:
        problems.extend(_validate_budget(data["budget"], profiles))
    if "context_window_tokens" in data and not _is_positive_int(
        data["context_window_tokens"]
    ):
        problems.append("context_window_tokens: must be an integer >= 1")
    return problems


def scan_dependencies(
    skill: str, files: Mapping[str, bytes], installed: AbstractSet[str]
) -> tuple[frozenset[str], frozenset[str]]:
    """Вернуть (жёсткие ссылки `../<скилл>/`, мягкие упоминания `/<скилл>`) по всем файлам скилла.

    Учитываются только установленные скиллы, кроме самого `skill`; жёсткая зависимость не
    повторяется в мягких. Файл, который не декодируется как UTF-8, пропускается.
    """
    hard: set[str] = set()
    soft: set[str] = set()
    for content in files.values():
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            continue
        hard.update(_HARD_REFERENCE.findall(text))
        soft.update(_SOFT_MENTION.findall(text))
    known = set(installed) - {skill}
    hard &= known
    return frozenset(hard), frozenset((soft & known) - hard)


def canonical_json(value: object) -> bytes:
    """Канонические байты JSON для хэшей resolver."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def skill_profile_sha256(profile: str, skills: list[JsonObject]) -> str:
    """SHA-256 профиля по его имени и парам (имя, sha256 SKILL.md), отсортированным по имени."""
    entries = sorted(
        ({"name": skill["name"], "sha256": skill["sha256"]} for skill in skills),
        key=lambda entry: str(entry["name"]),
    )
    return _sha256(canonical_json({"profile": profile, "skills": entries}))


def resolve(
    config: object, skills: SkillTree, roles: AbstractSet[str] | None
) -> Resolution:
    """Проверить конфигурацию против дерева скиллов и ролей и построить resolved-структуру.

    `roles=None` означает, что backend-orchestration не установлен: раздел `worker` тогда даёт
    предупреждение и не применяется. Ошибки оставляют `resolved` пустым.
    """
    problems = validate_config(config)
    if problems or not isinstance(config, dict):
        return Resolution(errors=tuple(problems))
    errors: list[str] = []
    warnings: list[str] = []
    installed = {name for name, files in skills.items() if "SKILL.md" in files}
    scans: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
    profiles: JsonObject = {}
    for name in sorted(config.get("profiles", {})):
        profile = config["profiles"][name]
        members = set(profile["skills"])
        ignored = set(profile.get("ignore_mentions", []))
        entries: list[JsonObject] = []
        for skill in sorted(members):
            if skill not in installed:
                errors.append(
                    f"profile '{name}': skill '{skill}' is not installed in .harness/skills"
                )
                continue
            if skill not in scans:
                scans[skill] = scan_dependencies(skill, skills[skill], installed)
            hard, soft = scans[skill]
            errors.extend(
                f"profile '{name}': skill '{skill}' references ../{dependency}/ "
                f"but '{dependency}' is not in the profile"
                for dependency in sorted(hard - members)
            )
            warnings.extend(
                f"profile '{name}': skill '{skill}' mentions /{mention} outside the profile; "
                f"add '{mention}' or list it in ignore_mentions"
                for mention in sorted(soft - members - ignored)
            )
            entries.append(
                {
                    "name": skill,
                    "path": (SKILLS_REL / skill).as_posix(),
                    "sha256": _sha256(skills[skill]["SKILL.md"]),
                }
            )
        profiles[name] = {
            "skills": entries,
            "skill_profile_sha256": skill_profile_sha256(name, entries),
        }
    worker: JsonObject | None = None
    section = config.get("worker")
    if section is not None and roles is None:
        warnings.append(
            "worker section does not apply: backend-orchestration is not installed"
        )
    elif section is not None and roles is not None:
        role_map = section.get("roles", {})
        installed_roles = ", ".join(sorted(roles)) or "none"
        errors.extend(
            f"worker.roles: unknown role '{role}' (installed: {installed_roles})"
            for role in sorted(role_map)
            if role not in roles
        )
        worker = {"default": section.get("default"), "roles": dict(role_map)}
    if errors:
        return Resolution(errors=tuple(errors), warnings=tuple(warnings))
    resolved: JsonObject = {
        "schema": RESOLVED_SCHEMA,
        "config_sha256": _sha256(canonical_json(config)),
        "profiles": profiles,
        "interactive": config.get("interactive"),
        "worker": worker,
    }
    return Resolution(resolved=resolved, warnings=tuple(warnings))


def profile_for_role(resolved: JsonObject, role: str) -> str | None:
    """Профиль роли: `worker.roles[role]`, иначе `worker.default`, иначе None."""
    worker = resolved.get("worker")
    if not isinstance(worker, dict):
        return None
    roles = worker.get("roles") or {}
    profile = roles.get(role, worker.get("default"))
    return profile if isinstance(profile, str) else None


REBUILD_REMEDY = (
    "run `harness health --fix` to rebuild .harness/skill-profiles.lock.json "
    "from .harness/skill-profiles.json, then repeat the command"
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _stale(reason: str) -> SkillProfileError:
    return SkillProfileError(
        f".harness/skill-profiles.lock.json {reason}", remedy=REBUILD_REMEDY
    )


def brief_snapshot(repo: Path, role: str) -> JsonObject | None:
    """Снимок профиля роли для brief: `{"skill_profile": {name, skills}, "skill_profile_sha256"}`.

    Источник — resolved-файл, привязанный к `.harness/skill-profiles.json` через
    `config_sha256` (ADR 0044). Без конфигурации возвращает None (оставшийся lock не читается);
    роль без профиля и без `worker.default` тоже даёт None. Некорректная конфигурация поднимает
    `SkillProfileError` с `SCHEMA_REMEDY`, устаревший или повреждённый lock — с `REBUILD_REMEDY`.
    Функция только читает файлы.
    """
    config, problems = load_config(repo)
    if config is None and not problems:
        return None
    problems = problems or validate_config(config)
    if problems or config is None:
        raise SkillProfileError(
            "invalid .harness/skill-profiles.json:\n  - " + "\n  - ".join(problems),
            remedy=SCHEMA_REMEDY,
        )
    try:
        lock = json.loads((repo / LOCK_REL).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _stale(f"cannot be read: {type(exc).__name__}") from exc
    if not isinstance(lock, dict):
        raise _stale("is not a JSON object")
    if lock.get("config_sha256") != _sha256(canonical_json(config)):
        raise _stale("was built from another .harness/skill-profiles.json")
    if "worker" in config and lock.get("worker") is None:
        raise _stale("was built without backend-orchestration")
    name = profile_for_role(lock, role)
    if name is None:
        return None
    profiles = lock.get("profiles")
    profile = profiles.get(name) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict) or not isinstance(profile.get("skills"), list):
        raise _stale(f"has no profile '{name}'")
    skills: list[JsonObject] = [
        {"name": entry.get("name"), "sha256": entry.get("sha256")}
        for entry in profile["skills"]
        if isinstance(entry, dict)
    ]
    snapshot: JsonObject = {"name": name, "skills": skills}
    pinned = profile.get("skill_profile_sha256")
    if len(skills) != len(profile["skills"]) or snapshot_problems(snapshot, pinned):
        raise _stale(f"has an inconsistent profile '{name}'")
    return {"skill_profile": snapshot, "skill_profile_sha256": pinned}


def snapshot_problems(snapshot: object, pinned: object) -> list[str]:
    """Нарушения пары brief-а `skill_profile` / `skill_profile_sha256`; пустой список — пара согласована.

    Последняя проверка пересчитывает `skill_profile_sha256` по снимку и сравнивает с `pinned`.
    """
    problems: list[str] = []
    if not isinstance(pinned, str) or not _SHA256.fullmatch(pinned):
        problems.append("skill_profile_sha256 must be a sha256 hex digest")
    if not isinstance(snapshot, dict):
        return [*problems, "skill_profile must be an object"]
    if set(snapshot) != {"name", "skills"}:
        problems.append("skill_profile must have exactly the keys name and skills")
    name = snapshot.get("name")
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        problems.append(f"skill_profile.name: invalid name {name!r}")
    skills = snapshot.get("skills")
    if not isinstance(skills, list) or not skills:
        return [*problems, "skill_profile.skills must be a non-empty array"]
    seen: set[str] = set()
    for index, entry in enumerate(skills):
        where = f"skill_profile.skills[{index}]"
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256"}:
            problems.append(f"{where}: must have exactly the keys name and sha256")
            continue
        skill = entry["name"]
        if not isinstance(skill, str) or not NAME_PATTERN.fullmatch(skill):
            problems.append(f"{where}.name: invalid name {skill!r}")
        elif skill in seen:
            problems.append(f"{where}.name: duplicate '{skill}'")
        else:
            seen.add(skill)
        if not isinstance(entry["sha256"], str) or not _SHA256.fullmatch(
            entry["sha256"]
        ):
            problems.append(f"{where}.sha256 must be a sha256 hex digest")
    if not problems and skill_profile_sha256(str(name), skills) != pinned:
        problems.append("skill_profile does not match skill_profile_sha256")
    return problems


def _skill_files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if (
            "__pycache__" in relative.parts
            or path.suffix == ".pyc"
            or not path.is_file()
        ):
            continue
        files[relative.as_posix()] = path.read_bytes()
    return files


def disk_skills(repo: Path) -> dict[str, dict[str, bytes]]:
    """Скиллы проекта на диске: каталоги `.harness/skills/*` с `SKILL.md` и все их файлы."""
    root = repo / SKILLS_REL
    if not root.is_dir():
        return {}
    return {
        path.name: _skill_files(path)
        for path in sorted(root.iterdir())
        if path.is_dir() and (path / "SKILL.md").is_file()
    }


def parse_role_frontmatter_text(text: str, where: str) -> dict[str, str | list[str]]:
    """Разобрать YAML-like frontmatter манифеста роли (stdlib-only, поддерживает `key: []`)."""
    match = re.match(r"\A---\r?\n(?P<body>.*?)\r?\n---(?:\r?\n|$)", text, re.DOTALL)
    if not match:
        raise ValueError(f"role manifest {where!r} has no valid frontmatter")
    metadata: dict[str, str | list[str]] = {}
    current: str | None = None
    for line in match.group("body").splitlines():
        if not line.strip():
            continue
        item = re.fullmatch(r"\s+-\s+(.+?)\s*", line)
        if item:
            if current is None:
                raise ValueError(f"role manifest {where!r} has an orphan list item")
            existing = metadata.setdefault(current, [])
            if not isinstance(existing, list):
                raise ValueError(f"role manifest {where!r} has invalid frontmatter")
            existing.append(item.group(1))
            continue
        field_match = re.fullmatch(r"([a-z_]+):\s*(.*?)\s*", line)
        if not field_match:
            raise ValueError(f"role manifest {where!r} has invalid frontmatter")
        key, value = field_match.groups()
        if value == "[]":
            current = None
            metadata[key] = []
        elif not value:
            current = key
            metadata[key] = []
        else:
            current = None
            metadata[key] = value
    return metadata


def parse_resource_dependency(spec: object) -> tuple[str | None, str]:
    """Разобрать спецификацию `<id>` или `<kind>:<id>` в `(kind | None, resource_id)`."""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError(f"invalid resource dependency {spec!r}")
    if ":" in spec:
        kind, sep, resource_id = spec.partition(":")
        if not sep or kind not in RESOURCE_KINDS or not NAME_PATTERN.fullmatch(resource_id):
            raise ValueError(f"invalid resource dependency {spec!r}")
        return kind, resource_id
    if not NAME_PATTERN.fullmatch(spec):
        raise ValueError(f"invalid resource dependency {spec!r}")
    return None, spec


def _non_empty_string_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(item, str) and bool(item.strip()) for item in value
    )


def _valid_project_tools(value: object) -> bool:
    return (
        isinstance(value, list)
        and _non_empty_string_list(value)
        and len(set(value)) == len(value)
    )


def validate_project_role_manifest(
    role: Mapping[str, object], stem: str, where: str
) -> list[str]:
    """Проверить frontmatter проектной роли (`.harness/roles/*.md`) без зависимости от orchestration."""
    problems: list[str] = []
    unknown = sorted(set(role) - PROJECT_ROLE_FIELDS)
    if unknown:
        problems.append(f"project role manifest {where} has unknown field(s): {', '.join(unknown)}")
    if role.get("name") != stem:
        problems.append(f"project role manifest {where} name must be {stem!r}")
    if stem in ROLE_CONTRACT_STEMS or not NAME_PATTERN.fullmatch(stem):
        problems.append(
            f"project role manifest {where} has invalid or reserved role name {stem!r}"
        )
    mode = role.get("mode")
    if not isinstance(mode, str) or mode not in ROLE_MODES:
        problems.append(
            f"project role manifest {where} mode must be one of {', '.join(sorted(ROLE_MODES))}"
        )
    tools = role.get("tools")
    if not _valid_project_tools(tools):
        problems.append(
            f"project role manifest {where} tools must be a non-empty list of unique tool names"
        )
    elif mode == "read-only":
        assert isinstance(tools, list)
        write_tools = sorted(
            str(tool)
            for tool in tools
            if str(tool).split("(", 1)[0].strip() in PROJECT_ROLE_WRITE_TOOLS
        )
        if write_tools:
            problems.append(
                f"project role manifest {where} read-only role cannot declare write tool(s): "
                + ", ".join(write_tools)
            )
    if "required_capabilities" in role and not _non_empty_string_list(role["required_capabilities"]):
        problems.append(
            f"project role manifest {where} required_capabilities must be a non-empty list"
        )
    if "risk_triggers" in role and not _non_empty_string_list(role["risk_triggers"]):
        problems.append(
            f"project role manifest {where} risk_triggers must be a non-empty list"
        )
    if "required_resources" in role:
        raw_deps = role["required_resources"]
        if not isinstance(raw_deps, list):
            problems.append(
                f"project role manifest {where} required_resources must be a list"
            )
        else:
            seen: set[str] = set()
            for item in raw_deps:
                try:
                    kind, resource_id = parse_resource_dependency(item)
                except ValueError as exc:
                    problems.append(f"project role manifest {where} {exc}")
                    continue
                if item in seen:
                    problems.append(
                        f"project role manifest {where} required_resources has duplicate '{item}'"
                    )
                seen.add(str(item))
                _ = (kind, resource_id)
    return problems


def builtin_disk_roles(repo: Path) -> frozenset[str]:
    """Штатные роли, установленные в проекте: stem файлов `.harness/orchestration/roles/*.md`."""
    root = repo / ROLES_REL
    if not root.is_dir():
        return frozenset()
    return frozenset(
        path.stem
        for path in root.glob("*.md")
        if path.is_file() and path.stem not in ROLE_CONTRACT_STEMS
    )


def role_inventory(repo: Path) -> tuple[frozenset[str], dict[str, tuple[str, ...]], list[str]]:
    """Инвентарь штатных и проектных ролей: `(valid_roles, required_resources_by_role, problems)`."""
    repo_resolved = repo.resolve()
    builtin = set(builtin_disk_roles(repo))
    roles: set[str] = set(builtin)
    dependencies: dict[str, tuple[str, ...]] = {}
    problems: list[str] = []

    builtin_root = repo / ROLES_REL
    if builtin_root.is_dir():
        for path in sorted(builtin_root.glob("*.md")):
            if path.stem in ROLE_CONTRACT_STEMS or not path.is_file():
                continue
            try:
                manifest = parse_role_frontmatter_text(path.read_text(encoding="utf-8"), path.name)
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            raw_deps = manifest.get("required_resources")
            if isinstance(raw_deps, list):
                dependencies[path.stem] = tuple(str(item) for item in raw_deps)
            else:
                dependencies[path.stem] = ()

    project_root = repo / PROJECT_ROLES_REL
    if project_root.exists() or project_root.is_symlink():
        try:
            resolved_dir = project_root.resolve(strict=True)
        except (OSError, RuntimeError):
            problems.append(
                f"project roles directory '{PROJECT_ROLES_REL.as_posix()}' cannot be resolved"
            )
            return frozenset(roles), dependencies, problems
        if not resolved_dir.is_relative_to(repo_resolved):
            problems.append(
                f"project roles directory '{PROJECT_ROLES_REL.as_posix()}' resolves outside the project"
            )
            return frozenset(roles), dependencies, problems
        if not resolved_dir.is_dir():
            problems.append(
                f"project roles path '{PROJECT_ROLES_REL.as_posix()}' is not a directory"
            )
            return frozenset(roles), dependencies, problems
        for path in sorted(project_root.glob("*.md")):
            stem = path.stem
            where = f"{PROJECT_ROLES_REL.as_posix()}/{path.name}"
            if stem in ROLE_CONTRACT_STEMS:
                problems.append(
                    f"project role manifest {where} uses reserved contract stem {stem!r}"
                )
                continue
            if not NAME_PATTERN.fullmatch(stem):
                problems.append(
                    f"project role manifest {where} has invalid role name {stem!r}"
                )
                continue
            if stem in builtin:
                problems.append(
                    f"project role manifest {where} collides with built-in role {stem!r}"
                )
                continue
            try:
                resolved_file = path.resolve(strict=True)
            except (OSError, RuntimeError):
                problems.append(
                    f"project role manifest {where} cannot be resolved"
                )
                continue
            if not resolved_file.is_relative_to(repo_resolved):
                problems.append(
                    f"project role manifest {where} resolves outside the project"
                )
                continue
            if not resolved_file.is_file():
                problems.append(
                    f"project role manifest {where} is not a file"
                )
                continue
            try:
                text = resolved_file.read_text(encoding="utf-8")
                manifest = parse_role_frontmatter_text(text, path.name)
            except UnicodeDecodeError:
                problems.append(f"project role manifest {where} is not UTF-8 text")
                continue
            except OSError as exc:
                problems.append(f"project role manifest {where} cannot be read: {exc}")
                continue
            except ValueError as exc:
                problems.append(f"project role manifest {where}: {exc}")
                continue
            role_problems = validate_project_role_manifest(manifest, stem, path.name)
            if role_problems:
                problems.extend(role_problems)
                continue
            roles.add(stem)
            raw_deps = manifest.get("required_resources")
            dependencies[stem] = tuple(str(item) for item in raw_deps) if isinstance(raw_deps, list) else ()
    return frozenset(roles), dependencies, problems


def disk_roles(repo: Path) -> frozenset[str]:
    """Роли проекта на диске: штатные (`.harness/orchestration/roles/*.md`) и валидные проектные (`.harness/roles/*.md`)."""
    roles, _, _ = role_inventory(repo)
    return roles


def planned_skills(
    repo: Path, package: Mapping[str, bytes], previous_managed: AbstractSet[str]
) -> dict[str, dict[str, bytes]]:
    """Дерево скиллов после установки пакета, ещё до записи файлов.

    Это скиллы пакета плюс собственные скиллы проекта на диске, которых нет в пакете и которые
    не были managed в прошлом lock (такие update удалит).
    """
    tree: dict[str, dict[str, bytes]] = {}
    prefix = SKILLS_REL.parts
    for relative, content in package.items():
        parts = Path(relative).parts
        if len(parts) >= 4 and parts[:2] == prefix:
            tree.setdefault(parts[2], {})[Path(*parts[3:]).as_posix()] = content
    for name, files in disk_skills(repo).items():
        if name not in tree and name not in previous_managed:
            tree[name] = files
    return tree


def planned_roles(package: Mapping[str, bytes]) -> frozenset[str] | None:
    """Роли из пакета; None, когда пакет не ставит backend-orchestration (нет файлов ролей)."""
    prefix = ROLES_REL.parts
    roles: set[str] = set()
    found = False
    for relative in package:
        path = Path(relative)
        if (
            len(path.parts) == len(prefix) + 1
            and path.parts[:-1] == prefix
            and path.suffix == ".md"
        ):
            found = True
            if path.stem not in ROLE_CONTRACT_STEMS:
                roles.add(path.stem)
    return frozenset(roles) if found else None


def preflight(
    repo: Path, package: Mapping[str, bytes], *, previous_managed: AbstractSet[str]
) -> Resolution | None:
    """Проверить профили против планового дерева до первой записи `init`, `adopt` или `update`.

    Без файла возвращает None и ничего не выводит. Ошибки поднимают `SkillProfileError`
    (CLI завершается с кодом 2); предупреждения печатаются в stdout.
    """
    config, problems = load_config(repo)
    if config is None and not problems:
        return None
    if problems:
        resolution = Resolution(errors=tuple(problems))
    else:
        resolution = resolve(
            config,
            planned_skills(repo, package, previous_managed),
            planned_roles(package),
        )
    _raise_errors(resolution)
    for warning in resolution.warnings:
        print(f"warning: {warning}")
    return resolution


def _raise_errors(resolution: Resolution) -> None:
    if resolution.errors:
        raise SkillProfileError(
            "invalid .harness/skill-profiles.json:\n  - "
            + "\n  - ".join(resolution.errors),
            remedy=SCHEMA_REMEDY,
        )


def check(repo: Path, *, orchestration_enabled: bool) -> Resolution | None:
    """Проверить профили против установленных скиллов и ролей для `harness health`; None без файла."""
    config, problems = load_config(repo)
    if config is None and not problems:
        return None
    if problems:
        return Resolution(errors=tuple(problems))
    roles = disk_roles(repo) if orchestration_enabled else None
    return resolve(config, disk_skills(repo), roles)


# --- Build of profile directories and the resolved file ---------------------------------------


@dataclass(frozen=True)
class Entry:
    """Ожидаемая запись каталога профилей: ссылка (`target`) или файл (`data`)."""

    target: str | None = None
    data: bytes | None = None


@dataclass(frozen=True)
class BuildResult:
    """Итог сборки: профиль `interactive` (или None) и repo-relative пути, которые изменились."""

    interactive: str | None
    changed: tuple[str, ...]


def resolved_bytes(resolved: JsonObject) -> bytes:
    """Байты `.harness/skill-profiles.lock.json`: порядок ключей resolver, отступ 2, перевод строки."""
    return (json.dumps(resolved, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _profile_skills(resolved: JsonObject) -> dict[str, list[str]]:
    return {
        name: [str(skill["name"]) for skill in profile["skills"]]
        for name, profile in (resolved.get("profiles") or {}).items()
    }


def expected_state(repo: Path, resolved: JsonObject) -> dict[str, Entry]:
    """Ожидаемое содержимое `.harness/skill-profiles/` и resolved-файл по resolved-структуре.

    Ссылка скилла относительна (`../../skills/<скилл>`), поэтому жёсткая ссылка `../<dep>/`
    из каталога профиля попадает в ссылку того же профиля.
    """
    state: dict[str, Entry] = {}
    for profile, skills in sorted(_profile_skills(resolved).items()):
        root = PROFILES_REL / profile
        for skill in skills:
            state[(root / skill).as_posix()] = Entry(
                target=native_link_target(f"../../skills/{skill}")
            )
        state[(root / "REGISTRY.md").as_posix()] = Entry(
            data=profile_registry(repo, profile, frozenset(skills)).encode("utf-8")
        )
    state[LOCK_REL.as_posix()] = Entry(data=resolved_bytes(resolved))
    return state


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _matches(path: Path, entry: Entry) -> bool:
    if entry.target is not None:
        return path.is_symlink() and os.readlink(path) == entry.target
    try:
        return (
            not path.is_symlink() and path.is_file() and path.read_bytes() == entry.data
        )
    except OSError:
        return False


def _extra_paths(repo: Path, state: Mapping[str, Entry]) -> list[str]:
    """Записи внутри `PROFILES_REL`, которых нет в ожидаемом состоянии: лишний профиль целиком."""
    root = repo / PROFILES_REL
    if root.is_symlink() or not root.is_dir():
        return []
    profiles = {
        Path(relative).parts[2]
        for relative in state
        if Path(relative).parts[:2] == PROFILES_REL.parts
    }
    extra: list[str] = []
    for child in sorted(root.iterdir()):
        relative = (PROFILES_REL / child.name).as_posix()
        if child.name not in profiles:
            extra.append(relative)
            continue
        if child.is_symlink() or not child.is_dir():
            continue
        extra.extend(
            (PROFILES_REL / child.name / entry.name).as_posix()
            for entry in sorted(child.iterdir())
            if (PROFILES_REL / child.name / entry.name).as_posix() not in state
        )
    return extra


def drift(repo: Path, resolved: JsonObject | None) -> list[str]:
    """Отсортированные repo-relative пути, где диск расходится с ожидаемым состоянием профилей.

    `resolved=None` (конфигурации нет) — расхождение составляют оставшиеся `PROFILES_REL` и
    `LOCK_REL`.
    """
    if resolved is None:
        return [
            relative.as_posix()
            for relative in (PROFILES_REL, LOCK_REL)
            if _present(repo / relative)
        ]
    state = expected_state(repo, resolved)
    divergent = [
        relative
        for relative, entry in state.items()
        if not _matches(repo / relative, entry)
    ]
    return sorted({*divergent, *_extra_paths(repo, state)})


def _remove(path: Path) -> None:
    """Удалить ссылку, файл или каталог; ссылку на каталог в Windows снимает только `rmdir`."""
    if path.is_symlink():
        try:
            path.unlink()
        except (IsADirectoryError, PermissionError):
            os.rmdir(path)
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _ensure_directory(path: Path, changed: list[str], repo: Path) -> None:
    if not path.is_symlink() and path.is_dir():
        return
    if _present(path):
        _remove(path)
        changed.append(path.relative_to(repo).as_posix())
    path.mkdir(parents=True)


def build(repo: Path, *, orchestration_enabled: bool) -> BuildResult:
    """Собрать `.harness/skill-profiles/<профиль>/` и `.harness/skill-profiles.lock.json` по диску.

    Единственная функция сборки для `harness init|adopt|update` и `harness health --fix`.
    Без конфигурации удаляет оставшиеся артефакты; некорректная конфигурация поднимает
    `SkillProfileError` до первой записи. Совпадающие записи не переписываются.
    """
    resolution = check(repo, orchestration_enabled=orchestration_enabled)
    changed: list[str] = []
    if resolution is None:
        for leftover in drift(repo, None):
            _remove(repo / leftover)
            changed.append(leftover)
        return BuildResult(interactive=None, changed=tuple(changed))
    _raise_errors(resolution)
    resolved = resolution.resolved
    state = expected_state(repo, resolved)
    for extra in _extra_paths(repo, state):
        _remove(repo / extra)
        changed.append(extra)
    _ensure_directory(repo / PROFILES_REL, changed, repo)
    for profile in sorted(_profile_skills(resolved)):
        _ensure_directory(repo / PROFILES_REL / profile, changed, repo)
    for relative, entry in state.items():
        path = repo / relative
        if _matches(path, entry):
            continue
        if entry.target is not None:
            if _present(path):
                _remove(path)
            os.symlink(entry.target, path, target_is_directory=True)
        else:
            if path.is_symlink() or path.is_dir():
                _remove(path)
            assert entry.data is not None
            _write_bytes(path, entry.data)
        changed.append(relative)
    interactive = resolved.get("interactive")
    return BuildResult(
        interactive=interactive if isinstance(interactive, str) else None,
        changed=tuple(sorted(set(changed))),
    )


def discovery_target(interactive: str | None) -> str:
    """Цель discovery-ссылок main checkout: профиль `interactive` или весь набор скиллов."""
    return (
        SKILLS_LINK_TARGET if interactive is None else PROFILE_LINK_PREFIX + interactive
    )


def is_managed_discovery_target(raw: str) -> bool:
    """Цель ссылки поставлена harness: весь набор скиллов или каталог одного профиля."""
    target = raw.replace(os.sep, "/")
    if target == SKILLS_LINK_TARGET:
        return True
    return target.startswith(PROFILE_LINK_PREFIX) and bool(
        NAME_PATTERN.fullmatch(target[len(PROFILE_LINK_PREFIX) :])
    )


def expected_discovery_target(repo: Path) -> str:
    """Цель discovery-ссылок по resolved-файлу: `interactive` из него, иначе весь набор скиллов."""
    try:
        data = json.loads((repo / LOCK_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return SKILLS_LINK_TARGET
    interactive = data.get("interactive") if isinstance(data, dict) else None
    if isinstance(interactive, str) and NAME_PATTERN.fullmatch(interactive):
        return discovery_target(interactive)
    return SKILLS_LINK_TARGET
