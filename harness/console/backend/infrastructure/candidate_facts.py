"""The cheap facts of a candidate project, read from its files alone: no process, no network and
no health check. `.git` tells a linked worktree (a file) from a main checkout (a directory);
`HEAD` and the refs give the branch and the short commit; `config` gives the origin remote,
reduced to `host/project` so a credential in its URL is never kept; `.harness/harness.lock` gives
the installed version and `.harness/project.json` the declared tracker type. Every read is
bounded in bytes; a fact that cannot be read is None or ""."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from ....health.project_tracker import parse_remote_url

# The most bytes one read takes: the small Git files, and the JSON files of the project.
GIT_FILE_BYTES = 64 * 1024
JSON_FILE_BYTES = 1024 * 1024
SHORT_COMMIT = 8

_ORIGIN = re.compile(r'^\[\s*remote\s+"origin"\s*\]$', re.IGNORECASE)
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


@dataclass(frozen=True)
class CandidateFiles:
    worktree: bool = False
    branch: str | None = None
    commit: str | None = None
    version: str = ""
    tracker: str = ""
    remote: str = ""


def _read(path: Path, limit: int) -> str | None:
    try:
        with path.open("rb") as handle:
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return None


def _git_dirs(project: Path) -> tuple[Path, Path, bool] | None:
    """The Git directory of the checkout, the common directory of its repository and whether the
    checkout is a linked worktree; None when `.git` is neither a directory nor a `gitdir:` file."""
    dot_git = project / ".git"
    if dot_git.is_dir():
        return dot_git, dot_git, False
    text = _read(dot_git, GIT_FILE_BYTES)
    if text is None or not text.startswith("gitdir:"):
        return None
    git_dir = project / text.removeprefix("gitdir:").strip()
    common = _read(git_dir / "commondir", GIT_FILE_BYTES)
    return git_dir, (git_dir / common.strip()) if common else git_dir, True


def _ref_commit(common: Path, ref: str) -> str | None:
    loose = _read(common / ref, GIT_FILE_BYTES)
    if loose is not None and _SHA.match(loose.strip()):
        return loose.strip()
    for line in (_read(common / "packed-refs", JSON_FILE_BYTES) or "").splitlines():
        sha, _, name = line.partition(" ")
        if name.strip() == ref and _SHA.match(sha):
            return sha
    return None


def _head(git_dir: Path, common: Path) -> tuple[str | None, str | None]:
    """The checked-out branch (None when detached) and the short commit of `HEAD`."""
    head = (_read(git_dir / "HEAD", GIT_FILE_BYTES) or "").strip()
    if head.startswith("ref:"):
        ref = head.removeprefix("ref:").strip()
        branch = (
            ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None
        )
        sha = _ref_commit(git_dir, ref) or _ref_commit(common, ref)
        return branch, sha[:SHORT_COMMIT] if sha else None
    return None, head[:SHORT_COMMIT] if _SHA.match(head) else None


def origin_remote(common: Path) -> str:
    """The origin URL of the repository config as `host/project`; "" without one or for a local
    path. Only the host and the project path are kept: a user, a token or a query is dropped."""
    inside = False
    for line in (_read(common / "config", GIT_FILE_BYTES) or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = bool(_ORIGIN.match(stripped))
            continue
        key, separator, value = stripped.partition("=")
        if inside and separator and key.strip().lower() == "url":
            found = parse_remote_url(value.strip().strip('"'))
            if found is None:
                return ""
            return f"{found.host}/{found.project}" if found.project else found.host
    return ""


def _json(path: Path) -> dict[str, object]:
    text = _read(path, JSON_FILE_BYTES)
    try:
        value = json.loads(text) if text is not None else None
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def candidate_files(project: Path) -> CandidateFiles:
    """The facts of the project at `project` that its files give."""
    lock = _json(project / ".harness" / "harness.lock")
    tracker = _json(project / ".harness" / "project.json").get("tracker")
    kind = tracker.get("type") if isinstance(tracker, dict) else None
    version = lock.get("package_version")
    facts = CandidateFiles(
        version=version if isinstance(version, str) else "",
        tracker=kind if isinstance(kind, str) else "",
    )
    dirs = _git_dirs(project)
    if dirs is None:
        return facts
    git_dir, common, worktree = dirs
    branch, commit = _head(git_dir, common)
    return CandidateFiles(
        worktree, branch, commit, facts.version, facts.tracker, origin_remote(common)
    )
