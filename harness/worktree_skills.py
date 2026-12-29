"""`harness worktree-skills`: профиль скиллов `interactive` в worktree пользователя (ADR 0044 §2).

Discovery-ссылки `.claude/skills` и `.agents/skills` worktree направляются на каталог профиля
`<main>/.harness/skill-profiles/<interactive>`. Отслеживаемой ссылке ставится `skip-worktree`, а
отсутствующая создаётся, только если Git игнорирует путь, поэтому `git status` worktree остаётся
чистым. Исходное состояние ссылок записывается в git-каталог worktree, и `--clear` возвращает ровно
его. Каталоги профилей и `.harness/skill-profiles.lock.json` main checkout команда не пишет: их
собирает только `skill_profiles.build`.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from harness.adapters import worktree_profile_lock
from harness.health.project_files import DISCOVERY_LINKS, git_command
from harness.json_types import JsonObject
from harness.skill_profiles import (
    PROFILES_REL,
    SCHEMA_REMEDY,
    SkillProfileError,
    load_config,
    validate_config,
)

STATE_NAME = "harness-worktree-skills.json"
STATE_SCHEMA = 1
# Windows returns an absolute link target as `\\?\D:\...` or `\\?\UNC\server\share\...`.
_WINDOWS_PREFIX = "\\\\?\\"
_WINDOWS_UNC_PREFIX = "\\\\?\\UNC\\"
CHECKOUT_REMEDY = "check that the path is a Git checkout and repeat the command"
INDEX_REMEDY = "repeat the command; harness worktree-skills <repo> <worktree> --clear restores the saved links"


class WorktreeSkillsError(SkillProfileError):
    """`harness worktree-skills` отказал; `remedy` называет следующий шаг."""


@dataclass(frozen=True)
class LinkState:
    """Исходное состояние одной discovery-ссылки: цель (None — ссылки нет) и флаги индекса."""

    target: str | None
    tracked: bool
    skip_worktree: bool


def apply_worktree_skills(repo: Path, worktree: Path) -> JsonObject:
    """Направить discovery-ссылки worktree на каталог профиля `interactive` main checkout.

    Проверки выполняются до первой записи. Исходное состояние записывается один раз, поэтому
    повторный запуск ничего не меняет.
    """
    main, target = _linked_worktree(repo, worktree)
    data, problems = load_config(main)
    if data is not None and not problems:
        problems = validate_config(data)
    if problems:
        raise WorktreeSkillsError("; ".join(problems), remedy=SCHEMA_REMEDY)
    interactive = data.get("interactive") if data is not None else None
    if not isinstance(interactive, str):
        return _answer(
            "skipped",
            target,
            reason="the interactive profile is not set in .harness/skill-profiles.json; "
            "links unchanged",
        )
    profile_dir = main / PROFILES_REL / interactive
    if profile_dir.is_symlink() or not profile_dir.is_dir():
        raise WorktreeSkillsError(
            f"profile directory '{profile_dir}' is missing",
            remedy=f"run harness health --fix {main} and repeat the command",
        )
    flags: dict[str, bool | None] = {}
    for relative in DISCOVERY_LINKS:
        _require_link_or_absent(target, relative)
        flags[relative] = _skip_worktree_flag(target, relative)
        if (
            flags[relative] is None
            and _git(target, "check-ignore", "-q", "--", relative).returncode
        ):
            raise WorktreeSkillsError(
                f"git neither tracks nor ignores '{relative}' in '{target}'; "
                "the link would show in git status",
                remedy=f"add /{relative} to the worktree .gitignore and repeat the command",
            )
    state_path = _state_path(target)
    changed = False
    if _read_state(state_path) is None:
        _write_state(
            state_path,
            {
                relative: LinkState(
                    target=_link_target(target / relative),
                    tracked=flag is not None,
                    skip_worktree=bool(flag),
                )
                for relative, flag in flags.items()
            },
        )
        changed = True
    for relative, flag in flags.items():
        if flag is False:
            _git_output(
                target, INDEX_REMEDY, "update-index", "--skip-worktree", "--", relative
            )
            changed = True
        changed = _set_link(target / relative, str(profile_dir)) or changed
    return _answer(
        "applied" if changed else "unchanged",
        target,
        profile=interactive,
        target=str(profile_dir),
        links=sorted(flags),
    )


def clear_worktree_skills(repo: Path, worktree: Path) -> JsonObject:
    """Вернуть discovery-ссылкам worktree исходные цели и флаги индекса по сохранённому состоянию."""
    _, target = _linked_worktree(repo, worktree)
    state_path = _state_path(target)
    links = _read_state(state_path)
    if links is None:
        return _answer(
            "not_applied",
            target,
            reason="the profile was not applied to this worktree; links unchanged",
        )
    for relative in links:
        _require_link_or_absent(target, relative)
    for relative, state in links.items():
        _set_link(target / relative, state.target)
        if state.tracked and not state.skip_worktree:
            _git_output(
                target,
                INDEX_REMEDY,
                "update-index",
                "--no-skip-worktree",
                "--",
                relative,
            )
    state_path.unlink()
    return _answer("cleared", target, links=sorted(links))


def _answer(status: str, worktree: Path, **extra: object) -> JsonObject:
    return {"status": status, "worktree": str(worktree), **extra}


def _git(checkout: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Выполнить Git в checkout без исключения на ненулевой код."""
    argv = git_command(checkout, *arguments)
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, "", f"git unavailable: {exc}")


def _git_output(checkout: Path, remedy: str, *arguments: str) -> str:
    result = _git(checkout, *arguments)
    if result.returncode:
        raise WorktreeSkillsError(
            result.stderr.strip() or f"git {' '.join(arguments)} failed", remedy=remedy
        )
    return result.stdout


def _linked_worktree(repo: Path, worktree: Path) -> tuple[Path, Path]:
    """Main checkout и worktree, зарегистрированный в его `git worktree list` (не сам main)."""
    main = repo.expanduser().resolve()
    target = worktree.expanduser()
    target = (target if target.is_absolute() else main / target).resolve()
    registered = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in _git_output(
            main, CHECKOUT_REMEDY, "worktree", "list", "--porcelain"
        ).splitlines()
        if line.startswith("worktree ")
    }
    if target not in registered or target == main:
        raise WorktreeSkillsError(
            f"'{target}' is not a linked worktree of '{main}' in git worktree list",
            remedy="create it with git worktree add and pass its path",
        )
    return main, target


def _skip_worktree_flag(worktree: Path, relative: str) -> bool | None:
    """Флаг `skip-worktree` пути по `git ls-files -v`; None — Git путь не отслеживает."""
    lines = _git_output(
        worktree, CHECKOUT_REMEDY, "ls-files", "-v", "--", relative
    ).splitlines()
    for line in lines:
        tag, _, path = line.partition(" ")
        if path == relative:
            return tag.upper() == "S"
    if lines:
        raise WorktreeSkillsError(
            f"'{relative}' is a tracked directory in '{worktree}', not a link",
            remedy="keep the worktree discovery path as a single link and repeat the command",
        )
    return None


def _state_path(worktree: Path) -> Path:
    """Файл исходного состояния в собственном git-каталоге worktree: Git его не показывает.

    Отказ, если к worktree применён профиль ресурсов `harness worktree-profile` (#1165): его
    корни — каталоги с управляемыми ссылками, и переключение корня целиком их сломало бы.
    """
    git_dir = Path(
        _git_output(worktree, CHECKOUT_REMEDY, "rev-parse", "--absolute-git-dir").strip()
    )
    if (git_dir / worktree_profile_lock.MANIFEST_NAME).exists():
        raise WorktreeSkillsError(
            f"harness worktree-profile applied a resource profile to '{worktree}'",
            remedy=f"run harness worktree-profile <repo> {worktree} --reset and repeat the command",
        )
    return git_dir / STATE_NAME


def _write_state(path: Path, links: dict[str, LinkState]) -> None:
    data = {
        "schema": STATE_SCHEMA,
        "links": {
            relative: {
                "target": state.target,
                "tracked": state.tracked,
                "skip_worktree": state.skip_worktree,
            }
            for relative, state in links.items()
        },
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _read_state(path: Path) -> dict[str, LinkState] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema"] != STATE_SCHEMA:
            raise ValueError(f"unsupported schema {data['schema']!r}")
        links: dict[str, LinkState] = {}
        for relative, entry in data["links"].items():
            state = LinkState(entry["target"], entry["tracked"], entry["skip_worktree"])
            if relative not in DISCOVERY_LINKS or not (
                (state.target is None or isinstance(state.target, str))
                and isinstance(state.tracked, bool)
                and isinstance(state.skip_worktree, bool)
            ):
                raise ValueError(f"invalid entry for {relative!r}")
            links[relative] = state
    except (OSError, ValueError, RecursionError, TypeError, KeyError, AttributeError):
        raise WorktreeSkillsError(
            f"cannot read the saved link state '{path}'",
            remedy=f"delete '{path}'; in the worktree, for each tracked discovery link run "
            "git update-index --no-skip-worktree -- <path> and then "
            "git restore --source=HEAD --worktree -- <path>; remove an untracked link",
        ) from None
    return links


def _link_target(path: Path) -> str | None:
    """Цель ссылки без префикса `\\\\?\\`, который Windows добавляет к абсолютной цели."""
    if not path.is_symlink():
        return None
    target = os.readlink(path)
    if target.startswith(_WINDOWS_UNC_PREFIX):
        return "\\\\" + target[len(_WINDOWS_UNC_PREFIX) :]
    return target.removeprefix(_WINDOWS_PREFIX)


def _require_link_or_absent(worktree: Path, relative: str) -> None:
    path = worktree / relative
    if path.exists() and not path.is_symlink():
        raise WorktreeSkillsError(
            f"'{path}' exists and is not a link",
            remedy="replace it with a link or remove it, then repeat the command",
        )


def _set_link(path: Path, target: str | None) -> bool:
    """Поставить ссылку на `target` (None — убрать ссылку); True, если диск изменился."""
    if _link_target(path) == target:
        return False
    if path.is_symlink():
        try:
            path.unlink()
        except (IsADirectoryError, PermissionError):
            # A directory link on Windows is removed only by rmdir.
            os.rmdir(path)
    if target is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path, target_is_directory=True)
    return True
