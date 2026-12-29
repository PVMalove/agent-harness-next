"""The role skill profile of an external worker: a session directory and switched links (ADR 0044 §2).

Before the launch the adapter checks the SHA-256 of every `SKILL.md` in the main checkout against
the brief's `skill_profile` snapshot, builds `.harness/.sandboxes/skill-sessions/<dispatch>/` with a
link per profile skill and saves the original state of the worktree's discovery links in its
`state.json`. A tracked link gets `skip-worktree` and points at the session directory; an absent
link is created only where Git ignores the path. So `git status` of the worktree stays clean.
After the worker exits the adapter restores the links, also when the runtime stops it with SIGTERM
(`exit_on_sigterm`); `dispatch cancel` and recovery do the same through `restore_dispatch`.

Only the standard library: the installed adapters import this module from their own directory and
never import the `harness` package. The brief's snapshot is the only source of the profile.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import FrameType
from typing import NamedTuple

# The container executor marks the worker environment with ``HARNESS_EXECUTOR=docker`` (ADR 0025).
# The one spelling of that marker for every adapter: this module has no harness imports, so each
# adapter and the coordinator's by-path load can read it.
EXECUTOR_ENV = "HARNESS_EXECUTOR"
CONTAINER_EXECUTOR = "docker"

DISCOVERY_LINKS = (".agents/skills", ".claude/skills")
OPTIONAL_DISCOVERY_LINKS = (".gemini/skills",)
ALL_DISCOVERY_LINKS = (*DISCOVERY_LINKS, *OPTIONAL_DISCOVERY_LINKS)
SESSIONS_REL = ".harness/.sandboxes/skill-sessions"
SKILLS_REL = ".harness/skills"
STATE_NAME = "state.json"
STATE_SCHEMA = 1
# Windows returns an absolute link target as `\\?\D:\...` or `\\?\UNC\server\share\...`.
_WINDOWS_PREFIX = "\\\\?\\"
_WINDOWS_UNC_PREFIX = "\\\\?\\UNC\\"
# The skill name rule of harness/skill_profiles.py (NAME_PATTERN), repeated: no package import.
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
DISPATCH_PATTERN = re.compile(r"^dispatch-[A-Za-z0-9-]+$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
FULL_SET = "the worker sees the full skill set"
PROPOSE_REMEDY = (
    "propose the dispatch again (coordinator.py dispatch propose) so its brief pins the "
    "current skills"
)
MANUAL_REMEDY = (
    "delete '{path}'; in the worktree, for each tracked discovery link run "
    "git update-index --no-skip-worktree -- <path> and then "
    "git restore --source=HEAD --worktree -- <path>; remove an untracked link"
)


class SkillSessionError(ValueError):
    """The skill session was refused; `remedy` names the next step."""

    def __init__(self, message: str, remedy: str) -> None:
        super().__init__(message)
        self.message = message
        self.remedy = remedy

    def __str__(self) -> str:
        return f"{self.message}; remedy: {self.remedy}"


class LinkState(NamedTuple):
    """The original state of one discovery link: its target (None: no link) and index flags."""

    target: str | None
    tracked: bool
    skip_worktree: bool


class SavedState(NamedTuple):
    """The `state.json` of a session: its worktree and the original state of every link."""

    worktree: Path
    links: dict[str, LinkState]


def skip_reason(brief: Mapping[str, object], environ: Mapping[str, str]) -> str | None:
    """Why a brief with a snapshot runs without its profile; None when the profile applies.

    A worker that rebases would hit `skip-worktree` on a target that changes the links, and the
    container executor cannot reach the host paths of the session links.
    """
    if "skill_profile" not in brief:
        return None
    target = brief.get("rebase_target_commit")
    if isinstance(target, str):
        return f"the brief rebases onto {target}; {FULL_SET}"
    if environ.get(EXECUTOR_ENV) == CONTAINER_EXECUTOR:
        return f"the container executor cannot reach host skill paths; {FULL_SET}"
    return None


def require_profile_settled(
    main: Path,
    worktree: Path,
    *,
    role_profile: bool,
    expected_flow_stage: Mapping[str, object] | None = None,
) -> None:
    """Refuse a launch while a worktree profile switch runs or after an interrupted one (#1165).

    Only reads the switch files of `worktree_profile_lock`. A role profile session switches whole
    discovery roots, so `role_profile=True` also refuses a worktree with an applied profile.
    For a flow stage (`expected_flow_stage`), verifies that the applied manifest matches the stage's
    pinned profile and snapshot (or is absent when `profile` is None). Otherwise an applied profile
    must name its resource snapshot (#1166), the snapshot must be intact, and every managed link
    must point at its recorded target.
    """
    # Imported here: the coordinator loads this module by path to restore sessions, without the
    # adapter directory on sys.path.
    if __package__:
        from . import worktree_profile_lock as profile_lock
    else:
        import worktree_profile_lock as profile_lock  # type: ignore[import-not-found,no-redef]

    git_directory = profile_lock.git_dir(worktree)
    if git_directory is None:
        return
    command = f"harness worktree-profile {main} {worktree}"
    if profile_lock.busy(git_directory):
        raise SkillSessionError(
            f"a worktree profile switch is in progress in '{worktree}'",
            remedy=f"wait until {command} finishes, then send the dispatch again",
        )
    if (git_directory / profile_lock.JOURNAL_NAME).exists():
        raise SkillSessionError(
            f"an interrupted worktree profile switch left "
            f"'{git_directory / profile_lock.JOURNAL_NAME}'",
            remedy=f"run {command} --recover, then send the dispatch again",
        )
    manifest_path = git_directory / profile_lock.MANIFEST_NAME
    if expected_flow_stage is not None:
        expected_profile = expected_flow_stage.get("profile")
        if expected_profile is None:
            if manifest_path.exists():
                raise SkillSessionError(
                    f"worktree '{worktree}' still has an applied resource profile, "
                    "but this flow stage specifies no profile",
                    remedy=f"reset the worktree profile ({command} --reset) before launching this stage",
                )
            return
        if not manifest_path.exists():
            raise SkillSessionError(
                f"flow stage requires profile '{expected_profile}', but '{worktree}' has no applied profile",
                remedy="send the dispatch through coordinator.py dispatch send so it applies the pinned profile",
            )
    if not manifest_path.exists():
        return
    if role_profile:
        raise SkillSessionError(
            f"worktree '{worktree}' has an applied resource profile, and the role skill "
            "profile of the brief switches whole discovery roots",
            remedy=f"run {command} --reset, then send the dispatch again",
        )
    try:
        manifest = profile_lock.read(manifest_path)
    except profile_lock.StateError as exc:
        raise SkillSessionError(
            str(exc), remedy=f"restore '{manifest_path}' or run {command} --reset"
        ) from None
    assert manifest is not None
    if expected_flow_stage is not None:
        expected_profile = expected_flow_stage.get("profile")
        expected_snapshot = expected_flow_stage.get("snapshot")
        if manifest.get("profile") != expected_profile or manifest.get("snapshot") != expected_snapshot:
            raise SkillSessionError(
                f"worktree '{worktree}' profile manifest ({manifest.get('profile')!r}, "
                f"{manifest.get('snapshot')!r}) does not match flow stage "
                f"({expected_profile!r}, {expected_snapshot!r})",
                remedy="send the dispatch through coordinator.py dispatch send to apply the pinned stage profile",
            )
    reapply = f"{command} --profile {manifest.get('profile')}"
    snapshot = manifest.get("snapshot")
    if not isinstance(snapshot, str):
        raise SkillSessionError(
            f"the resource profile of '{worktree}' has no snapshot id",
            remedy=f"run {reapply}, then send the dispatch again",
        )
    root = main.resolve() / profile_lock.SNAPSHOTS_REL / snapshot
    problems = profile_lock.verify_snapshot(root.parent, snapshot)
    links = manifest.get("links")
    for relative, target in (links.items() if isinstance(links, dict) else []):
        if not (
            isinstance(target, str)
            and Path(target).is_relative_to(root)
            and _link_target(worktree / relative) == target
        ):
            problems.append(f"managed link '{relative}' does not point at its recorded target")
    if problems:
        raise SkillSessionError(
            f"the resource snapshot {snapshot} of '{worktree}' is not intact: {problems[0]}",
            remedy=f"run {reapply} (it restores a snapshot with the same bytes) or "
            f"{command} --reset, then send the dispatch again",
        )
    if expected_flow_stage is not None:
        raw_deps = expected_flow_stage.get("required_resources")
        if isinstance(raw_deps, list) and raw_deps:
            provenance = profile_lock.read(root / profile_lock.PROVENANCE_NAME)
            entries = (
                provenance.get("resources") if isinstance(provenance, dict) else None
            )
            by_id: dict[str, str] = {}
            if isinstance(entries, list):
                for entry in entries:
                    if (
                        isinstance(entry, dict)
                        and isinstance(entry.get("id"), str)
                        and isinstance(entry.get("kind"), str)
                    ):
                        by_id[entry["id"]] = entry["kind"]
            for spec in raw_deps:
                if not isinstance(spec, str) or not spec.strip():
                    raise SkillSessionError(
                        f"invalid required_resources entry {spec!r} on flow stage",
                        remedy="fix required_resources in the role manifest and propose a new dispatch",
                    )
                if ":" in spec:
                    req_kind, _, req_id = spec.partition(":")
                else:
                    req_kind, req_id = None, spec
                if req_id not in by_id:
                    profile_name = manifest.get("profile")
                    raise SkillSessionError(
                        f"required resource '{spec}' is missing from profile '{profile_name}' "
                        f"(snapshot {snapshot})",
                        remedy=(
                            f"add '{spec}' to profile '{profile_name}' in .harness/flows.json and retry"
                        ),
                    )
                if req_kind is not None and by_id[req_id] != req_kind:
                    raise SkillSessionError(
                        f"required resource '{spec}' expects kind '{req_kind}', got '{by_id[req_id]}'",
                        remedy="fix the resource kind in .harness/flows.json or the role manifest",
                    )


def verify_brief(main: Path, brief: Mapping[str, object]) -> None:
    """Check a brief's snapshot without writing; a dry run refuses what a launch would refuse."""
    if "skill_profile" in brief:
        verify_snapshot(main.resolve(), brief["skill_profile"])


def verify_snapshot(main: Path, snapshot: object) -> list[str]:
    """Check the snapshot's skill names and SHA-256 against the main checkout; return the names."""
    skills = snapshot.get("skills") if isinstance(snapshot, dict) else None
    if not isinstance(skills, list) or not skills:
        raise SkillSessionError(
            "the brief skill_profile has no skills", remedy=PROPOSE_REMEDY
        )
    names: list[str] = []
    for entry in skills:
        name = entry.get("name") if isinstance(entry, dict) else None
        pinned = entry.get("sha256") if isinstance(entry, dict) else None
        if (
            not isinstance(name, str)
            or not NAME_PATTERN.fullmatch(name)
            or not isinstance(pinned, str)
            or not SHA256_PATTERN.fullmatch(pinned)
        ):
            raise SkillSessionError(
                f"the brief skill_profile has an invalid entry {entry!r}",
                remedy=PROPOSE_REMEDY,
            )
        try:
            actual = hashlib.sha256(
                (main / SKILLS_REL / name / "SKILL.md").read_bytes()
            ).hexdigest()
        except OSError:
            actual = None
        if actual != pinned:
            raise SkillSessionError(
                f"SKILL.md of skill '{name}' in the main checkout differs from the brief snapshot",
                remedy=PROPOSE_REMEDY,
            )
        names.append(name)
    return names


def apply(main: Path, worktree: Path, brief: Mapping[str, object]) -> Path | None:
    """Point the worktree's discovery links at a new session directory; return its `state.json`.

    Every check runs before the first write, and a failed write restores what the call changed. A
    repeated call for the same dispatch keeps the saved state. A brief without `skill_profile`
    changes nothing and returns None.
    """
    if "skill_profile" not in brief:
        return None
    main = main.resolve()
    worktree = worktree.resolve()
    dispatch_id = _dispatch_id(brief.get("dispatch_id"))
    names = verify_snapshot(main, brief["skill_profile"])
    session = main / SESSIONS_REL / dispatch_id
    state_path = session / STATE_NAME
    saved = _read_state(state_path)
    if saved is not None and saved.worktree != worktree:
        raise SkillSessionError(
            f"the skill session of {dispatch_id} belongs to worktree '{saved.worktree}'",
            remedy=f"cancel or recover {dispatch_id}, which restores its links",
        )
    active_links: list[str] = list(DISCOVERY_LINKS)
    for relative in OPTIONAL_DISCOVERY_LINKS:
        candidate = worktree / relative
        if (
            candidate.is_symlink()
            or candidate.exists()
            or _skip_worktree_flag(worktree, relative) is not None
        ):
            active_links.append(relative)
    flags: dict[str, bool | None] = {}
    for relative in active_links:
        _require_link_or_absent(worktree, relative)
        _require_no_other_session(main, worktree / relative, dispatch_id)
        flags[relative] = _skip_worktree_flag(worktree, relative)
        if (
            flags[relative] is None
            and _git(worktree, "check-ignore", "-q", "--", relative).returncode
        ):
            raise SkillSessionError(
                f"git neither tracks nor ignores '{relative}' in '{worktree}'; "
                "the link would show in git status",
                remedy=f"add /{relative} to the worktree .gitignore and send the dispatch again",
            )
    try:
        session.mkdir(parents=True, exist_ok=True)
        for name in names:
            _set_link(session / name, str(main / SKILLS_REL / name))
        if saved is None:
            _write_state(
                state_path,
                dispatch_id,
                worktree,
                {
                    relative: LinkState(
                        target=_link_target(worktree / relative),
                        tracked=flag is not None,
                        skip_worktree=bool(flag),
                    )
                    for relative, flag in flags.items()
                },
            )
        for relative, flag in flags.items():
            if flag is False:
                _git_checked(
                    worktree, "update-index", "--skip-worktree", "--", relative
                )
            _set_link(worktree / relative, str(session))
    except BaseException as exc:
        _roll_back(state_path, exc)
        raise
    return state_path


def _roll_back(state_path: Path, failure: BaseException) -> None:
    """Undo a failed `apply`: the saved links, or a session directory that has no state yet."""
    try:
        if state_path.is_file():
            restore(state_path)
        else:
            shutil.rmtree(state_path.parent, ignore_errors=True)
    except (OSError, SkillSessionError) as exc:
        raise SkillSessionError(
            f"switching the discovery links failed ({failure}) and so did their restore ({exc})",
            remedy=MANUAL_REMEDY.format(path=state_path.parent),
        ) from failure


def restore(state_path: Path) -> None:
    """Return the saved link targets and index flags, then remove the session directory."""
    saved = _read_state(state_path)
    if saved is None:
        return
    worktree, links = saved
    if worktree.is_dir():
        for relative in links:
            _require_link_or_absent(
                worktree,
                relative,
                remedy=f"move it aside, then run dispatch cancel or recovery again; the saved "
                f"state is '{state_path}'",
            )
        for relative, state in links.items():
            _set_link(worktree / relative, state.target)
            if state.tracked and not state.skip_worktree:
                _git_checked(
                    worktree, "update-index", "--no-skip-worktree", "--", relative
                )
    state_path.unlink()
    # rmtree unlinks the skill links of the session; it never follows them into .harness/skills.
    shutil.rmtree(state_path.parent)


def restore_dispatch(main: Path, dispatch_id: str) -> None:
    """Restore the links of one dispatch's session; a dispatch without saved state is left alone."""
    restore(main.resolve() / SESSIONS_REL / _dispatch_id(dispatch_id) / STATE_NAME)


def release(state: Path | str | None, label: str) -> bool:
    """Restore an adapter's session links; never raises, so the worker's outcome stays the adapter's.

    A failed restore is printed with its remedy to stderr and returns False.
    """
    if state is None:
        return True
    try:
        restore(Path(state))
    except (OSError, SkillSessionError) as exc:
        reason = (
            exc
            if isinstance(exc, SkillSessionError)
            else SkillSessionError(
                str(exc), remedy=MANUAL_REMEDY.format(path=Path(state).parent)
            )
        )
        print(
            f"{label}: skill session links not restored: {reason}",
            file=sys.stderr,
            flush=True,
        )
        return False
    return True


@contextlib.contextmanager
def exit_on_sigterm() -> Iterator[None]:
    """While active, SIGTERM ends the adapter through its `finally` blocks, which restore the links.

    The runtime stops a worker group with SIGTERM and only then with SIGKILL; Python's default
    SIGTERM action skips `finally`. A repeated SIGTERM is ignored while the links are restored.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, _exit_on_signal)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _exit_on_signal(signum: int, frame: FrameType | None) -> None:
    signal.signal(signum, signal.SIG_IGN)
    raise SystemExit(128 + signum)


def _dispatch_id(value: object) -> str:
    if not isinstance(value, str) or not DISPATCH_PATTERN.fullmatch(value):
        raise SkillSessionError(
            f"invalid dispatch id {value!r}",
            remedy="pass the dispatch id of an approved brief",
        )
    return value


def _git(checkout: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    argv = ["git", "-C", str(checkout), *arguments]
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


def _git_checked(checkout: Path, *arguments: str) -> str:
    result = _git(checkout, *arguments)
    if result.returncode:
        raise SkillSessionError(
            result.stderr.strip() or f"git {' '.join(arguments)} failed",
            remedy="check that the worktree is a Git checkout and send the dispatch again",
        )
    return result.stdout


def _skip_worktree_flag(worktree: Path, relative: str) -> bool | None:
    """The `skip-worktree` flag of a path by `git ls-files -v`; None when Git does not track it."""
    lines = _git_checked(worktree, "ls-files", "-v", "--", relative).splitlines()
    for line in lines:
        tag, _, path = line.partition(" ")
        if path == relative:
            return tag.upper() == "S"
    if lines:
        raise SkillSessionError(
            f"'{relative}' is a tracked directory in '{worktree}', not a link",
            remedy="keep the worktree discovery path as a single link and send the dispatch again",
        )
    return None


def _link_target(path: Path) -> str | None:
    """The link target without the `\\\\?\\` prefix Windows adds to an absolute target."""
    if not path.is_symlink():
        return None
    target = os.readlink(path)
    if target.startswith(_WINDOWS_UNC_PREFIX):
        return "\\\\" + target[len(_WINDOWS_UNC_PREFIX) :]
    return target.removeprefix(_WINDOWS_PREFIX)


def _require_link_or_absent(
    worktree: Path,
    relative: str,
    remedy: str = "replace it with a link or remove it, then send the dispatch again",
) -> None:
    path = worktree / relative
    if path.exists() and not path.is_symlink():
        raise SkillSessionError(f"'{path}' exists and is not a link", remedy=remedy)


def _require_no_other_session(main: Path, link: Path, dispatch_id: str) -> None:
    """Refuse a link another unrestored session already switched: its saved state comes first."""
    target = _link_target(link)
    if target is None or not os.path.isabs(target):
        return
    path = Path(target)
    if path.parent == main / SESSIONS_REL and path.name != dispatch_id:
        raise SkillSessionError(
            f"'{link}' still points at the skill session of {path.name}",
            remedy=f"cancel or recover {path.name}, which restores the links, "
            "then send the dispatch again",
        )


def _set_link(path: Path, target: str | None) -> None:
    """Point a link at `target` (None: remove the link)."""
    if _link_target(path) == target:
        return
    if path.is_symlink():
        try:
            path.unlink()
        except (IsADirectoryError, PermissionError):
            # A directory link on Windows is removed only by rmdir.
            os.rmdir(path)
    if target is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path, target_is_directory=True)


def _write_state(
    path: Path, dispatch_id: str, worktree: Path, links: Mapping[str, LinkState]
) -> None:
    data = {
        "schema": STATE_SCHEMA,
        "dispatch_id": dispatch_id,
        "worktree": str(worktree),
        "links": {relative: state._asdict() for relative, state in links.items()},
    }
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    partial.replace(path)


def _read_state(path: Path) -> SavedState | None:
    """The saved worktree and link states; None when no state was saved."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema"] != STATE_SCHEMA or data["dispatch_id"] != path.parent.name:
            raise ValueError("unsupported state")
        worktree = data["worktree"]
        if not isinstance(worktree, str) or not os.path.isabs(worktree):
            raise ValueError("invalid worktree")
        links: dict[str, LinkState] = {}
        for relative, entry in data["links"].items():
            state = LinkState(entry["target"], entry["tracked"], entry["skip_worktree"])
            if relative not in ALL_DISCOVERY_LINKS or not (
                (state.target is None or isinstance(state.target, str))
                and isinstance(state.tracked, bool)
                and isinstance(state.skip_worktree, bool)
            ):
                raise ValueError(f"invalid entry for {relative!r}")
            links[relative] = state
    except (OSError, ValueError, RecursionError, TypeError, KeyError, AttributeError):
        raise SkillSessionError(
            f"cannot read the saved link state '{path}'",
            remedy=MANUAL_REMEDY.format(path=path),
        ) from None
    return SavedState(Path(worktree), links)
