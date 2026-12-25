"""The «Открыть проект» facts of the one project a console server serves: its installation state
(the plan target and the blockers of every capability) and the candidate projects, each with the
command that starts the Web console there. The server never switches its project: another project
gets its own server. `OpenProjectFacts.to_payload` and `OpenProjectFacts.from_payload` are the
wire codec of an `open_project.snapshot` reply; reading it back is strict, so a reply off the
schema is a `ValueError`."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from .json_shape import json_list, json_object
from .project_target import CapabilityContents, ProjectTarget

# `harness console --web <path>`: the Web console of another project, started by its own server.
OPEN_ARGV = ("harness", "console", "--web")
Action = Literal["init", "adopt", "update"]
ACTIONS: tuple[Action, ...] = ("init", "adopt", "update")

_FIELDS = frozenset({"repo", "target", "error", "blockers", "candidates", "contents"})
_CONTENTS_FIELDS = frozenset({"files", "skills", "hooks"})
_TARGET_FIELDS = frozenset({"repo", "action", "capabilities", "conflicts", "found"})
_CANDIDATE_FIELDS = frozenset(
    {
        "path",
        "installed",
        "current",
        "command",
        "worktree",
        "branch",
        "commit",
        "version",
        "tracker",
        "remote",
    }
)


def open_command(path: str) -> str:
    """The command line that starts the Web console in the project at `path`."""
    argv = [*OPEN_ARGV, path]
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


@dataclass(frozen=True)
class Candidate:
    """A project the operator may open: its path, whether Harness is installed there and whether
    it is the project this server serves, with the cheap facts read from its files: whether it is
    a linked Git worktree (its `.git` is a file), the checked-out branch and short commit of
    `HEAD`, the installed version of `harness.lock`, the tracker type that `.harness/project.json`
    declares and the origin remote as `host/project`, never with its credentials. A fact that
    cannot be read is None or ""."""

    path: str
    installed: bool
    current: bool
    worktree: bool = False
    branch: str | None = None
    commit: str | None = None
    version: str = ""
    tracker: str = ""
    remote: str = ""

    @property
    def command(self) -> str:
        return open_command(self.path)


@dataclass(frozen=True)
class OpenProjectFacts:
    """What «Открыть проект» shows for the served project `repo`: `target` is None, with the
    reason in `error`, when the project cannot be installed into (not a Git project, a broken
    lock); `blockers` lists, per capability, the paths that stop its installation, and
    `contents` what each capability installs (absent when the package cannot resolve it)."""

    repo: str
    target: ProjectTarget | None
    error: str
    blockers: dict[str, tuple[str, ...]]
    candidates: tuple[Candidate, ...]
    contents: dict[str, CapabilityContents] = field(default_factory=dict)

    def to_payload(self) -> dict[str, object]:
        """The JSON object of an `open_project.snapshot` reply."""
        target = self.target
        return {
            "repo": self.repo,
            "target": None
            if target is None
            else {
                "repo": str(target.repo),
                "action": target.action,
                "capabilities": list(target.capabilities),
                "conflicts": list(target.conflicts),
                "found": list(target.found),
            },
            "error": self.error,
            "blockers": {name: list(paths) for name, paths in self.blockers.items()},
            "candidates": [
                {
                    "path": item.path,
                    "installed": item.installed,
                    "current": item.current,
                    "command": item.command,
                    "worktree": item.worktree,
                    "branch": item.branch,
                    "commit": item.commit,
                    "version": item.version,
                    "tracker": item.tracker,
                    "remote": item.remote,
                }
                for item in self.candidates
            ],
            "contents": {
                name: {"files": item.files, "skills": item.skills, "hooks": item.hooks}
                for name, item in self.contents.items()
            },
        }

    @classmethod
    def from_payload(cls, payload: object) -> OpenProjectFacts:
        """The facts of an `open_project.snapshot` reply; anything off the schema is a
        `ValueError`."""
        found = _object(payload, _FIELDS)
        repo, error = found["repo"], found["error"]
        if not isinstance(repo, str) or not isinstance(error, str):
            raise ValueError("open project repo or error")
        blockers = _object(found["blockers"])
        return cls(
            repo,
            None if found["target"] is None else _target(found["target"]),
            error,
            {name: _strings(paths) for name, paths in blockers.items()},
            tuple(_candidate(item) for item in _list(found["candidates"])),
            {
                name: _contents(item)
                for name, item in _object(found["contents"]).items()
            },
        )


def _object(value: object, fields: frozenset[str] | None = None) -> dict[str, object]:
    return json_object(value, "open project snapshot off the schema", fields)


def _list(value: object) -> list[object]:
    return json_list(value, "open project snapshot list")


def _strings(value: object) -> tuple[str, ...]:
    items = _list(value)
    if not all(isinstance(item, str) for item in items):
        raise ValueError("open project snapshot strings")
    return tuple(cast(list[str], items))


def _target(value: object) -> ProjectTarget:
    found = _object(value, _TARGET_FIELDS)
    repo, action = found["repo"], found["action"]
    if not isinstance(repo, str) or action not in ACTIONS:
        raise ValueError("open project target")
    return ProjectTarget(
        Path(repo),
        action,
        _strings(found["capabilities"]),
        _strings(found["conflicts"]),
        _strings(found["found"]),
    )


def _contents(value: object) -> CapabilityContents:
    found = _object(value, _CONTENTS_FIELDS)
    counts = [found["files"], found["skills"], found["hooks"]]
    if not all(type(item) is int and item >= 0 for item in counts):
        raise ValueError("open project capability contents")
    files, skills, hooks = cast(list[int], counts)
    return CapabilityContents(files, skills, hooks)


def _candidate(value: object) -> Candidate:
    found = _object(value, _CANDIDATE_FIELDS)
    path, installed, current = found["path"], found["installed"], found["current"]
    worktree, branch, commit = found["worktree"], found["branch"], found["commit"]
    version, tracker, remote = found["version"], found["tracker"], found["remote"]
    if not (
        isinstance(path, str)
        and isinstance(installed, bool)
        and isinstance(current, bool)
        and isinstance(found["command"], str)
        and isinstance(worktree, bool)
        and (branch is None or isinstance(branch, str))
        and (commit is None or isinstance(commit, str))
        and isinstance(version, str)
        and isinstance(tracker, str)
        and isinstance(remote, str)
    ):
        raise ValueError("open project candidate")
    return Candidate(
        path, installed, current, worktree, branch, commit, version, tracker, remote
    )
