"""`harness worktree-profile`: manual apply and reset of a resource profile in a worktree (#1165).

The profile comes from `profiles` of the main checkout's `.harness/flows.json`. Each selected
resource gets its own managed link in the worktree discovery roots: a skill in `.claude/skills`
(Claude Code) and `.agents/skills` (Codex), a rule in `.claude/rules`, an agent in
`.claude/agents`. Every root becomes a real directory, so an empty profile shows no resources
instead of the full set. Entries that harness did not create stay untouched; a name conflict stops
the command before the first write.

The managed links point into an immutable snapshot of the profile's resources
(`harness/resource_snapshots.py`, #1166), so a later change of a source never changes what the
worktree sees; the manifest records the snapshot id.

The switch runs under the lock and journal of `harness/adapters/worktree_profile_lock.py`; the
manifest in the worktree's own Git directory lists only the managed links and the original state of
each root, and `--reset` returns exactly that state. The command never runs by itself: neither
`git worktree add` nor any hook calls it.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from harness import resource_snapshots
from harness.adapters import worktree_profile_lock as profile_lock
from harness.json_types import JsonObject
from harness.skill_profiles import (
    SKILLS_LINK_TARGET,
    SkillProfileError,
    is_managed_discovery_target,
)
from harness.worktree_skills import STATE_NAME as SKILLS_STATE_NAME
from harness.worktree_skills import _git, _link_target, _linked_worktree

SKILL_ROOTS = (".claude/skills", ".agents/skills")
ROOTS = (*SKILL_ROOTS, ".claude/rules", ".claude/agents")
SESSIONS_REL = ".harness/.sandboxes/skill-sessions"


class WorktreeProfileError(SkillProfileError):
    """`harness worktree-profile` refused; `remedy` names the next step."""


def _apply_prepared(
    main: Path,
    target: Path,
    git_dir: Path,
    *,
    profile: str,
    snapshot: str,
    links: Mapping[str, str],
    flows_sha256: str,
    restored: tuple[str, ...] = (),
) -> JsonObject:
    """Apply an already-verified snapshot and link map inside `_switch` + `store_lock`."""
    extra: JsonObject = {"profile": profile, "snapshot": snapshot}
    if restored:
        extra["restored"] = list(restored)
    current = _manifest(git_dir)
    roots = current["roots"] if current else {root: _root_state(target, root) for root in ROOTS}
    old_links: dict[str, str] = dict(current["links"]) if current else {}
    _check_apply(main, target, old_links, links)
    wanted: JsonObject = {
        "profile": profile,
        "flows_sha256": flows_sha256,
        "snapshot": snapshot,
        "roots": roots,
        "links": dict(links),
    }
    if current == {**wanted, "schema": profile_lock.SCHEMA} and _settled(target, links):
        return _answer("unchanged", target, **extra, links=sorted(links))
    _transact(target, git_dir, "apply", current, wanted)
    return _answer("applied", target, **extra, links=sorted(links))


def apply_profile(repo: Path, worktree: Path, name: str) -> JsonObject:
    """Give the worktree the managed links of profile `name`; every check runs before a write.

    The links point into the profile's immutable snapshot. The worktree lock is taken before the
    store lock, and both stay held until the manifest names the snapshot, so a prune never removes
    it in between.
    """
    main, target = _linked_worktree(repo, worktree)
    with _switch(main, target) as git_dir, resource_snapshots.store_lock(main):
        prepared = resource_snapshots.prepare_profile(main, name)
        return _apply_prepared(
            main,
            target,
            git_dir,
            profile=name,
            snapshot=prepared.snapshot,
            links=prepared.links,
            flows_sha256=prepared.flows_sha256,
            restored=prepared.restored,
        )


def apply_pinned_profile(
    repo: Path,
    worktree: Path,
    *,
    profile: str,
    snapshot: str,
    links: Mapping[str, str],
    flows_sha256: str,
) -> JsonObject:
    """Apply a profile pinned in a flow contract without reading `.harness/flows.json` (#1168).

    Takes `_switch` -> `store_lock`, verifies the pinned snapshot fail-closed, resolves every
    snapshot-relative target inside `store / snapshot`, and atomically switches managed links.
    """
    main, target = _linked_worktree(repo, worktree)
    with _switch(main, target) as git_dir, resource_snapshots.store_lock(main) as store:
        problems = profile_lock.verify_snapshot(store, snapshot)
        if problems:
            raise WorktreeProfileError(
                f"the pinned resource snapshot {snapshot} for profile '{profile}' is not intact: "
                f"{problems[0]}",
                remedy="restore the pinned snapshot from backup; running flow stages never "
                "re-read .harness/flows.json",
            )
        root = (store / snapshot).resolve()
        resolved_links: dict[str, str] = {}
        for wt_rel, snap_rel in links.items():
            if not isinstance(snap_rel, str) or not snap_rel or os.path.isabs(snap_rel):
                raise WorktreeProfileError(
                    f"pinned link target '{snap_rel}' for '{wt_rel}' must be snapshot-relative",
                    remedy="restore the immutable flow_contract before continuing",
                )
            candidate = (root / snap_rel).resolve()
            if not candidate.is_relative_to(root):
                raise WorktreeProfileError(
                    f"pinned link target '{snap_rel}' for '{wt_rel}' escapes snapshot {snapshot}",
                    remedy="restore the immutable flow_contract before continuing",
                )
            resolved_links[wt_rel] = str(candidate)
        return _apply_prepared(
            main,
            target,
            git_dir,
            profile=profile,
            snapshot=snapshot,
            links=resolved_links,
            flows_sha256=flows_sha256,
        )


def reset_profile(repo: Path, worktree: Path) -> JsonObject:
    """Remove the managed links and return each root to its state from before the first apply."""
    main, target = _linked_worktree(repo, worktree)
    with _switch(main, target) as git_dir:
        current = _manifest(git_dir)
        if current is None:
            return _answer(
                "not_applied", target, reason="no resource profile is applied to this worktree"
            )
        _check_leave(target, current["links"], current["roots"])
        _transact(target, git_dir, "reset", current, None)
    return _answer("reset", target, profile=current["profile"], links=sorted(current["links"]))


def recover_profile(repo: Path, worktree: Path) -> JsonObject:
    """Finish an interrupted switch explicitly: the previous or the new profile, never a mix."""
    main, target = _linked_worktree(repo, worktree)
    with _switch(main, target, recover=False) as git_dir:
        journal = _journal(main, target, git_dir)
        if journal is None:
            return _answer("unchanged", target, reason="no interrupted profile switch")
        _recover(target, git_dir, journal)
        current = _manifest(git_dir)
    return _answer(
        "recovered",
        target,
        profile=current["profile"] if current else None,
        links=sorted(current["links"]) if current else [],
    )


def _answer(status: str, worktree: Path, **extra: object) -> JsonObject:
    return {"status": status, "worktree": str(worktree), **extra}


def _command(main: Path, worktree: Path) -> str:
    return f"harness worktree-profile {main} {worktree}"


@contextmanager
def _switch(main: Path, worktree: Path, *, recover: bool = True) -> Iterator[Path]:
    """Hold the switch lock; finish a journal a dead process on this host left behind first."""
    git_dir = profile_lock.git_dir(worktree)
    if git_dir is None:
        raise WorktreeProfileError(
            f"cannot find the Git directory of '{worktree}'",
            remedy="check that the path is a Git checkout and repeat the command",
        )
    if (git_dir / SKILLS_STATE_NAME).exists():
        raise WorktreeProfileError(
            f"harness worktree-skills applied the interactive profile to '{worktree}'",
            remedy=f"run harness worktree-skills {main} {worktree} --clear and repeat the command",
        )
    try:
        with profile_lock.hold(git_dir):
            if recover:
                journal = _journal(main, worktree, git_dir)
                if journal is not None:
                    owner = journal.get("owner")
                    host = owner.get("hostname") if isinstance(owner, dict) else None
                    if host != socket.gethostname():
                        raise WorktreeProfileError(
                            f"an interrupted profile switch of '{worktree}' belongs to host "
                            f"{host!r}, which may still run it",
                            remedy=f"make sure that switch stopped, then run "
                            f"{_command(main, worktree)} --recover",
                        )
                    _recover(worktree, git_dir, journal)
            yield git_dir
    except profile_lock.SwitchBusy:
        raise WorktreeProfileError(
            f"a profile switch of '{worktree}' is in progress",
            remedy="wait until it finishes and repeat the command",
        ) from None


def _journal(main: Path, worktree: Path, git_dir: Path) -> dict[str, object] | None:
    path = git_dir / profile_lock.JOURNAL_NAME
    try:
        journal = profile_lock.read(path)
    except profile_lock.StateError as exc:
        raise WorktreeProfileError(
            str(exc),
            remedy=f"inspect the managed links listed in '{git_dir / profile_lock.MANIFEST_NAME}', "
            f"restore the discovery roots of '{worktree}' by hand, then delete '{path}'",
        ) from None
    return journal


def _manifest(git_dir: Path) -> JsonObject | None:
    path = git_dir / profile_lock.MANIFEST_NAME
    try:
        data = profile_lock.read(path)
    except profile_lock.StateError as exc:
        raise WorktreeProfileError(
            str(exc), remedy=f"restore '{path}' or remove the managed links by hand and delete it"
        ) from None
    if data is not None and not (
        isinstance(data.get("profile"), str)
        and isinstance(data.get("links"), dict)
        and isinstance(data.get("roots"), dict)
    ):
        raise WorktreeProfileError(
            f"'{path}' is not a worktree profile manifest",
            remedy=f"restore '{path}' or remove the managed links by hand and delete it",
        )
    return data


def _root_state(worktree: Path, root: str) -> dict[str, str | None]:
    path = worktree / root
    if path.is_symlink():
        return {"kind": "link", "target": _link_target(path)}
    if path.is_dir():
        return {"kind": "directory", "target": None}
    if path.exists():
        raise _conflict(path, "is a file, not a discovery directory")
    return {"kind": "absent", "target": None}


def _conflict(path: Path, problem: str) -> WorktreeProfileError:
    return WorktreeProfileError(
        f"'{path}' {problem}",
        remedy="move the entry aside, then repeat the command; harness never changes "
        "entries it did not create",
    )


def _check_apply(
    main: Path, worktree: Path, old_links: Mapping[str, str], links: Mapping[str, str]
) -> None:
    """Refuse before any write: a foreign root, a taken link name or a link Git would show."""
    for root in ROOTS:
        path = worktree / root
        tracked = _git(worktree, "ls-files", "--", root).stdout.splitlines()
        if root in tracked:
            raise WorktreeProfileError(
                f"git tracks '{root}' in '{worktree}' as a single entry",
                remedy=f"stop tracking '{root}', add /{root} to .gitignore and repeat the command",
            )
        _root_state(worktree, root)
        link = _link_target(path)
        if link is None:
            continue
        if os.path.isabs(link) and Path(link).parent == main / SESSIONS_REL:
            raise WorktreeProfileError(
                f"'{path}' points at the skill session of {Path(link).name}",
                remedy=f"cancel or recover {Path(link).name}, then repeat the command",
            )
        if not (is_managed_discovery_target(link) or link == str(main / ".harness/skills")):
            raise _conflict(path, f"is a link to '{link}' that harness did not create")
    for relative, source in old_links.items():
        if _occupied(worktree / relative) and _link_target(worktree / relative) != source:
            raise _conflict(worktree / relative, "replaced a managed link")
    for relative in links:
        path = worktree / relative
        root_is_directory = not (worktree / str(PurePosixPath(relative).parent)).is_symlink()
        if root_is_directory and _occupied(path) and relative not in old_links:
            raise _conflict(path, "takes the name of a managed link")
        if not _ignored(worktree, relative):
            raise WorktreeProfileError(
                f"git does not ignore '{relative}' in '{worktree}'; the link would show in "
                "git status",
                remedy=f"add /{relative} to the worktree .gitignore and repeat the command",
            )


def _check_leave(worktree: Path, links: Mapping[str, str], roots: Mapping[str, object]) -> None:
    """Refuse a reset that would remove a user entry or replace a root that holds one."""
    for relative, source in links.items():
        if _occupied(worktree / relative) and _link_target(worktree / relative) != source:
            raise _conflict(worktree / relative, "replaced a managed link")
    for root, original in roots.items():
        path = worktree / root
        if not isinstance(original, dict) or original.get("kind") != "link" or path.is_symlink():
            continue
        foreign = [
            entry.name
            for entry in (path.iterdir() if path.is_dir() else [])
            if f"{root}/{entry.name}" not in links
        ]
        if foreign:
            raise _conflict(
                path,
                f"holds entries harness did not create ({', '.join(sorted(foreign))}); the "
                "original link cannot return",
            )


def _ignored(worktree: Path, relative: str) -> bool:
    """Whether Git ignores a future link; an ignored root covers it even while the root is a link.

    Git refuses a path beyond a symbolic link, so a link under a root that is still a link is
    checked through its root only.
    """
    root = str(PurePosixPath(relative).parent)
    if not _git(worktree, "check-ignore", "-q", "--", root).returncode:
        return True
    if (worktree / root).is_symlink():
        return False
    return not _git(worktree, "check-ignore", "-q", "--", relative).returncode


def _occupied(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def _settled(worktree: Path, links: Mapping[str, str]) -> bool:
    return all(
        not (worktree / root).is_symlink() and (worktree / root).is_dir() for root in ROOTS
    ) and all(_link_target(worktree / relative) == source for relative, source in links.items())


def _transact(
    worktree: Path,
    git_dir: Path,
    operation: str,
    current: JsonObject | None,
    wanted: JsonObject | None,
) -> None:
    """Journal, change the disk, commit with the manifest; a failure rolls back to `current`."""
    journal: dict[str, object] = {
        "operation": operation,
        "owner": {
            "hostname": socket.gethostname(),
            "pid": os.getpid(),
            "started_at": datetime.now(timezone.utc).isoformat(),
        },
        "from": current,
        "to": wanted,
    }
    profile_lock.write(git_dir / profile_lock.JOURNAL_NAME, journal)
    try:
        if wanted is None:
            assert current is not None
            _leave(worktree, current["links"], current["roots"])
            (git_dir / profile_lock.MANIFEST_NAME).unlink()
        else:
            _enter(worktree, wanted["links"], current["links"] if current else {})
            profile_lock.write(git_dir / profile_lock.MANIFEST_NAME, wanted)
    except BaseException as failure:
        try:
            _recover(worktree, git_dir, journal)
        except (OSError, WorktreeProfileError) as exc:
            raise WorktreeProfileError(
                f"the profile switch failed ({failure}) and so did its rollback ({exc})",
                remedy=f"fix the cause, then run harness worktree-profile <repo> {worktree} "
                "--recover",
            ) from failure
        raise
    (git_dir / profile_lock.JOURNAL_NAME).unlink()


def _recover(worktree: Path, git_dir: Path, journal: Mapping[str, object]) -> None:
    """Keep a committed switch or roll the disk back to the journal's `from` profile."""
    before, after = journal.get("from"), journal.get("to")
    current = _manifest(git_dir)
    if isinstance(after, dict):
        committed = current == {**after, "schema": profile_lock.SCHEMA}
    else:
        committed = current is None
    if not committed:
        known: dict[str, set[str]] = {}
        for state in (before, after):
            if isinstance(state, dict):
                for relative, source in state["links"].items():
                    known.setdefault(relative, set()).add(source)
        for relative, sources in known.items():
            path = worktree / relative
            if _occupied(path) and _link_target(path) not in sources:
                raise _conflict(path, "replaced a managed link")
        for relative in known:
            if (worktree / relative).is_symlink():
                _unlink(worktree / relative)
        if isinstance(before, dict):
            _enter(worktree, before["links"], {})
            profile_lock.write(git_dir / profile_lock.MANIFEST_NAME, before)
        else:
            assert isinstance(after, dict)
            _check_leave(worktree, {}, after["roots"])
            _leave(worktree, {}, after["roots"])
            (git_dir / profile_lock.MANIFEST_NAME).unlink(missing_ok=True)
    (git_dir / profile_lock.JOURNAL_NAME).unlink()


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except (IsADirectoryError, PermissionError):
        # A directory link on Windows is removed only by rmdir.
        os.rmdir(path)


def _enter(worktree: Path, links: Mapping[str, str], stale: Mapping[str, str]) -> None:
    """Make every root a directory, drop stale managed links and create the missing ones."""
    for relative in stale:
        if relative not in links and (worktree / relative).is_symlink():
            _unlink(worktree / relative)
    for root in ROOTS:
        path = worktree / root
        if path.is_symlink():
            _unlink(path)
        path.mkdir(parents=True, exist_ok=True)
    for relative, source in links.items():
        path = worktree / relative
        if _link_target(path) == source:
            continue
        if path.is_symlink():
            _unlink(path)
        os.symlink(source, path, target_is_directory=Path(source).is_dir())


def _leave(worktree: Path, links: Mapping[str, str], roots: Mapping[str, object]) -> None:
    """Remove managed links and give each root its original state: link, directory or absent."""
    for relative in links:
        if (worktree / relative).is_symlink():
            _unlink(worktree / relative)
    for root, original in roots.items():
        path = worktree / root
        kind = original.get("kind") if isinstance(original, dict) else None
        if kind == "link" and isinstance(original, dict) and not _occupied(path):
            os.symlink(str(original["target"] or SKILLS_LINK_TARGET), path, target_is_directory=True)
            continue
        if path.is_symlink() or not path.is_dir() or kind == "directory":
            continue
        if any(path.iterdir()):
            continue  # an absent root that now holds user entries stays a directory
        path.rmdir()
        if kind == "link" and isinstance(original, dict):
            os.symlink(str(original["target"] or SKILLS_LINK_TARGET), path, target_is_directory=True)
