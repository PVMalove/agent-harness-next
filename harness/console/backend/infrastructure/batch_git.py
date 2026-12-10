"""The ledger records and the local Git reads behind `batch.commits` and `context_package.map`.

Records are read without the ledger lock, as the worker steps do: in the runtime-store epoch
(ADR 0020) from the store, otherwise from the selected file generation. Git runs without the
network and without optional locks, each call bounded by `GIT_TIMEOUT_SECONDS`, only in the
project or in a worktree Git lists for it. The commit checks read as files, never through Git,
`.harness/project.json` and the qa-gate pass journal of the project (the main checkout, as for the
ledger) and the qa-gate marker of the batch worktree. Nothing is written."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.ledger.lifecycle import LifecycleLedger, store_is_authority
from harness.orchestration.runtime_client import (
    RuntimeClient,
    RuntimeClientError,
    read_state,
)

from ...kernel.batch_commits import (
    COMMIT_LIMIT,
    LOG_FORMAT,
    Logged,
    ReportedCommits,
    TreePass,
    attribute_roles,
    commit_checks,
    dispatch_rows,
    marker_head,
    parse_log,
    publication,
    qa_gate_passes,
    reported_commits,
    reported_tests,
    uncommitted_files,
)
from ...kernel.context_map import map_payload
from ...kernel.repo_map import RepoMapView, cached_map
from ..domain.worker_steps import valid_dispatch_id

STORE_READ_SECONDS = 2
GIT_TIMEOUT_SECONDS = 5.0
REMOTE = "origin"
_SHA = re.compile(r"[0-9a-f]{7,64}")
# Written by the hook `qa-gate-state.py` (record, mark): one generation rotated to `.1`.
QA_PASS_JOURNAL = ".harness/.sandboxes/logs/qa-gate-passes.jsonl"
QA_GATE_MARKER = ".claude/.qa-gate/passed"
# The most bytes read of one journal generation, of the marker and of the project config.
READ_LIMIT = 256 * 1024

type Records = dict[str, Mapping[str, object]]
type GitRun = Callable[[Path, Sequence[str]], tuple[int, str] | None]


class LedgerUnavailable(RuntimeError):
    """The runtime store did not answer the read."""


def read_records(repo: Path, paths: Sequence[str]) -> Records:
    """The ledger records at `paths` (`<collection>/<id>.json`) that exist and are objects."""
    state = repo / STATE_REL
    if store_is_authority(state):
        try:
            raw = read_state(
                RuntimeClient(repo),
                {"collections": [], "paths": list(paths)},
                operation_id=f"console.batch-git-{uuid.uuid4().hex}",
                timeout_seconds=STORE_READ_SECONDS,
            ).records
        except RuntimeClientError as exc:
            raise LedgerUnavailable(f"{exc.code}: {exc.message}") from None
        return {
            path: record
            for path, record in raw.items()
            if path in paths and isinstance(record, dict)
        }
    root = LifecycleLedger(state).records_root_lenient()
    if root is None:
        return {}
    found: Records = {}
    for path in paths:
        record = LifecycleLedger.read_record_lenient(root / path)
        if record is not None:
            found[path] = record
    return found


def run_git(cwd: Path, argv: Sequence[str]) -> tuple[int, str] | None:
    """The exit code and standard output of a read-only Git call; None when Git cannot run."""
    try:
        found = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.quotePath=false", "-C", str(cwd), *argv],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return found.returncode, found.stdout


def _text(record: Mapping[str, object], key: str) -> str | None:
    value = record.get(key)
    return value if isinstance(value, str) and value else None


def _batch(repo: Path, batch_id: str) -> Mapping[str, object] | None:
    if not valid_dispatch_id(batch_id):
        return None
    path = f"batches/{batch_id}.json"
    batch = read_records(repo, [path]).get(path)
    if batch is None or batch.get("batch_id") != batch_id:
        return None
    return batch


def _entries(batch: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw = batch.get("dispatches")
    return [
        entry
        for entry in (raw if isinstance(raw, list) else [])
        if isinstance(entry, dict) and valid_dispatch_id(str(entry.get("dispatch_id", "")))
    ]


def _by_dispatch(records: Records, kind: str, ids: Sequence[str]) -> Records:
    return {name: records[f"{kind}/{name}.json"] for name in ids if f"{kind}/{name}.json" in records}


def _worktrees(repo: Path, run: GitRun) -> set[Path]:
    found = run(repo, ["worktree", "list", "--porcelain"])
    if found is None or found[0] != 0:
        return set()
    return {
        Path(line.removeprefix("worktree ")).resolve()
        for line in found[1].splitlines()
        if line.startswith("worktree ")
    }


def _read(path: Path) -> str:
    """At most `READ_LIMIT` bytes of a local file; empty when it cannot be read."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.read(READ_LIMIT)
    except OSError:
        return ""


def _branch_pattern(repo: Path) -> str | None:
    try:
        config = json.loads(_read(repo / ".harness" / "project.json"))
    except ValueError:
        return None
    pattern = config.get("branch_pattern") if isinstance(config, dict) else None
    return pattern if isinstance(pattern, str) and pattern else None


def _tests_passes(repo: Path, worktree: Path | None, logged: Logged) -> list[TreePass]:
    """The recorded qa-gate passes, newest first: the journal, then the worktree marker."""
    journal = repo / QA_PASS_JOURNAL
    rotated = journal.with_name(journal.name + ".1")
    passes = qa_gate_passes(_read(rotated) + "\n" + _read(journal))
    head = marker_head(_read(worktree / QA_GATE_MARKER)) if worktree is not None else None
    if head is not None and head in logged:
        passes.append((logged[head][0], "qa-gate marker"))
    return passes


def _head(cwd: Path, ref: str, run: GitRun) -> str | None:
    found = run(cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    value = found[1].strip() if found is not None and found[0] == 0 else ""
    return value if _SHA.fullmatch(value) else None


def _log_head(
    repo: Path,
    recorded: str | None,
    branch: str,
    published_sha: object,
    reported: Sequence[ReportedCommits],
    run: GitRun,
) -> tuple[Path, str | None, str | None]:
    """Where the log of a batch is read, its head commit and the kind of the place: the
    registered worktree, else the local branch, else the newest head a report recorded (a
    merged batch whose worktree and branch are gone). A worktree whose directory is gone is
    not looked up: Git could not read its HEAD."""
    candidates: list[tuple[Path, str, str]] = []
    if recorded and Path(recorded).is_dir() and Path(recorded).resolve() in _worktrees(repo, run):
        candidates.append((Path(recorded), "HEAD", "worktree"))
    if branch and not branch.startswith("-"):
        candidates.append((repo, f"refs/heads/{branch}", "branch"))
    last = published_sha or next((head for _, _, head, _ in reversed(reported) if head), None)
    if isinstance(last, str) and _SHA.fullmatch(last):
        candidates.append((repo, last, "reported_head"))
    for place, ref, kind in candidates:
        if (head := _head(place, ref, run)) is not None:
            return place, head, kind
    return repo, None, None


def read_batch_commits(
    repo: Path, batch_id: str, run: GitRun = run_git
) -> dict[str, object] | None:
    """The `batch.commits` facts of `batch_id`; None for an unknown batch."""
    batch = _batch(repo, batch_id)
    if batch is None:
        return None
    entries = _entries(batch)
    ids = [str(entry["dispatch_id"]) for entry in entries]
    records = read_records(
        repo, [f"{kind}/{name}.json" for name in ids for kind in ("dispatches", "reports")]
    )
    dispatches = _by_dispatch(records, "dispatches", ids)
    reports = _by_dispatch(records, "reports", ids)
    branch = _text(batch, "branch") or ""
    base = _text(batch, "integration_base_commit") or _text(batch, "base_commit")
    recorded = _text(batch, "worktree")
    reported = reported_commits(entries, dispatches, reports)
    remote_tip = (
        _head(repo, f"refs/remotes/{REMOTE}/{branch}", run)
        if branch and not branch.startswith("-")
        else None
    )
    published = publication(entries, dispatches, reports, remote_tip)
    cwd, head, source = _log_head(
        repo, recorded, branch, published["published_sha"], reported, run
    )
    error: str | None = None
    commits: list[dict[str, object]] = []
    logged: Logged = {}
    if head is not None and base is not None and _SHA.fullmatch(base):
        found = run(
            cwd,
            [
                "log",
                "--no-renames",
                "--raw",
                "--numstat",
                f"--format={LOG_FORMAT}",
                f"--max-count={COMMIT_LIMIT + 1}",
                f"{base}..{head}",
                "--",
            ],
        )
        if found is None or found[0] != 0:
            error = "git log failed"
        else:
            commits, logged = parse_log(found[1])
    elif head is not None:
        error = "the batch records no integration base"
    truncated = len(commits) > COMMIT_LIMIT
    commits = commits[:COMMIT_LIMIT]
    authored = attribute_roles([str(commit["sha"]) for commit in reversed(commits)], reported)
    checks = commit_checks(
        commits,
        logged,
        branch or None,
        _branch_pattern(repo),
        reported_tests(entries, dispatches, reports),
        _tests_passes(repo, cwd if source == "worktree" else None, logged),
    )
    for commit in commits:
        role, dispatch_id, role_source = authored.get(str(commit["sha"]), (None, None, None))
        commit.update(
            role=role,
            dispatch_id=dispatch_id,
            role_source=role_source,
            head=commit["sha"] == head,
            checks=checks[str(commit["sha"])],
        )
    uncommitted: list[dict[str, object]] | None = None
    if source == "worktree":
        status = run(cwd, ["status", "--porcelain=v1", "-z", "--untracked-files=all"])
        numstat = run(cwd, ["diff", "HEAD", "--numstat", "--no-renames", "-z"])
        if status is not None and status[0] == 0:
            uncommitted = uncommitted_files(
                status[1], numstat[1] if numstat is not None and numstat[0] == 0 else ""
            )
    return {
        "batch_id": batch_id,
        "ticket": _text(batch, "ticket"),
        "branch": branch or None,
        "integration_ref": _text(batch, "integration_ref"),
        "base": base,
        "worktree": recorded,
        "source": source,
        "head": head,
        "error": error,
        "commits": commits,
        "commits_truncated": truncated,
        "uncommitted": uncommitted,
        "publication": published,
        "dispatches": dispatch_rows(entries, dispatches, authored),
    }


def read_context_map(
    repo: Path,
    batch_id: str,
    dispatch_id: str,
    general_map: Callable[[Path, str], RepoMapView | None] = cached_map,
) -> dict[str, object] | None:
    """The `context_package.map` facts: the package of `dispatch_id`, or the newest package of
    the batch for an empty id, compared with the general map `general_map` finds in the Repo Map
    cache for its candidate commit; None when the batch, the dispatch or its package is unknown."""
    batch = _batch(repo, batch_id)
    if batch is None:
        return None
    dispatch: Mapping[str, object] | None = None
    if dispatch_id:
        if dispatch_id not in {str(entry["dispatch_id"]) for entry in _entries(batch)}:
            return None
        path = f"dispatches/{dispatch_id}.json"
        dispatch = read_records(repo, [path]).get(path)
        package_id = _text(dispatch, "context_package_id") if dispatch is not None else None
    else:
        raw = batch.get("context_packages")
        packages = [item for item in (raw if isinstance(raw, list) else []) if isinstance(item, dict)]
        package_id = _text(packages[-1], "context_package_id") if packages else None
    if package_id is None or not valid_dispatch_id(package_id):
        return None
    path = f"context-packages/{package_id}.json"
    package = read_records(repo, [path]).get(path)
    if package is None:
        return None
    candidate = _text(package, "candidate_commit")
    general = (
        general_map(repo, candidate)
        if candidate is not None and _SHA.fullmatch(candidate)
        else None
    )
    return map_payload(batch, package, dispatch, general)


class RangeCache:
    """The commits of `base..head` ranges, newest first, keyed by (place, base, head): a range
    between two commits never changes, so an entry stays valid while it is kept. At most `size`
    ranges are kept, the least recently used dropped first; safe to share between threads."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._ranges: OrderedDict[tuple[str, str, str], tuple[str, ...]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str, str]) -> tuple[str, ...] | None:
        with self._lock:
            found = self._ranges.get(key)
            if found is not None:
                self._ranges.move_to_end(key)
            return found

    def put(self, key: tuple[str, str, str], shas: tuple[str, ...]) -> None:
        with self._lock:
            self._ranges[key] = shas
            self._ranges.move_to_end(key)
            while len(self._ranges) > self._size:
                self._ranges.popitem(last=False)


def read_dispatch_commits(
    repo: Path, batch_id: str, run: GitRun, cache: RangeCache
) -> dict[str, int] | None:
    """dispatch_id -> the commits it authored on the batch branch, as `batch.commits` counts
    them, for the roster of «Ход работы»; None for an unknown batch. Only the head is resolved
    and the commit list is read once per (place, base, head): no files, status or remote."""
    batch = _batch(repo, batch_id)
    if batch is None:
        return None
    entries = _entries(batch)
    ids = [str(entry["dispatch_id"]) for entry in entries]
    records = read_records(
        repo, [f"{kind}/{name}.json" for name in ids for kind in ("dispatches", "reports")]
    )
    dispatches = _by_dispatch(records, "dispatches", ids)
    reports = _by_dispatch(records, "reports", ids)
    base = _text(batch, "integration_base_commit") or _text(batch, "base_commit")
    reported = reported_commits(entries, dispatches, reports)
    cwd, head, _ = _log_head(
        repo,
        _text(batch, "worktree"),
        _text(batch, "branch") or "",
        publication(entries, dispatches, reports, None)["published_sha"],
        reported,
        run,
    )
    shas: tuple[str, ...] = ()
    if head is not None and base is not None and _SHA.fullmatch(base):
        key = (str(cwd), base, head)
        cached = cache.get(key)
        if cached is None:
            found = run(cwd, ["rev-list", f"--max-count={COMMIT_LIMIT + 1}", f"{base}..{head}", "--"])
            if found is not None and found[0] == 0:
                cached = tuple(found[1].split())
                cache.put(key, cached)
        shas = cached or ()
    authored = attribute_roles(list(reversed(shas[:COMMIT_LIMIT])), reported)
    return {
        str(row["dispatch_id"]): cast(int, row["commits"])
        for row in dispatch_rows(entries, dispatches, authored)
    }
