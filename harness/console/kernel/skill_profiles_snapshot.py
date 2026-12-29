"""«Профили скиллов» of «Настройка» (ADR 0044): `.harness/skill-profiles.json` with the problems
and warnings of the resolver, the sync state of `.harness/skill-profiles.lock.json` and the built
profile directories, the installed skills with their hard `../<skill>/` and soft `/<skill>`
dependencies, the profile each role starts with, and the start-context estimate.

Everything comes from the same functions the CLI uses: `skill_profiles.check` and `drift` as in
`harness health`, `skill_profiles.scan_dependencies` as in the resolver, and
`context_budget.measure`/`to_json` as in `harness context-budget --json`, measured without the
user's home directory (its row stays `not_measured`, as in `harness health`). The per-source
lists of the estimate are folded into totals per source kind, and the metadata estimate of every
skill is listed once per runtime, so a page can recompute an edited profile without the server.
Collecting reads files only; it never writes, never runs a subprocess and never touches the
network."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from harness import context_budget, skill_profiles
from harness.errors import HarnessError
from harness.health.project_files import BACKEND_ORCHESTRATION_CAPABILITY
from harness.json_types import JsonObject
from harness.package_snapshot import load_lock

# The most drifted paths one reply lists; `drift_count` keeps the whole number.
DRIFT_LIMIT = 50


def orchestration_installed(repo: Path) -> bool:
    """Whether the harness lock lists backend-orchestration: only then do role profiles apply."""
    try:
        lock = load_lock(repo) or {}
    except HarnessError:
        return False
    capabilities = lock.get("capabilities")
    return (
        isinstance(capabilities, list)
        and BACKEND_ORCHESTRATION_CAPABILITY in capabilities
    )


def _name(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _assignments(
    document: JsonObject | None, roles: list[str]
) -> list[dict[str, object]]:
    """The profile each scope names and the one it starts with: a role without its own profile
    inherits `worker.default` (`skill_profiles.profile_for_role`)."""
    data = document or {}
    worker = data.get("worker")
    section = worker if isinstance(worker, dict) else {}
    own_roles = section.get("roles")
    by_role = own_roles if isinstance(own_roles, dict) else {}
    interactive, default = _name(data.get("interactive")), _name(section.get("default"))
    rows: list[dict[str, object]] = [
        {
            "scope": "interactive",
            "role": None,
            "profile": interactive,
            "effective": interactive,
        },
        {
            "scope": "worker.default",
            "role": None,
            "profile": default,
            "effective": default,
        },
    ]
    for role in roles:
        own = _name(by_role.get(role))
        rows.append(
            {
                "scope": f"worker.roles.{role}",
                "role": role,
                "profile": own,
                "effective": own or default,
            }
        )
    return rows


def _lock(
    repo: Path, config_exists: bool, resolution: skill_profiles.Resolution | None
) -> dict[str, object]:
    exists = (repo / skill_profiles.LOCK_REL).is_file()
    facts: dict[str, object] = {
        "path": skill_profiles.LOCK_REL.as_posix(),
        "exists": exists,
    }
    if resolution is not None and resolution.errors:
        return {**facts, "state": "unchecked", "drift": [], "drift_count": 0}
    drifted = skill_profiles.drift(
        repo, resolution.resolved if resolution is not None else None
    )
    if not config_exists:
        state = "leftover" if drifted else "absent"
    else:
        state = "stale" if drifted else "synced"
    return {
        **facts,
        "state": state,
        "drift": drifted[:DRIFT_LIMIT],
        "drift_count": len(drifted),
    }


def _context(measured: JsonObject) -> tuple[dict[str, object], dict[str, JsonObject]]:
    """The estimate without its source lists, with the non-skill totals by kind of each runtime
    (`base`), and the metadata estimate of every skill per runtime, from the full-set cells."""
    cells: list[dict[str, object]] = []
    base: dict[str, dict[str, int]] = {}
    skills: dict[str, JsonObject] = {}
    for cell in measured["cells"]:
        by_kind: dict[str, int] = {}
        for source in cell["sources"]:
            by_kind[source["kind"]] = by_kind.get(source["kind"], 0) + source["tokens"]
        skill_sources = [
            source for source in cell["sources"] if source["kind"] == "skill"
        ]
        cells.append(
            {
                **{key: value for key, value in cell.items() if key != "sources"},
                "skills": len(skill_sources),
                "by_kind": by_kind,
            }
        )
        if cell["scope"] != context_budget.FULL:
            continue
        runtime = cell["runtime"]
        base[runtime] = {
            kind: tokens for kind, tokens in by_kind.items() if kind != "skill"
        }
        for source in skill_sources:
            entry = skills.setdefault(
                PurePosixPath(source["path"]).parent.name, {"tokens": {}, "hidden": {}}
            )
            entry["tokens"][runtime] = source["tokens"]
            entry["hidden"][runtime] = source["hidden"]
    context = {
        key: measured[key]
        for key in (
            "token_estimator_version",
            "context_window_tokens",
            "config_problems",
        )
    }
    return {**context, "cells": cells, "base": base}, skills


def collect_skill_profiles(repo: Path) -> dict[str, object]:
    """The `skill_profiles.snapshot` facts of `repo`."""
    orchestration = orchestration_installed(repo)
    path = repo / skill_profiles.CONFIG_REL
    exists = path.exists() or path.is_symlink()
    document, problems = skill_profiles.load_config(repo)
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if exists else ""
    except OSError:
        digest = ""
    resolution = skill_profiles.check(repo, orchestration_enabled=orchestration)
    tree = skill_profiles.disk_skills(repo)
    installed = frozenset(tree)
    roles = sorted(skill_profiles.disk_roles(repo)) if orchestration else []
    measured = context_budget.to_json(
        context_budget.measure(repo, orchestration_enabled=orchestration, home=None)
    )
    context, estimates = _context(measured)
    skills = []
    for name, files in tree.items():
        hard, soft = skill_profiles.scan_dependencies(name, files, installed)
        estimate = estimates.get(name, {"tokens": {}, "hidden": {}})
        skills.append(
            {"name": name, "hard": sorted(hard), "soft": sorted(soft), **estimate}
        )
    return {
        "config": {
            "path": skill_profiles.CONFIG_REL.as_posix(),
            "exists": exists,
            "document": document,
            "sha256": digest,
            "problems": problems,
        },
        "errors": list(resolution.errors) if resolution is not None else [],
        "warnings": list(resolution.warnings) if resolution is not None else [],
        "lock": _lock(repo, exists, resolution),
        "orchestration_installed": orchestration,
        "roles": roles,
        "assignments": _assignments(document, roles),
        "skills": skills,
        "context": context,
    }
