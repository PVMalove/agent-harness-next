"""Read-only state of a worktree resource profile for health and the installer (#1167).

`harness worktree-profile` (`harness/worktree_profiles.py`) writes the profile state into the
worktree's own Git directory. Health ships without that writer and without `harness.adapters`, so
this module repeats the few constants it needs; a parity test keeps them equal. It never writes and
never takes the switch lock: the writer records the journal before its first disk change, so a
journal alone marks a running or an interrupted switch.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .runtime_contract import NATIVE_ADAPTERS

# Copies of harness/adapters/worktree_profile_lock.py.
MANIFEST_NAME = "harness-worktree-profile.json"
JOURNAL_NAME = "harness-worktree-profile.journal.json"
SCHEMA = 1
# Copies of harness/worktree_profiles.py.
SKILL_ROOTS = (".claude/skills", ".agents/skills")
ROOTS = (*SKILL_ROOTS, ".claude/rules", ".claude/agents")

_WINDOWS_PREFIX = "\\\\?\\"
_WINDOWS_UNC_PREFIX = "\\\\?\\UNC\\"


@dataclass(frozen=True)
class ProfileState:
    """`state` is `none`, `interrupted`, `unreadable` or `applied`."""

    state: str
    worktree: Path
    main: Path | None = None
    profile: str | None = None
    links: Mapping[str, str] = field(default_factory=dict)
    damaged: tuple[str, ...] = ()
    foreign: tuple[str, ...] = ()
    detail: str = ""


def inspect(repo: Path) -> ProfileState:
    """The profile state of `repo`; a main checkout or a path outside Git has none."""
    dirs = _git_dirs(repo)
    if dirs is None:
        return ProfileState("none", repo)
    git_dir, common = dirs
    if git_dir == common:
        return ProfileState("none", repo)
    main = common.parent
    if (git_dir / JOURNAL_NAME).exists():
        return ProfileState(
            "interrupted", repo, main, detail=f"journal '{git_dir / JOURNAL_NAME}' is present"
        )
    manifest_path = git_dir / MANIFEST_NAME
    if not manifest_path.exists():
        return ProfileState("none", repo, main)
    manifest = _read_manifest(manifest_path)
    if manifest is None:
        return ProfileState(
            "unreadable", repo, main, detail=f"'{manifest_path}' is not a profile manifest"
        )
    profile, links = manifest
    return ProfileState(
        "applied",
        repo,
        main,
        profile=profile,
        links=links,
        damaged=_damaged(repo, links),
        foreign=_foreign(repo, links),
    )


def owned_roots(state: ProfileState) -> frozenset[str]:
    """Skill discovery roots that belong to the profile rather than to the full-set link."""
    return frozenset(SKILL_ROOTS) if state.state != "none" else frozenset()


def external_roots() -> list[tuple[str, tuple[str, ...], bool]]:
    """Skill roots outside the project that runtimes also read: path, runtimes, exists."""
    runtimes: dict[str, list[str]] = {}
    for adapter in NATIVE_ADAPTERS:
        paths = adapter.start_context.outside_context_paths if adapter.start_context else ()
        for path in paths:
            if path.rstrip("/").rsplit("/", 1)[-1] == "skills":
                runtimes.setdefault(path, []).append(adapter.runtime)
    return [
        (path, tuple(names), Path(path).expanduser().exists())
        for path, names in runtimes.items()
    ]


def _git_dirs(repo: Path) -> tuple[Path, Path] | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir", "--git-common-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 2:
        return None
    git_dir = Path(lines[0]).resolve()
    common = Path(lines[1])
    common = (common if common.is_absolute() else repo / common).resolve()
    return git_dir, common


def _read_manifest(path: Path) -> tuple[str, dict[str, str]] | None:
    """The profile name and managed links of a manifest; None when it is not one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    profile, links = data.get("profile"), data.get("links")
    if not (isinstance(profile, str) and isinstance(links, dict)):
        return None
    if not isinstance(data.get("roots"), dict):
        return None
    return profile, {str(key): str(value) for key, value in links.items()}


def _link_target(path: Path) -> str | None:
    """A link target without the `\\\\?\\` prefix Windows adds to an absolute target."""
    if not path.is_symlink():
        return None
    target = os.readlink(path)
    if target.startswith(_WINDOWS_UNC_PREFIX):
        return "\\\\" + target[len(_WINDOWS_UNC_PREFIX) :]
    return target.removeprefix(_WINDOWS_PREFIX)


def _damaged(worktree: Path, links: Mapping[str, str]) -> tuple[str, ...]:
    problems: list[str] = []
    for root in ROOTS:
        path = worktree / root
        if path.is_symlink() or not path.is_dir():
            problems.append(f"{root}: не каталог профиля")
    for relative, source in sorted(links.items()):
        target = _link_target(worktree / relative)
        if target is None:
            state = "заменена" if (worktree / relative).exists() else "отсутствует"
            problems.append(f"{relative}: управляемая ссылка {state}")
        elif target != source:
            problems.append(f"{relative}: ссылка ведёт на {target} вместо {source}")
        elif not Path(source).exists():
            problems.append(f"{relative}: источник {source} не существует")
    return tuple(problems)


def _foreign(worktree: Path, links: Mapping[str, str]) -> tuple[str, ...]:
    entries: list[str] = []
    for root in ROOTS:
        path = worktree / root
        if path.is_symlink() or not path.is_dir():
            continue
        entries.extend(
            f"{root}/{entry.name}" for entry in path.iterdir() if f"{root}/{entry.name}" not in links
        )
    return tuple(sorted(entries))
