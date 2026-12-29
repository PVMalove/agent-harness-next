"""Sequential three-axis frontend review: validation, applicability, and visual evidence (#1173).

Keeps single-axis report contracts (`review_axis`), Unslop applicability/skip checks, trustworthy
browser/screenshot evidence verification, and aggregate-score prohibition in one cohesive module.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import cast

from harness.orchestration import acceptance_commands
from harness.orchestration.core.constants import (
    AXIS_BY_ROLE,
    FORBIDDEN_AGGREGATE_SCORE_KEYS,
    MAX_CHECK_EVIDENCE_CHARS,
    REVIEW_AXIS_ROLES as REVIEW_AXIS_ROLES,
    VISUAL_EVIDENCE_SOURCES,
    ReviewRecommendation,
)
from harness.orchestration.core.git_utils import _changed_files_between
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
)

UI_FILE_EXTENSIONS = (
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".html",
    ".htm",
    ".jsx",
    ".tsx",
    ".vue",
    ".svelte",
    ".astro",
    ".svg",
)

_HEX_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SKIP_SENTINELS = frozenset({"none", "нет", "n/a", "na", "-"})
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "__mocks__", "e2e", "fixtures"})
_TEST_FILE_RE = re.compile(r"(?:\.(?:test|spec)\.[^./]+$|^test_[^/]+$|_test\.[^./]+$)", re.IGNORECASE)

_AXIS_REQUIRED_KEYS = frozenset(
    {"axis", "candidate_commit", "scope", "severity", "findings", "risks", "blockers"}
)
_AXIS_OPTIONAL_KEYS = frozenset({"recommendation"})
_APPLICABILITY_KEYS = frozenset({"suggested", "confirmed", "skip_justification"})
_VISUAL_REQUIRED_KEYS = frozenset({"source", "inspected_screens", "revision"})
_VISUAL_OPTIONAL_KEYS = frozenset({"artifact_path", "artifact_sha256", "command", "evidence"})

BLOCKING_REASONS = (
    "missing-review-axis",
    "revision-mismatch",
    "axis-blocker",
    "unconfirmed-applicability",
    "missing-skip-justification",
    "missing-visual-evidence",
    "stale-visual-evidence-revision",
    "invalid-visual-evidence",
)


def _is_test_path(path: str) -> bool:
    posix = PurePosixPath(path.replace("\\", "/"))
    if any(part.lower() in _TEST_DIRS for part in posix.parts[:-1]):
        return True
    return _TEST_FILE_RE.search(posix.name) is not None


def suggest_unslop_applicability(review_scope: Sequence[str]) -> bool:
    """Deterministically detect visible UI source files in `review_scope`, excluding test paths."""
    for raw_path in review_scope:
        if not isinstance(raw_path, str):
            continue
        normalized = raw_path.replace("\\", "/").strip()
        if not normalized or _is_test_path(normalized):
            continue
        if normalized.lower().endswith(UI_FILE_EXTENSIONS):
            return True
    return False


def reject_aggregate_scores(payload: Mapping[str, object], label: str) -> None:
    """Reject forbidden aggregate score keys on a review or single-axis report payload."""
    found = sorted(FORBIDDEN_AGGREGATE_SCORE_KEYS & set(payload))
    if found:
        raise CoordinatorError(
            f"{label} must not contain aggregate score field(s): {', '.join(found)}",
            remedy="remove aggregate score fields and report each review axis independently",
        )


def _is_safe_relative_path(raw: object) -> bool:
    if not isinstance(raw, str) or not raw.strip():
        return False
    normalized = raw.replace("\\", "/")
    if "\\" in raw or normalized.startswith("/"):
        return False
    parts = PurePosixPath(normalized).parts
    return bool(parts) and all(part not in {"", ".", ".."} for part in parts)


def _verify_artifact(
    entry: Mapping[str, object],
    worktree: Path | None,
    label: str,
) -> list[str]:
    """Validate artifact_path/artifact_sha256 shape and on-disk integrity; return errors."""
    artifact_path = entry.get("artifact_path")
    artifact_sha = entry.get("artifact_sha256")
    if not _is_safe_relative_path(artifact_path):
        return [f"{label} artifact_path must be a safe repository-relative path without '..'"]
    if not isinstance(artifact_sha, str) or not _SHA256_RE.fullmatch(artifact_sha):
        return [f"{label} artifact_sha256 must be a 64-character lowercase hex SHA-256"]
    if worktree is None:
        return []
    root = worktree.resolve()
    rel = PurePosixPath(cast(str, artifact_path).replace("\\", "/"))
    candidate = (root / rel).resolve()
    if not candidate.is_relative_to(root):
        return [f"{label} artifact_path resolves outside the worktree"]
    if not candidate.is_file():
        return [f"{label} artifact_path '{artifact_path}' does not exist"]
    data = candidate.read_bytes()
    if not data:
        return [f"{label} artifact_path '{artifact_path}' is empty"]
    actual = hashlib.sha256(data).hexdigest()
    if actual != artifact_sha:
        return [
            f"{label} artifact_sha256 mismatch for '{artifact_path}': expected {artifact_sha}, got {actual}"
        ]
    return []


def collect_visual_evidence_problems(
    items: object,
    *,
    expected_revision: str,
    worktree: Path | None = None,
    label: str = "unslop visual_evidence",
) -> list[tuple[str, str]]:
    """Validate `visual_evidence` entries and return `(blocking_reason, message)` pairs."""
    if not isinstance(items, list):
        return [("invalid-visual-evidence", f"{label} must be a list")]
    problems: list[tuple[str, str]] = []
    for index, entry in enumerate(items, start=1):
        where = f"{label}[{index}]"
        if not isinstance(entry, dict):
            problems.append(("invalid-visual-evidence", f"{where} must be an object"))
            continue
        keys = set(entry)
        if not _VISUAL_REQUIRED_KEYS <= keys or (keys - _VISUAL_REQUIRED_KEYS - _VISUAL_OPTIONAL_KEYS):
            problems.append(("invalid-visual-evidence", f"{where} has an invalid schema"))
            continue
        source = entry.get("source")
        if not isinstance(source, str) or source not in VISUAL_EVIDENCE_SOURCES:
            problems.append(
                (
                    "invalid-visual-evidence",
                    f"{where} source must be one of: {', '.join(VISUAL_EVIDENCE_SOURCES)}",
                )
            )
            continue
        screens = entry.get("inspected_screens")
        if not isinstance(screens, list) or not screens or not all(_non_empty(s) for s in screens):
            problems.append(
                (
                    "invalid-visual-evidence",
                    f"{where} inspected_screens must be a non-empty list of non-empty strings",
                )
            )
            continue
        revision = entry.get("revision")
        if not isinstance(revision, str) or not _HEX_SHA_RE.fullmatch(revision):
            problems.append(
                (
                    "stale-visual-evidence-revision",
                    f"{where} revision must be a full 40- or 64-character lowercase hex commit SHA",
                )
            )
            continue
        if revision != expected_revision:
            problems.append(
                (
                    "stale-visual-evidence-revision",
                    f"{where} revision {revision} does not match candidate_commit {expected_revision}",
                )
            )
            continue
        has_artifact_field = (
            "artifact_path" in entry and entry.get("artifact_path") is not None
        ) or (
            "artifact_sha256" in entry and entry.get("artifact_sha256") is not None
        )
        if source == "screenshot-artifact" or has_artifact_field:
            for msg in _verify_artifact(entry, worktree, where):
                problems.append(("invalid-visual-evidence", msg))
        else:
            command = entry.get("command")
            evidence = entry.get("evidence")
            valid_command = _non_empty(command) and len(command) <= MAX_CHECK_EVIDENCE_CHARS
            valid_evidence = _non_empty(evidence) and len(evidence) <= MAX_CHECK_EVIDENCE_CHARS
            if not (valid_command or valid_evidence):
                problems.append(
                    (
                        "invalid-visual-evidence",
                        f"{where} requires a verified artifact pair or bounded non-empty command/evidence",
                    )
                )
    return problems


def validate_visual_evidence(
    items: object,
    *,
    expected_revision: str,
    worktree: Path | None = None,
    label: str = "unslop visual_evidence",
) -> None:
    """Validate `visual_evidence` entries and raise `CoordinatorError` on the first problem."""
    problems = collect_visual_evidence_problems(
        items, expected_revision=expected_revision, worktree=worktree, label=label
    )
    if problems:
        _reason, message = problems[0]
        raise CoordinatorError(
            message,
            remedy="attach trustworthy visual_evidence from playwright, browser-mcp, screenshot-artifact, or devtools on the exact candidate_commit",
        )


def _validate_unslop_applicability(
    payload: Mapping[str, object],
    dispatch: Mapping[str, object],
    *,
    completed: bool,
    worktree: Path | None,
) -> None:
    applicability = payload.get("applicability")
    if not isinstance(applicability, dict) or set(applicability) != _APPLICABILITY_KEYS:
        raise CoordinatorError(
            "unslop applicability must contain suggested, confirmed, and skip_justification",
            remedy="provide applicability with boolean suggested/confirmed and string-or-null skip_justification",
        )
    suggested = applicability["suggested"]
    confirmed = applicability["confirmed"]
    justification = applicability["skip_justification"]
    if not isinstance(suggested, bool) or not isinstance(confirmed, bool):
        raise CoordinatorError(
            "unslop applicability suggested and confirmed must be booleans",
            remedy="set applicability.suggested and applicability.confirmed to booleans",
        )
    expected_suggested = suggest_unslop_applicability(
        cast(Sequence[str], dispatch.get("review_scope") or ())
    )
    if suggested != expected_suggested:
        raise CoordinatorError(
            f"unslop applicability.suggested ({suggested}) does not match review_scope ({expected_suggested})",
            remedy=f"set applicability.suggested to {expected_suggested}",
        )
    visual_evidence = payload.get("visual_evidence")
    if not isinstance(visual_evidence, list):
        raise CoordinatorError(
            "unslop visual_evidence must be a list",
            remedy="set review_axis.visual_evidence to a list of evidence records",
        )
    candidate = cast(str, dispatch["candidate_commit"])
    if not confirmed:
        if (
            not isinstance(justification, str)
            or not justification.strip()
            or justification.strip().lower() in _SKIP_SENTINELS
        ):
            raise CoordinatorError(
                "unslop skip requires a non-empty skip_justification",
                remedy="provide a specific non-empty applicability.skip_justification when confirmed is false",
            )
        if payload["severity"] not in {"none", "clean"}:
            raise CoordinatorError(
                "skipped unslop review must use severity none or clean",
                remedy="set severity to none or clean when applicability.confirmed is false",
            )
        if payload["findings"] != []:
            raise CoordinatorError(
                "skipped unslop review must have empty findings",
                remedy="set findings to [] when applicability.confirmed is false",
            )
        if visual_evidence:
            validate_visual_evidence(
                visual_evidence, expected_revision=candidate, worktree=worktree
            )
        return
    if justification is not None:
        raise CoordinatorError(
            "confirmed unslop review must set skip_justification to null",
            remedy="set applicability.skip_justification to null when applicability.confirmed is true",
        )
    if completed and not visual_evidence:
        raise CoordinatorError(
            "confirmed unslop review requires non-empty visual_evidence before completion",
            remedy="collect trustworthy visual_evidence for candidate_commit or report outcome blocked with blockers.status=present",
        )
    if visual_evidence:
        validate_visual_evidence(
            visual_evidence, expected_revision=candidate, worktree=worktree
        )


def validate_single_axis_report(
    review_axis: object,
    dispatch: Mapping[str, object],
    *,
    completed: bool = True,
    worktree: Path | None = None,
    findings_validator: Callable[[str, JsonObject], None],
    spec_criteria_validator: Callable[[JsonObject, JsonObject], None],
    evidence_validator: Callable[[object, str], None],
) -> None:
    """Validate one `report['review_axis']` payload for a `REVIEW_AXIS_ROLES` dispatch."""
    role_name = str(dispatch.get("role") or "")
    if role_name not in REVIEW_AXIS_ROLES:
        raise CoordinatorError(
            f"role {role_name!r} may not submit review_axis evidence",
            remedy=f"use review_axis only for {', '.join(REVIEW_AXIS_ROLES)}",
        )
    expected_axis = AXIS_BY_ROLE[role_name]
    if not isinstance(review_axis, dict):
        raise CoordinatorError(
            f"review_axis report for {role_name} must be an object",
            remedy="submit report.review_axis as a JSON object for this review axis role",
        )
    reject_aggregate_scores(review_axis, f"{expected_axis} review_axis")
    required = set(_AXIS_REQUIRED_KEYS)
    allowed_optional = set(_AXIS_OPTIONAL_KEYS)
    if expected_axis == "spec" and (
        "criteria" in review_axis
        or (completed and bool(dispatch.get("definition_of_done")))
    ):
        required.add("criteria")
    elif expected_axis == "unslop":
        required.update({"applicability", "visual_evidence"})
    keys = set(review_axis)
    if not required <= keys or (keys - required - allowed_optional):
        raise CoordinatorError(
            f"{expected_axis} review_axis evidence has an invalid schema",
            remedy=f"resubmit review_axis with required keys {', '.join(sorted(required))}",
        )
    if review_axis["axis"] != expected_axis:
        raise CoordinatorError(
            f"review_axis.axis must be {expected_axis!r} for role {role_name!r}",
            remedy=f"set review_axis.axis to {expected_axis!r}",
        )
    recommendation = review_axis.get("recommendation")
    if recommendation is not None and recommendation not in tuple(ReviewRecommendation):
        raise CoordinatorError(
            f"{expected_axis} review_axis recommendation must be accept or retry",
            remedy="set review_axis.recommendation to accept or retry",
        )
    if (
        review_axis["candidate_commit"] != dispatch.get("candidate_commit")
        or review_axis["scope"] != dispatch.get("review_scope")
    ):
        raise CoordinatorError(
            f"{expected_axis} review_axis evidence does not match the approved review brief",
            remedy="regenerate review_axis evidence from the actual candidate_commit and review_scope",
        )
    findings_validator(expected_axis, cast(JsonObject, review_axis))
    for field in ("risks", "blockers"):
        evidence_validator(review_axis[field], f"{expected_axis} review_axis {field}")
    if expected_axis == "spec" and "criteria" in review_axis:
        spec_criteria_validator(cast(JsonObject, review_axis), cast(JsonObject, dispatch))
    elif expected_axis == "unslop":
        _validate_unslop_applicability(
            review_axis, dispatch, completed=completed, worktree=worktree
        )


def is_review_axis_role(role_name: object) -> bool:
    return isinstance(role_name, str) and role_name in REVIEW_AXIS_ROLES


def axis_advances_to_review_chain(batch: Mapping[str, object]) -> bool:
    """Return True when the current flow stage is an axis role whose `on.completed` leads to
    another review axis stage or directly to a `review-gate` stage."""
    contract = batch.get("flow_contract")
    state = batch.get("flow_state")
    if not isinstance(contract, dict) or not isinstance(state, dict):
        return False
    stage_id = state.get("current_stage")
    stages = contract.get("stages")
    if not isinstance(stage_id, str) or not isinstance(stages, dict):
        return False
    stage = stages.get(stage_id)
    if not isinstance(stage, dict) or stage.get("kind") != "role":
        return False
    if stage.get("role") not in REVIEW_AXIS_ROLES:
        return False
    on = stage.get("on")
    target = on.get("completed") if isinstance(on, dict) else None
    if not isinstance(target, str) or target not in stages:
        return False
    target_stage = stages[target]
    if not isinstance(target_stage, dict):
        return False
    if target_stage.get("kind") == "gate" and target_stage.get("gate") == "review-gate":
        return True
    return target_stage.get("kind") == "role" and target_stage.get("role") in REVIEW_AXIS_ROLES


def _required_axis_roles(contract: Mapping[str, object]) -> list[str]:
    stages = contract.get("stages")
    if not isinstance(stages, dict):
        return []
    present = {
        stage.get("role")
        for stage in stages.values()
        if isinstance(stage, dict) and stage.get("kind") == "role"
    }
    return [role for role in REVIEW_AXIS_ROLES if role in present]


def _default_report_loader(root: Path, dispatch_id: str) -> JsonObject:
    from harness.orchestration.ledger.ledger_ops import _records_root
    from harness.orchestration.ledger.repository import read_state_record

    return read_state_record(
        root, _records_root(root) / "reports" / f"{dispatch_id}.json", "review axis report"
    )


def evaluate_review_gate(
    repo: Path,
    root: Path,
    batch: Mapping[str, object],
    *,
    override_warning: bool = False,
    note: str = "none",
    report_loader: Callable[[Path, str], JsonObject] | None = None,
) -> JsonObject:
    """Deterministically evaluate the shared `review-gate` over active single-axis evidence.

    Never collapses axes into an aggregate score. Missing evidence, revision drift, blockers,
    unconfirmed Unslop applicability, missing skip justification, or invalid visual evidence
    always produce outcome `blocked`.
    """
    from harness.orchestration.workflow import flow_execution, rebase

    contract = cast(Mapping[str, object], batch.get("flow_contract") or {})
    state = cast(Mapping[str, object], batch.get("flow_state") or {})
    loader = report_loader or _default_report_loader
    blocking_reasons: list[str] = []
    blocking_details: list[str] = []
    axes_summary: dict[str, JsonObject] = {}
    collected_findings: list[JsonObject] = []
    has_blocker = False
    has_warning_or_retry = False
    unslop_actionable = False

    worktree_raw = batch.get("worktree")
    worktree = Path(worktree_raw) if isinstance(worktree_raw, str) else None
    try:
        head = flow_execution.require_clean_delivery_state(repo, batch)
    except CoordinatorError as exc:
        return {
            "outcome": "blocked",
            "candidate_commit": state.get("candidate_commit"),
            "blocking_reasons": ["revision-mismatch"],
            "blocking_details": [exc.message],
            "axes": axes_summary,
            "findings": [],
        }

    evidence_list = [
        item
        for item in cast(list[object], state.get("delivery_evidence") or [])
        if isinstance(item, Mapping) and item.get("kind") == "review-axis"
    ]
    latest_by_role: dict[str, Mapping[str, object]] = {}
    for item in evidence_list:
        role_name = item.get("role_or_gate")
        if isinstance(role_name, str) and role_name in REVIEW_AXIS_ROLES:
            latest_by_role[role_name] = item

    required_roles = _required_axis_roles(contract)
    finding_number = 1
    expected_scope: list[str] | None = None
    batch_base_sha = rebase.batch_base(repo, cast(JsonObject, batch))
    if isinstance(batch_base_sha, str) and batch_base_sha != head:
        try:
            expected_scope = _changed_files_between(repo, batch_base_sha, head)
        except CoordinatorError:
            expected_scope = None

    for role_name in required_roles:
        axis = AXIS_BY_ROLE[role_name]
        ev = latest_by_role.get(role_name)
        if ev is None:
            blocking_reasons.append("missing-review-axis")
            blocking_details.append(f"missing active {axis} ({role_name}) evidence for {head}")
            continue
        ev_commit = ev.get("candidate_commit")
        dispatch_id = ev.get("dispatch_id")
        if ev_commit != head or not isinstance(dispatch_id, str):
            blocking_reasons.append("revision-mismatch")
            blocking_details.append(
                f"{axis} evidence commit {ev_commit!r} does not match clean HEAD {head}"
            )
            continue
        try:
            report = loader(root, dispatch_id)
        except CoordinatorError as exc:
            blocking_reasons.append("missing-review-axis")
            blocking_details.append(f"cannot load {axis} report {dispatch_id}: {exc.message}")
            continue
        expected_sha = ev.get("report_sha256")
        if isinstance(expected_sha, str) and expected_sha:
            actual_sha = hashlib.sha256(_canonical(report).encode("utf-8")).hexdigest()
            if actual_sha != expected_sha:
                blocking_reasons.append("revision-mismatch")
                blocking_details.append(
                    f"{axis} report {dispatch_id} sha256 mismatch: expected {expected_sha}, got {actual_sha}"
                )
                continue
        review_axis = report.get("review_axis")
        if not isinstance(review_axis, dict):
            blocking_reasons.append("missing-review-axis")
            blocking_details.append(f"{axis} report {dispatch_id} lacks review_axis payload")
            continue
        reject_aggregate_scores(review_axis, f"{axis} review_axis")
        if review_axis.get("candidate_commit") != head:
            blocking_reasons.append("revision-mismatch")
            blocking_details.append(
                f"{axis} report {dispatch_id} candidate_commit {review_axis.get('candidate_commit')!r} != {head}"
            )
            continue
        raw_scope = review_axis.get("scope")
        if expected_scope is not None:
            if not isinstance(raw_scope, list) or sorted(set(str(p) for p in raw_scope)) != sorted(set(expected_scope)):
                blocking_reasons.append("revision-mismatch")
                blocking_details.append(
                    f"{axis} report {dispatch_id} scope does not match diff {batch_base_sha}..{head}"
                )
                continue
        blockers_obj = review_axis.get("blockers")
        report_blockers = report.get("blockers")
        if (
            report.get("outcome") != "completed"
            or (isinstance(blockers_obj, dict) and blockers_obj.get("status") == "present")
            or (isinstance(report_blockers, dict) and report_blockers.get("status") == "present")
        ):
            blocking_reasons.append("axis-blocker")
            blocking_details.append(f"{axis} report {dispatch_id} reported an active blocker")
            continue
        if axis == "unslop":
            app = review_axis.get("applicability")
            if not isinstance(app, dict) or not isinstance(app.get("confirmed"), bool):
                blocking_reasons.append("unconfirmed-applicability")
                blocking_details.append("unslop applicability.confirmed is missing or not a boolean")
                continue
            scope_for_unslop = (
                expected_scope
                if expected_scope is not None
                else (raw_scope if isinstance(raw_scope, list) else [])
            )
            expected_suggested = suggest_unslop_applicability(cast(Sequence[str], scope_for_unslop))
            if app.get("suggested") is not expected_suggested:
                blocking_reasons.append("unconfirmed-applicability")
                blocking_details.append(
                    f"unslop applicability.suggested ({app.get('suggested')!r}) does not match "
                    f"current scope ({expected_suggested!r})"
                )
                continue
            if app["confirmed"] is False:
                justification = app.get("skip_justification")
                if (
                    not isinstance(justification, str)
                    or not justification.strip()
                    or justification.strip().lower() in _SKIP_SENTINELS
                ):
                    blocking_reasons.append("missing-skip-justification")
                    blocking_details.append(
                        "unslop skip lacks a non-empty applicability.skip_justification"
                    )
                    continue
            else:
                ve = review_axis.get("visual_evidence")
                if not isinstance(ve, list) or not ve:
                    blocking_reasons.append("missing-visual-evidence")
                    blocking_details.append(
                        f"unslop review on {head} lacks trustworthy visual_evidence"
                    )
                    continue
                for code, msg in collect_visual_evidence_problems(
                    ve, expected_revision=head, worktree=worktree
                ):
                    blocking_reasons.append(code)
                    blocking_details.append(msg)

        severity = str(review_axis.get("severity") or "none")
        recommendation = review_axis.get("recommendation")
        raw_findings = review_axis.get("findings")
        findings: list[object] = raw_findings if isinstance(raw_findings, list) else []
        axes_summary[axis] = {
            "role": role_name,
            "dispatch_id": dispatch_id,
            "candidate_commit": head,
            "severity": severity,
            "recommendation": recommendation,
            "findings_count": len(findings),
        }
        axis_actionable = False
        if severity == "blocker":
            has_blocker = True
            axis_actionable = True
            if axis == "unslop":
                unslop_actionable = True
        elif severity == "warning" or recommendation == "retry":
            has_warning_or_retry = True
            axis_actionable = True
            if axis == "unslop":
                unslop_actionable = True
        axis_findings: list[JsonObject] = []
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            f_sev = str(finding.get("severity") or "info")
            if f_sev not in {"warning", "blocker"}:
                continue
            axis_actionable = True
            if axis == "unslop":
                unslop_actionable = True
            if f_sev == "blocker":
                has_blocker = True
            else:
                has_warning_or_retry = True
            raw_file = finding.get("file")
            clean_file = raw_file.strip() if isinstance(raw_file, str) and raw_file.strip() else None
            files = [clean_file] if clean_file else []
            evidence_text = str(finding.get("evidence") or "")
            line_val = finding.get("line")
            if clean_file:
                location = (
                    f"{clean_file}:{line_val}"
                    if isinstance(line_val, int) and not isinstance(line_val, bool)
                    else clean_file
                )
                if location not in evidence_text:
                    evidence_text = f"{location}: {evidence_text}" if evidence_text else location
            axis_findings.append(
                {
                    "source": {
                        "kind": "review-finding",
                        "dispatch_id": dispatch_id,
                        "report_sha256": ev.get("report_sha256"),
                        "axis": axis,
                        "severity": f_sev,
                        "candidate_commit": head,
                    },
                    "summary": str(finding.get("summary") or ""),
                    "files": files,
                    "expected_evidence": evidence_text,
                }
            )
        if axis == "spec" and isinstance(review_axis.get("criteria"), list):
            for row in cast(list[object], review_axis["criteria"]):
                if not isinstance(row, dict):
                    continue
                c_status = row.get("status")
                if c_status == "met":
                    continue
                criterion_text = str(row.get("criterion") or "")
                c_evidence = str(row.get("evidence") or "")
                is_env_unverified = (
                    c_status == "unverified" and row.get("unverified_reason") == "environment"
                )
                if is_env_unverified and criterion_text in acceptance_commands.criteria(batch):
                    # The QA stage of the flow runs the command of this criterion (#1715).
                    continue
                axis_actionable = True
                if is_env_unverified:
                    has_warning_or_retry = True
                    c_sev = "warning"
                else:
                    has_blocker = True
                    c_sev = "blocker"
                already_cited = any(
                    criterion_text and criterion_text in str(item.get("summary") or "")
                    for item in axis_findings
                )
                if not already_cited:
                    axis_findings.append(
                        {
                            "source": {
                                "kind": "review-finding",
                                "dispatch_id": dispatch_id,
                                "report_sha256": ev.get("report_sha256"),
                                "axis": axis,
                                "severity": c_sev,
                                "candidate_commit": head,
                            },
                            "summary": f"Spec criterion {c_status}: {criterion_text}".strip(),
                            "files": [],
                            "expected_evidence": c_evidence or f"Verify criterion {criterion_text!r} on a new commit.",
                        }
                    )
        axis_findings.sort(
            key=lambda item: 0 if cast(Mapping[str, object], item["source"])["severity"] == "blocker" else 1
        )
        if axis_actionable and not axis_findings:
            synth_severity = "blocker" if severity == "blocker" else "warning"
            detail_parts = []
            if severity in {"warning", "blocker"}:
                detail_parts.append(f"severity={severity}")
            if recommendation == "retry":
                detail_parts.append("recommendation=retry")
            detail = ", ".join(detail_parts) or "actionable axis verdict"
            axis_findings.append(
                {
                    "source": {
                        "kind": "review-finding",
                        "dispatch_id": dispatch_id,
                        "report_sha256": ev.get("report_sha256"),
                        "axis": axis,
                        "severity": synth_severity,
                        "candidate_commit": head,
                    },
                    "summary": f"{axis} review axis requested changes ({detail}) without itemized findings",
                    "files": [],
                    "expected_evidence": (
                        f"Address the {axis} review feedback from {dispatch_id} ({detail}) "
                        "and verify on a new commit."
                    ),
                }
            )
        for item in axis_findings:
            collected_findings.append({"item_id": f"review-finding-{finding_number}", **item})
            finding_number += 1

    dedup_reasons = list(dict.fromkeys(blocking_reasons))
    if dedup_reasons:
        return {
            "outcome": "blocked",
            "candidate_commit": head,
            "blocking_reasons": dedup_reasons,
            "blocking_details": blocking_details,
            "axes": axes_summary,
            "findings": [],
        }

    gate_stage = flow_execution.current_stage(batch)
    raw_gate_on = gate_stage.get("on") if isinstance(gate_stage, dict) else None
    gate_on = raw_gate_on if isinstance(raw_gate_on, dict) else {}
    if has_blocker or (
        has_warning_or_retry
        and not (override_warning and _non_empty(note) and note.strip().lower() != "none")
    ):
        outcome = (
            "changes_requested_unslop"
            if unslop_actionable and "changes_requested_unslop" in gate_on
            else "changes_requested"
        )
        return {
            "outcome": outcome,
            "candidate_commit": head,
            "blocking_reasons": [],
            "blocking_details": [],
            "axes": axes_summary,
            "findings": collected_findings,
        }
    return {
        "outcome": "approved",
        "candidate_commit": head,
        "blocking_reasons": [],
        "blocking_details": [],
        "axes": axes_summary,
        "findings": [],
    }


def apply_review_gate_decision(
    repo: Path,
    root: Path,
    batch: JsonObject,
    *,
    approved_by: str,
    approved_at: str,
    override_warning: bool = False,
    note: str = "none",
    identity_kind: str | None = None,
    report_loader: Callable[[Path, str], JsonObject] | None = None,
) -> JsonObject:
    """Evaluate and apply a deterministic `review-gate` transition to `batch` (in place)."""
    from harness.orchestration.workflow import flow_execution

    if override_warning and (
        approved_by.startswith("policy:")
        or not _non_empty(note)
        or note.strip().lower() == "none"
    ):
        raise CoordinatorError(
            "review-gate warning override requires a human actor and a non-empty --note",
            remedy="pass --approved-by naming a human approver and --note explaining the override",
        )
    result = evaluate_review_gate(
        repo,
        root,
        batch,
        override_warning=override_warning,
        note=note,
        report_loader=report_loader,
    )
    state = cast(JsonObject, batch["flow_state"])
    outcome = cast(str, result["outcome"])
    stage_id = cast(str, state["current_stage"])
    visit = flow_execution._stage_visit(state, stage_id)
    head = cast(str | None, result.get("candidate_commit"))

    if outcome == "approved":
        state["review_gate_findings"] = []
        if isinstance(head, str):
            flow_execution.record_delivery_evidence(
                batch,
                stage_id=stage_id,
                visit=visit,
                kind="gate",
                role_or_gate="review-gate",
                candidate_commit=head,
                dispatch_id=None,
                report_sha256=None,
                outcome="approved",
                approved_by=approved_by,
                approved_at=approved_at,
            )
    elif outcome in {"changes_requested", "changes_requested_unslop"}:
        flow_execution.supersede_delivery_evidence(
            batch,
            reason="review-gate-changes-requested",
            superseded_at=approved_at,
        )
        state["review_gate_findings"] = list(cast(list[JsonObject], result["findings"]))
    else:
        state["review_gate_findings"] = []

    reason = (
        "; ".join(cast(list[str], result["blocking_reasons"]))
        if outcome == "blocked"
        else None
    )
    adv = flow_execution.advance(
        batch,
        outcome=outcome,
        moment=approved_at,
        approver=approved_by,
        reason=reason,
        note=note,
        gate={"kind": "review-gate", "name": "review-gate"},
        decision="review-gate",
        candidate_commit=head,
        identity_kind=identity_kind,
        repo=repo,
    )
    batch.setdefault("coordinator_decisions", []).append(
        {
            "decision": "flow-gate",
            "approved_by": approved_by,
            "approved_at": approved_at,
            "note": note,
            "dispatch_id": None,
            "outcome": outcome,
            "blocking_reasons": list(cast(list[str], result["blocking_reasons"])),
            "gate": adv["flow_decision"]["gate"],
            "timestamp": adv["flow_decision"]["timestamp"],
            "identity": adv["flow_decision"]["identity"],
            "run_context": adv["flow_decision"]["run_context"],
            "reason": adv["flow_decision"]["reason"],
        }
    )
    return {
        "batch_id": batch["batch_id"],
        "stage_id": stage_id,
        "outcome": outcome,
        "candidate_commit": head,
        "blocking_reasons": result["blocking_reasons"],
        "blocking_details": result["blocking_details"],
        "axes": result["axes"],
        "findings": result["findings"],
        "flow_status": adv["status"],
        "current_stage": adv["current_stage"],
        "next_action": adv["next_action"],
        "halt_reason": adv["halt_reason"],
    }


def decide_review_gate(args: object) -> JsonObject:
    """CLI handler for `coordinator.py batch review-gate` (deterministic, no `--outcome`)."""
    import argparse

    from harness.orchestration.ledger.ledger_ops import (
        _ledger_lock,
        _load_batch,
        _replace_record,
        _state_root,
    )
    from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
    from harness.orchestration.workflow import flow_execution
    from harness.orchestration.workflow.approval import _approval
    from harness.orchestration.workflow.history import _validate_batch_integrity

    ns = cast(argparse.Namespace, args)
    approval = _approval(ns)
    override_warning = bool(getattr(ns, "override_warning", False))
    note = ns.note.strip() if _non_empty(getattr(ns, "note", None)) else "none"
    repo = _repo(ns)
    root = _state_root(ns, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, ns.batch)
        if not flow_execution.has_flow(batch):
            raise CoordinatorError(
                f"batch {ns.batch} is not a flow-graph batch",
                remedy="use batch review-gate only on flow-graph batches with a review-gate stage",
            )
        _validate_batch_integrity(root, batch)
        state = cast(JsonObject, batch["flow_state"])
        if state.get("status") != "running":
            raise CoordinatorError(
                f"flow batch is not running (status={state.get('status')!r})",
                remedy="inspect batch status before running review-gate",
            )
        stage = flow_execution.current_stage(batch)
        stage_id = flow_execution.current_stage_id(batch)
        if stage is None or stage_id is None or stage.get("kind") != "gate" or stage.get("gate") != "review-gate":
            raise CoordinatorError(
                f"current flow stage {stage_id!r} is not a review-gate stage",
                remedy="run sequential review axis stages before calling batch review-gate",
            )
        result = apply_review_gate_decision(
            repo,
            root,
            batch,
            approved_by=approval["approved_by"],
            approved_at=approval["approved_at"],
            override_warning=override_warning,
            note=note,
        )
        _replace_record(ledger, BatchRecord.from_dict(batch))
        return result
