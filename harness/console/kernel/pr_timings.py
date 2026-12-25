"""Read PR creation times through the configured tracker CLI, without ledger writes.

The local ledger reader remains offline. This enrichment runs in the Reports worker,
on entry and manual refresh; failed/partial queries keep PR timing explicitly unknown.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import cast
from urllib.parse import quote, urlencode

from harness.health.project_tracker import ProjectTracker, resolve_project_tracker
from harness.orchestration.ledger.lifecycle import JsonObject
from .reports import LedgerView, load_ledger_view, timestamp

_LIMIT = 100


def _pull_requests(
    repo: Path, tracker: ProjectTracker, branch: str, timeout: float
) -> list[JsonObject] | None:
    if not tracker.host or not tracker.project:
        return None
    environment = dict(os.environ)
    if tracker.type == "github":
        argv = [
            "gh",
            "pr",
            "list",
            "--repo",
            f"{tracker.host}/{tracker.project}",
            "--head",
            branch,
            "--state",
            "all",
            "--limit",
            str(_LIMIT),
            "--json",
            "headRefName,createdAt,url,isCrossRepository",
        ]
    elif tracker.type == "gitlab":
        query = urlencode({"source_branch": branch, "state": "all", "per_page": _LIMIT})
        argv = [
            "glab",
            "api",
            f"projects/{quote(tracker.project, safe='')}/merge_requests?{query}",
        ]
        environment["GITLAB_HOST"] = tracker.host
    else:
        return None
    try:
        result = subprocess.run(
            argv,
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        payload: object = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(payload, list) or len(payload) >= _LIMIT:
        return None
    if any(not isinstance(item, dict) for item in payload):
        return None
    records = cast(list[JsonObject], payload)
    matching: list[JsonObject] = []
    for item in records:
        if tracker.type == "github":
            if (
                item.get("headRefName") != branch
                or item.get("isCrossRepository") is not False
            ):
                continue
            at, url = item.get("createdAt"), item.get("url")
        else:
            source, target = (
                item.get("source_project_id"),
                item.get("target_project_id"),
            )
            if (
                item.get("source_branch") != branch
                or not isinstance(source, int)
                or source != target
            ):
                continue
            at, url = item.get("created_at"), item.get("web_url")
        if not isinstance(at, str) or timestamp(at) is None or not isinstance(url, str):
            return None
        matching.append({"created_at": at, "url": url})
    return matching if matching or not records else None


def _pull_requests_bulk(
    repo: Path, tracker: ProjectTracker, timeout: float
) -> tuple[dict[str, list[JsonObject]], bool] | None:
    """Fetch recent PRs/MRs for all branches in one CLI call and group by branch name."""
    if not tracker.host or not tracker.project:
        return None
    environment = dict(os.environ)
    if tracker.type == "github":
        argv = [
            "gh",
            "pr",
            "list",
            "--repo",
            f"{tracker.host}/{tracker.project}",
            "--state",
            "all",
            "--limit",
            str(_LIMIT),
            "--json",
            "headRefName,createdAt,url,isCrossRepository",
        ]
    elif tracker.type == "gitlab":
        query = urlencode(
            {
                "state": "all",
                "order_by": "created_at",
                "sort": "desc",
                "per_page": _LIMIT,
            }
        )
        argv = [
            "glab",
            "api",
            f"projects/{quote(tracker.project, safe='')}/merge_requests?{query}",
        ]
        environment["GITLAB_HOST"] = tracker.host
    else:
        return None
    try:
        result = subprocess.run(
            argv,
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        payload: object = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(payload, list) or any(
        not isinstance(item, dict) for item in payload
    ):
        return None
    records = cast(list[JsonObject], payload)
    by_branch: dict[str, list[JsonObject]] = {}
    for item in records:
        if tracker.type == "github":
            if item.get("isCrossRepository") is not False:
                continue
            branch, at, url = (
                item.get("headRefName"),
                item.get("createdAt"),
                item.get("url"),
            )
        else:
            source, target = (
                item.get("source_project_id"),
                item.get("target_project_id"),
            )
            if not isinstance(source, int) or source != target:
                continue
            branch, at, url = (
                item.get("source_branch"),
                item.get("created_at"),
                item.get("web_url"),
            )
        if (
            not isinstance(branch, str)
            or not branch
            or not isinstance(at, str)
            or timestamp(at) is None
            or not isinstance(url, str)
        ):
            continue
        by_branch.setdefault(branch, []).append({"created_at": at, "url": url})
    return by_branch, len(records) >= _LIMIT


def _apply_branch_prs(
    view: LedgerView,
    by_branch: dict[str, list[JsonObject]] | Mapping[str, list[JsonObject] | None],
    *,
    truncated: bool,
) -> LedgerView:
    batches = list(view.batches)
    for index, batch in enumerate(batches):
        if not batch.branch:
            continue
        records = by_branch.get(batch.branch)
        if records is None:
            continue
        if not records:
            if not truncated:
                batches[index] = replace(batch, pr_state="missing")
            continue
        start = timestamp(batch.created_at)
        if start is None:
            continue
        eligible: list[tuple[JsonObject, float]] = []
        for record in records:
            at = timestamp(str(record["created_at"]))
            if at is not None and at >= start:
                eligible.append((record, at.timestamp()))
        if eligible:
            first, _ = min(eligible, key=lambda pair: pair[1])
            batches[index] = replace(
                batch,
                pr_state="found",
                pr_created_at=str(first["created_at"]),
                pr_url=str(first["url"]),
            )
    return replace(view, batches=batches)


def enrich_pr_timings(repo: Path, view: LedgerView) -> LedgerView:
    """Enrich an already-loaded LedgerView with PR creation dates from one bulk tracker query."""
    branches = dict.fromkeys(batch.branch for batch in view.batches if batch.branch)
    if not branches:
        return view
    tracker = resolve_project_tracker(repo).effective
    bulk = _pull_requests_bulk(repo, tracker, 10.0)
    if bulk is None:
        return view
    by_branch, truncated = bulk
    if not truncated:
        # A complete answer proves that a branch it does not name has no PR.
        by_branch = {branch: by_branch.get(branch, []) for branch in branches}
    return _apply_branch_prs(view, by_branch, truncated=truncated)


def load_reports_view(repo: Path) -> LedgerView:
    """Load local reports and confirmed PR creation dates for each exact batch branch."""
    view = load_ledger_view(repo)
    branches = dict.fromkeys(batch.branch for batch in view.batches if batch.branch)
    if not branches:
        return view
    tracker = resolve_project_tracker(repo).effective
    bulk = _pull_requests_bulk(repo, tracker, 10.0)
    if bulk is not None:
        by_branch, truncated = bulk
        return _apply_branch_prs(view, by_branch, truncated=truncated)
    deadline = monotonic() + 10
    observations: dict[str, list[JsonObject] | None] = {}
    for branch in branches:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        observations[branch] = _pull_requests(repo, tracker, branch, remaining)
    return _apply_branch_prs(view, observations, truncated=False)
