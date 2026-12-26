"""Verifiable PR preparation payload contract (#1175).

Single domain module for validating `report["pr_preparation"]`, computing its canonical
`pr_payload_sha256`, and enforcing target-branch, ticket-footer, and zero-auto-merge rules.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import re
import shlex
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import cast

from harness.orchestration.core import config as core_config
from harness.orchestration.core.config import _project
from harness.orchestration.core.constants import (
    PR_PREPARATION_ROLE,
    TERMINAL_BATCH_STATES,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
)
from harness.orchestration.core.workspace import _integration_ref, _validate_branch
from harness.orchestration.ledger.ledger_ops import (
    _load_batch,
    _records_root,
    _state_root,
)
from harness.orchestration.ledger.repository import read_state_record
from harness.orchestration.workflow import approval as approval_mod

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


_DISALLOWED_HANDOFF_STATES = frozenset(
    {"abandoned", "failed", "deleting", "not-required"}
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _active_delivery_evidence(batch: Mapping[str, object]) -> list[JsonObject]:
    state = batch.get("flow_state")
    if not isinstance(state, Mapping):
        return []
    raw = state.get("delivery_evidence")
    if not isinstance(raw, list):
        return []
    return [cast(JsonObject, item) for item in raw if isinstance(item, dict)]


def _latest_pr_preparation_entry(
    batch: Mapping[str, object], *, candidate_commit: str | None = None
) -> tuple[int, JsonObject] | None:
    entries = _active_delivery_evidence(batch)
    for idx in range(len(entries) - 1, -1, -1):
        entry = entries[idx]
        if entry.get("kind") != PR_PREPARATION_ROLE:
            continue
        if entry.get("outcome") != "accepted":
            continue
        if candidate_commit is not None and entry.get("candidate_commit") != candidate_commit:
            continue
        return idx, entry
    return None


def _is_write_role_stage(batch: Mapping[str, object], stage: Mapping[str, object]) -> bool:
    if stage.get("kind") != "role":
        return False
    role_name = stage.get("role")
    if not isinstance(role_name, str):
        return False
    contract = batch.get("flow_contract")
    roles = contract.get("roles") if isinstance(contract, Mapping) else None
    entry = roles.get(role_name) if isinstance(roles, Mapping) else None
    manifest = entry.get("manifest") if isinstance(entry, Mapping) else None
    mode = manifest.get("mode") if isinstance(manifest, Mapping) else None
    if isinstance(mode, str):
        return mode == "write"
    return role_name not in {"architect", "code-review", "review-standards", "review-spec", "review-unslop", "qa", "verification", PR_PREPARATION_ROLE}


def is_pr_confirmation_gate(batch: Mapping[str, object], stage_id: str | None) -> bool:
    """Return True if `stage_id` is a `human-approval` gate confirming `pr-preparation`."""
    if not isinstance(stage_id, str):
        return False
    contract = batch.get("flow_contract")
    stages = contract.get("stages") if isinstance(contract, Mapping) else None
    stage = stages.get(stage_id) if isinstance(stages, Mapping) else None
    if (
        not isinstance(stage, Mapping)
        or stage.get("kind") != "gate"
        or stage.get("gate") != "human-approval"
    ):
        return False
    if _latest_pr_preparation_entry(batch) is not None:
        return True
    assert isinstance(stages, Mapping)
    prep_ids = [
        sid
        for sid, sdef in stages.items()
        if isinstance(sdef, Mapping)
        and sdef.get("kind") == "role"
        and sdef.get("role") == PR_PREPARATION_ROLE
    ]
    for start_id in prep_ids:
        stack = [start_id]
        visited: set[str] = set()
        while stack:
            cursor = stack.pop()
            if cursor in visited:
                continue
            visited.add(cursor)
            cur_stage = stages.get(cursor)
            if not isinstance(cur_stage, Mapping):
                continue
            if cursor == stage_id:
                return True
            if cursor != start_id and _is_write_role_stage(batch, cur_stage):
                continue
            cur_on = cur_stage.get("on")
            if isinstance(cur_on, Mapping):
                for target in cur_on.values():
                    if isinstance(target, str) and target in stages and target not in visited:
                        stack.append(target)
    return False


def _load_verified_pr_report(
    root: Path,
    ev: Mapping[str, object],
    *,
    expected_candidate: str,
    batch: Mapping[str, object] | None = None,
    repo: Path | None = None,
    project: Mapping[str, object] | None = None,
) -> JsonObject:
    dispatch_id = ev.get("dispatch_id")
    if not _non_empty(dispatch_id):
        raise CoordinatorError(
            "pr-preparation delivery evidence is missing dispatch_id",
            remedy="re-run pr-preparation on the current candidate commit",
        )
    report_path = _records_root(root) / "reports" / f"{dispatch_id}.json"
    report = read_state_record(root, report_path, "pr-preparation completion report")
    expected_report_sha = ev.get("report_sha256")
    actual_report_sha = hashlib.sha256(_canonical(report).encode("utf-8")).hexdigest()
    if not isinstance(expected_report_sha, str) or actual_report_sha != expected_report_sha:
        raise CoordinatorError(
            f"pr-preparation report {dispatch_id} failed report_sha256 integrity check",
            remedy="re-run pr-preparation; the stored report no longer matches its recorded digest",
        )
    raw_payload = report.get("pr_preparation")
    synthetic_dispatch: dict[str, object] = {
        "dispatch_id": dispatch_id,
        "role": PR_PREPARATION_ROLE,
        "ticket": ev.get("ticket") or (batch.get("ticket") if isinstance(batch, Mapping) else None),
        "branch": ev.get("branch") or (batch.get("branch") if isinstance(batch, Mapping) else None),
        "candidate_commit": expected_candidate,
    }
    payload = validate_payload(
        raw_payload,
        synthetic_dispatch,
        batch=batch,
        repo=repo,
        project=project,
    )
    actual_payload_sha = pr_payload_sha256(payload)
    expected_payload_sha = ev.get("pr_payload_sha256")
    if not isinstance(expected_payload_sha, str) or actual_payload_sha != expected_payload_sha:
        raise CoordinatorError(
            f"pr-preparation report {dispatch_id} failed pr_payload_sha256 integrity check",
            remedy="re-run pr-preparation on the current candidate commit",
        )
    if ev.get("branch") != payload["branch"] or ev.get("target_branch") != payload["target_branch"]:
        raise CoordinatorError(
            "pr-preparation evidence branch/target_branch does not match report payload",
            remedy="re-run pr-preparation on the current candidate commit",
        )
    return payload


def _default_body_file(ticket: str, branch: str) -> str:
    issue_digits = re.sub(r"[^0-9]", "", ticket) or "ticket"
    slug_raw = branch.split("/")[-1].lower()
    slug = _SLUG_RE.sub("-", slug_raw).strip("-")[:48] or "pr"
    return (PR_BODY_DIR_REL / f"pr-body-{issue_digits}-{slug}.md").as_posix()


def decision_packet_fields(
    batch: Mapping[str, object],
    stage_id: str,
    *,
    root: Path | None = None,
) -> JsonObject:
    """Return PR-confirmation fields for `flow_execution.gate_decision_packet`."""
    del stage_id
    state = batch.get("flow_state")
    candidate = state.get("candidate_commit") if isinstance(state, Mapping) else None
    batch_id = batch.get("batch_id")
    sha_token = candidate if isinstance(candidate, str) else "<sha>"
    fields: JsonObject = {
        "pr_confirmation_required": True,
        "auto_merge": False,
        "next_command": (
            f"coordinator.py batch gate --batch {batch_id} "
            f"--outcome approved|rejected --candidate-commit {sha_token} "
            "--approved-by <human> --approved-at <ISO-8601>"
        ),
    }
    found = _latest_pr_preparation_entry(
        batch, candidate_commit=candidate if isinstance(candidate, str) else None
    )
    if found is None:
        return fields
    _, ev = found
    fields["pr_payload_sha256"] = ev.get("pr_payload_sha256")
    if root is not None and isinstance(candidate, str):
        _, project = _pinned_config_and_project(batch, None)
        payload = _load_verified_pr_report(
            root,
            ev,
            expected_candidate=candidate,
            batch=batch,
            repo=None,
            project=project,
        )
        fields["pr_preparation"] = payload
    else:
        fields["pr_preparation"] = {
            "title": ev.get("title"),
            "branch": ev.get("branch"),
            "target_branch": ev.get("target_branch"),
            "candidate_commit": ev.get("candidate_commit"),
            "ticket": ev.get("ticket"),
        }
    return fields


def _pinned_config_and_project(
    batch: Mapping[str, object], repo: Path | None
) -> tuple[JsonObject, JsonObject | None]:
    from harness.orchestration.workflow import flow_execution

    cfg, proj = flow_execution.pinned_orchestration_config(batch)
    if cfg is None and repo is not None:
        cfg = core_config._config(repo)
    if proj is None and repo is not None:
        proj = _project(repo)
    return (cfg if isinstance(cfg, dict) else {}), proj


def confirm_pr_gate(
    repo: Path,
    root: Path,
    batch: JsonObject,
    *,
    stage_id: str,
    visit: int,
    requested_candidate: str | None,
    head: str,
    approved_by: str,
    approved_at: str,
) -> JsonObject:
    """Validate and record a human revision-bound `pr-confirmation` evidence entry."""
    if not _non_empty(requested_candidate) or _HEX_SHA_RE.fullmatch(requested_candidate.strip()) is None:
        raise CoordinatorError(
            "PR confirmation gate requires --candidate-commit <full-sha>",
            remedy=f"re-run batch gate with --candidate-commit {head}",
        )
    req_sha = requested_candidate.strip()
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    pinned = state.get("candidate_commit")
    if req_sha != head or (isinstance(pinned, str) and req_sha != pinned):
        raise CoordinatorError(
            f"--candidate-commit {req_sha} does not match clean flow HEAD {head} "
            f"(pinned: {pinned!r})",
            remedy=f"inspect the updated candidate and confirm with --candidate-commit {head}",
        )
    found = _latest_pr_preparation_entry(batch, candidate_commit=head)
    if found is None:
        raise CoordinatorError(
            f"no active accepted pr-preparation evidence exists for candidate_commit {head}",
            remedy="run the pr-preparation stage on the current candidate before confirming",
        )
    _, ev = found
    _, project = _pinned_config_and_project(batch, repo)
    payload = _load_verified_pr_report(
        root,
        ev,
        expected_candidate=head,
        batch=batch,
        repo=repo,
        project=project,
    )
    payload_sha = pr_payload_sha256(payload)
    from harness.orchestration.workflow import flow_execution

    record = flow_execution.record_delivery_evidence(
        batch,
        stage_id=stage_id,
        visit=visit,
        kind="pr-confirmation",
        role_or_gate="pr-confirmation",
        candidate_commit=head,
        dispatch_id=cast(str | None, ev.get("dispatch_id")),
        report_sha256=cast(str | None, ev.get("report_sha256")),
        outcome="approved",
        approved_by=approved_by,
        approved_at=approved_at,
    )
    record["pr_payload_sha256"] = payload_sha
    record["branch"] = payload["branch"]
    record["target_branch"] = payload["target_branch"]
    record["title"] = payload["title"]
    record["ticket"] = payload["ticket"]
    return record


def _build_pr_create_command(
    payload: Mapping[str, object],
    body_file: str,
    project: Mapping[str, object] | None,
) -> str:
    tracker = project.get("tracker") if isinstance(project, Mapping) else None
    tracker_type = tracker.get("type") if isinstance(tracker, Mapping) else "github"
    target = str(payload["target_branch"])
    branch = str(payload["branch"])
    title = str(payload["title"])
    if tracker_type == "gitlab":
        tracker_proj = tracker.get("project") if isinstance(tracker, Mapping) else ""
        encoded_proj = str(tracker_proj or "<project-path>").replace("/", "%2F")
        return (
            f"glab api --method POST projects/{encoded_proj}/merge_requests "
            f"-f source_branch={shlex.quote(branch)} "
            f"-f target_branch={shlex.quote(target)} "
            f"-f title={shlex.quote(title)} "
            f"-F description=@{shlex.quote(body_file)}"
        )
    return (
        f"gh pr create --base {shlex.quote(target)} "
        f"--head {shlex.quote(branch)} "
        f"--title {shlex.quote(title)} "
        f"--body-file {shlex.quote(body_file)}"
    )


def verify_pr_open_allowed(
    repo: Path,
    root: Path,
    batch: Mapping[str, object],
    *,
    requested_candidate: str | None = None,
) -> tuple[JsonObject, JsonObject, JsonObject | None]:
    """Fail-closed check ensuring PR opening is backed by latest revision-bound human confirmation."""
    from harness.orchestration.workflow import flow_execution

    if not flow_execution.has_flow(batch):
        raise CoordinatorError(
            "batch pr-handoff requires a flow-graph batch with pr-preparation evidence",
            remedy="use a flow containing pr-preparation and a human-approval confirmation gate",
        )
    batch_state = batch.get("state")
    if batch_state in _DISALLOWED_HANDOFF_STATES or (
        batch_state in TERMINAL_BATCH_STATES and batch_state != "completed"
    ):
        raise CoordinatorError(
            f"batch {batch.get('batch_id')} in state {batch_state!r} cannot open a PR",
            remedy="start a valid delivery batch before preparing a PR handoff",
        )
    head = flow_execution.require_clean_delivery_state(repo, batch)
    if requested_candidate is not None:
        req = requested_candidate.strip()
        if _HEX_SHA_RE.fullmatch(req) is None or req != head:
            raise CoordinatorError(
                f"requested candidate_commit {requested_candidate!r} does not match clean HEAD {head}",
                remedy=f"re-run with --candidate-commit {head} after confirming that revision",
            )
    found_prep = _latest_pr_preparation_entry(batch, candidate_commit=head)
    if found_prep is None:
        raise CoordinatorError(
            f"no active accepted pr-preparation evidence exists for candidate_commit {head}",
            remedy="run the pr-preparation stage on the current clean candidate revision",
        )
    prep_idx, prep_ev = found_prep
    config, project = _pinned_config_and_project(batch, repo)
    payload = _load_verified_pr_report(
        root,
        prep_ev,
        expected_candidate=head,
        batch=batch,
        repo=repo,
        project=project,
    )
    payload_sha = pr_payload_sha256(payload)
    entries = _active_delivery_evidence(batch)
    confirmation: JsonObject | None = None
    for idx in range(len(entries) - 1, prep_idx, -1):
        entry = entries[idx]
        if entry.get("kind") != "pr-confirmation":
            continue
        approved_by = entry.get("approved_by")
        if (
            entry.get("outcome") == "approved"
            and isinstance(approved_by, str)
            and approved_by.strip()
            and not approved_by.strip().startswith("policy:")
            and entry.get("candidate_commit") == head
            and entry.get("dispatch_id") == prep_ev.get("dispatch_id")
            and entry.get("report_sha256") == prep_ev.get("report_sha256")
            and entry.get("pr_payload_sha256") == payload_sha
            and entry.get("branch") == payload["branch"]
            and entry.get("target_branch") == payload["target_branch"]
        ):
            confirmation = copy.deepcopy(entry)
            break
    if confirmation is None:
        raise CoordinatorError(
            f"PR opening blocked: missing human pr-confirmation bound to candidate_commit {head} "
            f"and latest pr_payload_sha256 {payload_sha}",
            remedy=(
                f"confirm the prepared PR with: coordinator.py batch gate "
                f"--batch {batch.get('batch_id')} --outcome approved "
                f"--candidate-commit {head} --approved-by <human> --approved-at <ISO-8601>"
            ),
        )
    approved_at = confirmation.get("approved_at")
    if not _non_empty(approved_at):
        raise CoordinatorError(
            "pr-confirmation evidence is missing approved_at timestamp",
            remedy="record a fresh human confirmation with --approved-at <ISO-8601>",
        )
    approval_mod._require_current_approval(str(approved_at), config)
    return payload, confirmation, project


def pr_handoff(args: argparse.Namespace) -> JsonObject:
    """Verify revision-bound confirmation and return a safe non-merging PR handoff packet."""
    repo = _repo(args)
    root = _state_root(args, repo)
    batch = _load_batch(root, args.batch)
    requested_candidate = getattr(args, "candidate_commit", None)
    payload, confirmation, project = verify_pr_open_allowed(
        repo,
        root,
        batch,
        requested_candidate=requested_candidate,
    )
    body_file = (
        str(payload["body_file"])
        if isinstance(payload.get("body_file"), str)
        else _default_body_file(str(payload["ticket"]), str(payload["branch"]))
    )
    body_file_staged = False
    if getattr(args, "stage_body_file", False):
        worktree = Path(str(batch["worktree"])).resolve()
        target_path = (worktree / body_file).resolve()
        body_root = (worktree / PR_BODY_DIR_REL).resolve()
        if target_path.parent != body_root:
            raise CoordinatorError(
                f"refusing to write PR body outside {PR_BODY_DIR_REL.as_posix()}/",
                remedy="set pr_preparation.body_file to a safe filename inside that directory",
            )
        body_root.mkdir(parents=True, exist_ok=True)
        target_path.write_text(str(payload["description"]), encoding="utf-8")
        body_file_staged = True
    result: JsonObject = {
        "ready_to_open_pr": True,
        "auto_merge": False,
        "batch_id": batch.get("batch_id"),
        "ticket": payload["ticket"],
        "branch": payload["branch"],
        "target_branch": payload["target_branch"],
        "candidate_commit": payload["candidate_commit"],
        "title": payload["title"],
        "description": payload["description"],
        "pr_payload_sha256": pr_payload_sha256(payload),
        "body_file": body_file,
        "body_file_staged": body_file_staged,
        "confirmation": confirmation,
        "pr_create_command": _build_pr_create_command(payload, body_file, project),
    }
    if "labels" in payload:
        result["labels"] = copy.deepcopy(payload["labels"])
    return result
