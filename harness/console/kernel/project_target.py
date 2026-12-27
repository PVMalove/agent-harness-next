"""Read-only project selection and explicit installation plans."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from harness.configuration_schema import PACKAGE
from harness.errors import HarnessError
from harness.storage import rel_posix
from harness.health.model import JsonObject

from .catalog import SETUP_COMMANDS, CatalogEntry


@dataclass(frozen=True)
class ProjectTarget:
    repo: Path
    action: Literal["init", "adopt", "update"]
    capabilities: tuple[str, ...]
    conflicts: tuple[str, ...]
    # The project's own files the installation meets: instruction files and discovery paths.
    found: tuple[str, ...] = ()


# A cold, busy machine (a Windows CI runner starting its first git.exe) needs more than a few seconds.
GIT_TIMEOUT_SECONDS = 30


# The status line shows the first line; the hint below it names the next step.
LOCK_BROKEN = (
    "harness.lock повреждён\n"
    "Сначала проверьте существующую установку: «Диагностика» (3)."
)


def _read_lock(repo: Path) -> JsonObject | None:
    """The CLI's lock reader: here a broken lock is an error of the target."""
    from harness.package_snapshot import load_lock

    try:
        return load_lock(repo)
    except HarnessError:
        raise ValueError(LOCK_BROKEN) from None


def inspect_target(value: str) -> ProjectTarget:
    if not value.strip():
        raise ValueError("Выберите каталог проекта")
    repo = Path(value).expanduser().resolve()
    if not repo.is_dir():
        raise ValueError(
            "Каталог проекта не существует\n"
            "Проверьте путь или выберите папку через «Обзор папок»."
        )
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(
            "Git недоступен или не отвечает\n"
            "Проверьте, что git установлен и доступен в PATH."
        ) from None
    if result.returncode != 0:
        raise ValueError(
            "Это не Git-проект\n"
            "Сначала выполните в каталоге: git init (y — копировать команду)"
        )
    repo = Path(result.stdout.strip()).resolve()
    selected: tuple[str, ...] = ()
    try:
        lock = _read_lock(repo)
        if lock is not None:
            capabilities = lock["capabilities"]
            known = dict(capability_options())
            if (
                not isinstance(lock.get("files", {}), dict)
                or not isinstance(capabilities, list)
                or not all(isinstance(x, str) for x in capabilities)
                or any(name not in known for name in capabilities)
            ):
                raise ValueError
            selected = tuple(dict.fromkeys(capabilities))
    except (ValueError, KeyError, TypeError):
        raise ValueError(LOCK_BROKEN) from None
    conflicts = tuple(
        rel_posix(path, repo)
        for path in (
            repo / ".agents/skills",
            repo / ".claude/skills",
            repo / ".harness/skills",
        )
        if path.exists() or path.is_symlink()
    )
    found = (
        tuple(name for name in ("AGENTS.md", "CLAUDE.md") if (repo / name).exists())
        + conflicts
    )
    return ProjectTarget(
        repo,
        "update" if lock is not None else ("adopt" if found else "init"),
        selected,
        conflicts,
        found,
    )


_LABELS = {
    "project-foundation": "Основа — небольшой набор инструкций и скиллов",
    "mattpocock-suite": "Upstream — полный закреплённый набор скиллов",
    "engineering-suite": "Workflow — задачи, QA и ручная настройка project.json",
    "backend-orchestration": "Backend — workflow и роли; добавляет orchestration.json",
    "standards-core": "Стандарты — архитектура, общие стандарты и шаблоны",
    "standards-python": "Стандарты Python — нормы Python поверх standards-core",
    "standards-csharp": "Стандарты C# — нормы C# поверх standards-core",
}


@lru_cache(maxsize=1)
def capability_options() -> tuple[tuple[str, str], ...]:
    """Every catalog capability; a new one without a curated label shows its description."""
    catalog = json.loads((PACKAGE / "CAPABILITIES.json").read_text(encoding="utf-8"))
    return tuple(
        (name, _LABELS.get(name) or str(entry.get("description", name)))
        for name, entry in catalog.items()
    )


def capability_title(name: str) -> str:
    """The short name of a capability (`Workflow`); one without a curated label is its id."""
    head, separator, _ = dict(capability_options()).get(name, name).partition(" — ")
    return head if separator else name


def capability_summary(name: str) -> str:
    """The one-line description of a capability, as a sentence."""
    label = dict(capability_options()).get(name, name)
    _, separator, tail = label.partition(" — ")
    text = tail if separator else label
    return text[:1].upper() + text[1:]


_DETAILS = {
    "project-foundation": "Добавляет инструкции и базовые скиллы. Не создаёт project.json и orchestration.json; подходит, когда нужен только общий каркас.",
    "mattpocock-suite": "Полный закреплённый upstream-набор скиллов. Не содержит workflow project.json; подходит, когда нужны только скиллы.",
    "engineering-suite": "Workflow задач, QA и code-review; создаёт project.json. Нужен для мастера project.json; без ролей оркестрации.",
    "backend-orchestration": "Всё из workflow плюс роли и координатор; добавляет orchestration.json. Выбирайте для backend-проекта с автоматизацией этапов.",
    "standards-core": "Устанавливает базовые стандарты и шаблоны в .harness/standards/, а схему в .harness/standards.schema.json.",
    "standards-python": "Расширяет standards-core стандартами Python в .harness/standards/python/.",
    "standards-csharp": "Расширяет standards-core стандартами C# в .harness/standards/csharp/.",
}


def capability_details(name: str) -> str:
    """Russian consequences of a capability; unknown ones fall back to the catalog text."""
    return _DETAILS.get(name) or dict(capability_options()).get(name, name)


def installation_entry(target: ProjectTarget, capability: str) -> CatalogEntry:
    """The CLI command of an installation, expressed as an ordinary catalog entry."""
    if capability not in dict(capability_options()):
        raise ValueError("Неизвестная capability")
    # The server job's own entry with the capability filled in, so the shown command and the
    # confirmation are those of the command the server runs.
    entry = next(
        item for item in SETUP_COMMANDS if item.key == f"setup-{target.action}"
    )
    return replace(
        entry,
        argv=tuple(part.replace("{capability}", capability) for part in entry.argv),
    )


def installation_plan(target: ProjectTarget, capability: str) -> list[str]:
    return installation_entry(target, capability).cli_argv(target.repo)


def installation_blockers(target: ProjectTarget, capability: str) -> tuple[str, ...]:
    """Use the same snapshot comparison as the CLI, before any installation writes."""
    from harness.package_snapshot import package_files, snapshot_diff
    from harness.health.project_files import DISCOVERY_LINKS, native_link_target

    blocked: set[str] = set()
    repo = target.repo
    for relative, expected in DISCOVERY_LINKS.items():
        path = repo / relative
        if path.exists() or path.is_symlink():
            if not path.is_symlink() or os.readlink(path) != native_link_target(
                expected
            ):
                blocked.add(relative)
    lock = _read_lock(repo)
    owned = (lock or {}).get("files", {})
    if not isinstance(owned, dict):
        raise ValueError(LOCK_BROKEN)
    for relative in package_files([capability]):
        path = repo / relative
        if (path.exists() and relative not in owned) or path.is_symlink():
            blocked.add(relative)
        for parent in path.parents:
            if parent == repo:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                blocked.add(rel_posix(parent, repo))
    if lock:
        try:
            diff = snapshot_diff(repo, [capability])
        except HarnessError:
            raise ValueError(LOCK_BROKEN) from None
        blocked.update(diff.get("local_changed", []))
        blocked.update(diff.get("conflict", []))
    return tuple(sorted(blocked))


@dataclass(frozen=True)
class CapabilityContents:
    """What installing one capability brings, as its resolved install plan (`extends`,
    `overrides`, `additions` and `resources` of harness/CAPABILITIES.json) lists it: the managed
    files harness.lock tracks, the skills, and the hook scripts the runtime settings wire."""

    files: int
    skills: int
    hooks: int


# The resolved contents of the one package key `_contents_key` last gave.
_CONTENTS: dict[tuple[object, ...], dict[str, CapabilityContents]] = {}


def _contents_key() -> tuple[object, ...]:
    """What changes the contents: the harness version, the catalog and the hook templates."""
    from harness.health.hook_settings import ADAPTERS
    from harness.package_snapshot import (
        CAPABILITIES_FILE,
        PROJECT_TEMPLATE_DIR,
        version,
    )

    files = (
        CAPABILITIES_FILE,
        *(PROJECT_TEMPLATE_DIR / item.template for item in ADAPTERS),
    )
    return (
        version(),
        *((stat.st_mtime_ns, stat.st_size) for stat in map(Path.stat, files)),
    )


def _wired_hooks() -> int:
    """The hook scripts the runtime settings templates wire, counted once across the runtimes."""
    from harness.health.hook_settings import ADAPTERS, script_name
    from harness.package_snapshot import PROJECT_TEMPLATE_DIR

    wired: set[str] = set()
    for adapter in ADAPTERS:
        document: object = json.loads(
            (PROJECT_TEMPLATE_DIR / adapter.template).read_text(encoding="utf-8")
        )
        hooks = document.get("hooks") if isinstance(document, dict) else None
        for groups in hooks.values() if isinstance(hooks, dict) else []:
            for group in groups if isinstance(groups, list) else []:
                handlers = group.get("hooks") if isinstance(group, dict) else None
                for handler in handlers if isinstance(handlers, list) else []:
                    if (name := script_name(handler)) is not None:
                        wired.add(name)
    return len(wired)


def _resolve_contents() -> tuple[dict[str, CapabilityContents], bool]:
    """The contents of every catalog capability, read from the package without writing; the flag
    is False when a capability could not be resolved and is left out."""
    from harness.health.project_files import SEED_CAPABILITIES
    from harness.package_snapshot import (
        capabilities,
        package_files,
        resolve_capability_skills,
    )

    catalog = capabilities()
    hooks = _wired_hooks()
    found: dict[str, CapabilityContents] = {}
    for name in catalog:
        try:
            files = len(package_files([name]))
            skills = len(resolve_capability_skills(name, catalog))
        except (HarnessError, OSError):
            continue
        # The CLI seeds the hooks only for these capabilities (`seed_capability_extras`).
        found[name] = CapabilityContents(
            files, skills, hooks if name in SEED_CAPABILITIES else 0
        )
    return found, len(found) == len(catalog)


def capability_contents() -> dict[str, CapabilityContents]:
    """The files, skills and hooks each catalog capability installs, by name. The result is kept
    until the harness version or the mtime of CAPABILITIES.json or a hook template changes; a
    capability the package cannot resolve is absent and is retried on the next call."""
    try:
        key = _contents_key()
        cached = _CONTENTS.get(key)
        if cached is not None:
            return dict(cached)
        found, complete = _resolve_contents()
    except (HarnessError, OSError, ValueError):
        return {}
    _CONTENTS.clear()
    if complete:
        _CONTENTS[key] = found
    return dict(found)
