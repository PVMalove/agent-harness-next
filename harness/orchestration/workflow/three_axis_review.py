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

from harness.orchestration.core.constants import (
    AXIS_BY_ROLE,
    FORBIDDEN_AGGREGATE_SCORE_KEYS,
    MAX_CHECK_EVIDENCE_CHARS,
    REVIEW_AXIS_ROLES,
    VISUAL_EVIDENCE_SOURCES,
    ReviewRecommendation,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _non_empty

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
