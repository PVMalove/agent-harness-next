"""«Коммиты» of «Ход работы»: the commits of a batch branch over its integration base with the
role that authored each one, the files of every commit and of the worktree, and the publication
state, built from Git output and the batch's ledger records. Pure: the Git reads and the ledger
reads are the caller's (`backend/infrastructure/batch_git.py`).

Git records no role, so the role of a commit comes from the completion reports of the batch's
work dispatches, in batch order: a commit a report lists in `commit_map` belongs to that report
(`commit_map`); otherwise every still unattributed commit up to and including the head a report
names in `commit_sha` belongs to that report (`report_head`). Commits after the last reported
head keep no role. A publish dispatch pushes the accepted candidate and never authors a commit.

The branch is `pushed` once a publish dispatch of the batch reported a completed push of its
candidate (`dispatch publish`), else `local`; the local remote-tracking ref is shown beside it
as of the last fetch, never fetched.

Every commit carries three delivery checks, each `passed`, `failed` or `unknown`:
- `tests_before_commit`: the tests passed for the commit's tree. A pass is a completed report of
  a batch dispatch whose `checks_run` all pass at its `commit_sha`, a qa-gate pass the hook
  `qa-gate-state.py` journaled for the tree, or the qa-gate marker of the worktree for a clean
  HEAD; a report whose checks did not all pass is a failure. Any pass of the tree outweighs a
  failure, and a tree without either is `unknown`, never `passed`.
- `no_attribution`: the commit message has no assistant attribution, by the pattern the hook
  `block-public-attribution.sh` and the CI check share (`harness.public_metadata`).
- `branch_pattern`: the batch branch matches `branch_pattern` of `.harness/project.json` as a
  whole; `unknown` without a branch or a valid pattern."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence

from harness.orchestration.core.check_results import parse_check_result
from harness.orchestration.core.constants import ReportCheckResult
from harness.public_metadata import ASSISTANT_ATTRIBUTION

# The most commits and files of one commit or of the worktree a reply lists.
COMMIT_LIMIT = 200
FILE_LIMIT = 200
_NUMSTAT = re.compile(r"^(\d+|-)\t(\d+|-)\t(.*)$")
_HEX = re.compile(r"[0-9a-f]{7,64}")
RECORD = "\x1e"
FIELD = "\x1f"
END = "\x1d"
# `git log` format of one commit header: separator, sha, tree, author date, subject and the whole
# message, closed by END before the --raw and --numstat lines.
LOG_FORMAT = f"{RECORD}%H{FIELD}%T{FIELD}%aI{FIELD}%s{FIELD}%B{END}"
# The `git hash-object` of an empty diff: the qa-gate marker of a clean checkout ends with it.
EMPTY_DIFF = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
CHECK_IDS = ("tests_before_commit", "no_attribution", "branch_pattern")

# (dispatch_id, role, reported head sha, shas of its commit_map)
type ReportedCommits = tuple[str, str, str, tuple[str, ...]]
# sha -> (tree, message) of every logged commit
type Logged = dict[str, tuple[str, str]]
# (reported commit sha or its prefix, dispatch_id, every check passed)
type ReportedTests = tuple[str, str, bool]
# (tree, evidence) of a recorded tests pass
type TreePass = tuple[str, str]


def _count(value: str) -> int | None:
    return None if value == "-" else int(value)


def parse_log(text: str) -> tuple[list[dict[str, object]], Logged]:
    """The commits of `git log --no-renames --raw --numstat --format=LOG_FORMAT`, newest first,
    each with its files: status letter (A, M, D, T), path, added and deleted lines (None for a
    binary file); beside them the tree and the message of every commit, which the reply omits."""
    commits: list[dict[str, object]] = []
    logged: Logged = {}
    for chunk in text.split(RECORD)[1:]:
        header, _, body = chunk.partition(END)
        sha, tree, authored_at, subject, message = (header.split(FIELD, 4) + [""] * 4)[
            :5
        ]
        logged[sha] = (tree, message)
        statuses: dict[str, str] = {}
        counts: dict[str, tuple[int | None, int | None]] = {}
        for line in body.splitlines():
            if line.startswith(":"):
                meta, _, path = line.partition("\t")
                statuses[path] = meta.split()[-1][:1]
            elif found := _NUMSTAT.match(line):
                counts[found.group(3)] = (
                    _count(found.group(1)),
                    _count(found.group(2)),
                )
        files = [
            {
                "status": status,
                "path": path,
                "added": counts.get(path, (None, None))[0],
                "deleted": counts.get(path, (None, None))[1],
            }
            for path, status in sorted(statuses.items())
        ]
        commits.append(
            {
                "sha": sha,
                "subject": subject,
                "authored_at": authored_at,
                "files": files[:FILE_LIMIT],
                "files_total": len(files),
            }
        )
    return commits, logged


def parse_status(text: str) -> list[tuple[str, str]]:
    """(status, path) of `git status --porcelain=v1 -z --untracked-files=all`: `?` untracked,
    `D` deleted, `A` added to the index, otherwise `M`; a rename keeps its new path."""
    found: list[tuple[str, str]] = []
    entries = iter(text.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            next(entries, None)  # the source path of a rename or copy
        if code == "??":
            status = "?"
        elif "D" in code:
            status = "D"
        elif "A" in code:
            status = "A"
        else:
            status = "M"
        found.append((status, path))
    return sorted(found, key=lambda item: item[1])


def parse_numstat_z(text: str) -> dict[str, tuple[int | None, int | None]]:
    """Added and deleted lines per path of `git diff --numstat --no-renames -z`."""
    counts: dict[str, tuple[int | None, int | None]] = {}
    for entry in text.split("\0"):
        parts = entry.split("\t", 2)
        if len(parts) == 3:
            counts[parts[2]] = (_count(parts[0]), _count(parts[1]))
    return counts


def uncommitted_files(status: str, numstat: str) -> list[dict[str, object]]:
    """The worktree files that differ from HEAD with their +/- lines (None when unknown)."""
    counts = parse_numstat_z(numstat)
    rows: list[dict[str, object]] = [
        {
            "status": code,
            "path": path,
            "added": counts.get(path, (None, None))[0],
            "deleted": counts.get(path, (None, None))[1],
        }
        for code, path in parse_status(status)
    ]
    return rows[:FILE_LIMIT]


def attribute_roles(
    commits: Sequence[str], reports: Sequence[ReportedCommits]
) -> dict[str, tuple[str, str, str]]:
    """sha -> (role, dispatch_id, source) by the rule of the module docstring; `commits` is
    oldest first and `reports` in batch order."""
    order = {sha: index for index, sha in enumerate(commits)}
    found: dict[str, tuple[str, str, str]] = {}
    for dispatch_id, role, _, mapped in reports:
        for sha in mapped:
            if sha in order:
                found.setdefault(sha, (role, dispatch_id, "commit_map"))
    for dispatch_id, role, head, _ in reports:
        if head not in order:
            continue
        for sha in commits[: order[head] + 1]:
            found.setdefault(sha, (role, dispatch_id, "report_head"))
    return found


def _text(record: Mapping[str, object] | None, key: str) -> str | None:
    value = record.get(key) if record is not None else None
    return value if isinstance(value, str) and value else None


def reported_commits(
    entries: Sequence[Mapping[str, object]],
    dispatches: Mapping[str, Mapping[str, object]],
    reports: Mapping[str, Mapping[str, object]],
) -> list[ReportedCommits]:
    """The reports of the batch's work dispatches (`entries` in batch order) that name commits."""
    found: list[ReportedCommits] = []
    for entry in entries:
        dispatch_id = _text(entry, "dispatch_id")
        report = reports.get(dispatch_id or "")
        if dispatch_id is None or report is None:
            continue
        if _text(dispatches.get(dispatch_id), "purpose") == "publish":
            continue
        role = _text(report, "role") or _text(entry, "role") or ""
        raw_map = report.get("commit_map")
        mapped = tuple(
            sha
            for item in (raw_map if isinstance(raw_map, list) else [])
            if isinstance(item, dict) and (sha := _text(item, "commit_sha"))
        )
        found.append((dispatch_id, role, _text(report, "commit_sha") or "", mapped))
    return found


def publication(
    entries: Sequence[Mapping[str, object]],
    dispatches: Mapping[str, Mapping[str, object]],
    reports: Mapping[str, Mapping[str, object]],
    remote_tip: str | None,
) -> dict[str, object]:
    """`pushed` with the newest completed publish report, else `local`."""
    for entry in reversed(entries):
        dispatch_id = _text(entry, "dispatch_id") or ""
        report = reports.get(dispatch_id)
        if (
            _text(dispatches.get(dispatch_id), "purpose") == "publish"
            and report is not None
            and _text(report, "outcome") == "completed"
            and _text(report, "commit_sha")
        ):
            return {
                "state": "pushed",
                "dispatch_id": dispatch_id,
                "published_sha": _text(report, "commit_sha"),
                "remote_tip": remote_tip,
            }
    return {
        "state": "local",
        "dispatch_id": None,
        "published_sha": None,
        "remote_tip": remote_tip,
    }


def dispatch_rows(
    entries: Sequence[Mapping[str, object]],
    dispatches: Mapping[str, Mapping[str, object]],
    authored: Mapping[str, tuple[str, str, str]],
) -> list[dict[str, object]]:
    """Every dispatch of the batch with the snapshot it reads and the commits it authored."""
    rows: list[dict[str, object]] = []
    for entry in entries:
        dispatch_id = _text(entry, "dispatch_id")
        if dispatch_id is None:
            continue
        record = dispatches.get(dispatch_id)
        rows.append(
            {
                "dispatch_id": dispatch_id,
                "role": _text(entry, "role") or _text(record, "role"),
                "purpose": _text(record, "purpose"),
                "state": _text(entry, "state"),
                "snapshot_commit": _text(record, "snapshot_commit"),
                "commits": sum(item[1] == dispatch_id for item in authored.values()),
            }
        )
    return rows


def reported_tests(
    entries: Sequence[Mapping[str, object]],
    dispatches: Mapping[str, Mapping[str, object]],
    reports: Mapping[str, Mapping[str, object]],
) -> list[ReportedTests]:
    """The completed reports of the batch's non-publish dispatches that ran checks at a commit:
    whether every check of `checks_run` passed there."""
    found: list[ReportedTests] = []
    for entry in entries:
        dispatch_id = _text(entry, "dispatch_id")
        report = reports.get(dispatch_id or "")
        if dispatch_id is None or report is None:
            continue
        if _text(dispatches.get(dispatch_id), "purpose") == "publish":
            continue
        sha = _text(report, "commit_sha")
        checks = report.get("checks_run")
        if (
            _text(report, "outcome") != "completed"
            or sha is None
            or not isinstance(checks, list)
        ):
            continue
        if not checks:
            continue
        passed = all(
            isinstance(check, dict)
            and parse_check_result(check.get("result")) is ReportCheckResult.PASS
            for check in checks
        )
        found.append((sha.lower(), dispatch_id, passed))
    return found


def qa_gate_passes(journal: str) -> list[TreePass]:
    """The trees of the qa-gate pass journal (JSON Lines, oldest first), newest first; a
    malformed line is skipped."""
    found: list[TreePass] = []
    for line in journal.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        tree, mode, at = entry.get("tree"), entry.get("mode"), entry.get("at")
        if (
            isinstance(tree, str)
            and _HEX.fullmatch(tree)
            and mode in {"record", "mark"}
        ):
            found.append(
                (tree, f"qa-gate {mode} {at if isinstance(at, str) else ''}".strip())
            )
    return found[::-1]


def marker_head(marker: str) -> str | None:
    """The HEAD a qa-gate marker (`<HEAD>:<hash of git diff HEAD>`) passed for on a clean tree."""
    head, _, digest = marker.strip().partition(":")
    return head if digest == EMPTY_DIFF and _HEX.fullmatch(head) else None


def _check(check_id: str, state: str, evidence: str | None) -> dict[str, object]:
    return {"id": check_id, "state": state, "evidence": evidence}


def _branch_check(branch: str | None, pattern: str | None) -> dict[str, object]:
    if branch is None or pattern is None:
        return _check("branch_pattern", "unknown", None)
    try:
        matched = re.fullmatch(pattern, branch) is not None
    except re.error:
        return _check("branch_pattern", "unknown", None)
    return _check("branch_pattern", "passed" if matched else "failed", pattern)


def commit_checks(
    commits: Sequence[Mapping[str, object]],
    logged: Mapping[str, tuple[str, str]],
    branch: str | None,
    pattern: str | None,
    reported: Sequence[ReportedTests],
    passes: Sequence[TreePass],
) -> dict[str, list[dict[str, object]]]:
    """sha -> its checks in `CHECK_IDS` order by the rules of the module docstring; `passes` is
    newest first, and a report names a full sha or its prefix."""
    tree_of = {sha: tree for sha, (tree, _) in logged.items()}
    passed: dict[str, str] = {}
    failed: dict[str, str] = {}
    for sha_prefix, dispatch_id, ok in reported:
        for sha, tree in tree_of.items():
            if sha.startswith(sha_prefix):
                (passed if ok else failed).setdefault(tree, f"report {dispatch_id}")
    for tree, evidence in passes:
        passed.setdefault(tree, evidence)
    branch_check = _branch_check(branch, pattern)
    found: dict[str, list[dict[str, object]]] = {}
    for commit in commits:
        sha = str(commit["sha"])
        tree, message = logged.get(sha, ("", ""))
        if tree in passed:
            tests = _check("tests_before_commit", "passed", passed[tree])
        elif tree in failed:
            tests = _check("tests_before_commit", "failed", failed[tree])
        else:
            tests = _check("tests_before_commit", "unknown", None)
        signature = ASSISTANT_ATTRIBUTION.search(message)
        attribution = (
            _check("no_attribution", "failed", signature.group(0)[:120])
            if signature
            else _check("no_attribution", "passed", None)
        )
        found[sha] = [tests, attribution, dict(branch_check)]
    return found
