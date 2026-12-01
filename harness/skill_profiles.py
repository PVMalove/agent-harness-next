"""Профили скиллов: валидатор `.harness/skill-profiles.json`, сканер зависимостей и resolver (ADR 0044).

Модуль работает только над данными: файлом конфигурации, деревом скиллов
`{имя: {путь внутри каталога скилла: bytes}}` и множеством ролей (или `None`, когда
backend-orchestration не установлен). Он импортирует только stdlib, `harness.errors` и
`harness.json_types` и ставится в проект ресурсом engineering-suite, поэтому работает и без
`harness.orchestration`. Resolver не читает окружение и не принимает параметр выбора профиля:
результат зависит только от файла и установленных скиллов.

JSON Schema для редакторов лежит в `harness/project/skill-profiles.schema.json`; рукописный
валидатор повторяет её, `tests/core/test_skill_profiles.py` держит их согласованными.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet

from harness.errors import HarnessError
from harness.json_types import JsonObject

CONFIG_REL = Path(".harness/skill-profiles.json")
SKILLS_REL = Path(".harness/skills")
ROLES_REL = Path(".harness/orchestration/roles")
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
# Copy of harness.orchestration.contract.ROLE_CONTRACT_STEMS: the shared contract is not a role.
ROLE_CONTRACT_STEMS = frozenset({"common", "_common"})
TOP_LEVEL_KEYS = frozenset(
    {"$schema", "profiles", "interactive", "worker", "budget", "context_window_tokens"}
)
RESOLVED_SCHEMA = 1
SCHEMA_REMEDY = (
    "fix .harness/skill-profiles.json (schema: harness/project/skill-profiles.schema.json) "
    "and repeat the command"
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


def _unexpected(where: str, value: Mapping[str, object], allowed: AbstractSet[str]) -> list[str]:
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
        if not isinstance(item, str) or not NAME_PATTERN.match(item):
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
        if not NAME_PATTERN.match(name):
            problems.append(f"profiles: invalid name '{name}'")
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
            problems.extend(_name_list(f"{where}.skills", profile["skills"], non_empty=True))
        if "ignore_mentions" in profile:
            problems.extend(
                _name_list(
                    f"{where}.ignore_mentions", profile["ignore_mentions"], non_empty=False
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
        if not NAME_PATTERN.match(role):
            problems.append(f"worker.roles: invalid name '{role}'")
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
    if "context_window_tokens" in data and not _is_positive_int(data["context_window_tokens"]):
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


def _skill_files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts or path.suffix == ".pyc" or not path.is_file():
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


def disk_roles(repo: Path) -> frozenset[str]:
    """Роли, установленные в проекте: stem файлов `.harness/orchestration/roles/*.md`."""
    root = repo / ROLES_REL
    if not root.is_dir():
        return frozenset()
    return frozenset(
        path.stem
        for path in root.glob("*.md")
        if path.is_file() and path.stem not in ROLE_CONTRACT_STEMS
    )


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
        if len(path.parts) == len(prefix) + 1 and path.parts[:-1] == prefix and path.suffix == ".md":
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
    if resolution.errors:
        raise SkillProfileError(
            "invalid .harness/skill-profiles.json:\n  - " + "\n  - ".join(resolution.errors),
            remedy=SCHEMA_REMEDY,
        )
    for warning in resolution.warnings:
        print(f"warning: {warning}")
    return resolution


def check(repo: Path, *, orchestration_enabled: bool) -> Resolution | None:
    """Проверить профили против установленных скиллов и ролей для `harness health`; None без файла."""
    config, problems = load_config(repo)
    if config is None and not problems:
        return None
    if problems:
        return Resolution(errors=tuple(problems))
    roles = disk_roles(repo) if orchestration_enabled else None
    return resolve(config, disk_skills(repo), roles)
