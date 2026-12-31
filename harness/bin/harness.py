#!/usr/bin/env python3
# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""CLI пакетирования harness проекта во время сборки. Не участвует в сессиях агента."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

# Captured read-only before `_bootstrap_cli()` reconfigures streams in CLI mode so `harness health`
# can still warn about the console's own encoding (harness.health.checks.environment.check_output_encoding).
ORIGINAL_STDOUT_ENCODING: str | None = getattr(sys.stdout, "encoding", None)
MIN_PYTHON = (3, 12)  # same floor as bin/install-global.py and scripts/test_clean_room
PACKAGE = Path(__file__).resolve().parent.parent
ROOT = PACKAGE.parent


def _bootstrap_cli() -> None:
    """Configure UTF-8 stdio and verify the minimum Python version for CLI execution."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    if sys.version_info < MIN_PYTHON:
        sys.stderr.write(
            "[ERROR] harness requires Python %s+ (found %s).\n"
            % (".".join(map(str, MIN_PYTHON)), sys.version.split()[0])
        )
        sys.exit(1)


if __name__ == "__main__":
    # Run as a script, this file's own directory is on sys.path, where `harness.py` would shadow the
    # `harness` package; ROOT goes first even when PYTHONPATH already lists it behind that directory.
    _BIN_DIR = Path(__file__).resolve().parent
    sys.path[:] = [
        entry
        for entry in sys.path
        if entry != str(ROOT) and Path(entry or os.curdir).resolve() != _BIN_DIR
    ]
    sys.path.insert(0, str(ROOT))
from harness.errors import HarnessError, print_and_exit
from harness.branch_delete import BranchDeleteRefused, delete_merged_branch
from harness.cleanup import apply_cleanup, plan_cleanup, plan_digest, remove_worktree
from harness.fmea import db as fmea_db
from harness.fmea import triggers
from harness.worktree_venv import WorktreeVenvError, link_worktree_venv
from harness.source_checkout import SourceCheckoutError, update_source_checkout
from harness.uninstall import (
    CLAUDE_MD_SEED,
    GEMINI_MD_SEED,
    CONFIRM_WORD,
    GITIGNORE_LINES as RUNTIME_GITIGNORE_LINES,
    LEGACY_INSTRUCTIONS_DIR,
    SEED_FOLDERS,
    seed_sources,
    apply_uninstall,
    plan_uninstall,
)
from harness.memory import (
    build as memory_build,
    evaluate_memory,
    search_with_refresh as memory_search,
    rebuild as memory_rebuild,
    sync as memory_sync,
)
from harness import runtime_cutover
from harness.storage import storage_path
from harness.runtime_adapters import adapter_problem, is_adapter
from harness import skill_invocation
from harness import skill_profiles
from harness import resource_snapshots, worktree_profiles, worktree_skills
from harness import context_budget
from harness.seed_install import (
    FORCED_REASON as FORCED_REASON,
    OUTDATED_REASON as OUTDATED_REASON,
    SEED_BACKUP_REL as SEED_BACKUP_REL,
    SEED_GROUP_LABELS as SEED_GROUP_LABELS,
    SEED_MOVED_SECTIONS as SEED_MOVED_SECTIONS,
    MovedSection as MovedSection,
    SeedBackup as SeedBackup,
    SeedInstall as SeedInstall,
    baselined_seed_files as baselined_seed_files,
    hook_template_files as hook_template_files,
    moved_section_notices as moved_section_notices,
    read_seed_baseline as read_seed_baseline,
    seed_groups as seed_groups,
    write_lock as write_lock,
)
from harness.seed_links import propose_contract_links, print_contract_proposals
from harness.standards import (
    DEFAULT_MAX_NOISE_RATIO as DEFAULT_STANDARDS_MAX_NOISE,
    DEFAULT_MIN_RECALL_AT_5 as DEFAULT_STANDARDS_MIN_RECALL,
    evaluate_standards_rag,
    generate_index as generate_standards_index,
    install_rag_model as install_standards_rag_model,
    install_rag_runtime as install_standards_rag_runtime,
    load_config as load_standards_config,
    lock_local_standards,
    rebuild_rag_cache as rebuild_standards_rag_cache,
    search_standards,
    validate_document_file as validate_standard_document_file,
    validate_standards,
    verify_local_standard,
)
from harness.health import git_hooks
from harness.health import registry as health_registry
from harness.health import render as health_render
from harness.health import report_json as health_report_json
from harness.health import worktree_profile
from harness.health.checks.hooks import describe_hook, recorded_managed_entries
from harness.health.hook_catalog import (
    WRAPPERS_DIR,
    call_programs_directly,
    project_hooks,
    runtimes,
    settings,
    to_bytes,
)
from harness.health.hook_settings import (
    critical_wiring,
    merge_git_settings,
    merge_hooks,
    template_digests,
)
from harness.health.model import JsonObject
from harness.health.project_files import (
    BACKEND_ORCHESTRATION_CAPABILITY,
    DISCOVERY_LINKS,
    HOOK_POLICY_REL,
    INTEGRATIONS_REL,
    JSON_READ_ERRORS,
    LOCK_REL,
    REGISTRY_REL,
    STANDARDS_CAPABILITIES,
    STANDARDS_CONFIG_REL,
    STANDARDS_INDEX_REL,
    STANDARDS_LOCAL_LOCK_REL,
    TEST_PATH_PATTERN,
    TRACKER_FIELDS,
    TRACKER_HOST_PATTERN,
    TRACKER_HOST_RULE,
    TRACKER_HOSTED_TYPES,
    TRACKER_PROJECT_PATTERN,
    TRACKER_PROJECT_RULE,
    TRACKER_TYPES,
    digest,
    fail,
    git_command,
    native_link_target,
    project_registry,
    project_skill_files,
    public_skill_names,
    skill_inventory,
    test_runner_problems,
    tracker_field_problems,
)
from harness.health.project_tracker import resolve_project_tracker
from harness.package_snapshot import (
    HARNESS_CLI as HARNESS_CLI,
    INSTRUCTIONS_TARGET as INSTRUCTIONS_TARGET,
    PROJECT_TEMPLATE_DIR as PROJECT_TEMPLATE_DIR,
    PackageError,
    build_project_json as build_project_json,
    capabilities as capabilities,
    load_lock as load_lock,
    package_files as package_files,
    render as render,
    resolve_capability_skills as resolve_capability_skills,
    seed_differing as seed_differing,
    seed_template_files as seed_template_files,
    seed_template_sources as seed_template_sources,
    selected_capabilities as selected_capabilities,
    selected_resources as selected_resources,
    selected_skills as selected_skills,
    snapshot_diff as snapshot_diff,
    version as version,
)

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter

# Bound of each local git probe (`rev-parse`); git that does not answer counts as unavailable.
GIT_TIMEOUT_SECONDS = 10
# argparse errors of the --test-* flags; like the tracker rules, they never quote the value.
TEST_PATH_RULE = "must be a relative glob without '..' segments"
TEST_RUNNER_COMMAND_RULE = (
    "must split into non-empty arguments with exactly one {test_id} argument, "
    "not the first"
)


def write_registry(repo: Path) -> None:
    """Записать актуальный реестр скиллов в файл REGISTRY.md проекта."""
    path = repo / REGISTRY_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        content = project_registry(repo)
    except ValueError as exc:
        fail(str(exc))
    path.write_text(content, encoding="utf-8", newline="\n")


def skill_file_hashes(repo: Path, directory: Path) -> dict[str, str]:
    """Вычислить хэши sha256 всех файлов скилла относительно его директории."""
    return {
        path.relative_to(directory).as_posix(): digest(path.read_bytes())
        for path in project_skill_files(repo, directory)
    }


def _run_git(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str] | None:
    """Выполнить git в `repo`; None — git не запустился или не ответил за GIT_TIMEOUT_SECONDS."""
    try:
        return subprocess.run(
            git_command(repo, *arguments),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def source_revision() -> str:
    """Получить ревизию Git исходного репозитория harness."""
    result = _run_git(ROOT, "rev-parse", "HEAD")
    if result is None or result.returncode != 0:
        return "uncommitted"
    return result.stdout.strip()


def ensure_git_repo(repo: Path) -> None:
    """Убедиться, что целевая директория является репозиторием Git."""
    result = _run_git(repo, "rev-parse", "--show-toplevel")
    if result is None:
        fail(
            f"cannot run git in {repo}: git is missing or did not answer in "
            f"{GIT_TIMEOUT_SECONDS}s (install git or check the repository, then retry)"
        )
    if result.returncode != 0:
        fail(f"not a Git repository: {repo} (run 'git init' there first)")


def _is_accessible_dir(path: Path) -> bool:
    """Return True when `path` resolves to an accessible directory.

    On Windows a file symlink pointing to a directory raises `PermissionError` (`WinError 5`)
    from `Path.is_dir()`; treat that as an unusable link so `ensure_links` can repair it.
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def ensure_links(
    repo: Path,
    *,
    target: str = skill_profiles.SKILLS_LINK_TARGET,
    replace: bool = False,
    fix_hint: str = "remove or rename it, then retry",
    keep: frozenset[str] = frozenset(),
) -> list[str]:
    """Создать или обновить символические ссылки обнаружения скиллов для сред выполнения.

    `target` — весь набор скиллов или каталог профиля `interactive` (ADR 0044). Ссылку с целью,
    поставленной harness, заменяет без `replace`; чужую ссылку — только с `replace`, каталог — никогда.
    Корни из `keep` принадлежат профилю ресурсов worktree и не трогаются (#1167).
    """
    changed: list[str] = []
    native_target = native_link_target(target)
    for relative in DISCOVERY_LINKS:
        if relative in keep:
            continue
        path = repo / relative
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            continue
        if (
            path.is_symlink()
            and os.readlink(path) == native_target
            and _is_accessible_dir(path)
        ):
            continue
        if path.is_symlink() or path.exists():
            managed = path.is_symlink() and skill_profiles.is_managed_discovery_target(
                os.readlink(path)
            )
            if not managed and not replace:
                fail(
                    f"discovery path already exists and is not managed: {path} ({fix_hint})"
                )
            if not path.is_symlink() and path.is_dir():
                fail(f"refusing to replace directory: {path}")
            try:
                path.unlink()
            except IsADirectoryError:
                os.rmdir(path)
            except PermissionError:
                continue
        try:
            path.symlink_to(native_target, target_is_directory=True)
            changed.append(relative)
        except PermissionError:
            continue
    return changed


def _profile_guard(
    repo: Path, selected: list[str], package: Iterable[str], lock: JsonObject | None
) -> frozenset[str]:
    """Refuse before the first write when a worktree resource profile cannot survive the install.

    Returns the discovery roots the profile owns, which `ensure_links` keeps (#1167). A main
    checkout or a worktree without a profile gets an empty set and the previous behaviour."""
    state = worktree_profile.inspect(repo)
    command = f"harness worktree-profile {state.main} {repo}"
    if state.state == "interrupted":
        fail(
            f"a worktree resource profile switch of {repo} was interrupted ({state.detail}); "
            f"run {command} --recover, then repeat the command"
        )
    if state.state == "unreadable":
        fail(
            f"the worktree resource profile of {repo} cannot be read ({state.detail}); restore "
            "the manifest, or remove the managed links by hand and delete it, then repeat the "
            "command"
        )
    if state.state == "applied":
        targets = set(package)
        targets.update(
            seed_template_files(
                repo, orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected
            )
        )
        targets.update((lock or {}).get("files") or {})
        owned = sorted(set(state.links) & targets)
        if owned:
            fail(
                f"worktree resource profile '{state.profile}' owns {', '.join(owned)}: the "
                f"install would write through its managed links into {state.main}; run "
                f"{command} --reset, repeat the command, then apply --profile {state.profile} "
                "again"
            )
    return worktree_profile.owned_roots(state)


def explicit_invocation(
    repo: Path, selected: list[str], lock: JsonObject, args: argparse.Namespace
) -> set[str]:
    try:
        previous = skill_invocation.requested_skills(lock)
    except ValueError as exc:
        fail(str(exc))
    requested = set(args.no_model_invocation or [])
    cleared = set(args.clear_no_model_invocation or [])
    names = {source.name for source in selected_skills(selected)}
    if unknown := (requested | cleared) - names:
        fail(f"unknown managed skill(s): {', '.join(sorted(unknown))}")
    if requested & cleared:
        fail("a skill cannot be both added to and cleared from explicit invocation")
    selected_skills_with_policy = ((previous | requested) - cleared) & names
    try:
        skill_invocation.check_targets(
            repo, selected_skills_with_policy | previous, lock.get("files") or {}
        )
    except ValueError as exc:
        fail(str(exc))
    return selected_skills_with_policy


def write_snapshot(
    repo: Path, selected: list[str], *, force: bool, explicit: set[str]
) -> list[str]:
    """Записать снимок файлов возможностей, сформировать harness.lock и обновить реестр."""
    files = package_files(selected, explicit)
    previous_lock = load_lock(repo) or {}
    previous_hashes = previous_lock.get("files") or {}
    for relative in files:
        if is_adapter(relative):
            problem = adapter_problem(
                repo, relative, previous_hashes.get(relative), force=force
            )
            if problem:
                fail(
                    f"adapter conflict: {relative}: {problem}; preserve or move the local file before retrying"
                )
    skills_root = repo / ".harness/skills"
    skills_root.mkdir(parents=True, exist_ok=True)

    if force:
        lock = load_lock(repo) or {}
        for relative in lock.get("files") or {}:
            path = repo / relative
            if (
                is_adapter(relative)
                and relative not in files
                and adapter_problem(repo, relative, previous_hashes.get(relative))
            ):
                continue
            if path.is_file():
                path.unlink()

    written: list[str] = []
    for relative, data in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if "/scripts/" in f"/{relative}/" and data.startswith(b"#!"):
            path.chmod(path.stat().st_mode | 0o111)
        written.append(relative)

    lock = {
        "schema": 1,
        "package_version": version(),
        "source_revision": source_revision(),
        "capabilities": selected,
        "files": {relative: digest(data) for relative, data in sorted(files.items())},
    }
    if explicit:
        lock["explicit_invocation"] = sorted(explicit)
    if "seed_files" in previous_lock:
        lock["seed_files"] = previous_lock["seed_files"]
    write_lock(repo, lock)
    prune_empty_skill_directories(repo)
    write_registry(repo)
    written.append(LOCK_REL.as_posix())
    written.append(REGISTRY_REL.as_posix())
    return written


def prune_empty_skill_directories(repo: Path) -> None:
    """Удалить пустые директории скиллов (включая вложенные), оставшиеся после удаления управляемых скиллов."""
    root = repo / ".harness/skills"
    if not root.is_dir():
        return
    for directory in root.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue
        for subdir in sorted(
            (p for p in directory.rglob("*") if not p.is_symlink() and p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        ):
            try:
                subdir.rmdir()
            except OSError:
                pass
        try:
            directory.rmdir()
        except OSError:
            pass


REPO_MAP_REGISTRY_REL = Path(
    ".harness/.sandboxes/cache/repo_map/parser_bundle/registry"
)


def _non_empty_string(value: object) -> bool:
    """Проверить, является ли значение непустой строкой."""
    return isinstance(value, str) and bool(value)


def _string_list(value: object) -> bool:
    """Проверить, является ли значение списком непустых строк."""
    return isinstance(value, list) and all(_non_empty_string(item) for item in value)


def record_integration(
    repo: Path,
    *,
    identifier: str,
    kind: str,
    runtimes: list[str],
    config: Path,
    secret_refs: list[str],
    verify: str,
    managed_entries: list[str] | None = None,
) -> None:
    """Зарегистрировать или обновить запись интеграции в .harness/integrations.json.

    `managed_entries` — отсортированные отпечатки managed hook-записей, которые harness записал
    в `config`: по ним слияние отличает устаревшую запись от правки пользователя."""
    entries = [
        entry
        for entry in read_integrations(repo)
        if not (isinstance(entry, dict) and entry.get("id") == identifier)
    ]
    entry: JsonObject = {
        "id": identifier,
        "kind": kind,
        "runtimes": runtimes,
        "config": config.as_posix(),
        "sha256": digest((repo / config).read_bytes()),
        "secret_refs": secret_refs,
        "verify": verify,
    }
    if managed_entries is not None:
        entry["managed_entries"] = sorted(managed_entries)
    entries.append(entry)
    write_integrations(repo, entries)


def read_integrations(repo: Path) -> list[object]:
    """Записи .harness/integrations.json; нечитаемый каталог останавливает CLI, а не теряется."""
    path = repo / INTEGRATIONS_REL
    data: object = {}
    if path.is_file():
        # Never rewrite an inventory that cannot be read: it holds the project's own entries.
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except JSON_READ_ERRORS as exc:
            fail(f"cannot read {path}: {exc} (fix or remove it, then retry)")
    existing = (data.get("integrations") if isinstance(data, dict) else None) or []
    if not isinstance(data, dict) or not isinstance(existing, list):
        fail(
            f"cannot read {path}: expected an object with an integrations list "
            "(fix or remove it, then retry)"
        )
    return list(existing)


def write_integrations(repo: Path, entries: list[object]) -> None:
    """Записать .harness/integrations.json со схемой 1."""
    path = repo / INTEGRATIONS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema": 1, "integrations": entries}, indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


RUNTIME_EVENTS_VERIFY = (
    "Open a fresh session of the runtime and confirm that the commands of "
    ".harness/runtime-events.json run at their lifecycle events."
)


def record_runtime_events(repo: Path, changed: list[str]) -> None:
    """Inventory every native config that holds Harness-written lifecycle hooks.

    Each such runtime gets a `runtime-events-<runtime>` entry at the current file hash; other
    entries of a config this write changed get the new hash too. Entries of runtimes that no
    longer own a hook are dropped."""
    from harness.health.runtime_contract import NATIVE_ADAPTERS
    from harness.runtime_events import owned_configs

    try:
        owned = owned_configs(repo)
    except (OSError, ValueError) as exc:
        fail(f"runtime events: {exc}")
    if not owned and not (repo / INTEGRATIONS_REL).is_file():
        return
    ids = {f"runtime-events-{adapter.runtime}" for adapter in NATIVE_ADAPTERS}
    entries: list[object] = []
    for entry in read_integrations(repo):
        if isinstance(entry, dict):
            if entry.get("id") in ids:
                continue
            config = entry.get("config")
            if config in changed and (repo / str(config)).is_file():
                entry["sha256"] = digest((repo / str(config)).read_bytes())
        entries.append(entry)
    for runtime, config in owned.items():
        if not (repo / config).is_file():
            continue
        entries.append(
            {
                "id": f"runtime-events-{runtime}",
                "kind": "hook",
                "runtimes": [runtime],
                "config": config,
                "sha256": digest((repo / config).read_bytes()),
                "secret_refs": [],
                "verify": RUNTIME_EVENTS_VERIFY,
            }
        )
    write_integrations(repo, entries)


def print_diff(result: JsonObject) -> None:
    """Вывести текстовый отчёт о различиях снимка файлов в консоль."""
    print(f"state: {result['state']}")
    if "capabilities" in result:
        print(f"capabilities: {', '.join(result['capabilities'])}")
    for key in (
        "added",
        "missing",
        "package_changed",
        "local_changed",
        "conflict",
        "retired",
    ):
        for path in result.get(key, []):
            print(f"  {key}: {path}")


ENGINEERING_CAPABILITY = "engineering-suite"


def missing_runtime_gitignore_lines(content: str) -> list[str]:
    """Определить строки игнорирования рантайма, отсутствующие в файле .gitignore."""
    existing = set(content.splitlines())
    harness_ignored = ".harness/" in existing or "/.harness/" in existing
    return [
        line
        for line in RUNTIME_GITIGNORE_LINES
        if line not in existing
        and not (harness_ignored and line.startswith("/.harness/"))
    ]


def _stdin_is_terminal() -> bool:
    """Определить, подключён ли stdin к терминалу пользователя.

    На Windows `isatty()` истинен для любого символьного устройства, включая NUL, поэтому
    терминалом считается только дескриптор консоли.
    """
    if not sys.stdin.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    mode = ctypes.c_ulong()
    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def _prompt(label: str, default: str) -> str:
    """Запросить строковое значение у пользователя с дефолтным вариантом."""
    if not _stdin_is_terminal():
        return default
    try:
        answer = input(f"{label} [{default}]: ").strip()
    except EOFError:
        return default
    return answer or default


def _seed_tracker_dict(repo: Path, args: argparse.Namespace) -> JsonObject | None:
    """Собрать объект `tracker` нового project.json или None, если поле не пишется.

    Флаги --tracker-* важнее всего; в терминале остальное спрашивается с дефолтами из origin
    (docs/adr/0011). Ответ или флаг — явный выбор, он пишется даже как `local`; без них пишется
    только полностью выведенный трекер GitHub/GitLab.
    """
    origin = resolve_project_tracker(repo).from_origin
    flags = {name: getattr(args, f"tracker_{name}", None) for name in TRACKER_FIELDS}
    explicit = _stdin_is_terminal() or any(flags.values())
    tracker_type = flags["type"] or _prompt(
        "tracker type (github/gitlab/local)", origin.type
    )
    field: JsonObject = {"type": tracker_type}
    for name, label in (
        ("host", "tracker host[:port]"),
        ("project", "tracker project (group/sub/project)"),
    ):
        value = flags[name]
        if value is None and tracker_type in TRACKER_HOSTED_TYPES:
            # The host and project of origin are no default for a tracker of another hosted type.
            default = (
                getattr(origin, name)
                if origin.type in (tracker_type, "local")
                else None
            )
            value = _prompt(label, default or "")
        if value:
            field[name] = value
    problems = tracker_field_problems(field)
    if problems:
        # The problems never quote a value: a pasted URL can carry credentials.
        if explicit:
            print(
                f"harness: tracker field left out: {'; '.join(problems)}",
                file=sys.stderr,
            )
        return None
    if tracker_type not in TRACKER_HOSTED_TYPES and not explicit:
        return None
    return field


def _seed_tracker_field(repo: Path, args: argparse.Namespace) -> str:
    """Совместимая строковая обёртка над `_seed_tracker_dict`."""
    field = _seed_tracker_dict(repo, args)
    if field is None:
        return ""
    return '\n  "tracker": ' + json.dumps(field, ensure_ascii=False) + ","


def _seed_test_dict(args: argparse.Namespace) -> tuple[list[str], JsonObject | None]:
    """Собрать `test_paths` и `test_runner` нового project.json как типизированные объекты."""
    paths = list(dict.fromkeys(getattr(args, "test_path", None) or []))
    command = getattr(args, "test_runner_command", None)
    runner: JsonObject | None = None
    if command:
        runner = {"command": command}
        build = getattr(args, "test_build_command", None)
        if build:
            runner["build"] = {
                "command": build,
                "artifact_paths": args.test_artifact_path,
            }
        engine = getattr(args, "test_database_engine", None)
        if engine:
            runner["database"] = {
                "engine": engine,
                "test_ids": args.test_database_test_id,
                "command": args.test_database_command,
                "ready_command": args.test_database_ready_command,
            }
    return paths, runner


def _seed_test_fields(args: argparse.Namespace) -> str:
    """Собрать записи `test_paths` и `test_runner` нового project.json для шаблона; "" — флагов нет.

    Поля пишутся только по флагам --test-path и --test-runner-command: без `test_paths` тест-автор
    выключен, а значения зависят от раскладки и стека проекта (site/docs/hooks/run-test.md).
    """
    paths, runner = _seed_test_dict(args)
    fields = ""
    if paths:
        fields += '\n  "test_paths": ' + json.dumps(paths, ensure_ascii=False) + ","
    if runner is not None:
        fields += '\n  "test_runner": ' + json.dumps(runner, ensure_ascii=False) + ","
    return fields


def _test_runner_command(value: str) -> list[str]:
    """argparse-тип --test-runner-command: argv без шелла по правилам `test_runner`; ошибка не
    цитирует значение."""
    try:
        command = shlex.split(value)
    except ValueError:
        command = []
    if not command or test_runner_problems({"command": command}):
        raise argparse.ArgumentTypeError(TEST_RUNNER_COMMAND_RULE)
    return command


def _preparation_command(value: str) -> list[str]:
    try:
        command = shlex.split(value)
    except ValueError:
        command = []
    if not command or any(
        not part or "{test_id}" in part or "\x00" in part for part in command
    ):
        raise argparse.ArgumentTypeError("must be non-empty argv without {test_id}")
    return command


def _validate_test_options(
    args: argparse.Namespace, root: argparse.ArgumentParser
) -> None:
    groups = (
        ("test_build_command", "test_artifact_path"),
        (
            "test_database_engine",
            "test_database_test_id",
            "test_database_command",
            "test_database_ready_command",
        ),
    )
    for group in groups:
        present = [bool(getattr(args, name, None)) for name in group]
        if any(present) and (
            not all(present) or not getattr(args, "test_runner_command", None)
        ):
            root.error(
                "incomplete --test-build/--test-database option group or missing --test-runner-command"
            )
    if getattr(args, "test_runner_command", None):
        _, runner = _seed_test_dict(args)
        if runner is not None and test_runner_problems(runner):
            root.error("invalid --test-build/--test-database settings")


def _matching_arg(pattern: str, rule: str) -> Callable[[str], str]:
    """Создать argparse-тип, принимающий значение по `pattern`; ошибка не цитирует значение."""

    def parse(value: str) -> str:
        if not re.fullmatch(pattern, value):
            raise argparse.ArgumentTypeError(rule)
        return value

    return parse


def _install_hook_config(
    repo: Path, adapter: Adapter, seeds: SeedInstall
) -> list[str]:
    """Записать или слить файл hooks одного ИИ, напечатать отчёт и зарегистрировать интеграцию.

    Нет файла или он forced — файл пишется целиком. Иначе записи harness сливаются по пути команды
    скрипта, записи пользователя не меняются; файл, который нельзя разобрать, остаётся как есть."""
    config = Path(adapter.config)
    template = settings(adapter, repo)
    template_bytes = to_bytes(template)
    target = repo / config
    written: list[str] = []
    baseline = set(template_digests(template, adapter)) | set(
        recorded_managed_entries(repo, adapter.integration_id) or []
    )
    if not target.exists() or seeds.forced(adapter.config):
        if target.exists() and target.read_bytes() != template_bytes:
            seeds.overwrite(adapter.config, FORCED_REASON)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(template_bytes)
        written.append(str(target))
        print(f"hooks merge: {adapter.config}: installed from template")
    else:
        try:
            document: object = json.loads(target.read_text(encoding="utf-8"))
        except JSON_READ_ERRORS:
            document = None
        merge = merge_hooks(document, adapter, template, baseline)
        if merge.problem is not None or merge.document is None:
            print(
                f"hooks merge: {adapter.config}: cannot merge: "
                f"{merge.problem or 'not valid JSON'}"
            )
        else:
            wanted, present = template.get("env"), merge.document.get("env", {})
            env = present
            if isinstance(wanted, dict) and isinstance(present, dict):
                env = merge_git_settings(present, wanted)
            if env is None:
                print(
                    f"[WARNING] {adapter.config}: набор GIT_CONFIG_* в env повреждён и оставлен "
                    "без изменений, Git-hooks харнесса не подключены"
                )
            env_changed = env is not None and env != present
            if env_changed:
                merge.document["env"] = env
                print(f"hooks merge: {adapter.config}: env of the template added")
            if merge.changed or env_changed:
                same = merge.document == template
                target.write_bytes(template_bytes if same else to_bytes(merge.document))
                written.append(str(target))
            print(
                f"hooks merge: {adapter.config}: added={merge.added} "
                f"replaced={merge.replaced} current={merge.current} "
                f"retired={merge.retired} user={merge.user} "
                f"conflicts={len(merge.conflicts)}"
            )
            if merge.conflicts:
                print(
                    "[WARNING] Managed hook-записи изменены локально и оставлены без изменений:"
                )
                for conflict in merge.conflicts:
                    print(
                        f"hooks conflict: {adapter.config}: {conflict.event} "
                        f"[{conflict.matcher}] {conflict.script}"
                    )
                print(
                    f"После просмотра: --force-seed-file {adapter.config} "
                    "(заменит весь файл шаблоном)"
                )
        if target.read_bytes() != template_bytes:
            seeds.modified.append(adapter.config)
    try:
        final: object = json.loads(target.read_text(encoding="utf-8"))
    except JSON_READ_ERRORS:
        final = None
    if isinstance(final, dict):
        wired, total, missing = critical_wiring(final, adapter)
        gaps = f"; missing: {', '.join(missing)}" if missing else ""
        print(f"hooks check: {adapter.config}: critical wired {wired}/{total}{gaps}")
    record_integration(
        repo,
        identifier=adapter.integration_id,
        kind="hook",
        runtimes=[adapter.runtime],
        config=config,
        secret_refs=[],
        verify=adapter.verify,
        managed_entries=sorted(baseline),
    )
    return written


def _install_hook_policy(repo: Path) -> list[str]:
    """Записать `.harness/hook-policy.json` — effective policy hooks (ADR 0024, раздел 3).

    Единственный писатель файла. Байты вычисляются до записи: некорректный hook_policy даёт
    PolicyError (код 2), и существующий файл не меняется. Те же байты на диске — файл не трогается."""
    from harness.orchestration.hook_policy import (
        effective_policy,
        load_policy,
        render_policy_file,
    )

    document = effective_policy(load_policy(repo), hook_template_files())
    content = render_policy_file(document)
    target = repo / HOOK_POLICY_REL
    written: list[str] = []
    if target.is_file() and target.read_bytes() == content:
        state = "unchanged"
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        written.append(str(target))
        state = "written"
    print(
        f"hooks policy: {HOOK_POLICY_REL.as_posix()}: {state} "
        f"hook_policy_sha256={document['hook_policy_sha256']}"
    )
    return written


def migrate_legacy_instructions(repo: Path) -> None:
    """Перенести seed-руководства из `docs/agents/` в `.harness/instructions/` (#1249).

    Руководство переезжает вместе с правками проекта и своим baseline в lock; дальше `SeedInstall`
    решает, обновлять ли его, по обычным правилам. Копию, равную файлу на новом месте, команда
    удаляет. Отличающуюся копию и файлы, которые harness не ставит, она оставляет и называет."""
    legacy = repo / LEGACY_INSTRUCTIONS_DIR
    if legacy.is_symlink() or not legacy.is_dir():
        return
    names = {
        source.name
        for folder, _, suffixes in SEED_FOLDERS
        if folder == "instructions"
        for source in seed_sources(PROJECT_TEMPLATE_DIR, folder, suffixes)
    }
    lock = load_lock(repo)
    baseline = read_seed_baseline(lock)
    moved: list[str] = []
    conflicting: list[str] = []
    foreign: list[str] = []
    for path in sorted(legacy.iterdir()):
        old = f"{LEGACY_INSTRUCTIONS_DIR}/{path.name}"
        if path.name not in names or path.is_symlink() or not path.is_file():
            foreign.append(old)
            continue
        new = f"{INSTRUCTIONS_TARGET}/{path.name}"
        target = repo / new
        if target.exists():
            if target.is_file() and target.read_bytes() == path.read_bytes():
                path.unlink()
                moved.append(new)
            else:
                conflicting.append(old)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, target)
        moved.append(new)
    if lock is not None and baseline is not None:
        for old in [
            key for key in baseline if key.startswith(f"{LEGACY_INSTRUCTIONS_DIR}/")
        ]:
            name = old.split("/")[-1]
            if name in names and old not in conflicting:
                value = baseline.pop(old)
                baseline.setdefault(f"{INSTRUCTIONS_TARGET}/{name}", value)
        lock["seed_files"] = {key: baseline[key] for key in sorted(baseline)}
        write_lock(repo, lock)
    for directory in (legacy, legacy.parent):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    if moved:
        print(
            f"\n[INFO] Руководства перенесены из {LEGACY_INSTRUCTIONS_DIR}/ в "
            f"{INSTRUCTIONS_TARGET}/ вместе с правками проекта:"
        )
        for relative in moved:
            print(f"  - {relative}")
    if conflicting:
        print(
            f"\n[WARNING] В {LEGACY_INSTRUCTIONS_DIR}/ оставлены руководства: в "
            f"{INSTRUCTIONS_TARGET}/ уже есть другой файл с тем же именем. Перенесите нужные "
            "правки в новый файл и удалите старый:"
        )
        for relative in conflicting:
            print(f"  - {relative}")
    if foreign:
        print(
            f"\n[INFO] В {LEGACY_INSTRUCTIONS_DIR}/ оставлены файлы, которые harness не ставит:"
        )
        for relative in foreign:
            print(f"  - {relative}")


def _install_git_hooks(repo: Path) -> list[str]:
    """Поставить Git-hooks в `.git/hooks`: они действуют в любом git, а не только в сессии ИИ."""
    found = git_hooks.install(repo)
    if found is None:
        return []
    if found.stale:
        print(
            f"\n[INFO] Git-hooks установлены в {found.folder}: "
            + ", ".join(path.name for path in found.stale)
            + ". При коммите или push в защищённую ветку git спросит подтверждение в терминале"
        )
        print(
            "[INFO] Любой ИИ, кроме Claude Code, запускайте командой `harness run <ИИ>`: тогда "
            "проверяются и вызовы git, gh и glab внутри скриптов"
        )
    if gap := found.gap:
        print(f"\n[INFO] {gap}")
    return [str(path) for path in found.stale]


def scaffold_engineering_extras(
    repo: Path, args: argparse.Namespace, *, orchestration_enabled: bool = False
) -> list[str]:
    """Развернуть дополнительные файлы и настройки для набора возможностей engineering-suite."""
    written: list[str] = []
    migrate_legacy_instructions(repo)
    seeds = SeedInstall(repo, args, orchestration_enabled=orchestration_enabled)

    for folder, target, suffixes in SEED_FOLDERS:
        for source in seed_sources(PROJECT_TEMPLATE_DIR, folder, suffixes):
            result = seeds.install(
                f"{target}/{source.name}",
                executable=folder in ("hooks", "hooks/wrappers"),
            )
            if result:
                written.append(result)

    scratch_gitignore = storage_path(repo, "scratch", ".gitignore")
    if scratch_gitignore.is_relative_to(repo):
        scratch_gitignore_result = seeds.install(
            scratch_gitignore.relative_to(repo).as_posix()
        )
        if scratch_gitignore_result:
            written.append(scratch_gitignore_result)

    harness_gitignore_result = seeds.install(".harness/.gitignore")
    if harness_gitignore_result:
        written.append(harness_gitignore_result)

    root_gitignore = repo / ".gitignore"
    root_gitignore_text = (
        root_gitignore.read_text(encoding="utf-8") if root_gitignore.exists() else ""
    )
    missing_ignore_lines = missing_runtime_gitignore_lines(root_gitignore_text)
    if missing_ignore_lines:
        if root_gitignore_text and not root_gitignore_text.endswith("\n"):
            root_gitignore_text += "\n"
        root_gitignore_text += "\n".join(missing_ignore_lines) + "\n"
        root_gitignore.write_text(root_gitignore_text, encoding="utf-8", newline="\n")
        written.append(str(root_gitignore))

    for adapter in runtimes():
        written.extend(_install_hook_config(repo, adapter, seeds))
    seeds.retire_hooks()
    written.append(str(repo / INTEGRATIONS_REL))
    written.extend(_install_git_hooks(repo))

    project_json = repo / ".harness/project.json"
    if not project_json.exists():
        language = getattr(args, "language", None) or _prompt("language (ru/en)", "ru")
        base_branch = getattr(args, "pr_base_branch", None) or _prompt(
            "Release/base branch", getattr(args, "base_branch", None) or "main"
        )
        branch_pattern = getattr(args, "branch_pattern", None) or _prompt(
            "branch_pattern (regex)", "^feature/issue-[0-9]+-.+"
        )
        commands = list(getattr(args, "qa_gate_command", None) or [])
        if not commands and _stdin_is_terminal():
            print(
                "qa_gate_commands (по одной команде на строку, пустая строка — конец):"
            )
            while True:
                line = _prompt("  command", "")
                if not line:
                    break
                commands.append(line)
        tracker_dict = _seed_tracker_dict(repo, args)
        test_paths, test_runner = _seed_test_dict(args)
        template = (PROJECT_TEMPLATE_DIR / "project.json.tmpl").read_text(
            encoding="utf-8"
        )
        rendered = build_project_json(
            template,
            language=language,
            base_branch=base_branch,
            branch_pattern=branch_pattern,
            qa_gate_commands=commands,
            tracker=tracker_dict,
            test_paths=test_paths or None,
            test_runner=test_runner,
        )
        project_json.parent.mkdir(parents=True, exist_ok=True)
        project_json.write_text(rendered, encoding="utf-8", newline="\n")
        written.append(str(project_json))

    schema_result = seeds.install(".harness/project.schema.json")
    if schema_result:
        written.append(schema_result)

    if orchestration_enabled:
        # The project's own config starts as a copy of the managed example
        # (.harness/orchestration.example.json, refreshed by every init/adopt/update) and is
        # replaced afterwards only when it is outdated (equals its baseline) or forced.
        orchestration_result = seeds.install(".harness/orchestration.json")
        if orchestration_result:
            written.append(orchestration_result)

    seeds.record()
    seeds.report_replaced()
    seeds.report_kept()

    written.extend(_install_hook_policy(repo))
    return written


def seed_capability_extras(
    repo: Path, args: argparse.Namespace, selected: list[str]
) -> list[str]:
    """Развернуть seed-файлы engineering-suite или backend-orchestration; [] — ни одна не выбрана."""
    if (
        ENGINEERING_CAPABILITY not in selected
        and BACKEND_ORCHESTRATION_CAPABILITY not in selected
    ):
        return []
    return scaffold_engineering_extras(
        repo,
        args,
        orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected,
    )


_SUPPLIED_STANDARDS_SUBDIRS = (
    "architecture",
    "common",
    "python",
    "csharp",
    "_templates",
)


def _prune_empty_supplied_standards_dirs(repo: Path) -> None:
    """Удалить только пустые поставляемые подкаталоги `.harness/standards/`, не трогая `local/`."""
    standards_root = repo / ".harness/standards"
    if not standards_root.is_dir():
        return
    for name in _SUPPLIED_STANDARDS_SUBDIRS:
        subdir = standards_root / name
        if not subdir.is_symlink() and subdir.is_dir() and not any(subdir.iterdir()):
            subdir.rmdir()


def _sync_standards_index(
    repo: Path, selected: list[str], *, warn_stale: bool = False
) -> None:
    """Перегенерировать `.harness/standards/INDEX.md`, если выбрана хотя бы одна capability стандартов."""
    if not any(cap in STANDARDS_CAPABILITIES for cap in selected):
        return
    result = generate_standards_index(repo)
    if warn_stale:
        for warning in result.report.warnings:
            if warning.code != "stale_extension":
                continue
            target_id = warning.standard_id or ""
            hint = f"harness standards verify-local {repo} {target_id}".strip()
            print(
                f"[WARN] {warning.code} ({warning.path or target_id}): "
                f"{warning.message}; run: {hint}",
                file=sys.stderr,
            )


def cmd_init(args: argparse.Namespace) -> int:
    """Инициализировать harness в новом проекте."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    if load_lock(repo) is not None:
        fail(f"project harness already exists; use 'harness update {repo}'")

    selected = selected_capabilities(args.capability)
    explicit = explicit_invocation(repo, selected, load_lock(repo) or {}, args)
    package = package_files(selected, explicit)
    skill_profiles.preflight(repo, package, previous_managed=set())
    profile_roots = _profile_guard(repo, selected, package, None)
    values = {
        "PROJECT_NAME": repo.name,
        "PROJECT_SUMMARY": "{{PROJECT_SUMMARY}}",
        "PROJECT_TYPE": args.project_type,
        "STACK_SUMMARY": ", ".join(args.stack or ["N/A"]),
        "CAPABILITY_SUMMARY": ", ".join(selected),
        "STAGE": "{{STAGE}}",
        "TRACKER": "{{TRACKER}}",
        "BASE_BRANCH": args.base_branch,
        "CMD_SETUP": "{{CMD_SETUP}}",
        "CMD_RUN": "{{CMD_RUN}}",
        "CMD_TEST": "{{CMD_TEST}}",
        "CMD_LINT": "{{CMD_LINT}}",
        "CMD_BUILD": "{{CMD_BUILD}}",
        "STRUCTURE": "{{STRUCTURE}}",
        "ALLOWED": "{{ALLOWED}}",
        "ASK_FIRST": "{{ASK_FIRST}}",
        "FORBIDDEN": "{{FORBIDDEN}}",
        "DOD": "{{DOD}}",
        "MERGE_POLICY": "{{MERGE_POLICY}}",
        "GOTCHAS": "{{GOTCHAS}}",
    }

    agents = repo / "AGENTS.md"
    if not agents.exists():
        template = (PACKAGE / "project/AGENTS.md.tmpl").read_text(encoding="utf-8")
        agents.write_text(render(template, values), encoding="utf-8", newline="\n")

    claude = repo / "CLAUDE.md"
    if not claude.exists():
        claude.write_text(CLAUDE_MD_SEED, encoding="utf-8", newline="\n")

    gemini = repo / "GEMINI.md"
    if not gemini.exists():
        gemini.write_text(GEMINI_MD_SEED, encoding="utf-8", newline="\n")

    written = write_snapshot(repo, selected, force=False, explicit=explicit)
    profiles = skill_profiles.build(
        repo, orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected
    )
    written.extend(profiles.changed)
    written.extend(
        ensure_links(
            repo,
            target=skill_profiles.discovery_target(profiles.interactive),
            fix_hint="remove it manually, or use 'harness adopt' instead of 'init' if this "
            "project already has its own skills there",
            keep=profile_roots,
        )
    )
    written.extend(seed_capability_extras(repo, args, selected))
    _sync_standards_index(repo, selected)
    print(f"installed agent-harness {version()} in {repo}")
    print(f"capabilities: {', '.join(selected)}")
    print(f"managed files: {len(written)}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Сравнить текущее состояние проекта с эталонным снимком и вывести различия."""
    repo = Path(args.repo).expanduser().resolve()
    read_seed_baseline(load_lock(repo))
    result = snapshot_diff(repo, args.capability)
    proposals = propose_contract_links(repo, PROJECT_TEMPLATE_DIR)
    groups = seed_groups(repo)
    if args.json:
        result["seed_link_proposals"] = proposals
        result["seed_differing"] = seed_differing(repo)
        for name, paths in groups.items():
            result[f"seed_{name}"] = paths
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_diff(result)
        hints = {
            "outdated": f"Заменит с бэкапом: harness update {repo}",
            "modified": "После просмотра: --force-seed-file {path}",
            "unbaselined": f"Записать baseline: harness update {repo} --record-seed-baseline",
        }
        group_of = {path: name for name, paths in groups.items() for path in paths}
        for relative in seed_differing(repo):
            name = group_of[relative]
            print(f"  seed_differing: {relative} ({SEED_GROUP_LABELS[name]})")
            print(f"    {hints[name].replace('{path}', relative)}")
            if name != "outdated":
                for notice in moved_section_notices(relative):
                    print(f"    {notice}")
        print_contract_proposals(proposals)
    return 0 if result["state"] == "clean" else 1


def skill_provenance(repo: Path) -> JsonObject:
    """Explain the current package source and local state of each project skill."""
    diff = snapshot_diff(repo)
    sources: dict[str, JsonObject] = {}
    catalog = capabilities()
    for capability in diff.get("capabilities", []):
        for source in resolve_capability_skills(capability, catalog).values():
            entry = sources.setdefault(
                source.name,
                {
                    "package_source": (source / "SKILL.md")
                    .relative_to(ROOT)
                    .as_posix(),
                    "capabilities": [],
                },
            )
            entry["capabilities"].append(capability)

    drift: dict[str, dict[str, list[str]]] = {}
    prefix = ".harness/skills/"
    for status in (
        "added",
        "missing",
        "package_changed",
        "local_changed",
        "conflict",
        "retired",
    ):
        for relative in diff.get(status, []):
            if relative.startswith(prefix):
                name = relative[len(prefix) :].split("/", 1)[0]
                drift.setdefault(name, {}).setdefault(status, []).append(relative)

    from harness.health.runtime_contract import NATIVE_ADAPTERS

    discovery: list[JsonObject] = []
    for relative, target in DISCOVERY_LINKS.items():
        path = repo / relative
        if path.is_symlink() and os.readlink(path) == native_link_target(target):
            state = "linked" if path.is_dir() else "unresolved"
        else:
            state = "foreign" if path.exists() or path.is_symlink() else "missing"
        discovery.append(
            {
                "path": relative,
                "target": target,
                "runtimes": [
                    adapter.runtime
                    for adapter in NATIVE_ADAPTERS
                    if adapter.skill_root == relative
                ],
                "status": state,
            }
        )
    skills_dir = repo / prefix
    local = (
        {
            path.name
            for path in skills_dir.iterdir()
            if not path.is_symlink() and (path / "SKILL.md").is_file()
        }
        if not skills_dir.is_symlink() and skills_dir.is_dir()
        else set()
    )
    return {
        "schema_version": 1,
        "discovery": discovery,
        "skills": [
            {
                "name": name,
                "path": f"{prefix}{name}/SKILL.md",
                **sources.get(name, {"package_source": None, "capabilities": []}),
                "drift": drift.get(name, {}),
            }
            for name in sorted(sources.keys() | drift.keys() | local)
        ],
    }


def artifact_provenance(repo: Path) -> JsonObject:
    """Extend skill provenance with seeded and project-owned hooks and templates."""
    from harness.health.runtime_contract import NATIVE_ADAPTERS

    result = skill_provenance(repo)
    lock = load_lock(repo) or {}
    selected = set(lock.get("capabilities") or [])
    expected = seed_template_sources(
        orchestration_enabled=(
            BACKEND_ORCHESTRATION_CAPABILITY in selected
            or (repo / ".harness/orchestration.json").is_file()
        )
    )
    installations_with_seeds = selected & {
        ENGINEERING_CAPABILITY,
        BACKEND_ORCHESTRATION_CAPABILITY,
    }
    grouped = {
        path: status for status, paths in seed_groups(repo).items() for path in paths
    }
    # Настройки ИИ собирает его адаптер hooks.
    expected.update(
        {
            adapter.config: PROJECT_TEMPLATE_DIR / f"hooks/adapters/{adapter.runtime}.py"
            for adapter in runtimes()
        }
    )
    hooks = {adapter.config for adapter in runtimes()}
    hooks.update(adapter.config for adapter in NATIVE_ADAPTERS)
    local: set[str] = set()
    for _, target, suffixes in SEED_FOLDERS:
        directory = repo / target
        if (
            not directory.is_symlink()
            and not directory.is_junction()
            and directory.is_dir()
        ):
            local.update(
                f"{target}/{path.name}"
                for path in directory.iterdir()
                if path.suffix in suffixes and path.is_file() and not path.is_symlink()
            )
    local.update(path for path in hooks if (repo / path).is_file())
    # Managed files share seed directories (`.harness/instructions/`, `.claude/rules/`); the lock
    # snapshot owns them, so they are neither seeds nor project files.
    local -= set(lock.get("files") or {})
    result.update({"hooks": [], "templates": []})
    paths = set(expected) | local if installations_with_seeds else local
    for relative in sorted(paths):
        source = expected.get(relative)
        if source is None:
            status = "project"
        elif not (repo / relative).is_file():
            status = "missing"
        else:
            status = grouped.get(relative, "current")
        kind = (
            "hooks"
            if relative in hooks or relative.startswith(".claude/hooks/")
            else "templates"
        )
        result[kind].append(
            {
                "path": relative,
                "package_source": source.relative_to(ROOT).as_posix()
                if source is not None
                else None,
                "status": status,
            }
        )
    return result


def cmd_workflow_overlays(args: argparse.Namespace) -> int:
    from harness.overlay_install import workflow_overlays

    repo = Path(args.repo).expanduser().resolve()
    manifest = Path(args.manifest).expanduser() if args.manifest else None
    if args.apply and manifest is None:
        fail("--apply requires --manifest")
    try:
        result = workflow_overlays(repo, manifest, apply=args.apply)
    except (OSError, ValueError) as exc:
        fail(f"workflow overlays: {exc}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_flows(args: argparse.Namespace) -> int:
    from harness import builtin_flows, flows
    from harness.configuration import read_config_json
    from harness.health.mutation_policy import effective_policy

    repo = Path(args.repo).expanduser().resolve()
    mutation_qa = False
    name = args.flow
    if name is None:
        config, _ = flows.load_config(repo)
        name = flows.builtin_default(config) if config is not None else None
    if builtin_flows.is_builtin_flow_name(name):
        # Граф встроенного flow зависит от политики мутаций. Граф проекта с ней сверяет `batch create`.
        try:
            project = read_config_json(repo / ".harness/project.json")
            mutation_qa = isinstance(project, dict) and effective_policy(project) is not None
        except (OSError, ValueError) as exc:
            fail(f"invalid .harness/project.json: {exc}\nfix the file, then run `harness health`")
    try:
        selection = flows.select_flow(repo, args.flow, mutation_qa=mutation_qa)
    except flows.FlowConfigError as exc:
        fail(f"{exc.message}\n{exc.remedy}")
    if selection is None:
        report: dict[str, object] = {"source": "builtin"}
    else:
        source = (
            "builtin"
            if selection.source == "builtin"
            else flows.CONFIG_REL.as_posix()
        )
        report = {
            "source": source,
            "version": flows.SUPPORTED_VERSION,
            "flow": selection.name,
            "selected_by": selection.selected_by,
            "start": selection.flow["start"],
            "stages": selection.flow["stages"],
        }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def installed_capabilities(repo: Path) -> set[str]:
    lock = load_lock(repo) or {}
    catalog = capabilities()
    available: set[str] = set()
    for selected in lock.get("capabilities", []):
        name: str | None = selected
        while name and name not in available:
            if name not in catalog:
                fail(f"installed capability is unknown: {name}")
            available.add(name)
            name = catalog[name].get("extends")
    return available


def cmd_catalogs(args: argparse.Namespace) -> int:
    from harness.catalogs import list_catalogs

    repo = Path(args.repo).expanduser().resolve()
    try:
        inventory = list_catalogs(repo, args.source)
    except (OSError, ValueError) as exc:
        fail(f"catalogs: {exc}")
    print(json.dumps(inventory, indent=2, ensure_ascii=False))
    return 0


def cmd_presets(args: argparse.Namespace) -> int:
    from harness.catalogs import load_preset
    from harness.overlay_install import read_manifest
    from harness.presets import apply_preset

    repo = Path(args.repo).expanduser().resolve()
    if bool(args.catalog) != bool(args.entry):
        fail("--catalog and --entry must be supplied together")
    try:
        preset = (
            load_preset(repo, args.catalog, args.entry)
            if args.catalog
            else read_manifest(Path(args.manifest).expanduser())
        )
        result = apply_preset(
            repo, preset, installed_capabilities(repo), apply=args.apply
        )
    except (OSError, ValueError) as exc:
        fail(f"preset: {exc}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_runtime_events(args: argparse.Namespace) -> int:
    from harness.runtime_events import adapter_inventory, sync

    if args.list_adapters:
        print(
            json.dumps({"schema_version": 1, "adapters": adapter_inventory()}, indent=2)
        )
        return 0
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    try:
        changed = sync(repo)
    except (OSError, ValueError) as exc:
        fail(f"runtime events: {exc}")
    record_runtime_events(repo, changed)
    for path in changed:
        print(f"updated {path}")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from harness.mcp_server import serve

    serve(
        Path(args.repo).expanduser().resolve(),
        artifact_provenance,
        sys.stdin.buffer,
        sys.stdout.buffer,
    )
    return 0


def cmd_inventory(args: argparse.Namespace) -> int:
    inventory = artifact_provenance(Path(args.repo).expanduser().resolve())
    if args.json:
        print(json.dumps(inventory, indent=2, ensure_ascii=False))
    else:
        for link in inventory["discovery"]:
            runtimes = ", ".join(link["runtimes"])
            print(f"{link['path']} -> {link['target']}  {runtimes}  [{link['status']}]")
        for skill in inventory["skills"]:
            origin = skill["package_source"] or "project"
            state = ", ".join(skill["drift"]) or (
                "current" if skill["package_source"] else "project"
            )
            print(f"{skill['path']}  {origin}  [{state}]")
        for kind in ("hooks", "templates"):
            for item in inventory[kind]:
                origin = item["package_source"] or "project"
                print(f"{item['path']}  {origin}  [{item['status']}]")
    return 0


def cmd_context_budget(args: argparse.Namespace) -> int:
    """Print the start-context estimate; an exceeded budget is reported, never an error code."""
    repo = Path(args.repo).expanduser().resolve()
    capabilities = (load_lock(repo) or {}).get("capabilities") or []
    try:
        home: Path | None = Path.home()
    except RuntimeError:
        home = None
    measurement = context_budget.measure(
        repo,
        orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in capabilities,
        home=home,
    )
    if args.json:
        print(
            json.dumps(
                context_budget.to_json(measurement), ensure_ascii=False, indent=2
            )
        )
    else:
        print(context_budget.render_text(measurement), end="")
    return 0


def cmd_adopt(args: argparse.Namespace) -> int:
    """Внедрить harness в существующий проект с сохранением собственных скиллов."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    read_seed_baseline(load_lock(repo))
    selected = selected_capabilities(args.capability)
    explicit = explicit_invocation(repo, selected, load_lock(repo) or {}, args)
    package = package_files(selected, explicit)
    skill_profiles.preflight(
        repo, package, previous_managed=public_skill_names(load_lock(repo) or {})
    )
    profile_roots = _profile_guard(repo, selected, package, load_lock(repo))
    selected_names = [source.name for source in selected_skills(selected)]
    occupied = [repo / ".harness/skills" / name for name in selected_names]
    occupied = [path for path in occupied if path.exists() or path.is_symlink()]
    if occupied and not args.replace_conflicts:
        for path in occupied:
            print(f"conflict: {path}", file=sys.stderr)
        fail(
            "selected skill names already exist; inspect them or use --replace-conflicts"
        )
    for path in occupied:
        if path.is_symlink() or path.is_file():
            path.unlink()
        else:
            shutil.rmtree(path)

    written = write_snapshot(repo, selected, force=False, explicit=explicit)
    profiles = skill_profiles.build(
        repo, orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected
    )
    written.extend(profiles.changed)
    ensure_links(
        repo,
        target=skill_profiles.discovery_target(profiles.interactive),
        replace=args.replace_conflicts,
        fix_hint="re-run with --replace-conflicts",
        keep=profile_roots,
    )
    written.extend(seed_capability_extras(repo, args, selected))
    _sync_standards_index(repo, selected)
    print(f"adopted agent-harness {version()} in {repo}")
    print(f"preserved project-owned skill names outside: {', '.join(selected_names)}")
    print(f"managed files: {len(written)}")
    return 0


def record_seed_baseline(repo: Path, lock: JsonObject) -> int:
    """Записать baseline seed-файлам без записи в lock: хэш шаблона или null. Файлы не меняются."""
    baseline = read_seed_baseline(lock) or {}
    selected = selected_capabilities(lock.get("capabilities"))
    templates = baselined_seed_files(
        repo,
        orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected,
    )
    added: list[str] = []
    for relative, content in templates.items():
        path = repo / relative
        if relative in baseline or not path.is_file():
            continue
        baseline[relative] = digest(content) if path.read_bytes() == content else None
        added.append(relative)
    lock["seed_files"] = {relative: baseline[relative] for relative in sorted(baseline)}
    write_lock(repo, lock)
    print(f"recorded seed baseline for {len(added)} files in {LOCK_REL.as_posix()}")
    for relative in sorted(added):
        state = "template" if baseline[relative] else "null (differs from the template)"
        print(f"  {relative}: {state}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    """Обновить управляемые файлы harness в целевом проекте."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    lock = load_lock(repo)
    if lock is None:
        fail(f"project harness is missing; use 'harness init {repo}'")
    read_seed_baseline(lock)
    if args.record_seed_baseline:
        if (
            args.force
            or args.force_managed_files
            or args.force_seed_files
            or args.force_seed_file
            or args.no_model_invocation
            or args.clear_no_model_invocation
        ):
            fail(
                "--record-seed-baseline only records the seed baseline; "
                "run it without --force, --force-managed-files and --force-seed-file(s)"
            )
        return record_seed_baseline(repo, lock)
    # Harness 2.0.0 runs only on the runtime store: a version-3 ledger is cut over by this update,
    # and every refusal comes before the first installed file (ADR 0020, section 6).
    approval = runtime_cutover.CutoverApproval(
        approved_by=getattr(args, "approved_by", None),
        approved_at=getattr(args, "approved_at", None),
        reason=getattr(args, "reason", None),
    )
    cutover = runtime_cutover.prepare(repo, approval)
    selected = selected_capabilities(args.capability or lock.get("capabilities"))
    result = snapshot_diff(repo, selected)
    explicit = explicit_invocation(repo, selected, lock, args)
    current_files = package_files(selected, explicit)
    skill_profiles.preflight(
        repo, current_files, previous_managed=public_skill_names(lock)
    )
    profile_roots = _profile_guard(repo, selected, current_files, lock)
    blocked = [
        relative
        for relative in result.get("local_changed", []) + result.get("conflict", [])
        if not (is_adapter(relative) and relative not in current_files)
    ]
    force_managed = args.force or args.force_managed_files
    for relative in current_files:
        if is_adapter(relative):
            problem = adapter_problem(
                repo,
                relative,
                (lock.get("files") or {}).get(relative),
                force=force_managed,
            )
            if problem:
                fail(
                    f"adapter conflict: {relative}: {problem}; preserve or move the local file before retrying"
                )
    if blocked and not force_managed:
        print_diff(result)
        print("\n[ВНИМАНИЕ] Обнаружены изменённые стандартные скиллы (дрейф):")
        for b in blocked:
            print(f"  - {b}")
        print("\nЧтобы просмотреть, что именно изменилось:")
        print(f"  git diff {' '.join(blocked)}")
        print("\nВыберите действие:")
        print("  ЗАМЕНИТЬ (сбросить ваши правки до версии из апстрима):")
        print(f"    harness update {repo} --force-managed-files")
        print(
            f"    (или harness update {repo} --force: также заменит каждый отличающийся "
            "seed-файл, сохранив его прежние байты в "
            f"{SEED_BACKUP_REL.as_posix()}/<UTC-время>/; у managed-скиллов бэкапа нет)"
        )
        print("  ОСТАВИТЬ (сохранить ваши правки):")
        print("    (обновление прервано, ваши файлы не тронуты)")
        fail("update aborted due to local skill changes (drift).")

    previous = set((lock.get("files") or {}).keys())
    current = set(current_files)
    for relative in sorted(previous - current):
        path = repo / relative
        if is_adapter(relative) and adapter_problem(
            repo, relative, (lock.get("files") or {}).get(relative)
        ):
            print(f"preserved adapter: {relative}")
            continue
        if path.is_file():
            path.unlink()
    _prune_empty_supplied_standards_dirs(repo)

    written = write_snapshot(repo, selected, force=force_managed, explicit=explicit)
    profiles = skill_profiles.build(
        repo, orchestration_enabled=BACKEND_ORCHESTRATION_CAPABILITY in selected
    )
    written.extend(profiles.changed)
    ensure_links(
        repo,
        target=skill_profiles.discovery_target(profiles.interactive),
        replace=force_managed,
        fix_hint="re-run with --force or --force-managed-files",
        keep=profile_roots,
    )
    written.extend(seed_capability_extras(repo, args, selected))
    standards = set(STANDARDS_CAPABILITIES)
    if standards.intersection(lock.get("capabilities") or []) and standards.isdisjoint(
        selected
    ):
        index = repo / STANDARDS_INDEX_REL
        if not index.parent.is_symlink():
            index.unlink(missing_ok=True)
    _sync_standards_index(repo, selected, warn_stale=True)
    record_runtime_events(repo, [])
    print(f"updated agent-harness to {version()} in {repo}")
    print(f"managed files: {len(written)}")
    print_contract_proposals(propose_contract_links(repo, PROJECT_TEMPLATE_DIR))
    if cutover is not None:
        output = runtime_cutover.run(repo, cutover)
        if output:
            print(output)
    return 0


def cmd_registry(args: argparse.Namespace) -> int:
    """Перегенерировать файл REGISTRY.md для целевого репозитория."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    write_registry(repo)
    print(f"wrote {REGISTRY_REL} for {repo}")
    return 0


def cmd_fmea(args: argparse.Namespace) -> int:
    """Напечатать запись FMEA по `title` или GUID из собранного SQLite-файла."""
    entry = fmea_db.find_entry(args.key, fmea_db.DB_PATH)
    print(f"FMEA: {entry.id} ({entry.title})")
    print(f"mode: {entry.mode}")
    print(f"detection: {entry.detection}")
    print(f"recovery: {entry.recovery}")
    print(f"test: {entry.test}")
    print(f"residual_risk: {entry.residual_risk}")
    return 0


def _format_standard_issue(issue: object) -> dict[str, object]:
    return {
        "severity": getattr(issue, "severity"),
        "code": getattr(issue, "code"),
        "path": getattr(issue, "path"),
        "standard_id": getattr(issue, "standard_id"),
        "message": getattr(issue, "message"),
        "hint": getattr(issue, "hint"),
    }


def cmd_standards(args: argparse.Namespace) -> int:
    """Выполнить операции каталога стандартов: index, validate, lock-local, verify-local, search, rag-install, rag-runtime-install, eval."""
    operation = args.standards_operation
    if operation == "verify-local":
        if args.standard_id is None:
            repo = Path(".").expanduser().resolve()
            standard_id = str(args.repo_or_id)
        else:
            repo = Path(args.repo_or_id).expanduser().resolve()
            standard_id = str(args.standard_id)
        verified = verify_local_standard(repo, standard_id)
        print(
            f"verified {verified.standard_id}: base_sha256={verified.new_base_sha256[:12]} "
            f"({verified.local_path.relative_to(repo).as_posix()})"
        )
        print(
            f"updated {STANDARDS_LOCAL_LOCK_REL.as_posix()} and {STANDARDS_INDEX_REL.as_posix()}"
        )
        return 0

    if operation == "search":
        if args.query is None:
            repo = Path(".").expanduser().resolve()
            query_text = str(args.repo_or_query)
        else:
            repo = Path(args.repo_or_query).expanduser().resolve()
            query_text = str(args.query)
        search_result = search_standards(
            repo,
            query_text,
            audience=args.audience,
            languages=args.language,
            technologies=args.technology,
            scale_profile=args.scale_profile,
            top_k=args.top_k,
            min_similarity=args.min_similarity,
        )
        if args.json:
            print(json.dumps(search_result.to_dict(), indent=2, ensure_ascii=False))
        elif search_result.status != "ok":
            print(
                f"[ERROR] {search_result.status}: {search_result.diagnostic or ''}",
                file=sys.stderr,
            )
        else:
            reason_suffix = (
                f" (fallback_reason={search_result.fallback_reason})"
                if search_result.fallback_reason
                else ""
            )
            print(
                f"engine={search_result.engine}{reason_suffix} "
                f"hits={len(search_result.hits)}/{search_result.total_candidates} "
                f"tokens={search_result.used_tokens}/{search_result.budget_tokens}"
            )
            for hit in search_result.hits:
                print(
                    f"- [{hit.score:.5f}] {hit.standard_id} ({hit.tier}, {hit.source_kind}) "
                    f"{hit.rel_path} — {hit.title}"
                )
        return 0 if search_result.status == "ok" else 2

    if operation == "rag-runtime-install":
        runtime = install_standards_rag_runtime(ROOT)
        if args.json:
            print(json.dumps(runtime.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(
                f"installed the {runtime.group} group ({', '.join(runtime.modules)}) "
                f"into {runtime.python}"
            )
        return 0

    repo = Path(args.repo).expanduser().resolve()
    if operation == "index":
        index_result = generate_standards_index(repo)
        print(
            f"wrote {STANDARDS_INDEX_REL.as_posix()} ({index_result.row_count} standards)"
        )
        if args.rebuild_cache:
            cache_result = rebuild_standards_rag_cache(repo)
            mode = "hybrid" if cache_result.vector_ready else "fts5_fallback"
            reason_suffix = (
                f" (fallback_reason={cache_result.fallback_reason})"
                if cache_result.fallback_reason
                else ""
            )
            print(
                f"rebuilt {cache_result.index_path} "
                f"(docs={cache_result.doc_count}, chunks={cache_result.chunk_count}, "
                f"mode={mode}){reason_suffix}"
            )
        for warning in index_result.report.warnings:
            hint_suffix = f"; run: {warning.hint}" if warning.hint else ""
            print(
                f"[WARN] {warning.code} ({warning.path or warning.standard_id or '<catalog>'}): "
                f"{warning.message}{hint_suffix}",
                file=sys.stderr,
            )
        return 0

    if operation == "rag-install":
        lock_path = Path(args.lock).expanduser().resolve() if args.lock else None
        install_result = install_standards_rag_model(
            repo, model_id=args.model, lock_path=lock_path
        )
        if args.json:
            print(json.dumps(install_result.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(
                f"installed {install_result.model_id}@{install_result.revision[:12]} "
                f"({install_result.artifacts_verified} artifacts, {install_result.total_bytes} bytes) "
                f"-> {install_result.model_dir}"
            )
        return 0

    if operation == "eval":
        dataset_path = Path(args.dataset).expanduser() if args.dataset else None
        eval_report = evaluate_standards_rag(
            repo,
            dataset_path=dataset_path,
            min_recall_at_5=args.min_recall,
            max_noise_ratio=args.max_noise,
            require_vector=args.require_vector,
        )
        if args.json:
            print(json.dumps(eval_report.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(f"Queries: {eval_report.total_queries}")
            for k, value in eval_report.mean_recall.items():
                print(f"recall@{k}: {value:.6f}")
            print(f"noise_ratio: {eval_report.mean_noise_ratio:.6f}")
            print(f"forbidden_violations: {eval_report.forbidden_violations}")
            print(f"engines: {json.dumps(eval_report.engines_used, sort_keys=True)}")
            print(f"Gate: {'PASS' if eval_report.gate_passed else 'FAIL'}")
        return eval_report.exit_code

    if operation == "lock-local":
        lock_result = lock_local_standards(repo)
        print(
            f"wrote {STANDARDS_LOCAL_LOCK_REL.as_posix()} "
            f"({lock_result.standard_count} local standards)"
        )
        for warning in lock_result.report.warnings:
            hint_suffix = f"; run: {warning.hint}" if warning.hint else ""
            print(
                f"[WARN] {warning.code} ({warning.path or warning.standard_id or '<catalog>'}): "
                f"{warning.message}{hint_suffix}",
                file=sys.stderr,
            )
        return 0

    if operation == "validate":
        if args.file:
            candidate = Path(args.file)
            if not candidate.is_absolute() and not candidate.exists():
                candidate = repo / candidate
            config = (
                load_standards_config(repo)
                if (repo / STANDARDS_CONFIG_REL).is_file()
                else None
            )
            standards_root = repo / ".harness/standards"
            report = validate_standard_document_file(
                candidate,
                config=config,
                standards_root=standards_root if standards_root.is_dir() else None,
            )
        else:
            report = validate_standards(repo)

        if args.json:
            payload = {
                "ok": report.ok,
                "errors": [_format_standard_issue(item) for item in report.errors],
                "warnings": [_format_standard_issue(item) for item in report.warnings],
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            for item in report.errors:
                print(
                    f"[ERROR] {item.code} ({item.path or '<config>'}): {item.message}",
                    file=sys.stderr,
                )
            for item in report.warnings:
                hint_suffix = f"; run: {item.hint}" if item.hint else ""
                print(
                    f"[WARN] {item.code} ({item.path or item.standard_id or '<catalog>'}): "
                    f"{item.message}{hint_suffix}",
                    file=sys.stderr,
                )
            if report.ok:
                print(f"standards valid (errors=0, warnings={len(report.warnings)})")
        return 0 if report.ok else 1

    fail(f"unknown standards operation: {operation}")


def cmd_lock_project_skills(args: argparse.Namespace) -> int:
    """Зафиксировать хэши файлов локальных проектных скиллов в overlay-lock файле."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    lock = load_lock(repo)
    if lock is None:
        fail("project harness is missing; use init or adopt")
    claimed: set[str] = set()
    overlay_root = repo / ".harness/overlays"
    if overlay_root.is_dir():
        for path in sorted(overlay_root.iterdir()):
            if not path.is_file() or not path.name.endswith((".lock", ".lock.json")):
                continue
            if path.name in ("project-local.lock", STANDARDS_LOCAL_LOCK_REL.name):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except JSON_READ_ERRORS as exc:
                fail(f"cannot read existing overlay lock {path}: {exc}")
            skills = payload.get("skills", []) if isinstance(payload, dict) else None
            if not isinstance(skills, list):
                fail(
                    f"cannot read existing overlay lock {path}: "
                    "expected an object with a skills list"
                )
            for entry in skills:
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    claimed.add(entry["name"])
    selected = []
    for name, directory, _ in skill_inventory(repo):
        if name in public_skill_names(lock) or name in claimed:
            continue
        selected.append(
            {
                "name": name,
                "source": f".harness/skills/{name}",
                "files": skill_file_hashes(repo, directory),
            }
        )
    payload = {
        "schema": 1,
        "overlay_id": "project-local",
        "source": {"type": "project-local"},
        "bundles": ["project-local"],
        "skills": selected,
    }
    target = overlay_root / "project-local.lock"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    write_registry(repo)
    print(f"locked {len(selected)} project-local skills in {target.relative_to(repo)}")
    return 0


def _cli_snapshot_diff(repo: Path) -> JsonObject:
    """`snapshot_diff` for `harness health`: a package error ends the check through `fail()`."""
    try:
        return snapshot_diff(repo)
    except PackageError as exc:
        fail(exc.message)


def cmd_health(args: argparse.Namespace) -> int:
    """Выполнить все зарегистрированные проверки harness health и вывести отчёт."""
    repo = Path(args.repo).expanduser().resolve()
    fix = getattr(args, "fix", False)
    online = getattr(args, "online", False)
    checks = list(getattr(args, "checks", None) or ())
    if hook_id := getattr(args, "hook", None):
        if fix or online or checks:
            print(
                "--hook нельзя сочетать с --fix, --online или --check", file=sys.stderr
            )
            return 2
        try:
            detail = describe_hook(repo, hook_id)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        print(json.dumps(detail, ensure_ascii=False, indent=None if args.json else 2))
        return 0
    if checks:
        if not fix:
            print("--check можно использовать только вместе с --fix", file=sys.stderr)
            return 2
        for check_id in checks:
            if check_id not in health_registry.FIXERS:
                print(
                    f"Проверка {check_id} не поддерживает автоматическое исправление",
                    file=sys.stderr,
                )
                return 2
            if check_id in health_registry.ONLINE_FIXERS and not online:
                print(f"Проверка {check_id} требует флага --online", file=sys.stderr)
                return 2
    report = health_registry.run(
        repo,
        snapshot_diff=_cli_snapshot_diff,
        output_encoding=ORIGINAL_STDOUT_ENCODING,
        fix=fix,
        fix_checks=checks or None,
        online=online,
        harness_cli=HARNESS_CLI,
        hook_templates=hook_template_files(),
    )
    if args.json:
        print(json.dumps(health_report_json.to_json(report), ensure_ascii=False))
    else:
        print(health_render.render_text(report), end="")
    return 1 if report.summary()["fail"] else 0


def cmd_console(args: argparse.Namespace) -> int:
    """Запустить интерактивную консоль TUI для диагностики harness."""
    # The console theme is an exact hex palette; do not let a 16/256-colour profile remap it.
    os.environ["TEXTUAL_COLOR_SYSTEM"] = "truecolor"
    from harness.console.launcher import run_console

    repo = Path(args.repo).expanduser().resolve()
    return run_console(repo, web=args.web, no_open=args.no_open)


def cmd_console_server(args: argparse.Namespace) -> int:
    """Запустить Сервер консоли проекта; его стартует `harness console` под `uv run --with`."""
    from harness.console.backend.server import run

    run(Path(args.repo).expanduser().resolve())
    return 0


def cmd_ticket_status(args: argparse.Namespace) -> int:
    """Сменить статус тикета спеки: заменить метку status::* в трекере, если переход разрешён.

    Печатает одну строку JSON с результатом; код выхода 0 — изменено, 3 — отказ без записи,
    1 — ошибка записи или трекер недоступен."""
    from harness.console.backend.application.ticket_status import change_status
    from harness.console.backend.infrastructure.screen_facts import collect_ledger
    from harness.console.backend.infrastructure.task_board_tracker import (
        TrackerBoardReader,
    )
    from harness.console.backend.infrastructure.ticket_status_writer import (
        TrackerStatusWriter,
    )

    outcome = change_status(
        Path(args.repo).expanduser().resolve(),
        spec=args.spec,
        ticket=args.ticket,
        to=args.to,
        reader=TrackerBoardReader(),
        ledger=collect_ledger,
        writer=TrackerStatusWriter(),
    )
    print(json.dumps(outcome.to_json(), ensure_ascii=False))
    return outcome.exit_code


def cmd_allow(args: argparse.Namespace) -> int:
    """Ответить на запрос hook-а: разрешить остановленное действие один раз или отказать."""
    with project_hooks():
        from harness.project.hooks import adapters, approvals
    if not _stdin_is_terminal():
        fail("на запрос отвечает человек: запустите команду в своём терминале")
    try:
        found = approvals.find(args.code, os.environ)
        print(f"{adapters.get(found.runtime).title} просит разрешить действие.")
        print(f"\nКаталог:    {found.cwd}\nИнструмент: {found.tool}\n\n{found.text}\n")
        print(f"Почему остановлено:\n{found.reason}\n")
        reply = _prompt("Разрешить один раз? да/нет", "").lower()
        allow = reply in ("да", "yes", "y")
        if not allow and reply not in ("нет", "no", "n"):
            fail("ответ не записан: запрос ждёт «да» или «нет»")
        approvals.answer(found, allow, os.environ)
    except approvals.ApprovalError as exc:
        fail(str(exc))
    minutes = approvals.ANSWER_SECONDS // 60
    print(
        f"Разрешено один раз на {minutes} минут. ИИ может повторить действие."
        if allow
        else "Отказ записан."
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Запустить ИИ так, чтобы проверялись и его скрипты: обёртки `git`, `gh`, `glab` в PATH первые."""
    with project_hooks():
        from harness.project.hooks import adapters, checkouts
    if args.ai not in adapters.names():
        fail(f"неизвестный ИИ {args.ai!r}; есть: {', '.join(adapters.names())}")
    checkout = checkouts.containing(Path.cwd()) or Path.cwd()
    roots = (checkouts.main(checkout), checkout)
    folders = [root / WRAPPERS_DIR for root in roots if (root / WRAPPERS_DIR).is_dir()]
    if not folders:
        fail(f"в {checkout} нет hooks harness: их ставит `harness update <repo>`")
    names = adapters.get(args.ai).programs
    program = next(filter(None, map(shutil.which, names)), None)
    if program is None:
        fail(f"программа не найдена: {', '.join(names)}")
    command = [program, *args.arguments]
    if os.name == "nt":
        print("[INFO] в Windows обёрток нет: скрипты ИИ проверяют только Git-hooks")
        return subprocess.call(command)
    path = f"{folders[0]}{os.pathsep}{os.environ.get('PATH', '')}"
    os.execve(program, command, {**os.environ, "PATH": path})


def cmd_list(args: argparse.Namespace) -> int:
    """Вывести отсортированный список имён всех доступных в проекте скиллов."""
    repo = Path(args.repo).expanduser().resolve()
    for name in sorted(
        path.parent.name for path in (repo / ".harness/skills").rglob("SKILL.md")
    ):
        print(name)
    return 0


def _add_engineering_args(sub: argparse.ArgumentParser) -> None:
    """Добавить аргументы командной строки, специфичные для набора возможностей engineering-suite."""
    sub.add_argument(
        "--language",
        choices=["ru", "en"],
        default=None,
        help="engineering-suite: .harness/project.json language",
    )
    sub.add_argument(
        "--pr-base-branch",
        default=None,
        help="engineering-suite: release/base branch for epic integration branches (default: --base-branch)",
    )
    sub.add_argument(
        "--branch-pattern", default=None, help="engineering-suite: branch name regex"
    )
    sub.add_argument(
        "--qa-gate-command",
        action="append",
        default=None,
        help="engineering-suite: repeatable, in run order",
    )
    sub.add_argument(
        "--tracker-type",
        choices=TRACKER_TYPES,
        default=None,
        help="engineering-suite: .harness/project.json tracker type (default: derived from origin)",
    )
    sub.add_argument(
        "--tracker-host",
        type=_matching_arg(TRACKER_HOST_PATTERN, TRACKER_HOST_RULE),
        default=None,
        help="engineering-suite: tracker web host with an optional :port (default: from origin)",
    )
    sub.add_argument(
        "--tracker-project",
        type=_matching_arg(TRACKER_PROJECT_PATTERN, TRACKER_PROJECT_RULE),
        default=None,
        help="engineering-suite: full tracker project path with subgroups (default: from origin)",
    )
    sub.add_argument(
        "--test-path",
        action="append",
        type=_matching_arg(TEST_PATH_PATTERN, TEST_PATH_RULE),
        default=None,
        help="engineering-suite: repeatable test_paths glob, the test author's write zone (default: none)",
    )
    sub.add_argument(
        "--test-runner-command",
        type=_test_runner_command,
        default=None,
        help="engineering-suite: test_runner command, split without a shell; one argument is "
        "{test_id} (default: none)",
    )

    for flag in (
        "--test-build-command",
        "--test-database-command",
        "--test-database-ready-command",
    ):
        sub.add_argument(flag, type=_preparation_command, default=None)
    for flag in ("--test-artifact-path", "--test-database-test-id"):
        sub.add_argument(flag, action="append", default=None)
    sub.add_argument("--test-database-engine", default=None)


def cmd_cleanup(args: argparse.Namespace) -> int:
    """Выполнить предварительный просмотр или удаление временных данных harness."""
    if args.apply and args.mode == "hard" and args.confirm != "HARD":
        fail("hard cleanup requires --confirm HARD")
    try:
        plan = plan_cleanup(
            Path(args.repo), args.mode, min_age_hours=args.min_age_hours
        )
        if args.plan_digest and plan_digest(plan) != args.plan_digest:
            fail("cleanup plan changed; preview again before applying")
        print(json.dumps({"plan": plan}, ensure_ascii=False, indent=2))
        if args.apply:
            result = apply_cleanup(Path(args.repo), plan, confirm=args.confirm)
            print(json.dumps({"result": result}, ensure_ascii=False, indent=2))
            return 1 if result["failed"] else 0
        return 0
    except ValueError as exc:
        fail(str(exc))


def cmd_worktree_remove(args: argparse.Namespace) -> int:
    """Remove a managed checkout after refreshing its safety facts, without force."""
    try:
        remove_worktree(Path(args.repo), Path(args.worktree))
    except ValueError as exc:
        fail(str(exc))
    print(f"Removed worktree: {args.worktree}")
    return 0


def cmd_branch_delete(args: argparse.Namespace) -> int:
    """Delete a merged ticket's local branch; a refusal names the unmet condition."""
    try:
        result: dict[str, str] = delete_merged_branch(Path(args.repo), args.branch)
    except BranchDeleteRefused as exc:
        result = {"status": "refused", "branch": args.branch, "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "deleted" else 1


def cmd_worktree_venv(args: argparse.Namespace) -> int:
    """Link an issue worktree's .harness/.venv to the main checkout's venv when locks match."""
    try:
        result = link_worktree_venv(Path(args.repo), Path(args.worktree))
    except WorktreeVenvError as exc:
        result = {"status": "refused", "reason": str(exc), "remedy": exc.remedy}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    except OSError as exc:
        fail(f"cannot link the worktree venv: {exc}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_worktree_skills(args: argparse.Namespace) -> int:
    """Apply the interactive skill profile to a user worktree, or restore its links with --clear."""
    operation = (
        worktree_skills.clear_worktree_skills
        if args.clear
        else worktree_skills.apply_worktree_skills
    )
    try:
        result = operation(Path(args.repo), Path(args.worktree))
    except skill_profiles.SkillProfileError as exc:
        result = {"status": "refused", "reason": exc.message, "remedy": exc.remedy}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    except OSError as exc:
        fail(f"cannot switch the worktree skill links: {exc}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_worktree_profile(args: argparse.Namespace) -> int:
    """Apply a flows.json resource profile to a worktree, reset it, or recover a switch."""
    repo, worktree = Path(args.repo), Path(args.worktree)
    try:
        if args.reset:
            result = worktree_profiles.reset_profile(repo, worktree)
        elif args.recover:
            result = worktree_profiles.recover_profile(repo, worktree)
        else:
            result = worktree_profiles.apply_profile(repo, worktree, args.profile)
    except skill_profiles.SkillProfileError as exc:
        result = {"status": "refused", "reason": exc.message, "remedy": exc.remedy}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    except OSError as exc:
        fail(f"cannot switch the worktree profile links: {exc}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_resource_snapshots(args: argparse.Namespace) -> int:
    """List the resource snapshots of a main checkout, or prune those no profile or run holds."""
    try:
        result = resource_snapshots.listing(Path(args.repo), prune=args.prune)
    except skill_profiles.SkillProfileError as exc:
        result = {"status": "refused", "reason": exc.message, "remedy": exc.remedy}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    except OSError as exc:
        fail(f"cannot read the resource snapshot store: {exc}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_self_update(args: argparse.Namespace) -> int:
    """Move this harness source checkout to the latest commit of an `origin` branch."""
    try:
        result = update_source_checkout(ROOT, args.ref)
    except SourceCheckoutError as exc:
        fail(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Показать план полного удаления харнесса или применить его с подтверждением."""
    repo = Path(args.repo).expanduser().resolve()
    ensure_git_repo(repo)
    if args.apply and args.confirm != CONFIRM_WORD:
        fail(f"uninstall requires --confirm {CONFIRM_WORD}")
    plan = plan_uninstall(repo)
    print(json.dumps({"plan": plan}, ensure_ascii=False, indent=2))
    if not args.apply:
        return 1 if plan["blocked"] else 0
    try:
        result = apply_uninstall(repo, plan, confirm=args.confirm)
    except ValueError as exc:
        fail(str(exc))
    print(json.dumps({"result": result}, ensure_ascii=False, indent=2))
    return 1 if result["failed"] else 0


def cmd_memory(args: argparse.Namespace) -> int:
    """Run offline writers or main-only refresh followed by read-only pointer search."""
    repo = Path(args.repo).expanduser().resolve()
    try:
        if args.memory_operation == "eval":
            report = evaluate_memory(
                repo,
                dataset_path=Path(args.dataset).expanduser() if args.dataset else None,
                min_recall_at_5=args.min_recall,
                max_noise_ratio=args.max_noise,
            )
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False))
            else:
                print(f"Queries: {report.total_queries}")
                for k, value in report.mean_recall.items():
                    print(f"recall@{k}: {value:.6f}")
                print(f"noise_ratio: {report.mean_noise_ratio:.6f}")
                print(f"Gate: {'PASS' if report.gate_passed else 'FAIL'}")
                for query_result in report.query_results:
                    if query_result.search_status != "ok":
                        print(
                            f"#{query_result.ticket_id}: {query_result.search_status}"
                        )
            return 0 if report.gate_passed else 1
        elif args.memory_operation == "search":
            result = memory_search(repo, args.query)
        elif args.memory_operation == "rebuild":
            result = memory_rebuild(repo)
        elif args.memory_operation == "sync":
            result = memory_sync(repo)
        else:
            result = memory_build(repo)
    except (ValueError, OSError) as exc:
        fail(str(exc))
    skipped = result.get("skipped_source_types")
    if isinstance(skipped, list):
        print(
            f"harness: memory does not index source types {', '.join(skipped)}: "
            "the runtime store keeps these records in runtime.db",
            file=sys.stderr,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_parsers(args: argparse.Namespace) -> int:
    """Show or install the Repo Map parsers (tree-sitter grammars) of the project's languages."""
    from harness.repo_map.bundle_fetch import install_languages, parser_status
    from harness.repo_map.bundle_pins import LANGUAGES

    repo = Path(args.repo).expanduser().resolve()
    labels = {language.key: language.label for language in LANGUAGES}
    if args.parsers_operation == "status":
        status = parser_status(repo)
        if args.json:
            print(
                json.dumps(
                    {
                        "registry": str(status.registry),
                        "pair": status.pair,
                        "source": status.source,
                        "ready": status.ready,
                        "problem": status.problem,
                        "grammars": list(status.grammars),
                        "languages": list(status.languages),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"Registry: {status.registry}")
            print(f"Pair: {status.pair or '-'}")
            print(
                "State: "
                + ("ready (tier full)" if status.ready else str(status.problem))
            )
            print(
                "Languages: " + (", ".join(labels[k] for k in status.languages) or "-")
            )
        return 0
    result = install_languages(
        repo, args.language, progress=lambda line: print(line, flush=True)
    )
    print("Languages: " + ", ".join(labels[key] for key in result.languages))
    print(f"Pair: {result.pair}\nRegistry: {result.registry}")
    if not result.ready:
        print(
            f"Bundle is built, but tier full is not ready yet: {result.problem}",
            file=sys.stderr,
        )
        return 1
    print("Tier full is ready")
    return 0


def _add_invocation_args(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--no-model-invocation",
        metavar="SKILL",
        action="append",
        help="require explicit invocation for this managed skill (repeatable)",
    )
    command.add_argument(
        "--clear-no-model-invocation",
        metavar="SKILL",
        action="append",
        help="restore the packaged invocation policy for this managed skill (repeatable)",
    )


def parser() -> argparse.ArgumentParser:
    """Сконфигурировать парсер аргументов командной строки CLI harness."""
    root = argparse.ArgumentParser(prog="harness")
    commands = root.add_subparsers(dest="command", required=True)

    cleanup = commands.add_parser(
        "cleanup",
        help="preview or remove disposable .harness data and orphaned container resources",
    )
    cleanup.add_argument("repo")
    cleanup.add_argument("--mode", choices=("soft", "hard"), default="soft")
    cleanup.add_argument("--min-age-hours", type=float, default=24)
    cleanup.add_argument(
        "--apply", action="store_true", help="apply the printed cleanup plan"
    )
    cleanup.add_argument("--confirm", help="pass HARD when applying hard cleanup")
    cleanup.add_argument(
        "--plan-digest", help="require the exact previously approved deletion set"
    )
    cleanup.set_defaults(func=cmd_cleanup)

    worktree = commands.add_parser(
        "worktree-remove", help="safely remove a managed worktree, keeping its branch"
    )
    worktree.add_argument("repo")
    worktree.add_argument("worktree")
    worktree.set_defaults(func=cmd_worktree_remove)

    branch_delete = commands.add_parser(
        "branch-delete",
        help="delete the local branch of a merged ticket once its commits are preserved",
    )
    branch_delete.add_argument("repo")
    branch_delete.add_argument("branch")
    branch_delete.set_defaults(func=cmd_branch_delete)

    worktree_venv = commands.add_parser(
        "worktree-venv",
        help="link an issue worktree's .harness/.venv to the main checkout's venv",
    )
    worktree_venv.add_argument("repo")
    worktree_venv.add_argument("worktree")
    worktree_venv.set_defaults(func=cmd_worktree_venv)

    worktree_skills = commands.add_parser(
        "worktree-skills",
        help="point a user worktree's skill discovery links at the interactive skill profile",
    )
    worktree_skills.add_argument("repo")
    worktree_skills.add_argument("worktree")
    worktree_skills.add_argument(
        "--clear",
        action="store_true",
        help="restore the worktree's original discovery links and index flags",
    )
    worktree_skills.set_defaults(func=cmd_worktree_skills)

    worktree_profile = commands.add_parser(
        "worktree-profile",
        help="give a worktree individual discovery links of a .harness/flows.json resource profile",
    )
    worktree_profile.add_argument("repo")
    worktree_profile.add_argument("worktree")
    profile_action = worktree_profile.add_mutually_exclusive_group(required=True)
    profile_action.add_argument("--profile", help="the profile from .harness/flows.json to apply")
    profile_action.add_argument(
        "--reset",
        action="store_true",
        help="remove the managed links and return the discovery roots to their original state",
    )
    profile_action.add_argument(
        "--recover",
        action="store_true",
        help="finish an interrupted switch: keep the new profile or roll back to the previous one",
    )
    worktree_profile.set_defaults(func=cmd_worktree_profile)

    snapshots = commands.add_parser(
        "resource-snapshots",
        help="list the immutable resource snapshots of worktree profiles, or prune unused ones",
    )
    snapshots.add_argument("repo")
    snapshots.add_argument(
        "--prune",
        action="store_true",
        help="remove snapshots no worktree profile, interrupted switch or run pin references",
    )
    snapshots.set_defaults(func=cmd_resource_snapshots)

    self_update = commands.add_parser(
        "self-update",
        help="fetch an origin branch and detach the harness checkout this CLI runs from at it",
    )
    self_update.add_argument(
        "--ref", help="origin branch to follow (default: the branch of origin/HEAD)"
    )
    self_update.set_defaults(func=cmd_self_update)

    uninstall = commands.add_parser(
        "uninstall", help="preview or remove everything the harness installed"
    )
    uninstall.add_argument("repo")
    uninstall.add_argument(
        "--apply", action="store_true", help="apply the printed uninstall plan"
    )
    uninstall.add_argument(
        "--confirm", help=f"pass {CONFIRM_WORD} when applying the uninstall"
    )
    uninstall.set_defaults(func=cmd_uninstall)

    init = commands.add_parser("init")
    init.add_argument("repo")
    init.add_argument(
        "--project-type", default="unspecified", help="informational project domain"
    )
    init.add_argument("--stack", action="append", help="informational project stack")
    init.add_argument("--capability", action="append")
    init.add_argument("--base-branch", default="main")
    _add_engineering_args(init)
    _add_invocation_args(init)
    init.set_defaults(func=cmd_init)

    inventory = commands.add_parser(
        "inventory", help="explain project skill provenance"
    )
    inventory.add_argument("repo")
    inventory.add_argument("--json", action="store_true")
    inventory.set_defaults(func=cmd_inventory)

    budget = commands.add_parser(
        "context-budget",
        help="estimate the start context per runtime and skill profile",
    )
    budget.add_argument("repo")
    budget.add_argument("--json", action="store_true")
    budget.set_defaults(func=cmd_context_budget)

    overlays = commands.add_parser(
        "workflow-overlays", help="resolve named workflow slots"
    )
    overlays.add_argument("repo")
    overlays.add_argument("--manifest")
    overlays.add_argument("--apply", action="store_true")
    overlays.set_defaults(func=cmd_workflow_overlays)

    flows_parser = commands.add_parser(
        "flows", help="validate .harness/flows.json and show the selected flow"
    )
    flows_parser.add_argument("repo")
    flows_parser.add_argument("--flow", help="flow to select instead of default_flow")
    flows_parser.set_defaults(func=cmd_flows)

    catalogs = commands.add_parser(
        "catalogs", help="list project catalog sources and presets"
    )
    catalogs.add_argument("repo")
    catalogs.add_argument("--source")
    catalogs.set_defaults(func=cmd_catalogs)

    presets = commands.add_parser("presets", help="preview or apply a team preset")
    presets.add_argument("repo")
    preset_source = presets.add_mutually_exclusive_group(required=True)
    preset_source.add_argument("--manifest")
    preset_source.add_argument("--catalog")
    presets.add_argument("--entry")
    presets.add_argument("--apply", action="store_true")
    presets.set_defaults(func=cmd_presets)

    events = commands.add_parser(
        "runtime-events", help="synchronise native project lifecycle hooks"
    )
    events.add_argument("repo")
    events.add_argument("--list-adapters", action="store_true")
    events.set_defaults(func=cmd_runtime_events)

    mcp = commands.add_parser(
        "mcp", help="serve local read-only project tools through stdio"
    )
    mcp.add_argument("repo")
    mcp.set_defaults(func=cmd_mcp)

    diff = commands.add_parser("diff")
    diff.add_argument("repo")
    diff.add_argument("--capability", action="append")
    diff.add_argument("--json", action="store_true")
    diff.set_defaults(func=cmd_diff)

    adopt = commands.add_parser("adopt")
    adopt.add_argument("repo")
    adopt.add_argument("--capability", action="append")
    adopt.add_argument("--replace-conflicts", action="store_true")
    _add_engineering_args(adopt)
    _add_invocation_args(adopt)
    adopt.set_defaults(func=cmd_adopt)

    update = commands.add_parser("update")
    update.add_argument("repo")
    update.add_argument("--capability", action="append")
    update.add_argument("--force", action="store_true")
    update.add_argument(
        "--force-managed-files",
        action="store_true",
        help="overwrite only managed snapshot files; preserve project-owned seed files",
    )
    update.add_argument(
        "--force-seed-files",
        action="store_true",
        help="overwrite seed files even if present",
    )
    update.add_argument(
        "--force-seed-file",
        action="append",
        default=[],
        metavar="PATH",
        help="overwrite only this seed file (path from the project root); repeatable",
    )
    update.add_argument(
        "--record-seed-baseline",
        action="store_true",
        help="only record a seed_files baseline for seed files without one; change no file",
    )
    _add_engineering_args(update)
    update.add_argument(
        "--approved-by",
        help="the human who approves the cutover of a version-3 ledger to the runtime store",
    )
    update.add_argument("--approved-at", help="the time of that approval (RFC 3339)")
    update.add_argument("--reason", help="why the state is cut over now")
    _add_invocation_args(update)
    update.set_defaults(func=cmd_update)

    registry = commands.add_parser("registry")
    registry.add_argument("repo")
    registry.set_defaults(func=cmd_registry)

    lock_project = commands.add_parser("lock-project-skills")
    lock_project.add_argument("repo")
    lock_project.set_defaults(func=cmd_lock_project_skills)

    fmea = commands.add_parser("fmea", help="read the FMEA failure-mode catalog")
    fmea_commands = fmea.add_subparsers(dest="fmea_operation", required=True)
    fmea_show = fmea_commands.add_parser(
        "show",
        help="print a failure mode from .harness/fmea.db "
        "(build it with `python scripts/fmea_catalog.py db`)",
    )
    fmea_show.add_argument("key", help="title or id (GUID) of the failure mode")
    fmea_show.set_defaults(func=cmd_fmea)

    memory = commands.add_parser("memory", help="explicit offline project-memory cache")
    memory_commands = memory.add_subparsers(dest="memory_operation", required=True)
    for operation in ("build", "search", "rebuild", "sync", "eval"):
        memory_command = memory_commands.add_parser(operation)
        memory_command.add_argument("repo")
        if operation == "search":
            memory_command.add_argument("query")
        if operation == "eval":
            memory_command.add_argument("--dataset", help="offline labeled ticket JSON")
            memory_command.add_argument("--min-recall", type=float, default=0.6)
            memory_command.add_argument("--max-noise", type=float, default=0.7)
            memory_command.add_argument("--json", action="store_true")
        memory_command.set_defaults(func=cmd_memory)

    standards = commands.add_parser(
        "standards",
        help="normative standards index, validation, and local overlay lock",
    )
    standards_commands = standards.add_subparsers(
        dest="standards_operation", required=True
    )
    standards_index = standards_commands.add_parser(
        "index", help="generate deterministic .harness/standards/INDEX.md"
    )
    standards_index.add_argument("repo", nargs="?", default=".")
    standards_index.add_argument(
        "--rebuild-cache",
        action="store_true",
        help="also atomically rebuild .harness/.sandboxes/cache/standards/index.sqlite3",
    )
    standards_index.set_defaults(func=cmd_standards)

    standards_search = standards_commands.add_parser(
        "search",
        help="search the isolated standards RAG cache (hybrid ONNX or deterministic fts5_fallback)",
    )
    standards_search.add_argument(
        "repo_or_query",
        help="target repository path (when query is also given) or query text for current directory",
    )
    standards_search.add_argument(
        "query", nargs="?", default=None, help="search query text"
    )
    standards_search.add_argument(
        "--audience",
        action="append",
        default=None,
        help="filter by audience; repeatable",
    )
    standards_search.add_argument(
        "--language",
        action="append",
        default=None,
        help="filter by language; repeatable",
    )
    standards_search.add_argument(
        "--technology",
        action="append",
        default=None,
        help="filter by technology; repeatable",
    )
    standards_search.add_argument(
        "--scale-profile",
        choices=("core", "production", "highload"),
        default=None,
        help="override scale_profile pre-filter",
    )
    standards_search.add_argument("--top-k", type=int, default=None)
    standards_search.add_argument("--min-similarity", type=float, default=None)
    standards_search.add_argument("--json", action="store_true")
    standards_search.set_defaults(func=cmd_standards)

    standards_rag_install = standards_commands.add_parser(
        "rag-install",
        help="explicitly download, SHA-256 verify, and atomically install the pinned ONNX model",
    )
    standards_rag_install.add_argument("repo", nargs="?", default=".")
    standards_rag_install.add_argument(
        "--model", default=None, help="model id from rag_lock.json"
    )
    standards_rag_install.add_argument(
        "--lock", default=None, help="path to alternative rag_lock.json"
    )
    standards_rag_install.add_argument("--json", action="store_true")
    standards_rag_install.set_defaults(func=cmd_standards)

    standards_rag_runtime_install = standards_commands.add_parser(
        "rag-runtime-install",
        help=(
            "install the pinned onnxruntime/tokenizers/numpy group of uv.lock into "
            "the Python that runs harness"
        ),
    )
    standards_rag_runtime_install.add_argument("--json", action="store_true")
    standards_rag_runtime_install.set_defaults(func=cmd_standards)

    standards_eval = standards_commands.add_parser(
        "eval",
        help="evaluate the standards RAG cache against a golden dataset",
    )
    standards_eval.add_argument("repo", nargs="?", default=".")
    standards_eval.add_argument(
        "--dataset", default=None, help="path to golden standards JSON dataset"
    )
    standards_eval.add_argument(
        "--min-recall", type=float, default=DEFAULT_STANDARDS_MIN_RECALL
    )
    standards_eval.add_argument(
        "--max-noise", type=float, default=DEFAULT_STANDARDS_MAX_NOISE
    )
    standards_eval.add_argument(
        "--require-vector",
        action="store_true",
        help="fail gate if any query fell back from hybrid to fts5_fallback",
    )
    standards_eval.add_argument("--json", action="store_true")
    standards_eval.set_defaults(func=cmd_standards)

    standards_validate = standards_commands.add_parser(
        "validate", help="validate .harness/standards.json and standard documents"
    )
    standards_validate.add_argument("repo", nargs="?", default=".")
    standards_validate.add_argument(
        "--file", help="validate a single standard markdown file"
    )
    standards_validate.add_argument("--json", action="store_true")
    standards_validate.set_defaults(func=cmd_standards)

    standards_lock = standards_commands.add_parser(
        "lock-local",
        help="record local standards hashes in .harness/overlays/standards-local.lock",
    )
    standards_lock.add_argument("repo", nargs="?", default=".")
    standards_lock.set_defaults(func=cmd_standards)

    standards_verify = standards_commands.add_parser(
        "verify-local",
        help="update local overlay base_sha256, refresh standards-local.lock, and rebuild INDEX.md",
    )
    standards_verify.add_argument(
        "repo_or_id",
        help="target repository path (when standard_id is also given) or standard id for current directory",
    )
    standards_verify.add_argument(
        "standard_id", nargs="?", default=None, help="standard id to verify"
    )
    standards_verify.set_defaults(func=cmd_standards)

    parsers = commands.add_parser(
        "parsers", help="Repo Map parsers (tree-sitter grammars) for project languages"
    )
    parsers_commands = parsers.add_subparsers(dest="parsers_operation", required=True)
    parsers_status = parsers_commands.add_parser("status")
    parsers_status.add_argument("repo")
    parsers_status.add_argument("--json", action="store_true")
    parsers_install = parsers_commands.add_parser(
        "install",
        help="download the pinned wheels of the chosen languages (network) and build the bundle",
    )
    parsers_install.add_argument("repo")
    parsers_install.add_argument(
        "--language",
        action="append",
        required=True,
        help="python, typescript, javascript, go, java or csharp; repeatable",
    )
    for operation_parser in (parsers_status, parsers_install):
        operation_parser.set_defaults(func=cmd_parsers)

    health = commands.add_parser("health")
    health.add_argument("repo")
    health.add_argument(
        "--hook", metavar="HOOK_ID", help="explain a single managed hook"
    )
    health.add_argument(
        "--json", action="store_true", help="print the schema_version-1 --json report"
    )
    health.add_argument(
        "--fix",
        action="store_true",
        help="create missing .harness directories and regenerate a stale skill registry; "
        "system settings and worktrees are never changed",
    )
    health.add_argument(
        "--check",
        action="append",
        dest="checks",
        metavar="CHECK_ID",
        help="with --fix, apply the fixer only for the specified auto-fixable check id; repeatable",
    )
    health.add_argument(
        "--online",
        action="store_true",
        help="also run the tracker group: gh/glab auth, permissions, reachability and label "
        "checks against GitHub/GitLab (10s timeout each); without it every tracker.* check is "
        "skipped",
    )
    health.set_defaults(func=cmd_health)

    ticket_status = commands.add_parser(
        "ticket-status",
        help="move a spec's ticket to a task-board column (replaces its status::* label)",
    )
    ticket_status.add_argument("repo")
    ticket_status.add_argument(
        "--spec", required=True, help="the spec (epic) of the ticket"
    )
    ticket_status.add_argument(
        "--ticket", required=True, help="the ticket as the board shows it"
    )
    ticket_status.add_argument(
        "--to",
        required=True,
        choices=("backlog", "ready", "progress", "review", "done"),
    )
    ticket_status.set_defaults(func=cmd_ticket_status)

    allow = commands.add_parser(
        "allow",
        help="answer a hook in your own terminal: allow the action it stopped once, or deny it",
    )
    allow.add_argument("code", help="the request code from the hook message")
    allow.set_defaults(func=cmd_allow)

    run = commands.add_parser(
        "run",
        help="start an AI in this project so that the git, gh and glab calls of its scripts are "
        "checked too; Claude Code and the workers of harness need no such start",
    )
    run.add_argument("ai", help="codex, gemini, grok, cursor, antigravity or claude")
    run.add_argument("arguments", nargs=argparse.REMAINDER, help="passed to the AI")
    run.set_defaults(func=cmd_run)

    list_cmd = commands.add_parser("list")
    list_cmd.add_argument("repo")
    list_cmd.set_defaults(func=cmd_list)

    console = commands.add_parser(
        "console",
        help="interactive TUI diagnostics console or --web URL (needs uv + network)",
    )
    console.add_argument("repo")
    console.add_argument(
        "--web",
        action="store_true",
        help="start the console server, print its URL with a token and exit",
    )
    console.add_argument(
        "--no-open", action="store_true", help="with --web, do not open the browser"
    )
    console.set_defaults(func=cmd_console)

    console_server = commands.add_parser(
        "console-server",
        help="project-bound console server (started by `harness console` under `uv run --with`)",
    )
    console_server.add_argument("repo")
    console_server.set_defaults(func=cmd_console_server)
    return root


def main() -> int:
    """Основная точка входа CLI harness."""
    _bootstrap_cli()
    call_programs_directly(os.environ)
    root = parser()
    args = root.parse_args()
    _validate_test_options(args, root)
    repo = Path(getattr(args, "repo", None) or ".")
    operation = getattr(args, f"{args.command}_operation", None)
    command = " ".join(
        part for part in (args.command, operation) if isinstance(part, str)
    )
    try:
        exit_code: int = args.func(args)
    except PackageError as exc:
        triggers.record_error(repo, exc, source="harness", command=command)
        fail(exc.message)
    except HarnessError as exc:
        triggers.record_error(repo, exc, source="harness", command=command)
        return print_and_exit(exc)
    if exit_code == 0:
        triggers.record_success(repo, source="harness", command=command)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
