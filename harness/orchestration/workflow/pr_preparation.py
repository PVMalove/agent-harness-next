"""Verifiable PR preparation payload contract (#1175).

Single domain module for validating `report["pr_preparation"]`, computing its canonical
`pr_payload_sha256`, and enforcing target-branch, ticket-footer, and zero-auto-merge rules.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import cast

from harness.orchestration.core.config import _project
from harness.orchestration.core.constants import PR_PREPARATION_ROLE
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
)
from harness.orchestration.core.workspace import _integration_ref, _validate_branch

PR_PREPARATION_REQUIRED_FIELDS = frozenset(
    {"title", "description", "branch", "target_branch", "candidate_commit", "ticket"}
)
PR_PREPARATION_OPTIONAL_FIELDS = frozenset({"labels", "body_file"})
FORBIDDEN_PR_AUTOMATION_KEYS = frozenset(
    {
        "auto_merge",
        "automerge",
        "merge",
        "merge_method",
        "auto_publish",
        "auto_open",
        "open_pr",
        "publish_pr",
        "merged",
    }
)
FORBIDDEN_AUTO_MERGE_LABELS = frozenset(
    {"auto-merge", "automerge", "merge-when-ready"}
)
PR_BODY_DIR_REL = PurePosixPath(".harness/.sandboxes/pr_body")
MAX_TITLE_CHARS = 256
MAX_DESCRIPTION_CHARS = 65536

_HEX_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def _footer_regex(keyword_pattern: str, ticket: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![0-9A-Za-z_])(?:{keyword_pattern})\s+{re.escape(ticket)}(?![0-9A-Za-z_])",
        re.IGNORECASE,
    )


def _validate_body_file(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\\" in value:
        raise CoordinatorError(
            "pr_preparation.body_file must be a safe repo-relative path inside "
            f"{PR_BODY_DIR_REL.as_posix()}/",
            remedy=f"use a path under {PR_BODY_DIR_REL.as_posix()}/ whose filename contains 'pr-body'",
        )
    posix = PurePosixPath(value)
    if posix.is_absolute() or ".." in posix.parts:
        raise CoordinatorError(
            "pr_preparation.body_file must not be absolute or contain '..'",
            remedy=f"use a repo-relative path under {PR_BODY_DIR_REL.as_posix()}/",
        )
    if posix.parent != PR_BODY_DIR_REL or "pr-body" not in posix.name:
        raise CoordinatorError(
            "pr_preparation.body_file must live directly under "
            f"{PR_BODY_DIR_REL.as_posix()}/ with 'pr-body' in the filename",
            remedy=f"use a path like {PR_BODY_DIR_REL.as_posix()}/pr-body-<issue>-<slug>.md",
        )
    return posix.as_posix()


def _validate_labels(value: object) -> list[str]:
    if not isinstance(value, list) or not all(_non_empty(item) for item in value):
        raise CoordinatorError(
            "pr_preparation.labels must be a list of non-empty strings",
            remedy="provide non-empty label strings without auto-merge labels",
        )
    cleaned: list[str] = []
    for item in value:
        label = item.strip()
        if label.lower() in FORBIDDEN_AUTO_MERGE_LABELS:
            raise CoordinatorError(
                f"pr_preparation.labels forbids auto-merge label {label!r}",
                remedy="remove auto-merge labels; merging stays manual",
            )
        cleaned.append(label)
    return cleaned


def _expected_target_branch(
    batch: Mapping[str, object] | None,
    repo: Path | None,
    project: Mapping[str, object] | None,
) -> str | None:
    if not isinstance(batch, Mapping):
        return None
    bugfix = batch.get("bugfix")
    if isinstance(bugfix, Mapping) and _non_empty(bugfix.get("target")):
        return str(bugfix["target"]).strip()
    if repo is not None:
        return _integration_ref(repo, cast(JsonObject, dict(batch)))
    ref = batch.get("integration_ref")
    if _non_empty(ref):
        return str(ref).strip()
    if isinstance(project, Mapping) and _non_empty(project.get("base_branch")):
        return str(project["base_branch"]).strip()
    return None


def _validate_ticket_footer(
    description: str,
    ticket: str,
    target_branch: str,
    default_branch: str,
) -> None:
    related_re = _footer_regex(r"Related\s+to", ticket)
    closes_re = _footer_regex(r"Closes", ticket)
    closing_any_re = _footer_regex(r"Closes|Fixes|Resolves", ticket)
    if target_branch != default_branch:
        if closing_any_re.search(description):
            raise CoordinatorError(
                f"pr_preparation.description targeting non-default branch {target_branch!r} "
                f"must not use Closes/Fixes/Resolves {ticket}; use 'Related to {ticket}'",
                remedy=f"replace closing keyword with 'Related to {ticket}' for target {target_branch!r}",
            )
        if not related_re.search(description):
            raise CoordinatorError(
                f"pr_preparation.description targeting non-default branch {target_branch!r} "
                f"must contain 'Related to {ticket}'",
                remedy=f"add 'Related to {ticket}' to pr_preparation.description",
            )
    else:
        if related_re.search(description):
            raise CoordinatorError(
                f"pr_preparation.description targeting default branch {default_branch!r} "
                f"must use 'Closes {ticket}', not 'Related to {ticket}'",
                remedy=f"replace 'Related to {ticket}' with 'Closes {ticket}' for default branch {default_branch!r}",
            )
        if not closes_re.search(description):
            raise CoordinatorError(
                f"pr_preparation.description targeting default branch {default_branch!r} "
                f"must contain 'Closes {ticket}'",
                remedy=f"add 'Closes {ticket}' to pr_preparation.description",
            )


def pr_payload_sha256(payload: Mapping[str, object]) -> str:
    """Return canonical SHA-256 of a validated `pr_preparation` payload object."""
    return hashlib.sha256(_canonical(dict(payload)).encode("utf-8")).hexdigest()


def validate_payload(
    raw: object,
    dispatch: Mapping[str, object],
    *,
    batch: Mapping[str, object] | None = None,
    repo: Path | None = None,
    project: Mapping[str, object] | None = None,
) -> JsonObject:
    """Validate a `report["pr_preparation"]` object against dispatch, batch, and branch rules."""
    if not isinstance(raw, dict):
        raise CoordinatorError(
            "report.pr_preparation must be an object",
            remedy="submit report.pr_preparation as a JSON object with required PR metadata",
        )
    keys = set(raw)
    forbidden = sorted(FORBIDDEN_PR_AUTOMATION_KEYS & keys)
    if forbidden:
        raise CoordinatorError(
            "report.pr_preparation forbids PR automation/merge field(s): "
            + ", ".join(forbidden),
            remedy="remove automation and merge keys; PR opening needs human confirmation and auto-merge is prohibited",
        )
    allowed = PR_PREPARATION_REQUIRED_FIELDS | PR_PREPARATION_OPTIONAL_FIELDS
    unexpected = sorted(keys - allowed)
    if unexpected:
        raise CoordinatorError(
            f"report.pr_preparation has unexpected field(s): {', '.join(unexpected)}",
            remedy=f"use only {', '.join(sorted(allowed))}",
        )
    missing = sorted(PR_PREPARATION_REQUIRED_FIELDS - keys)
    if missing:
        raise CoordinatorError(
            f"report.pr_preparation is missing required field(s): {', '.join(missing)}",
            remedy=f"include {', '.join(missing)} in report.pr_preparation",
        )

    title = raw["title"]
    if (
        not isinstance(title, str)
        or not title.strip()
        or "\n" in title
        or "\r" in title
        or len(title) > MAX_TITLE_CHARS
    ):
        raise CoordinatorError(
            f"pr_preparation.title must be a non-empty single-line string (<= {MAX_TITLE_CHARS} chars)",
            remedy="provide a concise single-line PR title without newlines",
        )
    description = raw["description"]
    if (
        not isinstance(description, str)
        or not description.strip()
        or len(description) > MAX_DESCRIPTION_CHARS
    ):
        raise CoordinatorError(
            f"pr_preparation.description must be a non-empty string (<= {MAX_DESCRIPTION_CHARS} chars)",
            remedy="provide a non-empty PR description within the length limit",
        )

    ticket = raw["ticket"]
    if not _non_empty(ticket) or ticket != dispatch.get("ticket"):
        raise CoordinatorError(
            f"pr_preparation.ticket {ticket!r} does not match dispatch ticket {dispatch.get('ticket')!r}",
            remedy="set pr_preparation.ticket to the exact ticket from the brief",
        )

    branch = raw["branch"]
    if not _non_empty(branch) or branch != dispatch.get("branch"):
        raise CoordinatorError(
            f"pr_preparation.branch {branch!r} does not match dispatch branch {dispatch.get('branch')!r}",
            remedy="set pr_preparation.branch to the exact issue branch from the brief",
        )

    target_branch = raw["target_branch"]
    if not _non_empty(target_branch):
        raise CoordinatorError(
            "pr_preparation.target_branch must be a non-empty string",
            remedy="set pr_preparation.target_branch to the batch target branch",
        )
    if branch == target_branch:
        raise CoordinatorError(
            f"pr_preparation.branch and target_branch must differ (got {branch!r})",
            remedy="use an issue branch targeting a different integration or base branch",
        )
    if branch.startswith(("integration/", "release/")):
        raise CoordinatorError(
            f"pr_preparation.branch {branch!r} must be an issue branch, not integration/* or release/*",
            remedy="prepare the PR from an issue branch matching branch_pattern",
        )

    candidate_commit = raw["candidate_commit"]
    if (
        not isinstance(candidate_commit, str)
        or _HEX_SHA_RE.fullmatch(candidate_commit) is None
    ):
        raise CoordinatorError(
            "pr_preparation.candidate_commit must be a full 40- or 64-character lowercase hex SHA",
            remedy="set pr_preparation.candidate_commit to the full pinned commit SHA",
        )
    if candidate_commit != dispatch.get("candidate_commit"):
        raise CoordinatorError(
            f"pr_preparation.candidate_commit {candidate_commit!r} does not match "
            f"dispatch candidate_commit {dispatch.get('candidate_commit')!r}",
            remedy="set pr_preparation.candidate_commit to the exact candidate_commit from the brief",
        )

    resolved_project: Mapping[str, object] | None = project
    if resolved_project is None and repo is not None:
        resolved_project = _project(repo)

    if repo is not None:
        _validate_branch(repo, branch)
    elif isinstance(resolved_project, Mapping):
        base = resolved_project.get("base_branch")
        if isinstance(base, str) and branch == base:
            raise CoordinatorError(
                f"pr_preparation.branch {branch!r} must not equal base_branch {base!r}",
                remedy="prepare the PR from an issue branch",
            )

    expected_target = _expected_target_branch(batch, repo, resolved_project)
    if expected_target is not None and target_branch != expected_target:
        raise CoordinatorError(
            f"pr_preparation.target_branch {target_branch!r} does not match "
            f"batch target branch {expected_target!r}",
            remedy=f"set pr_preparation.target_branch to {expected_target!r}",
        )

    default_branch = (
        resolved_project.get("base_branch")
        if isinstance(resolved_project, Mapping)
        else None
    )
    if isinstance(default_branch, str) and default_branch.strip():
        _validate_ticket_footer(description, ticket, target_branch, default_branch)

    if repo is not None and isinstance(batch, Mapping):
        from harness.orchestration.workflow import flow_execution

        if flow_execution.has_flow(batch):
            head = flow_execution.require_clean_delivery_state(repo, batch)
            if candidate_commit != head:
                raise CoordinatorError(
                    f"pr_preparation.candidate_commit {candidate_commit} does not match "
                    f"clean flow HEAD {head}",
                    remedy="re-run pr-preparation on the current clean candidate revision",
                )

    validated: JsonObject = {
        "title": title,
        "description": description,
        "branch": branch,
        "target_branch": target_branch,
        "candidate_commit": candidate_commit,
        "ticket": ticket,
    }
    if "labels" in raw:
        validated["labels"] = _validate_labels(raw["labels"])
    if "body_file" in raw:
        validated["body_file"] = _validate_body_file(raw["body_file"])
    return validated


def validate_report(
    report: Mapping[str, object],
    dispatch: Mapping[str, object],
    *,
    batch: Mapping[str, object] | None = None,
    repo: Path | None = None,
    project: Mapping[str, object] | None = None,
) -> JsonObject | None:
    """Validate `pr_preparation` presence and contract for a completion report."""
    role_name = report.get("role") or dispatch.get("role")
    has_field = "pr_preparation" in report
    if role_name != PR_PREPARATION_ROLE:
        if has_field:
            raise CoordinatorError(
                f"only {PR_PREPARATION_ROLE} may submit pr_preparation payload",
                remedy=f"omit pr_preparation for role {role_name!r}",
            )
        return None
    if not has_field:
        if report.get("outcome") == "completed":
            raise CoordinatorError(
                f"completed {PR_PREPARATION_ROLE} report requires report.pr_preparation",
                remedy="include a valid pr_preparation object with title, description, branch, target_branch, candidate_commit, and ticket",
            )
        return None
    return validate_payload(
        report["pr_preparation"],
        dispatch,
        batch=batch,
        repo=repo,
        project=project,
    )
