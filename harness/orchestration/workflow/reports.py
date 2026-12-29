"""What a role reports back, and what the coordinator records from it.

A completion report is immutable evidence: it is validated against the brief it answers, written
once as JSON and Markdown, and never rewritten.  Checkpoints and continuations live here too --
they are the same worker-to-coordinator channel, just before the work is finished.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import re
import uuid
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import cast

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.orchestration import acceptance_commands, mutation_phase, operational_hold
from harness.orchestration.contract import NO_GATE_WORK_ROLES
from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.check_results import parse_check_result
from harness.adapters import modern_web_guidance
from harness.orchestration.core.developer_skill import developer_skill
from harness.orchestration.core.logging_context import (
    extract_enrich_fields,
    log_context,
    log_guard_event,
)
from harness.orchestration.core.report_evidence import evidence_text, validate_evidence
from harness.orchestration.core.config import (
    _adaptive_continuation_policy,
    _context_advisory,
    _continuation_policy,
    _execution_policy,
    _reject_sensitive,
)
from harness.orchestration.core.constants import (
    RUNNER_OWNED_ROLES,
    PLANNING_ROLES,
    BATCH_WRITER_ROLES,
    CHECKED_ITEM_OPTIONAL_FIELDS,
    CHECKED_ITEM_REQUIRED_FIELDS,
    CHECKED_ITEM_STATUSES,
    CHECKPOINT_INPUT_FIELDS,
    CHECKPOINT_NO_CONTEXT_PACKAGE,
    CONTINUATION_DECISIONS,
    CONTINUATION_FACTS_FIELDS,
    FINDING_SEVERITIES,
    INCOMPLETE_ITEM_FIELDS,
    INCOMPLETE_ITEM_OPTIONAL_FIELDS,
    INCOMPLETE_ITEM_TARGET_ROLES,
    LIVE_DISPATCH_STATES,
    MAX_CHECK_EVIDENCE_CHARS,
    PLANNED_TRIGGER_KINDS,
    PLANNED_TRIGGER_THRESHOLD_KEY,
    QA_ARTIFACT_FIELDS,
    QA_CODE_CHECKS_STARTED,
    QA_DIAGNOSIS_CATEGORIES,
    QA_DIAGNOSIS_FIELDS,
    QA_NOT_RUN_RESULT,
    QA_STAGE_ENTRY_FIELDS,
    QA_STAGE_ENTRY_OPTIONAL_FIELDS,
    QA_STAGE_DOMAINS,
    QA_PRIMARY_STAGE_NAMES,
    QA_STAGE_NAMES,
    QA_STAGES_FIELDS,
    QA_STAGES_OPTIONAL_FIELDS,
    RATE_LIMIT_RESUME_DECISIONS,
    RATE_LIMIT_TERMINATION_REASONS,
    REPORT_CHECK_OPTIONAL_FIELDS,
    REPORT_CHECK_REQUIRED_FIELDS,
    REPORT_CHECK_RESULTS,
    REPORT_FIELDS,
    REPORT_OPTIONAL_FIELDS,
    REPORT_OUTCOMES,
    REVIEW_AXIS_ROLES,
    REVIEW_FINDING_OPTIONAL_FIELDS,
    REVIEW_FINDING_REQUIRED_FIELDS,
    SPEC_CRITERION_STATUSES,
    SPEC_UNVERIFIED_REASONS,
    REVIEW_SEVERITIES,
    TELEMETRY_FIELDS,
    TELEMETRY_SESSION_KINDS,
    TOOLING_BLOCKER_FIELDS,
    TOOLING_BLOCKER_UNCOMMITTED_FIELD,
    ReviewRecommendation,
)
from harness.orchestration.core.git_utils import (
    _candidate_commit,
    _changed_files_between,
    _commit_changed_files,
    _git_is_ancestor,
)
from harness.orchestration.core.system_fields import EXACT_SPELLING, near_miss
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _moment,
    _non_empty,
    _read_object,
    _repo,
    _safe_id,
    _sanitise,
    _strings,
)
from harness.orchestration.core.workspace import (
    _agent_authored_file,
    _agent_inbox,
    _reject_non_english,
)
from harness.orchestration.ledger.ledger_ops import (
    read_state_record,
    _ledger_lock,
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _records_root,
    _replace_record,
    _state_root,
    _write_exclusive,
    _write_record,
    _write_text_exclusive,
    persist_writes,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    CheckpointRecord,
    DispatchStatusRecord,
    LedgerError,
    LifecycleLedger,
)
from harness.orchestration.runtime_attestation import (
    AttestationError,
    requires_attestation,
)
from harness.orchestration.runtime_attestation import (
    attest as attest_runtime_worktree,
)
from harness.orchestration.workflow import carried_items
from harness.orchestration.workflow import failure_domains
from harness.orchestration.workflow import pr_preparation
from harness.orchestration.workflow import three_axis_review
from harness.orchestration.workflow.fix_forward import FixForwardHistory
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow import red_test
from harness.orchestration.workflow import rebase
from harness.orchestration.workflow import rebaser
from harness.orchestration.workflow import resolver_state
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow.approval import (
    _approval,
)
from harness.orchestration.workflow.history import (
    _dispatch_entry,
    _latest_checkpoint_for_dispatch,
    _latest_context_package,
    _live_status,
    _validate_batch_integrity,
    _validate_dispatch,
)
from harness.orchestration.workflow import risk
from harness.orchestration.workflow.models import (
    ReportSubmissionSummary as ReportSubmissionSummary,
)
from harness.orchestration.workflow.risk import (
    _risk_triggers,
    _validate_trigger_names,
)

_logger = logging.getLogger(__name__)
_SOURCE_CONTEXT = "harness.orchestration.workflow.reports"

# The one write role whose change outside write_paths is a warning, not a rejection (issue #633).
SCOPE_WARNING_ROLE = "developer"


def _bind_reassessment(
    repo: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    was_retry: bool,
    retry_candidate: str | None,
) -> None:
    """Bind a completed or blocked writer report to the batch's risk-reassessment state (issue #781).

    The report escalates the triggers it names (a retry inherits the batch's earlier ones); the new
    state is decided by ``risk.next_after_writer_report`` and checked before anything is written."""
    triggers: list[str] = []
    if dispatch["role"] in BATCH_WRITER_ROLES and "risk_triggers" in report:
        triggers = _validate_trigger_names(
            report["risk_triggers"],
            "completion report risk_triggers",
            _risk_triggers(repo),
        )
        if not triggers and was_retry:
            triggers = sorted(
                {
                    trigger
                    for escalation in batch.get("risk_escalations", [])
                    for trigger in escalation.get("triggers", [])
                }
            )
    fields = risk.reassessment_fields(batch)
    before = risk.reassessment_state(batch)
    candidate = (
        retry_candidate or _candidate_commit(repo, report["commit_sha"])
        if triggers or before.kind != risk.IDLE
        else ""
    )
    after = risk.next_after_writer_report(before, candidate, tuple(triggers))
    proposed = dict(batch)
    risk.apply_reassessment(proposed, after)
    risk.require_legal_reassessment(fields, proposed, risk.WRITER_REPORT)
    if triggers or (after.triggers and after != before):
        batch.setdefault("risk_escalations", []).append(
            {
                "dispatch_id": dispatch["dispatch_id"],
                "candidate_commit": candidate,
                "triggers": list(after.triggers),
            }
        )
    if after != before or "risk_triggers" in report:
        risk.apply_reassessment(batch, after)


def _continuation_counts(batch: JsonObject, dispatch_id: str) -> tuple[int, int]:
    decisions = [
        decision
        for decision in batch.get("coordinator_decisions", [])
        if decision.get("dispatch_id") == dispatch_id
        and decision.get("decision") in CONTINUATION_DECISIONS
    ]
    automatic = sum(
        1
        for decision in decisions
        if decision.get("decision") in RATE_LIMIT_RESUME_DECISIONS
    )
    return len(decisions), automatic


def self_report_dispatch(args: argparse.Namespace) -> JsonObject:
    """Compare the model a dispatched role is actually running against its immutable brief.

    A mismatch blocks the dispatch here, at first contact, instead of letting a misconfigured
    worker spend the coordinator's budget producing nothing."""
    repo = _repo(args)
    root = _state_root(args, repo)
    reported = args.model.strip() if _non_empty(args.model) else ""
    if not reported:
        raise CoordinatorError(
            "a model self-report must name the actually active model",
            remedy="pass --model naming the model actually running this session",
        )
    return record_self_report(
        repo, root, args.dispatch, reported, getattr(args, "worktree", None)
    )


def record_self_report(
    repo: Path,
    root: Path,
    dispatch_id: str,
    reported: str,
    supplied_worktree: str | None,
    *,
    source: str | None = None,
    evidence: JsonObject | None = None,
    block: bool = True,
) -> JsonObject:
    """Record the model and checkout a worker runs in, and block the dispatch on a mismatch.

    The worker reports them itself (``dispatch self-report``); a container worker, which has no
    runtime socket, is reported by the host coordinator from its event stream and its plan
    (``source``, with the launch ``evidence``; #1014, ADR 0025). Both take the same checks.

    ``block=False`` records a mismatch without blocking: the store refuses ``blocked`` while the
    execution of a supervised dispatch runs, so its state waits for the exit (ADR 0021)."""
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch, status = _live_status(root, dispatch_id)
        operational_hold.require_no_hold(root, dispatch["batch_id"])
        progress = dispatch.get("preserved_progress")
        if (
            progress is not None
            and not status.get("model_self_report")
            and status.get("last_event") != "resumed"
        ):
            from harness.orchestration.workflow import preserved_progress

            batch = _load_batch(root, dispatch["batch_id"])
            _validate_batch_integrity(root, batch)
            preserved_progress.require_current(repo, root, batch, progress)
        expected = dispatch["resolved_model"]
        model_matched = reported == expected
        attestation: JsonObject | None = None
        worktree_matched = True
        if requires_attestation(dispatch):
            if not _non_empty(supplied_worktree):
                worktree_matched = False
                attestation = {
                    "match": False,
                    "error": "runtime worktree attestation is required",
                }
            else:
                try:
                    startup = {
                        **dispatch,
                        **(
                            {"worker_worktree": status["worker_worktree"]}
                            if status.get("worker_worktree")
                            else {}
                        ),
                    }
                    if status.get("last_event") == "resumed":
                        batch = _load_batch(root, dispatch["batch_id"])
                        _validate_batch_integrity(root, batch)
                        if any(
                            c["dispatch_id"] == dispatch["dispatch_id"]
                            for c in batch.get("checkpoints", [])
                        ):
                            checkpoint = _latest_checkpoint_for_dispatch(
                                root, batch, dispatch["dispatch_id"]
                            )
                        else:
                            from harness.orchestration.workflow import (
                                startup as startup_evidence,
                            )

                            checkpoint = startup_evidence.recorded(
                                root, batch, dispatch["dispatch_id"]
                            )
                        # The approved continuation starts at recorded progress. Keep the
                        # original snapshot for the full dispatch's commit-plan evidence.
                        startup = {
                            **startup,
                            "snapshot_commit": checkpoint["commit_sha"],
                        }
                    attestation = {
                        "match": True,
                        **attest_runtime_worktree(repo, startup, supplied_worktree),
                    }
                except AttestationError as exc:
                    worktree_matched = False
                    attestation = {"match": False, "error": str(exc)}
        matched = model_matched and worktree_matched
        moment = utils._now()
        if matched:
            status["state"] = "working"
        elif block:
            status["state"] = "blocked"
        status["updated_at"] = moment
        status["heartbeat_at"] = moment
        # A record without ``source`` is the worker's own report.
        origin: JsonObject = {"source": source} if source else {}
        status["model_self_report"] = {
            "reported_model": reported,
            "expected_model": expected,
            "match": model_matched,
            "reported_at": moment,
            **origin,
        }
        if attestation is not None:
            status["worktree_attestation"] = {
                **attestation,
                "reported_at": moment,
                **origin,
                **({"container": evidence} if evidence is not None else {}),
            }
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
        if not matched and block:
            batch = _load_batch(root, dispatch["batch_id"])
            for entry in batch.get("dispatches", []):
                if entry["dispatch_id"] == dispatch["dispatch_id"]:
                    entry["state"] = "blocked"
            batch["state"] = "blocked"
            _safe_id(batch["batch_id"], "batch")
            _replace_record(ledger, BatchRecord.from_dict(batch))
    if not matched:
        mismatch = []
        if not model_matched:
            mismatch.append(
                f"running {reported!r} but approved brief resolved {expected!r}"
            )
        if not worktree_matched:
            if attestation is None:
                raise CoordinatorError(
                    "a mismatched worktree recorded no attestation",
                    remedy=INTERNAL_INVARIANT_REMEDY,
                )
            mismatch.append(str(attestation["error"]))
        raise CoordinatorError(
            "dispatch "
            + "; ".join(mismatch)
            + "; the dispatch is blocked and needs a new coordinator decision",
            remedy="resolve the listed mismatch(es) and get a fresh coordinator decision before continuing this dispatch",
        )
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "state": "working",
        "model": reported,
        "worktree": attestation.get("worktree") if attestation else None,
    }


def heartbeat_dispatch(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    root = _state_root(args, repo)
    note = args.note.strip() if _non_empty(args.note) else "none"
    _reject_sensitive({"note": note}, "dispatch heartbeat")
    context_tokens = args.context_tokens
    context_source = args.context_source
    if (context_tokens is None) != (context_source is None):
        raise CoordinatorError(
            "--context-tokens and --context-source must be given together",
            remedy="pass --context-tokens together with --context-source",
        )
    if context_tokens is not None and (
        isinstance(context_tokens, bool)
        or not isinstance(context_tokens, int)
        or context_tokens < 0
    ):
        raise CoordinatorError(
            "--context-tokens must be a non-negative integer",
            remedy="pass --context-tokens as a non-negative integer",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch, status = _live_status(root, args.dispatch)
        moment = utils._now()
        status["updated_at"] = moment
        status["heartbeat_at"] = moment
        status["heartbeat_note"] = _sanitise(note)[:240]
        if context_tokens is not None:
            status["context_tokens"] = context_tokens
            status["context_source"] = context_source
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
    result = {
        "dispatch_id": dispatch["dispatch_id"],
        "state": status["state"],
        "heartbeat_at": moment,
    }
    if context_tokens is not None:
        result["context_tokens"] = context_tokens
        result["context_source"] = context_source
    return result


def rate_limited_dispatch(args: argparse.Namespace) -> JsonObject:
    """Record a provider 429 without model-side polling or a lost checkpoint."""
    repo = _repo(args)
    root = _state_root(args, repo)
    retry_after = (
        args.retry_after_seconds
        if args.retry_after_seconds is not None
        else _execution_policy(core_config._config(repo))["rate_limit_retry_seconds"]
    )
    if (
        isinstance(retry_after, bool)
        or not isinstance(retry_after, int)
        or retry_after < 1
    ):
        raise CoordinatorError(
            "retry-after-seconds must be a positive integer",
            remedy="pass --retry-after-seconds as a positive integer",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, args.dispatch)
        batch = _load_batch(root, dispatch["batch_id"])
        _validate_batch_integrity(root, batch)
        status = _load_dispatch_status(root, dispatch["dispatch_id"])
        entry = _dispatch_entry(batch, dispatch["dispatch_id"])
        if (
            entry
            and entry.get("state") == "rate_limited"
            and status.get("state") == "rate_limited"
        ):
            return {
                "dispatch_id": dispatch["dispatch_id"],
                "event": "rate_limited",
                "retry_not_before": status["retry_not_before"],
            }
        has_checkpoint = any(
            c["dispatch_id"] == dispatch["dispatch_id"]
            for c in batch.get("checkpoints", [])
        )
        startup_point = None
        if has_checkpoint:
            _latest_checkpoint_for_dispatch(root, batch, dispatch["dispatch_id"])
        else:
            from harness.orchestration.workflow import startup

            startup_point = startup.point(repo, root, batch, dispatch)
        if (
            not entry
            or entry.get("state")
            not in ({"checkpointed"} if has_checkpoint else {"dispatched"})
            or status.get("state")
            not in ({"checkpointed"} if has_checkpoint else {"dispatched", "working"})
        ):
            raise CoordinatorError(
                "rate_limited requires a checkpointed write dispatch",
                remedy="only mark a checkpointed write dispatch as rate-limited",
            )
        retry_not_before = (
            datetime.now(UTC) + timedelta(seconds=retry_after)
        ).isoformat()
        status.update(
            {
                "state": "rate_limited",
                "updated_at": utils._now(),
                "retry_not_before": retry_not_before,
                "last_event": "rate_limited",
            }
        )
        entry["state"] = "rate_limited"
        if startup_point is not None and startup_point not in batch.get(
            "startup_evidence", []
        ):
            batch.setdefault("startup_evidence", []).append(startup_point)
        batch.setdefault("liveness_events", []).append(
            {
                "dispatch_id": dispatch["dispatch_id"],
                "event": "rate_limited",
                "recorded_at": utils._now(),
                "retry_not_before": retry_not_before,
            }
        )
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
        _safe_id(batch["batch_id"], "batch")
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision=startup.audit(startup_point)
            if startup_point is not None
            else None,
        )
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "event": "rate_limited",
        "retry_not_before": retry_not_before,
    }


def record_telemetry(args: argparse.Namespace) -> JsonObject:
    """Attach source-observed worker/coordinator metrics to the batch audit trail.

    Missing provider fields stay ``null`` rather than becoming estimated zeroes. This command is
    intentionally data-only: it cannot alter role state, scheduling, approvals or model routing.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    payload = _read_object(Path(args.file), "telemetry payload")
    if set(payload) != TELEMETRY_FIELDS:
        raise CoordinatorError(
            "telemetry payload schema mismatch",
            remedy="the telemetry payload schema is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    _reject_sensitive(payload, "telemetry payload")
    if payload["session_kind"] not in TELEMETRY_SESSION_KINDS:
        raise CoordinatorError(
            "telemetry session_kind must be worker or coordinator",
            remedy="set session_kind to 'worker' or 'coordinator'",
        )
    if not _non_empty(payload["restart_reason"]) or not _non_empty(
        payload["recorded_at"]
    ):
        raise CoordinatorError(
            "telemetry restart_reason and recorded_at must be non-empty strings",
            remedy="set restart_reason and recorded_at to non-empty strings",
        )
    _moment(payload["recorded_at"], "telemetry recorded_at")
    for field in TELEMETRY_FIELDS - {
        "dispatch_id",
        "session_kind",
        "restart_reason",
        "recorded_at",
    }:
        value = payload[field]
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise CoordinatorError(
                f"telemetry {field} must be a non-negative integer or null",
                remedy=f"pass telemetry {field} as a non-negative integer or omit it",
            )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, payload["dispatch_id"])
        batch = _load_batch(root, dispatch["batch_id"])
        _validate_batch_integrity(root, batch)
        record = dict(payload)
        record["telemetry_id"] = f"telemetry-{uuid.uuid4()}"
        record["record_sha256"] = hashlib.sha256(
            _canonical(record).encode("utf-8")
        ).hexdigest()
        batch.setdefault("telemetry", []).append(record)
        _safe_id(batch["batch_id"], "batch")
        _replace_record(ledger, BatchRecord.from_dict(batch))
    advisory = _context_advisory(
        core_config._config(repo), payload["max_context_tokens"]
    )
    return {
        "telemetry_id": record["telemetry_id"],
        "dispatch_id": payload["dispatch_id"],
        "context_advisory": advisory,
    }


def _validate_checkpoint(
    checkpoint: JsonObject,
    dispatch: JsonObject,
    role: JsonObject,
    repo: Path,
    base_commit: str | None,
    root: Path,
    batch: JsonObject,
) -> None:
    _reject_sensitive(checkpoint, "checkpoint")
    if set(checkpoint) != CHECKPOINT_INPUT_FIELDS:
        raise CoordinatorError(
            "checkpoint schema mismatch",
            remedy="the checkpoint schema is malformed -- " + INTERNAL_INVARIANT_REMEDY,
        )
    if checkpoint["dispatch_id"] != dispatch["dispatch_id"]:
        raise CoordinatorError(
            "checkpoint dispatch_id does not match the dispatched role",
            remedy="the checkpoint dispatch_id does not match the dispatched role -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if role["mode"] != "write":
        raise CoordinatorError(
            "a checkpoint is only valid for a write role; a read-only role cannot span multiple worker sessions",
            remedy="only checkpoint a write role; a read-only role completes in a single worker session",
        )
    for field in ("risks", "blockers"):
        validate_evidence(checkpoint[field], f"checkpoint {field}")
    commit_sha = checkpoint["commit_sha"]
    if (
        not isinstance(commit_sha, str)
        or re.fullmatch(r"[0-9a-fA-F]{7,64}", commit_sha) is None
    ):
        raise CoordinatorError(
            "checkpoint requires a commit_sha",
            remedy="pass a commit_sha in the checkpoint payload",
        )
    changed_files = _strings(
        checkpoint["changed_files"], "checkpoint changed_files", allow_empty=True
    )
    paths = dispatch["write_paths"]
    for changed_file in changed_files:
        normalized = changed_file.replace("\\", "/")
        if (
            normalized.startswith("/")
            or ".." in Path(normalized).parts
            or not any(fnmatchcase(normalized, pattern) for pattern in paths)
        ):
            raise CoordinatorError(
                "checkpoint changed_files must remain inside the approved scope",
                remedy="keep checkpoint changed_files inside the brief's write_paths",
            )
    resolved = _candidate_commit(repo, commit_sha)
    actual_files = (
        _changed_files_between(repo, base_commit, resolved)
        if base_commit
        else _commit_changed_files(repo, resolved)
    )
    if actual_files != changed_files:
        raise CoordinatorError(
            "checkpoint changed_files must exactly match commit_sha",
            remedy="regenerate changed_files from the actual diff at commit_sha",
        )
    remaining = _strings(
        checkpoint["remaining_definition_of_done"],
        "checkpoint remaining_definition_of_done",
        allow_empty=True,
    )
    if not set(remaining) <= set(dispatch["definition_of_done"]):
        raise CoordinatorError(
            "checkpoint remaining_definition_of_done must be drawn from the dispatch definition_of_done",
            remedy="only list remaining_definition_of_done items that are part of the dispatch's own definition_of_done",
        )
    passing_checks = checkpoint["passing_checks"]
    if not isinstance(passing_checks, list):
        raise CoordinatorError(
            "checkpoint passing_checks must be a list",
            remedy="set passing_checks to a list",
        )
    for check in passing_checks:
        if not isinstance(check, dict) or set(check) != {
            "command",
            "result",
            "evidence",
        }:
            raise CoordinatorError(
                "checkpoint passing_checks has an invalid entry",
                remedy="fix the malformed passing_checks entry",
            )
        if not all(
            _non_empty(check[field]) for field in ("command", "result", "evidence")
        ):
            raise CoordinatorError(
                "checkpoint passing_checks entries must contain text evidence",
                remedy="each passing_checks entry must contain text evidence of the check result",
            )
        if check["command"] not in dispatch["verification_commands"]:
            raise CoordinatorError(
                "checkpoint passing_checks must reference an approved verification command",
                remedy="each passing_checks entry must reference one of the dispatch's approved verification commands",
            )
    package = _latest_context_package(root, batch)
    if package is None:
        if checkpoint["context_package_id"] != CHECKPOINT_NO_CONTEXT_PACKAGE:
            raise CoordinatorError(
                "checkpoint context_package_id must be the no-package sentinel; "
                "the batch has no registered context package",
                remedy="leave checkpoint context_package_id as the no-package sentinel; this batch has no registered context package",
            )
    elif checkpoint["context_package_id"] != package["context_package_id"]:
        raise CoordinatorError(
            "checkpoint context_package_id must reference the batch's latest registered context package",
            remedy="reference the batch's latest registered context package, or omit context_package_id",
        )


def _checkpoint_base(
    repo: Path, root: Path, batch: JsonObject, dispatch: JsonObject, commit_sha: object
) -> str | None:
    """The commit a checkpoint's ``changed_files`` are measured from: the one the dispatch's
    completion report is measured from (``rebase.report_base``), or the rebase target the report
    must contain (``rebase.required_target``) once the checkpointed commit contains it, so upstream files
    a moved integration base brought in are never attributed to the ticket."""
    target = rebase.required_target(batch, dispatch)
    if target is not None:
        try:
            if _git_is_ancestor(repo, target, _candidate_commit(repo, commit_sha)):
                return target
        except CoordinatorError:
            # An unresolvable commit_sha keeps the report base: _validate_checkpoint refuses it.
            pass
    return rebase.report_base(repo, root, batch, dispatch)


def _require_no_hold_keeping(
    root: Path, ledger: LifecycleLedger, dispatch: JsonObject, submitted: JsonObject
) -> None:
    """Refuse a report or checkpoint of a held batch.  The refused submission is kept first as
    unaccepted evidence -- no report, checkpoint or decision -- so the worker's output outlives
    the hold, and the refusal names where it is."""
    from harness.orchestration.pinned_configuration import capture_unaccepted

    try:
        operational_hold.require_no_hold(root, dispatch["batch_id"])
    except operational_hold.OperationalHoldError as exc:
        path = capture_unaccepted(root, dispatch, submitted, exc)
        persist_writes(ledger)
        exc.remedy = f"{exc.remedy}; unaccepted evidence: {path}"
        raise


def checkpoint_dispatch(args: argparse.Namespace) -> JsonObject:
    """Record a non-terminal checkpoint for an in-flight write-role dispatch so its worker session
    can end here and a fresh session can resume the same dispatch later.

    A checkpoint is deliberately not a completion report: it never touches the outcome enum or the
    reporting path, and it is rejected outright for a read-only role, which may never span more
    than one worker session."""
    repo = _repo(args)
    root = _state_root(args, repo)
    checkpoint = _read_object(
        _agent_authored_file(repo, args.file, "a checkpoint"), "checkpoint"
    )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch, status = _live_status(root, cast(str, checkpoint.get("dispatch_id")))
        batch = _load_batch(root, dispatch["batch_id"])
        _require_no_hold_keeping(root, ledger, dispatch, checkpoint)
        from harness.orchestration.pinned_configuration import (
            read_snapshot,
            capture_unaccepted,
        )

        try:
            _validate_batch_integrity(root, batch)
            pinned = read_snapshot(dispatch)
            _validate_dispatch(repo, pinned["config"], root, batch, dispatch)
        except CoordinatorError as exc:
            path = capture_unaccepted(root, dispatch, checkpoint, exc)
            raise CoordinatorError(
                exc.message, remedy=f"{exc.remedy}; unaccepted evidence: {path}"
            ) from exc
        role = pinned["role"]
        entry = _dispatch_entry(batch, dispatch["dispatch_id"])
        if not entry or entry.get("state") != "dispatched":
            raise CoordinatorError(
                "a checkpoint requires a dispatched role",
                remedy="only checkpoint a dispatched role",
            )
        self_report = status.get("model_self_report")
        if not isinstance(self_report, dict) or self_report.get("match") is not True:
            raise CoordinatorError(
                "a dispatched role must confirm its active model before checkpointing",
                remedy="pass --model naming the model actually running this session before checkpointing",
            )
        _validate_checkpoint(
            checkpoint,
            dispatch,
            role,
            repo,
            _checkpoint_base(repo, root, batch, dispatch, checkpoint.get("commit_sha")),
            root,
            batch,
        )
        record = {
            "checkpoint_id": f"checkpoint-{uuid.uuid4()}",
            "batch_id": batch["batch_id"],
            "created_at": utils._now(),
            **checkpoint,
        }
        _safe_id(record["checkpoint_id"], "checkpoint")
        _write_record(ledger, CheckpointRecord.from_dict(record))
        entry["state"] = "checkpointed"
        # Batch-level pointer, the same ownership pattern as risk_assessments/context_packages;
        # dispatch_id is carried alongside since a checkpoint is dispatch-scoped, not batch-scoped.
        batch.setdefault("checkpoints", []).append(
            {
                "checkpoint_id": record["checkpoint_id"],
                "dispatch_id": dispatch["dispatch_id"],
                "record_sha256": hashlib.sha256(
                    _canonical(record).encode("utf-8")
                ).hexdigest(),
            }
        )
        _safe_id(batch["batch_id"], "batch")
        _replace_record(ledger, BatchRecord.from_dict(batch))
        moment = utils._now()
        status.update({"state": "checkpointed", "updated_at": moment})
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "state": "checkpointed",
        "checkpoint_id": record["checkpoint_id"],
    }


def _authorize_rate_limit_continuation(termination_reason: str) -> JsonObject:
    return {
        "decision": "continue-automatic",
        "approved_by": "runtime-adapter",
        "approved_at": utils._now(),
        "note": f"termination_reason={termination_reason}",
    }


def _authorize_planned_continuation(
    config: JsonObject,
    dispatch: JsonObject,
    checkpoint: JsonObject,
    args: argparse.Namespace,
    batch: JsonObject | None = None,
) -> JsonObject:
    """A planned trigger (context limit, N TDD cycles, a large failure log, or a completed
    vertical slice) is a safe-default-toward-approval path: it always requires the same explicit
    coordinator decision an accept/retry/block/fail already does, reusing that record type rather
    than inventing a new one. Under ``approval_policy: auto`` the policy gives that decision when
    no approval is passed (issue #643); the answer to a resolver's options stays a human's."""
    trigger = args.trigger.strip() if _non_empty(args.trigger) else ""
    if trigger not in PLANNED_TRIGGER_KINDS:
        raise CoordinatorError(
            "a continuation without a recognized rate-limit termination reason is a planned trigger and "
            f"requires --trigger to be one of {sorted(PLANNED_TRIGGER_KINDS)}",
            remedy="pass --trigger naming one of the configured planned-trigger kinds",
        )
    threshold_key = PLANNED_TRIGGER_THRESHOLD_KEY.get(trigger)
    if threshold_key is not None:
        threshold = _adaptive_continuation_policy(config)[threshold_key]
        measured = args.measured_value
        if (
            isinstance(measured, bool)
            or not isinstance(measured, int)
            or measured < threshold
        ):
            raise CoordinatorError(
                f"planned trigger {trigger!r} requires --measured-value at least the configured "
                f"threshold ({threshold})",
                remedy=f"pass --measured-value >= {threshold} for planned trigger {trigger!r}",
            )
    _check_continuation_facts_unchanged(dispatch, checkpoint, args)
    if (
        batch is not None
        and trigger != "human-decision"
        and not _non_empty(getattr(args, "approved_by", None))
        and not _non_empty(getattr(args, "approved_at", None))
        and approvals.auto_active(config, batch)
    ):
        approval = {"approved_by": approvals.AUTO_APPROVER, "approved_at": utils._now()}
    else:
        approval = _approval(args)
    return {
        "decision": "continue",
        "approved_by": approval["approved_by"],
        "approved_at": approval["approved_at"],
        "note": args.note.strip()
        if _non_empty(args.note)
        else f"planned trigger: {trigger}",
    }


def _check_continuation_facts_unchanged(
    dispatch: JsonObject,
    checkpoint: JsonObject,
    args: argparse.Namespace,
) -> None:
    """Reject a continuation whose recorded facts show scope, Definition of Done, risks, or
    dependencies changed since the checkpoint (Issue #140's continuation-authorization contract).
    The coordinator must restate those facts explicitly -- a mismatch means real drift, not
    something the coordinator can wave through, so it must close the dispatch and open a new one
    through ordinary approval instead. Blockers are deliberately not compared here: unlike the
    other four, their wording can legitimately evolve session to session without the underlying
    scope, DoD, risks or dependencies having changed at all."""
    if not _non_empty(getattr(args, "file", None)):
        raise CoordinatorError(
            "a planned-trigger continuation requires --file restating the current remaining "
            "Definition of Done, risks and dependencies",
            remedy="pass --file with the continuation facts (remaining Definition of Done, risks and dependencies)",
        )
    facts = _read_object(Path(args.file).resolve(), "continuation facts")
    _reject_sensitive(facts, "continuation facts")
    if set(facts) != CONTINUATION_FACTS_FIELDS:
        raise CoordinatorError(
            "continuation facts schema mismatch",
            remedy="the continuation facts schema is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if facts["dispatch_id"] != dispatch["dispatch_id"]:
        raise CoordinatorError(
            "continuation facts dispatch_id does not match the dispatched role",
            remedy="the continuation facts dispatch_id does not match the dispatched role -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    validate_evidence(facts["risks"], "continuation facts risks")
    unchanged = (
        facts["remaining_definition_of_done"]
        == checkpoint["remaining_definition_of_done"]
        and facts["risks"] == checkpoint["risks"]
        and facts["dependencies"] == dispatch["dependencies"]
    )
    if not unchanged:
        raise CoordinatorError(
            "continuation facts differ from the checkpointed remaining Definition of Done, risks "
            "or dependencies; close this dispatch and open a new one through ordinary approval instead "
            "of resuming it",
            remedy="open a new dispatch through ordinary approval instead of resuming one whose scope has drifted",
        )


def resume_dispatch(args: argparse.Namespace) -> JsonObject:
    """Start a new worker session at a checkpoint or proven startup SHA, under the same ID.

    The resumed session is put through the exact same liveness contract as a first session: its
    prior model self-report is discarded, so `dispatch self-report` and `dispatch heartbeat` are
    both mandatory again before any further checkpoint or completion report.

    Continuation authorization (Issue #140): a runtime adapter reporting a recognized rate-limit
    termination reason authorizes the new session automatically, without a new human/coordinator
    decision. Anything else -- no reason, or one this coordinator does not recognize -- is treated
    as a planned trigger and requires the existing coordinator-decision approval, with its recorded
    facts checked against the checkpoint for drift."""
    # Only an exact spelling is recognized: a variant of one is refused before anything is read,
    # and any other text stays an unrecognized diagnostic, kept as it was given.
    termination_reason = (
        args.termination_reason if isinstance(args.termination_reason, str) else ""
    )
    if exact := near_miss(termination_reason, RATE_LIMIT_TERMINATION_REASONS):
        raise CoordinatorError(
            f"--termination-reason {termination_reason!r} is not a recognized rate-limit "
            f"reason; write exactly {' or '.join(map(repr, exact))}",
            remedy="pass --termination-reason as exactly one of: "
            + ", ".join(sorted(RATE_LIMIT_TERMINATION_REASONS))
            + f" ({EXACT_SPELLING}), or pass --trigger for a planned continuation",
        )
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, args.dispatch)
        # A resumed developer reads the installed skill again: refuse before any ledger change.
        skill = developer_skill(repo) if dispatch.get("role") == "developer" else None
        mwg_cli: JsonObject | None = None
        if modern_web_guidance.requires_mwg(dispatch):
            try:
                mwg_cli = modern_web_guidance.handoff_metadata(
                    modern_web_guidance.verify_cli(repo)
                )
            except modern_web_guidance.ModernWebGuidanceError as exc:
                raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        batch = _load_batch(root, dispatch["batch_id"])
        _validate_batch_integrity(root, batch)
        if batch["state"] in {"paused", "blocked", "failed"}:
            raise CoordinatorError(
                "batch stop must be recovered before continuing a session",
                remedy="use human batch resume-stop or batch rewind before dispatch resume",
            )
        config = core_config._config(repo)
        _validate_dispatch(repo, config, root, batch, dispatch)
        status = _load_dispatch_status(root, dispatch["dispatch_id"])
        entry = _dispatch_entry(batch, dispatch["dispatch_id"])
        resumable_rate_limit = (
            entry
            and entry.get("state") == "rate_limited"
            and status.get("state") == "rate_limited"
        )
        startup_restart = (
            getattr(args, "trigger", None) == "startup-failure"
            and entry is not None
            and entry.get("state") == "dispatched"
            and status.get("state") in LIVE_DISPATCH_STATES
            and not (
                status.get("last_event") == "resumed"
                and not status.get("model_self_report")
            )
            and not any(
                c["dispatch_id"] == dispatch["dispatch_id"]
                for c in batch.get("checkpoints", [])
            )
        )
        if (
            not entry
            or (
                entry.get("state") != "checkpointed"
                and not resumable_rate_limit
                and not startup_restart
            )
            or (
                status.get("state") != "checkpointed"
                and not resumable_rate_limit
                and not startup_restart
            )
        ):
            raise CoordinatorError(
                "only a checkpointed or rate-limited dispatch may start a new worker session",
                remedy="use a recorded checkpoint or 429; before the first checkpoint, --trigger startup-failure requires --runtime-stopped, unchanged facts and human approval",
            )
        continuation_policy = _continuation_policy(config)
        continuation_count, rate_limit_count = _continuation_counts(
            batch, dispatch["dispatch_id"]
        )
        if continuation_count >= continuation_policy["max_continuations"]:
            raise CoordinatorError(
                "continuation budget is exhausted for this dispatch; submit a final report or block for a new scoped batch",
                remedy="submit a final completion report, or block this batch for a new, newly scoped batch",
            )
        startup_point = None
        if startup_restart:
            from harness.orchestration.workflow import startup

            authorization = startup.restart_authorization(dispatch, args)
            startup_point = startup.point(repo, root, batch, dispatch)
        elif termination_reason in RATE_LIMIT_TERMINATION_REASONS:
            if rate_limit_count >= continuation_policy["max_rate_limit_resumes"]:
                raise CoordinatorError(
                    "automatic rate-limit resume budget is exhausted; require a newly scoped batch instead of looping",
                    remedy="require a newly scoped batch instead of looping rate-limit resumes",
                )
            retry_not_before = status.get("retry_not_before")
            if isinstance(retry_not_before, str) and _moment(
                retry_not_before, "retry_not_before"
            ) > datetime.now(UTC):
                raise CoordinatorError(
                    "rate-limit retry window has not elapsed",
                    remedy="wait for the recorded retry-after window to elapse before resuming",
                )
            authorization = _authorize_rate_limit_continuation(termination_reason)
            if not approvals.auto_resumed(batch):
                authorization = {
                    "decision": "continue-rate-limit",
                    **_approval(args),
                    "note": f"human-approved termination_reason={termination_reason} after recovery",
                }
            if not any(
                c["dispatch_id"] == dispatch["dispatch_id"]
                for c in batch.get("checkpoints", [])
            ):
                from harness.orchestration.workflow import startup

                startup.recorded(root, batch, dispatch["dispatch_id"])
                startup.point(repo, root, batch, dispatch)
        else:
            if _non_empty(args.trigger) and args.trigger.strip() == "human-decision":
                # The answer to the options a resolver listed is its own audit event; the same
                # dispatch continues only once it is recorded, and nothing else is spent.
                if not resolver_state.is_resolver_brief(
                    dispatch
                ) or not resolver_state.human_decision_recorded(
                    root, batch, dispatch["dispatch_id"]
                ):
                    raise CoordinatorError(
                        "a human-decision continuation resumes a conflict-resolver whose latest checkpoint has a recorded human decision",
                        remedy="record the decision first with 'integration resolver-event --kind human-decision --dispatch <id>', then resume",
                    )
            checkpoint = _latest_checkpoint_for_dispatch(
                root, batch, dispatch["dispatch_id"]
            )
            authorization = _authorize_planned_continuation(
                config, dispatch, checkpoint, args, batch
            )
            if authorization["approved_by"] == approvals.AUTO_APPROVER:
                approvals.record_auto(
                    batch,
                    kind="continuation",
                    dispatch_id=dispatch["dispatch_id"],
                    rationale=f"planned trigger {args.trigger.strip()} with unchanged "
                    "continuation facts inside the continuation budget",
                    evidence={
                        "trigger": args.trigger.strip(),
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "continuations_spent": continuation_count,
                        "max_continuations": continuation_policy["max_continuations"],
                    },
                    moment=authorization["approved_at"],
                )
        entry["state"] = "dispatched"
        if startup_point is not None and startup_point not in batch.get(
            "startup_evidence", []
        ):
            batch.setdefault("startup_evidence", []).append(startup_point)
        batch.setdefault("coordinator_decisions", []).append(
            {
                "dispatch_id": dispatch["dispatch_id"],
                **authorization,
            }
        )
        _safe_id(batch["batch_id"], "batch")
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision=startup.audit(startup_point)
            if startup_point is not None
            else None,
        )
        moment = utils._now()
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(
            ledger,
            DispatchStatusRecord.from_dict(
                {
                    "dispatch_id": dispatch["dispatch_id"],
                    "state": "dispatched",
                    "updated_at": moment,
                    "heartbeat_at": moment,
                    "last_event": "resumed",
                    **(
                        {"worker_worktree": status["worker_worktree"]}
                        if status.get("worker_worktree")
                        else {}
                    ),
                }
            ),
        )
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "state": "dispatched",
        "authorization": authorization["decision"],
        "next_role_action": "dispatch self-report",
        **({"developer_skill": skill} if skill is not None else {}),
        **({"modern_web_guidance_cli": mwg_cli} if mwg_cli is not None else {}),
    }


def _persist_report(
    ledger: LifecycleLedger,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    *,
    auto_accept_policy: str | None = None,
    report_relay: JsonObject | None = None,
) -> Path:
    """Persist a role report and advance its batch atomically under the coordinator lock.

    ``auto_accept_policy`` is the policy ``report submit`` found authorized to decide the report; it
    is kept on the dispatch status so a stopped policy chain is completed with that same policy."""
    report_json = _records_root(root) / "reports" / f"{dispatch['dispatch_id']}.json"
    report_md = _records_root(root) / "reports" / f"{dispatch['dispatch_id']}.md"
    if report_json.exists() or report_md.exists():
        raise CoordinatorError(
            "refusing to overwrite immutable completion report",
            remedy="a completion report already exists at this immutable path -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    _write_exclusive(ledger, report_json, report)
    try:
        _write_text_exclusive(
            ledger,
            report_md,
            _report_markdown(
                report,
                unenforced_restrictions=cast(
                    list[JsonObject] | None, dispatch.get("unenforced_restrictions")
                ),
            ),
        )
    except CoordinatorError as exc:
        try:
            ledger.delete(report_json, reason="discard incomplete immutable report")
        except LedgerError as cleanup:
            raise CoordinatorError(cleanup.message, remedy=cleanup.remedy) from exc
        raise CoordinatorError(
            "refusing to overwrite immutable Markdown report",
            remedy=f"a Markdown report already exists at this immutable path -- {INTERNAL_INVARIANT_REMEDY}",
        ) from exc
    entry = _dispatch_entry(batch, dispatch["dispatch_id"])
    if entry is None:
        raise CoordinatorError(
            "dispatch is not registered in its batch",
            remedy="the dispatch is not registered in its batch -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if report_relay is not None:
        entry["report_relay"] = report_relay
    entry["state"] = "reported"
    entry["report"] = f"reports/{dispatch['dispatch_id']}.json"
    entry["report_sha256"] = hashlib.sha256(
        _canonical(report).encode("utf-8")
    ).hexdigest()
    batch["state"] = "awaiting-approval"
    closed = _load_dispatch_status(root, dispatch["dispatch_id"])
    closed.update(
        {
            "dispatch_id": dispatch["dispatch_id"],
            "state": "reported",
            "updated_at": utils._now(),
        }
    )
    if auto_accept_policy is not None:
        closed["auto_accept_policy"] = auto_accept_policy
    _safe_id(dispatch["dispatch_id"], "dispatch")
    _replace_record(ledger, DispatchStatusRecord.from_dict(closed))
    _safe_id(batch["batch_id"], "batch")
    _replace_record(
        ledger,
        BatchRecord.from_dict(batch),
        decision={"decision": "report-relay", "report_relay": report_relay}
        if report_relay
        else None,
    )
    return report_json


def _validate_spec_criteria(evidence: JsonObject, dispatch: JsonObject) -> None:
    rows = evidence["criteria"]
    required_keys = {"criterion", "status", "evidence"}

    def _valid_row(row: object) -> bool:
        if not isinstance(row, dict):
            return False
        keys = set(row)
        if not required_keys <= keys or keys - required_keys - {"unverified_reason"}:
            return False
        if not (
            _non_empty(row["criterion"])
            and _non_empty(row["evidence"])
            and row["status"] in SPEC_CRITERION_STATUSES
        ):
            return False
        if "unverified_reason" in row:
            return (
                row["status"] == "unverified"
                and row["unverified_reason"] in SPEC_UNVERIFIED_REASONS
            )
        return True

    if (
        not isinstance(rows, list)
        or not all(_valid_row(row) for row in rows)
        or [row["criterion"] for row in rows] != dispatch["definition_of_done"]
    ):
        raise CoordinatorError(
            "Spec review criteria must account for every criterion in the approved brief",
            remedy="list the original criteria in brief order with status and evidence (optional unverified_reason: environment | evidence-missing when status is unverified)",
        )
    findings = evidence["findings"]

    def _finding_satisfies(row: JsonObject) -> bool:
        if row["status"] == "met":
            return True
        allowed_severities: tuple[str, ...] = (
            ("info", "warning", "blocker")
            if row["status"] == "unverified"
            and row.get("unverified_reason") == "environment"
            else ("warning", "blocker")
        )
        return any(
            finding["severity"] in allowed_severities
            and row["criterion"] in finding["summary"]
            for finding in findings
        )

    if any(not _finding_satisfies(row) for row in rows):
        raise CoordinatorError(
            "Spec review has unresolved criteria without actionable findings",
            remedy="cite each unresolved criterion verbatim in a warning or blocker finding (or an info finding naming where proof appears when status is unverified with unverified_reason='environment')",
        )


def _validate_axis_findings(axis: str, evidence: JsonObject) -> None:
    """Validate axis severity, finding entries, and disclosure of warning/blocker findings."""
    if evidence["severity"] not in REVIEW_SEVERITIES:
        raise CoordinatorError(
            f"composite review {axis} severity is invalid",
            remedy=f"set composite review {axis} severity to a recognized value",
        )
    if not isinstance(evidence["findings"], list):
        raise CoordinatorError(
            f"composite review {axis} findings must be a list",
            remedy=f"set composite review {axis} findings to a list",
        )
    highest = "none"
    for finding in evidence["findings"]:
        if (
            not isinstance(finding, dict)
            or not REVIEW_FINDING_REQUIRED_FIELDS <= set(finding)
            or set(finding)
            - REVIEW_FINDING_REQUIRED_FIELDS
            - REVIEW_FINDING_OPTIONAL_FIELDS
        ):
            raise CoordinatorError(
                f"composite review {axis} finding has an invalid schema",
                remedy=f"fix the malformed composite review {axis} finding",
            )
        if finding["severity"] not in FINDING_SEVERITIES or not all(
            _non_empty(finding[field]) for field in ("summary", "evidence")
        ):
            raise CoordinatorError(
                f"composite review {axis} finding is invalid",
                remedy=f"fix the invalid composite review {axis} finding",
            )
        if (
            "file" in finding
            and finding["file"] is not None
            and not _non_empty(finding["file"])
        ):
            raise CoordinatorError(
                f"composite review {axis} finding file must be a non-empty string or null",
                remedy=f"fix the invalid composite review {axis} finding file",
            )
        if "line" in finding and finding["line"] is not None:
            line = finding["line"]
            if not isinstance(line, int) or isinstance(line, bool) or line < 1:
                raise CoordinatorError(
                    f"composite review {axis} finding line must be a positive integer or null",
                    remedy=f"fix the invalid composite review {axis} finding line",
                )
        if finding["severity"] == "blocker":
            highest = "blocker"
        elif finding["severity"] == "warning" and highest == "none":
            highest = "warning"
    if highest == "blocker" and evidence["severity"] != "blocker":
        raise CoordinatorError(
            f"composite review {axis} hides a blocker finding",
            remedy=f"composite review {axis} must disclose every blocker finding, not hide it",
        )
    if highest == "warning" and evidence["severity"] in {"none", "clean"}:
        raise CoordinatorError(
            f"composite review {axis} hides a warning finding",
            remedy=f"composite review {axis} must disclose every warning finding, not hide it",
        )


def _validate_review(
    review: object, dispatch: JsonObject, *, completed: bool = True
) -> None:
    if isinstance(review, dict):
        three_axis_review.reject_aggregate_scores(review, "composite review")
    # ``carried_items`` (issue #499) is optional: the review's account of the brief's carried items.
    if not isinstance(review, dict) or set(review) - {
        "carried_items",
        "recommendation",
    } != {"candidate_commit", "scope", "standards", "spec"}:
        raise CoordinatorError(
            "composite review must contain independent standards and spec evidence",
            remedy="submit composite review evidence with independent standards and spec findings",
        )
    recommendation = review.get("recommendation")
    if recommendation is not None and recommendation not in tuple(ReviewRecommendation):
        raise CoordinatorError(
            "composite review recommendation must be accept or retry",
            remedy="set review.recommendation to accept or retry",
        )
    if (
        review["candidate_commit"] != dispatch["candidate_commit"]
        or review["scope"] != dispatch["review_scope"]
    ):
        raise CoordinatorError(
            "composite review evidence does not match the approved review brief",
            remedy="regenerate composite review evidence from the actual approved review brief",
        )
    delta_review_of = dispatch.get("delta_review_of")
    delta_review_axis = dispatch.get("delta_review_axis")
    for axis in ("standards", "spec"):
        evidence = review[axis]
        inherited = delta_review_of is not None and axis != delta_review_axis
        expected_keys = (
            {"severity", "findings", "risks", "blockers", "inherited_from"}
            if inherited
            else {"severity", "findings", "risks", "blockers"}
        )
        # A completed full Spec review accounts for every acceptance criterion of the reviewed
        # candidate; a delta review keeps the scope of the prior review it narrows.
        has_criteria = (
            axis == "spec"
            and delta_review_of is None
            and isinstance(evidence, dict)
            and (
                "criteria" in evidence
                or (completed and bool(dispatch.get("definition_of_done")))
            )
        )
        if has_criteria:
            expected_keys.add("criteria")
        if not isinstance(evidence, dict) or set(evidence) != expected_keys:
            raise CoordinatorError(
                f"composite review {axis} evidence has an invalid schema",
                remedy=f"resubmit composite review {axis} evidence with a valid schema",
            )
        three_axis_review.reject_aggregate_scores(evidence, f"composite review {axis}")
        if inherited:
            if evidence["severity"] != "clean" or evidence["findings"] != []:
                raise CoordinatorError(
                    f"composite review {axis} must inherit the prior Clean verdict without re-analysis",
                    remedy=f"set composite review {axis} severity=clean and findings=[] to inherit a delta-review's prior Clean verdict",
                )
            if evidence["inherited_from"] != delta_review_of:
                raise CoordinatorError(
                    f"composite review {axis} must reference the prior review as evidence",
                    remedy=f"composite review {axis} must cite the prior review as evidence for a delta-review",
                )
            for field in ("risks", "blockers"):
                validate_evidence(evidence[field], f"composite review {axis} {field}")
            continue
        _validate_axis_findings(axis, evidence)
        for field in ("risks", "blockers"):
            validate_evidence(evidence[field], f"composite review {axis} {field}")
        if has_criteria:
            _validate_spec_criteria(evidence, dispatch)
    carried_items.validate_review_accounting(review, dispatch)


def _validate_tooling_blocker(report: JsonObject, dispatch: JsonObject) -> None:
    """``tooling_blocker`` is the structured evidence of a tool that blocked a legitimate action
    (issue #500): exactly ``tool``, ``command`` and ``message``, each a bounded non-empty string, on a
    ``blocked`` report only. It alone lets the coordinator classify a retry as ``tooling``.

    A developer whose commit the tool blocked also lists the files it left uncommitted (issue #502),
    each inside its write zone; the restart's preflight holds the worktree to exactly that list."""
    if "tooling_blocker" not in report:
        return
    if report["outcome"] != "blocked":
        raise CoordinatorError(
            "completion report tooling_blocker is allowed only on a blocked report",
            remedy="set outcome to blocked for a tool that blocked the role, or drop tooling_blocker",
        )
    blocker = report["tooling_blocker"]
    if isinstance(blocker, dict) and TOOLING_BLOCKER_UNCOMMITTED_FIELD in blocker:
        if report["role"] != "developer":
            raise CoordinatorError(
                f"completion report tooling_blocker {TOOLING_BLOCKER_UNCOMMITTED_FIELD} is allowed only on a developer report",
                remedy=f"drop tooling_blocker {TOOLING_BLOCKER_UNCOMMITTED_FIELD}: only a developer whose commit a tool blocked lists them",
            )
        _validate_uncommitted_files(
            blocker[TOOLING_BLOCKER_UNCOMMITTED_FIELD], dispatch["write_paths"]
        )
        blocker = {
            key: value
            for key, value in blocker.items()
            if key != TOOLING_BLOCKER_UNCOMMITTED_FIELD
        }
    _check_tooling_blocker_shape(
        blocker,
        "completion report tooling_blocker",
        "tooling_blocker",
    )


def _validate_uncommitted_files(value: object, write_paths: list[str]) -> None:
    label = f"completion report tooling_blocker {TOOLING_BLOCKER_UNCOMMITTED_FIELD}"
    files = _strings(value, label)
    if len(set(files)) != len(files):
        raise CoordinatorError(
            f"{label} must not repeat a path",
            remedy=f"list each uncommitted path once in tooling_blocker {TOOLING_BLOCKER_UNCOMMITTED_FIELD}",
        )
    for path in files:
        # The restart compares each path verbatim with Git's own output, so it must be in that form.
        if (
            path != PurePosixPath(path).as_posix()
            or "\\" in path
            or path.startswith("/")
            or ".." in PurePosixPath(path).parts
            or not any(fnmatchcase(path, pattern) for pattern in write_paths)
        ):
            raise CoordinatorError(
                f"{label} must be normalized paths inside the approved zone: {path}",
                remedy=f"list in tooling_blocker {TOOLING_BLOCKER_UNCOMMITTED_FIELD} only normalized repository-relative paths (as git status prints them) inside the role's write zone",
            )


def _check_tooling_blocker_shape(blocker: object, label: str, name: str) -> None:
    """Exactly ``tool``, ``command`` and ``message``, each a bounded non-empty string. ``label``
    opens the refusal and ``name`` is the field its remedy tells the role to fix."""
    fields = ", ".join(sorted(TOOLING_BLOCKER_FIELDS))
    if not isinstance(blocker, dict) or set(blocker) != TOOLING_BLOCKER_FIELDS:
        raise CoordinatorError(
            f"{label} must carry exactly: {fields}",
            remedy=f"set {name} to an object with exactly {fields}",
        )
    for field in sorted(TOOLING_BLOCKER_FIELDS):
        if not _non_empty(blocker[field]):
            raise CoordinatorError(
                f"{label} {field} must be a non-empty string",
                remedy=f"set {name} {field} to the tool's exact text",
            )
        if len(blocker[field]) > MAX_CHECK_EVIDENCE_CHARS:
            raise CoordinatorError(
                f"{label} {field} exceeds the bounded summary limit",
                remedy=f"truncate {name} {field} to at most {MAX_CHECK_EVIDENCE_CHARS} characters",
            )


def _validate_incomplete_items(report: JsonObject, role: JsonObject) -> None:
    """``incomplete_items`` lists the brief items a read-only role left undone (issue #501).

    Each entry names the ``brief_item``, the ``reason`` and the ``target_role`` it can be handed to
    (the reporting stage itself or a later role of the pipeline), and may carry the item's own
    ``tooling_blocker``. The text reaches a later brief as agent-to-agent protocol text, so it is
    English and bounded like check evidence.
    """
    if "incomplete_items" not in report:
        return
    stage = report["role"]
    if role["mode"] != "read-only" or stage not in INCOMPLETE_ITEM_TARGET_ROLES:
        raise CoordinatorError(
            f"completion report incomplete_items is allowed only on a "
            f"{', '.join(INCOMPLETE_ITEM_TARGET_ROLES)} report, not a {stage} report",
            remedy="drop incomplete_items; a writing role reports unfinished work as a blocker "
            "or a not_covered dod_coverage record",
        )
    items = report["incomplete_items"]
    required = ", ".join(sorted(INCOMPLETE_ITEM_FIELDS))
    shape = (
        f"set each incomplete_items entry to an object with exactly {required}, "
        "plus an optional tooling_blocker"
    )
    if not isinstance(items, list):
        raise CoordinatorError(
            "completion report incomplete_items must be a list", remedy=shape
        )
    targets = INCOMPLETE_ITEM_TARGET_ROLES[stage]
    for position, item in enumerate(items, start=1):
        label = f"completion report incomplete_items entry {position}"
        if (
            not isinstance(item, dict)
            or not INCOMPLETE_ITEM_FIELDS <= set(item)
            or set(item) - INCOMPLETE_ITEM_FIELDS - INCOMPLETE_ITEM_OPTIONAL_FIELDS
        ):
            raise CoordinatorError(f"{label} has an invalid schema", remedy=shape)
        for field in ("brief_item", "reason"):
            if not _non_empty(item[field]):
                raise CoordinatorError(
                    f"{label} {field} must be a non-empty string",
                    remedy=f"set incomplete_items entry {position} {field}: name the brief "
                    "item and why it was left undone",
                )
            if len(item[field]) > MAX_CHECK_EVIDENCE_CHARS:
                raise CoordinatorError(
                    f"{label} {field} exceeds the bounded summary limit",
                    remedy=f"shorten incomplete_items entry {position} {field} to at most "
                    f"{MAX_CHECK_EVIDENCE_CHARS} characters",
                )
        try:
            _reject_non_english([item["brief_item"], item["reason"]], label)
        except CoordinatorError as exc:
            raise CoordinatorError(
                f"{label} is handed to a later brief as agent-to-agent protocol text and must "
                "be written in English",
                remedy=exc.remedy,
            ) from exc
        if item["target_role"] not in targets:
            raise CoordinatorError(
                f"{label} target_role {item['target_role']!r} is not a role a {stage} report "
                "can hand an item to",
                remedy=f"set incomplete_items entry {position} target_role to one of: "
                f"{', '.join(targets)}",
            )
        if "tooling_blocker" in item:
            _check_tooling_blocker_shape(
                item["tooling_blocker"],
                f"{label} tooling_blocker",
                f"incomplete_items entry {position} tooling_blocker",
            )


def _validate_qa_stages(report: JsonObject, dispatch: JsonObject) -> None:
    """Shape and consistency of a QA report's ``qa_stages`` against its checks and outcome (issue #618).

    The stage list is the evidence: its gate entries must be the leading approved verification
    commands with the same results as ``checks_run``, every later command is ``not_run``, and the
    failed stage, the code-check fact, the diagnosis and the outcome must follow from the entries.
    """
    if "qa_stages" not in report:
        return
    stages = report["qa_stages"]

    def refuse(problem: str) -> CoordinatorError:
        return CoordinatorError(
            f"completion report qa_stages {problem}",
            remedy="resubmit qa_stages exactly as the clean-room QA runner records it; "
            "QA reports are produced by 'qa run', not by hand",
        )

    if dispatch.get("role") != "qa":
        raise refuse("belongs only to a QA report")
    if (
        not isinstance(stages, dict)
        or not QA_STAGES_FIELDS <= set(stages)
        or set(stages) - QA_STAGES_FIELDS - QA_STAGES_OPTIONAL_FIELDS
    ):
        raise refuse("has an invalid schema")
    entries = stages["stages"]
    if not isinstance(entries, list) or not entries:
        raise refuse("stages must be a non-empty list")
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not QA_STAGE_ENTRY_FIELDS <= set(entry)
            or set(entry) - QA_STAGE_ENTRY_FIELDS - QA_STAGE_ENTRY_OPTIONAL_FIELDS
            or entry["stage"] not in QA_STAGE_NAMES
            or not _non_empty(entry["command"])
            or isinstance(entry["exit_code"], bool)
            or not isinstance(entry["exit_code"], int)
            or entry["result"] != ("pass" if entry["exit_code"] == 0 else "fail")
            or entry.get("domain", QA_STAGE_DOMAINS[0]) not in QA_STAGE_DOMAINS
        ):
            raise refuse("has an invalid stage entry")
        if "duration_seconds" in entry and entry["duration_seconds"] is not None:
            duration = entry["duration_seconds"]
            if (
                isinstance(duration, bool)
                or not isinstance(duration, (int, float))
                or not math.isfinite(duration)
                or duration < 0
            ):
                raise refuse(
                    "stage duration_seconds must be a non-negative finite number or null"
                )
        diagnostics = entry.get("diagnostics")
        if (diagnostics is not None) != (entry["exit_code"] != 0) or (
            diagnostics is not None
            and (
                not _non_empty(diagnostics)
                or len(diagnostics) > MAX_CHECK_EVIDENCE_CHARS
            )
        ):
            raise refuse(
                "carries sanitised, bounded diagnostics for a failed stage and none otherwise"
            )
    names = [entry["stage"] for entry in entries]
    if names != sorted(names, key=QA_STAGE_NAMES.index):
        raise refuse("lists the gate stage before the preparation stage")
    # Probes and project-file checks run only to diagnose a failed preparation, so their own
    # failures are facts, not stage failures.
    primary = [entry for entry in entries if entry["stage"] in QA_PRIMARY_STAGE_NAMES]
    failed = [entry for entry in primary if entry["result"] == "fail"]
    if failed and failed[0] is not primary[-1]:
        raise refuse("continues past the first failing stage")
    facts = [entry for entry in entries if entry["stage"] not in QA_PRIMARY_STAGE_NAMES]
    if facts and not (failed and failed[0]["stage"] == "preparation"):
        raise refuse(
            "records environment probes or project-file checks without a failed preparation"
        )
    failed_stage = stages["failed_stage"]
    if failed_stage != (failed[0]["stage"] if failed else None):
        raise refuse("failed_stage does not match the failing stage entry")
    gate = [entry for entry in entries if entry["stage"] == "gate"]
    started = stages["code_checks_started"]
    if started not in QA_CODE_CHECKS_STARTED:
        raise refuse(
            f"code_checks_started must be one of: {', '.join(QA_CODE_CHECKS_STARTED)}"
        )
    if bool(gate) != (started == "started"):
        raise refuse("code_checks_started contradicts the gate stage entries")
    diagnosis = stages.get("diagnosis")
    if failed_stage == "preparation":
        if (
            not isinstance(diagnosis, dict)
            or set(diagnosis) != QA_DIAGNOSIS_FIELDS
            or diagnosis["category"] not in QA_DIAGNOSIS_CATEGORIES
            or not isinstance(diagnosis["signals"], list)
            or not all(_non_empty(item) for item in diagnosis["signals"])
            or not _non_empty(diagnosis["basis"])
        ):
            raise refuse("needs a valid diagnosis for a failed preparation stage")
        if diagnosis["category"] != "unknown" and started != "not_started":
            raise refuse(
                "confirms a cause although it does not confirm that no code check started"
            )
        probes_failed = [
            e
            for e in facts
            if e["stage"] == "environment-probe" and e["result"] == "fail"
        ]
        file_checks = [e for e in facts if e["stage"] == "project-file-check"]
        if diagnosis["category"] == "infrastructure" and not (
            probes_failed
            and file_checks
            and all(e["result"] == "pass" for e in file_checks)
        ):
            raise refuse(
                "confirms an infrastructure cause without a failed environment probe "
                "and passing project-file checks"
            )
    elif diagnosis is not None:
        raise refuse("carries a diagnosis although preparation did not fail")
    approved = dispatch["verification_commands"]
    commands = [entry["command"] for entry in gate]
    if commands != approved[: len(commands)]:
        raise refuse("gate entries are not the leading approved verification commands")
    checks = report["checks_run"]
    expected = [(entry["command"], entry["result"]) for entry in gate] + [
        (command, QA_NOT_RUN_RESULT) for command in approved[len(gate) :]
    ]
    if [
        (check["command"], parse_check_result(check["result"])) for check in checks
    ] != expected:
        raise refuse(
            "does not agree with checks_run (a command never reached is not_run)"
        )
    expected_outcome = failure_domains.qa_report_outcome(stages)
    if report["outcome"] != expected_outcome:
        raise refuse(
            f"requires outcome {expected_outcome} for failed_stage {failed_stage}"
        )


def _resolve_report_commit(repo: Path, commit_sha: str) -> str:
    try:
        return _candidate_commit(repo, commit_sha)
    except CoordinatorError as exc:
        raise CoordinatorError(
            f"completion report commit_sha {commit_sha} does not resolve to a commit",
            remedy="report a commit_sha that resolves to a real commit in this repository",
        ) from exc


def _validate_reported_commit_plan(
    report: JsonObject, dispatch: JsonObject, allowed_paths: object
) -> None:
    """An architect's ``commit_plan`` is checked at submit, not later at the accept (#1015).

    It must pass the same rules as a ``--commit-plan-file`` and stay inside the batch scope the
    brief names; a path beyond that scope is a risk the architect reports, not a plan entry.
    """
    if "commit_plan" not in report:
        return
    from harness.orchestration.workflow import commit_plan as plan_rules

    if dispatch.get("role") not in PLANNING_ROLES:
        raise CoordinatorError(
            "only an architect or diagnostician completion report carries commit_plan",
            remedy="drop commit_plan from the completion report",
        )
    plan = plan_rules.pinned_plan(
        {"commit_plan": report["commit_plan"]}, dispatch["definition_of_done"]
    )
    allowed = dispatch.get("allowed_paths", allowed_paths)
    outside = plan_rules.paths_outside_scope(plan, allowed)
    undeclared = plan_rules.outside_scope(outside, scope_extension_paths(report))
    if undeclared:
        raise CoordinatorError(
            f"completion report commit_plan names paths outside the batch allowed_paths and "
            f"its scope_extension: {', '.join(undeclared)} "
            f"(allowed_paths: {', '.join(cast(list[str], allowed))})",
            fmea=FmeaId.REPORT_PLAN_OUTSIDE_SCOPE,
        )


def scope_extension_paths(report: JsonObject) -> list[str]:
    """The paths a report's optional ``scope_extension`` asks to add to the batch scope (issue
    #1330); an empty list without one. The field is ``{"paths": [...], "reason": "..."}``."""
    extension = report.get("scope_extension")
    if extension is None:
        return []
    if (
        not isinstance(extension, dict)
        or set(extension) != {"paths", "reason"}
        or not _non_empty(extension.get("reason"))
    ):
        raise CoordinatorError(
            'completion report scope_extension must be {"paths": [...], "reason": "..."} '
            "with a non-empty reason",
            remedy="report scope_extension as an object with a list of repository-relative "
            "paths or globs and the reason the work needs them",
        )
    paths = _strings(extension["paths"], "completion report scope_extension.paths")
    for path in paths:
        if path.startswith("/") or "\\" in path or ".." in path.split("/"):
            raise CoordinatorError(
                f"completion report scope_extension path {path!r} is not repository-relative",
                remedy="name repository-relative paths or globs without a leading '/', a "
                "backslash or '..'",
            )
    return paths


def _validate_context_seeds(
    report: JsonObject, dispatch: JsonObject, repo: Path | None
) -> None:
    """An architect's optional ``context_seeds`` (issue #1425) names the extra read inputs of the
    developer package: ``{"paths": [...], "reason": "..."}`` of literal tracked files at the
    snapshot that the Repo Map policy allows, no more than ``max_starting_files``."""
    if "context_seeds" not in report:
        return

    def refuse(message: str, hint: str) -> CoordinatorError:
        return CoordinatorError(f"{message}; {hint}", fmea=FmeaId.REPORT_SCHEMA_INVALID)

    if dispatch.get("role") not in PLANNING_ROLES:
        raise refuse(
            "only an architect or diagnostician completion report carries context_seeds",
            "drop context_seeds from the completion report",
        )
    seeds = report["context_seeds"]
    if (
        not isinstance(seeds, dict)
        or set(seeds) != {"paths", "reason"}
        or not _non_empty(seeds.get("reason"))
    ):
        raise refuse(
            'completion report context_seeds must be {"paths": [...], "reason": "..."} '
            "with a non-empty reason",
            "report context_seeds as an object with a list of tracked file paths and the "
            "reason the developer needs them",
        )
    paths = _strings(seeds["paths"], "completion report context_seeds.paths")
    for path in paths:
        if (
            path.startswith("/")
            or "\\" in path
            or ".." in path.split("/")
            or any(character in path for character in "*?[")
        ):
            raise refuse(
                f"completion report context_seeds path {path!r} is not a canonical "
                "repository-relative literal path",
                "name tracked files without a leading '/', a backslash, '..' or glob "
                "characters (*, ?, [)",
            )
    unique = list(dict.fromkeys(paths))
    ceiling = core_config._context_package_policy(
        core_config._config(repo) if repo is not None else {}
    )["max_starting_files"]
    if len(unique) > ceiling:
        raise refuse(
            f"completion report context_seeds names {len(unique)} paths, over "
            f"max_starting_files={ceiling}",
            f"name at most {ceiling} files the developer must read first",
        )
    if repo is None:
        return
    snapshot = cast(str, dispatch["snapshot_commit"])
    from harness.orchestration.core.git_utils import _git
    from harness.repo_map.policy import load_policy, path_allowed

    tracked = set(
        _git(repo, "ls-tree", "-r", "-z", "--name-only", snapshot, "--", *unique).split(
            "\0"
        )
    )
    untracked = [path for path in unique if path not in tracked]
    if untracked:
        raise refuse(
            f"completion report context_seeds path {untracked[0]!r} is not tracked at the "
            f"snapshot {snapshot}",
            "name only files tracked at the dispatch snapshot_commit",
        )
    policy = load_policy(repo / ".harness" / "orchestration.json", explicit=False)
    denied = [path for path in unique if not path_allowed(path, policy)]
    if denied:
        raise refuse(
            f"completion report context_seeds path {denied[0]!r} is excluded by the Repo Map "
            "policy",
            "drop paths that repo_map_policy or the built-in Repo Map exclusions forbid",
        )


def _validate_report(
    report: JsonObject,
    dispatch: JsonObject,
    role: JsonObject,
    repo: Path | None = None,
    base_commit: str | None = None,
    *,
    history: FixForwardHistory | None = None,
    allowed_paths: object = None,
) -> None:
    """Validate report shape and its proof through the candidate's history module.

    ``allowed_paths`` is the batch scope, for a brief recorded before briefs named it."""
    with log_context(**extract_enrich_fields(dispatch)):
        try:
            _validate_report_inner(
                report,
                dispatch,
                role,
                repo=repo,
                base_commit=base_commit,
                history=history,
                allowed_paths=allowed_paths,
            )
        except CoordinatorError as exc:
            log_guard_event(
                _logger,
                "report.validation_failed",
                "completion report validation failed: %s",
                exc.message,
                level=logging.WARNING,
                source_context=_SOURCE_CONTEXT,
            )
            raise


def _validate_report_inner(
    report: JsonObject,
    dispatch: JsonObject,
    role: JsonObject,
    repo: Path | None = None,
    base_commit: str | None = None,
    *,
    history: FixForwardHistory | None = None,
    allowed_paths: object = None,
) -> None:
    _reject_sensitive(report, "completion report")
    if (
        not REPORT_FIELDS <= set(report)
        or set(report) - REPORT_FIELDS - REPORT_OPTIONAL_FIELDS
    ):
        missing = sorted(REPORT_FIELDS - set(report))
        extra = sorted(set(report) - REPORT_FIELDS - REPORT_OPTIONAL_FIELDS)
        raise CoordinatorError(
            f"completion report schema mismatch (missing={missing}, extra={extra})",
            fmea=FmeaId.REPORT_SCHEMA_INVALID,
        )
    report_language = report.get("report_language")
    if report_language is not None and report_language != "ru":
        raise CoordinatorError(
            "completion report report_language must be ru",
            fmea=FmeaId.REPORT_SCHEMA_INVALID,
        )
    if "communication_policy" in dispatch and report_language != "ru":
        raise CoordinatorError(
            "new completion reports must set report_language to ru",
            fmea=FmeaId.REPORT_SCHEMA_INVALID,
        )
    brief = dispatch
    for field in ("lessons", "used_memory"):
        if field in report:
            _strings(report[field], f"completion report {field}", allow_empty=True)
    for field in ("dispatch_id", "ticket", "role"):
        if report[field] != brief[field]:
            raise CoordinatorError(
                f"completion report {field} does not match the approved dispatch "
                f"(expected {brief[field]!r})",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
    if (
        not isinstance(report["outcome"], str)
        or report["outcome"] not in REPORT_OUTCOMES
    ):
        raise CoordinatorError(
            "completion report outcome is invalid; use an exact English enum value: "
            + ", ".join(sorted(REPORT_OUTCOMES)),
            fmea=FmeaId.REPORT_SCHEMA_INVALID,
        )
    _validate_tooling_blocker(report, dispatch)
    _validate_incomplete_items(report, role)
    _validate_reported_commit_plan(report, dispatch, allowed_paths)
    _validate_context_seeds(report, dispatch, repo)
    red_test.validate_report(report, dispatch, repo)
    for field in ("output", "next_coordinator_action"):
        if not _non_empty(report[field]):
            raise CoordinatorError(
                f"completion report {field} must be a non-empty string",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
    for field in ("risks", "blockers"):
        validate_evidence(report[field], f"completion report {field}")
    if "prohibited_changes" in report:
        validate_evidence(
            report["prohibited_changes"], "completion report prohibited_changes"
        )
    if "checked_items" in report:
        items = report["checked_items"]
        if not isinstance(items, list):
            raise CoordinatorError(
                "completion report checked_items must be a list",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
        for position, item in enumerate(items):
            if (
                not isinstance(item, dict)
                or not CHECKED_ITEM_REQUIRED_FIELDS <= set(item)
                or set(item)
                - CHECKED_ITEM_REQUIRED_FIELDS
                - CHECKED_ITEM_OPTIONAL_FIELDS
                or not _non_empty(item["title"])
            ):
                raise CoordinatorError(
                    f"completion report checked_items[{position}] is invalid: "
                    "expected title and optional details/status",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
            if (
                "details" in item
                and item["details"] is not None
                and not isinstance(item["details"], str)
            ):
                raise CoordinatorError(
                    f"completion report checked_items[{position}].details must be a string or null",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
            if (
                "status" in item
                and item["status"] is not None
                and (
                    not isinstance(item["status"], str)
                    or item["status"] not in CHECKED_ITEM_STATUSES
                )
            ):
                raise CoordinatorError(
                    f"completion report checked_items[{position}].status is invalid",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
    if "qa_artifact" in report:
        artifact = report["qa_artifact"]
        if (
            not isinstance(artifact, dict)
            or set(artifact) != QA_ARTIFACT_FIELDS
            or not _non_empty(artifact["path"])
            or not isinstance(artifact["sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]) is None
        ):
            raise CoordinatorError(
                "completion report qa_artifact must have path and 64-char lowercase hex sha256",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
    changed_files = _strings(
        report["changed_files"], "completion report changed_files", allow_empty=True
    )
    checks = report["checks_run"]
    # Only a work role that owns no verification gate (the architect), or whose whole gate QA runs as
    # acceptance commands (#1715), reports an empty list; every other role must report the non-empty
    # command list its brief approved.
    owns_no_gate = dispatch.get("purpose") == "work" and (
        dispatch.get("role") in NO_GATE_WORK_ROLES
        or (acceptance_commands.FIELD in dispatch and not dispatch["verification_commands"])
    )
    if not isinstance(checks, list) or (not checks and not owns_no_gate):
        raise CoordinatorError(
            "completion report checks_run must be a non-empty list",
            fmea=FmeaId.REPORT_SCHEMA_INVALID,
        )
    for position, check in enumerate(checks):
        if (
            not isinstance(check, dict)
            or not REPORT_CHECK_REQUIRED_FIELDS <= set(check)
            or set(check) - REPORT_CHECK_REQUIRED_FIELDS - REPORT_CHECK_OPTIONAL_FIELDS
        ):
            raise CoordinatorError(
                f"completion report checks_run[{position}] is invalid: an entry has "
                "command, result, evidence and optional duration_seconds/not_run_reason",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
        if not all(
            _non_empty(check[field]) for field in ("command", "result", "evidence")
        ):
            raise CoordinatorError(
                f"completion report checks_run[{position}] must contain text command, result "
                "and evidence of the check result",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
        allowed_results = REPORT_CHECK_RESULTS
        parsed_result = parse_check_result(check["result"])
        if parsed_result not in allowed_results:
            raise CoordinatorError(
                f"completion report checks_run[{position}].result is invalid "
                f"({check['result']!r}) for command {check['command']!r}; use one of: "
                f"{', '.join(sorted(allowed_results))} (pass only if the evidence confirms the "
                "command passed, fail if it failed, not_run if it was not executed; aliases "
                "and translated values are invalid)",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
        if "duration_seconds" in check and check["duration_seconds"] is not None:
            duration = check["duration_seconds"]
            if (
                isinstance(duration, bool)
                or not isinstance(duration, (int, float))
                or not math.isfinite(duration)
                or duration < 0
            ):
                raise CoordinatorError(
                    f"completion report checks_run[{position}].duration_seconds must be a "
                    "non-negative finite number or null",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
        if "not_run_reason" in check and check["not_run_reason"] is not None:
            reason = check["not_run_reason"]
            if not _non_empty(reason) or len(reason) > MAX_CHECK_EVIDENCE_CHARS:
                raise CoordinatorError(
                    f"completion report checks_run[{position}].not_run_reason must be a "
                    "bounded non-empty string or null",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
            if parsed_result != "not_run":
                raise CoordinatorError(
                    f"completion report checks_run[{position}].not_run_reason is allowed "
                    "only when result is not_run",
                    fmea=FmeaId.REPORT_SCHEMA_INVALID,
                )
        if len(check["evidence"]) > MAX_CHECK_EVIDENCE_CHARS:
            raise CoordinatorError(
                f"completion report checks_run[{position}] evidence exceeds the bounded summary "
                "limit; store the full log as an artifact and report its path instead of the "
                "raw output",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
    commands_run = [check["command"] for check in checks]
    if commands_run != dispatch["verification_commands"]:
        raise CoordinatorError(
            f"completion report checks_run must exactly match approved verification commands "
            f"(expected {dispatch['verification_commands']}, got {commands_run})",
            fmea=FmeaId.REPORT_CHECKS_NOT_APPROVED,
        )
    _validate_qa_stages(report, dispatch)
    mutation_problem = mutation_phase.report_problem(report, dispatch)
    if mutation_problem is not None:
        raise CoordinatorError(
            f"completion report mutation {mutation_problem}",
            remedy="run the phase again with 'qa run'; no mutation report is written by hand",
        )
    plan_rules.check_fields_allowed(report, dispatch)
    carried_items.check_closure(report, dispatch)
    commit_sha = report["commit_sha"]
    if role["mode"] == "write":
        if (
            not isinstance(commit_sha, str)
            or re.fullmatch(r"[0-9a-fA-F]{7,64}", commit_sha) is None
            or (report.get("outcome") == "completed" and not changed_files)
        ):
            raise CoordinatorError(
                "write-role completion reports require commit_sha and changed_files",
                fmea=FmeaId.REPORT_SCHEMA_INVALID,
            )
        if not changed_files:
            expected_checkout = dispatch.get("snapshot_commit") or dispatch.get(
                "base_commit"
            )
            mismatch = False
            if repo is not None:
                resolved = _resolve_report_commit(repo, commit_sha)
                expected_resolved = (
                    _candidate_commit(repo, expected_checkout)
                    if expected_checkout
                    else None
                )
                mismatch = resolved != expected_resolved
            elif expected_checkout and commit_sha != expected_checkout:
                mismatch = True

            if mismatch:
                raise CoordinatorError(
                    f"early blocked write-role report commit_sha {commit_sha} does not match checkout snapshot {expected_checkout}",
                    remedy=f"report the checked-out checkout commit {expected_checkout} when stopped before making changes",
                )
    if role["mode"] == "read-only" and changed_files:
        raise CoordinatorError(
            "read-only completion reports cannot claim changed files",
            remedy="a read-only role's completion report must not claim changed_files",
        )
    if role["mode"] == "write":
        for changed_file in changed_files:
            normalized = changed_file.replace("\\", "/")
            if normalized.startswith("/") or ".." in Path(normalized).parts:
                raise CoordinatorError(
                    "completion report changed_files must remain inside the repository",
                    remedy="report changed_files as repository-relative paths without '..'",
                )
        # A developer's change outside write_paths is recorded and shown as a scope warning that
        # only an explicit override-warning accepts (issue #633); other write roles stay strict.
        outside_write = plan_rules.outside_scope(
            (path.replace("\\", "/") for path in changed_files), dispatch["write_paths"]
        )
        if role.get("name") != SCOPE_WARNING_ROLE and outside_write:
            raise CoordinatorError(
                "completion report changed_files must remain inside the approved scope; "
                f"outside the brief's write_paths: {', '.join(outside_write)}",
                fmea=FmeaId.REPORT_CHANGED_FILES_OUTSIDE_SCOPE,
            )
        if repo is not None:
            (history or FixForwardHistory(repo)).validate_report(
                report, dispatch, role, base_commit
            )
    if role["mode"] == "read-only" and commit_sha != "not applicable — read-only role":
        raise CoordinatorError(
            "read-only completion reports must not claim a commit SHA",
            remedy="a read-only role's completion report must not claim a commit_sha",
        )
    if "risk_triggers" in report:
        _strings(
            report["risk_triggers"], "completion report risk_triggers", allow_empty=True
        )
    if role.get("name") == "code-review":
        _validate_review(
            report.get("review"),
            dispatch,
            completed=report.get("outcome") == "completed",
        )
    elif "review" in report:
        raise CoordinatorError(
            "only the code-review role may submit composite review evidence",
            remedy="only the code-review role may submit composite review evidence",
        )
    if role.get("name") in REVIEW_AXIS_ROLES:
        worktree_path = (
            Path(dispatch["worktree"])
            if isinstance(dispatch.get("worktree"), str)
            else repo
        )
        three_axis_review.validate_single_axis_report(
            report.get("review_axis"),
            dispatch,
            completed=report.get("outcome") == "completed",
            worktree=worktree_path,
            findings_validator=_validate_axis_findings,
            spec_criteria_validator=_validate_spec_criteria,
            evidence_validator=validate_evidence,
        )
    elif "review_axis" in report:
        raise CoordinatorError(
            f"only {', '.join(REVIEW_AXIS_ROLES)} roles may submit review_axis evidence",
            remedy=f"omit review_axis for role {role.get('name')!r}",
        )
    if role.get("name") == "pr-preparation" or "pr_preparation" in report:
        pr_preparation.validate_report(report, dispatch, repo=repo)


def _validate_report_in_batch(
    repo: Path,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    role: JsonObject,
) -> None:
    """Validate ``report`` against its brief and the batch's Git history, as ``report submit``
    and every decision on the report do: each base it is measured from comes from the batch."""
    _validate_report(
        report,
        dispatch,
        role,
        repo,
        history=FixForwardHistory(repo, root, batch),
        allowed_paths=batch.get("allowed_paths"),
    )
    pr_preparation.validate_report(report, dispatch, batch=batch, repo=repo)
    resolver_state.validate_report(repo, root, batch, dispatch, report)
    rebaser.validate_report(repo, dispatch, report)


def report_scope_warnings(report: JsonObject, dispatch: JsonObject) -> list[str]:
    """The ``changed_files`` of a developer report that lie outside the brief's write_paths.

    Only a developer report carries them as a warning (issue #633); any other report has none.
    """
    if report.get("role") != SCOPE_WARNING_ROLE:
        return []
    return plan_rules.outside_scope(
        (path.replace("\\", "/") for path in report["changed_files"]),
        dispatch["write_paths"],
    )


def _report_markdown(
    report: JsonObject,
    *,
    unenforced_restrictions: list[JsonObject] | None = None,
) -> str:
    lines = [f"# Completion report: {report['dispatch_id']}", ""]
    lines.extend(
        [
            f"- Outcome: {report['outcome']}",
            f"- Ticket: {report['ticket']}",
            f"- Role: {report['role']}",
            f"- Output: {report['output']}",
            f"- Commit SHA: {report['commit_sha']}",
            f"- Changed files: {', '.join(report['changed_files']) or 'none'}",
            "- Checks run:",
        ]
    )
    for check in report["checks_run"]:
        lines.append(
            f"  - `{check['command']}` — {check['result']}, {check['evidence']}"
        )
    lines.extend(
        [
            f"- Risks: {evidence_text(report['risks'])}",
            f"- Blockers: {evidence_text(report['blockers'])}",
            f"- Next coordinator action: {report['next_coordinator_action']}",
        ]
    )
    for field, label in (
        ("lessons", "Lessons (не подтверждено человеком)"),
        ("used_memory", "Used memory (слабый сигнал, не гейт)"),
    ):
        if field in report:
            lines.append(f"- {label}:")
            lines.extend(f"  - {item}" for item in report[field])
    qa_stages = report.get("qa_stages")
    if isinstance(qa_stages, dict):
        lines.append(
            f"- QA stages: failed stage {qa_stages['failed_stage'] or 'none'}, "
            f"code checks started: {qa_stages['code_checks_started']}"
        )
        for entry in qa_stages["stages"]:
            lines.append(
                f"  - [{entry['stage']}] `{entry['command']}` — {entry['result']}, exit {entry['exit_code']}"
            )
        diagnosis = qa_stages.get("diagnosis")
        if isinstance(diagnosis, dict):
            lines.append(
                f"  - Diagnosis: {diagnosis['category']} ({diagnosis['basis']}; "
                f"signals: {', '.join(diagnosis['signals']) or 'none'})"
            )
    tooling = report.get("tooling_blocker")
    if isinstance(tooling, dict):
        lines.append(
            f"- Tooling blocker: {tooling['tool']} — `{tooling['command']}`: {tooling['message']}"
        )
        uncommitted = tooling.get(TOOLING_BLOCKER_UNCOMMITTED_FIELD)
        if uncommitted:
            lines.append(f"- Uncommitted files: {', '.join(uncommitted)}")
    incomplete = report.get("incomplete_items")
    if incomplete:
        lines.append("- Incomplete items:")
        for item in incomplete:
            line = f"  - [{item['target_role']}] {item['brief_item']}: {item['reason']}"
            blocker = item.get("tooling_blocker")
            if isinstance(blocker, dict):
                line += f" (tooling blocker: {blocker['tool']} — `{blocker['command']}`: {blocker['message']})"
            lines.append(line)
    if unenforced_restrictions:
        lines.append("- Unenforced role restrictions:")
        for item in unenforced_restrictions:
            lines.append(
                f"  - [{item['code']}] {item['restriction']} "
                f"({item['runtime']}/{item['transport']}): {item['reason']}"
            )
    review = report.get("review")
    pr_prep = report.get("pr_preparation")
    if isinstance(pr_prep, dict):
        payload_sha = pr_preparation.pr_payload_sha256(pr_prep)
        lines.extend(
            [
                "- PR preparation:",
                f"  - Title: {pr_prep.get('title')}",
                f"  - Branch: {pr_prep.get('branch')} -> {pr_prep.get('target_branch')}",
                f"  - Candidate commit: {pr_prep.get('candidate_commit')}",
                f"  - PR payload SHA-256: {payload_sha}",
            ]
        )
    if isinstance(review, dict):
        lines.extend(
            [
                f"- Review candidate commit: {review['candidate_commit']}",
                f"- Review scope: {', '.join(review['scope']) or 'none'}",
            ]
        )
        for axis in ("standards", "spec"):
            evidence = review[axis]
            lines.extend(
                [
                    f"- Review {axis.title()} severity: {evidence['severity']}",
                    f"- Review {axis.title()} findings: {len(evidence['findings'])}",
                    f"- Review {axis.title()} risks: {evidence_text(evidence['risks'])}",
                    f"- Review {axis.title()} blockers: {evidence_text(evidence['blockers'])}",
                ]
            )
            if "inherited_from" in evidence:
                lines.append(
                    f"- Review {axis.title()} inherited from: {evidence['inherited_from']}"
                )
            for finding in evidence["findings"]:
                lines.append(
                    f"  - [{finding['severity']}] {finding['summary']}: {finding['evidence']}"
                )
    review_axis = report.get("review_axis")
    if isinstance(review_axis, dict):
        axis_title = str(review_axis["axis"]).title()
        lines.extend(
            [
                f"- Review axis: {review_axis['axis']}",
                f"- Review candidate commit: {review_axis['candidate_commit']}",
                f"- Review scope: {', '.join(review_axis['scope']) or 'none'}",
                f"- Review {axis_title} severity: {review_axis['severity']}",
                f"- Review {axis_title} findings: {len(review_axis['findings'])}",
                f"- Review {axis_title} risks: {evidence_text(review_axis['risks'])}",
                f"- Review {axis_title} blockers: {evidence_text(review_axis['blockers'])}",
            ]
        )
        if "applicability" in review_axis and isinstance(review_axis["applicability"], dict):
            app = review_axis["applicability"]
            lines.append(
                f"- Review {axis_title} applicability: suggested={app['suggested']}, "
                f"confirmed={app['confirmed']}, skip_justification={app['skip_justification'] or 'none'}"
            )
        if "visual_evidence" in review_axis and isinstance(review_axis["visual_evidence"], list):
            lines.append(
                f"- Review {axis_title} visual evidence entries: {len(review_axis['visual_evidence'])}"
            )
        for finding in review_axis["findings"]:
            lines.append(
                f"  - [{finding['severity']}] {finding['summary']}: {finding['evidence']}"
            )
    lines.append("")
    return "\n".join(lines)


def _record_report(
    repo: Path,
    ledger: LifecycleLedger,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    role: JsonObject,
    config: JsonObject,
    report_relay: JsonObject | None,
) -> tuple[Path, str | None]:
    """Record a validated report under the held coordinator lock: the retry candidate, the risk
    reassessment binding, the immutable report and the ``reported`` transition. ``report submit``
    and the reaction to an exited execution (``execution_reaction``) share it."""
    from harness.orchestration.workflow.decisions import _auto_accept_policy

    auto_accept_policy = _auto_accept_policy(config, batch, dispatch, report)
    retry_candidate: str | None = None
    was_retry = False
    if (
        role["name"] in BATCH_WRITER_ROLES
        and report.get("outcome") == "completed"
        and batch.get("retry_candidate_required")
    ):
        retry_candidate = _candidate_commit(repo, report["commit_sha"])
        was_retry = True
        prior_candidates = {
            item.get("candidate_commit")
            for item in batch.get("risk_assessments", [])
            if isinstance(item.get("candidate_commit"), str)
        }
        if retry_candidate in prior_candidates:
            raise CoordinatorError(
                "a retry must produce a new candidate commit before review or QA",
                remedy="produce a new candidate commit (developer retry) before the next review or QA dispatch",
            )
        batch["retry_candidate_required"] = False
    # Only a work report reaches this point with risk_triggers: a publish dispatch is refused by
    # `send` and recorded by `publish_dispatch` (publication.py) without a submitted report, and it
    # runs after QA, so it has no reassessment to bind (issue #781).  A blocked writer report
    # binds too: it carries the commit that `accept-conditional` or an infrastructure retry
    # then makes the batch's candidate, and no later step would bind it.
    if (
        role["name"] in {*BATCH_WRITER_ROLES, "conflict-resolver", rebaser.REBASER_ROLE}
        and report.get("outcome") in {"completed", "blocked"}
        and dispatch.get("purpose", "work") == "work"
    ):
        _bind_reassessment(repo, batch, dispatch, report, was_retry, retry_candidate)
    report_json = _persist_report(
        ledger,
        root,
        batch,
        dispatch,
        report,
        auto_accept_policy=auto_accept_policy,
        report_relay=report_relay,
    )
    if resolver_state.is_resolver_brief(dispatch):
        resolver_state.record_report(ledger, root, batch, dispatch, report)
    return report_json, auto_accept_policy


def submit_report(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    path = _agent_authored_file(repo, args.file, "a completion report")
    compact = getattr(args, "compact", False)
    relay_fields = [
        getattr(args, key, None)
        for key in ("relayed_by", "relay_reason", "source_sha256")
    ]
    report_relay: JsonObject | None = None
    if any(value is not None for value in relay_fields):
        if not all(
            _non_empty(value) and value.strip().lower() != "none"
            for value in relay_fields
        ):
            raise CoordinatorError(
                "report relay requires sender, reason and source checksum",
                remedy="pass --relayed-by, --relay-reason and --source-sha256 together",
            )
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise CoordinatorError(
                "cannot read the original worker report",
                remedy="preserve the worker file and restore its read access",
            ) from exc
        checksum = hashlib.sha256(raw).hexdigest()
        if checksum != args.source_sha256:
            raise CoordinatorError(
                "worker report source checksum differs",
                remedy="inspect the original worker file; never rewrite it to pass relay validation",
            )
        try:
            report = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise CoordinatorError(
                "completion report is not valid JSON",
                remedy="return the validation failure to its author; preserve the original file",
            ) from exc
        if not isinstance(report, dict):
            raise CoordinatorError(
                "completion report must be an object",
                remedy="preserve the worker evidence and report its invalid format",
            )
        report_relay = utils.sealed(
            {
                "author_dispatch_id": report.get("dispatch_id"),
                "author_role": report.get("role"),
                "submitted_by": args.relayed_by,
                "reason": args.relay_reason,
                "source_path": str(path),
                "source_sha256": checksum,
                "recorded_at": utils._now(),
            }
        )
        _reject_sensitive(report_relay, "report relay")
    else:
        report = _read_object(path, "completion report")
    root = _state_root(args, repo)
    from harness.orchestration import container_attestation

    container_attestation.attest_before_submit(repo, root, report.get("dispatch_id"))
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, cast(str, report.get("dispatch_id")))
        batch = _load_batch(root, dispatch["batch_id"])
        _require_no_hold_keeping(root, ledger, dispatch, report)
        from harness.orchestration.pinned_configuration import (
            read_snapshot,
            capture_unaccepted,
        )

        try:
            _validate_batch_integrity(root, batch)
            pinned = read_snapshot(dispatch)
            _validate_dispatch(repo, pinned["config"], root, batch, dispatch)
        except CoordinatorError as exc:
            path = capture_unaccepted(root, dispatch, report, exc)
            raise CoordinatorError(
                exc.message, remedy=f"{exc.remedy}; unaccepted evidence: {path}"
            ) from exc
        config = pinned["config"]
        if dispatch["role"] in RUNNER_OWNED_ROLES:
            raise CoordinatorError(
                "QA reports must be produced by the clean-room QA runner",
                remedy="run QA through the clean-room QA runner (qa run), not by hand",
            )
        status = _load_dispatch_status(root, dispatch["dispatch_id"])
        entry = _dispatch_entry(batch, dispatch["dispatch_id"])
        if (
            report_relay is not None
            and path
            != Path(
                dispatch.get("report_staging_path")
                or _agent_inbox(repo) / f"{dispatch['dispatch_id']}.json"
            ).resolve()
        ):
            raise CoordinatorError(
                "relay file does not match the worker staging path",
                remedy="use the exact report_staging_path from the immutable brief",
            )
        if entry and entry.get("report") and (report_relay is not None or compact):
            recorded_path = _records_root(root) / entry["report"]
            recorded = read_state_record(root, recorded_path, "recorded report")
            prior_relay = entry.get("report_relay") or {}
            if recorded != report or (
                report_relay is not None
                and prior_relay.get("source_sha256") != report_relay["source_sha256"]
            ):
                raise CoordinatorError(
                    "a different worker report is already recorded",
                    remedy="inspect the recorded evidence; do not submit or replace it again",
                )
            return {
                "dispatch_id": dispatch["dispatch_id"],
                "state": "reported",
                "report": str(recorded_path),
                "already_recorded": True,
                **({"report_relay": prior_relay} if report_relay is not None else {}),
                "next_coordinator_action": "inspect the decision packet; use report complete only for a pending policy chain",
            }
        if (
            not entry
            or entry.get("state") != "dispatched"
            or status.get("state") not in LIVE_DISPATCH_STATES
        ):
            raise CoordinatorError(
                "completion report requires a dispatched role",
                remedy="only a dispatched role may submit a completion report",
            )
        self_report = status.get("model_self_report")
        if not isinstance(self_report, dict) or self_report.get("match") is not True:
            raise CoordinatorError(
                "a dispatched role must confirm its active model before reporting",
                remedy="pass --model naming the model actually running this session before reporting",
            )
        if (
            requires_attestation(dispatch)
            and status.get("worktree_attestation", {}).get("match") is not True
        ):
            raise CoordinatorError(
                "a dispatched role must attest its canonical Git worktree before reporting",
                remedy="attest the canonical Git worktree (dispatch self-report) before reporting",
            )
        role = pinned["role"]
        with log_context(**extract_enrich_fields(dispatch)):
            _validate_report_in_batch(repo, root, batch, dispatch, report, role)
            for check in report.get("checks_run", ()):
                if (
                    isinstance(check, dict)
                    and parse_check_result(check.get("result")) == "fail"
                ):
                    log_guard_event(
                        _logger,
                        "report.check_failed",
                        "reported check failed: %s",
                        check.get("command"),
                        level=logging.WARNING,
                        source_context=_SOURCE_CONTEXT,
                        command=check.get("command"),
                        result="fail",
                    )
        rebase_check = rebase.rebase_check(repo, report, dispatch)
        # Only a new report must carry its closure: one recorded earlier is decided as a gap.
        carried_items.require_closure(report, dispatch)
        from harness.orchestration.workflow import execution_reaction

        if execution_reaction.awaits_exit(repo, root, dispatch):
            # The store refuses a terminal state while the execution may run: the report is
            # recorded now and the transition waits for the observed exit (ADR 0021, section 6).
            execution_reaction.hold_report(ledger, status, report, report_relay)
            return {
                "dispatch_id": dispatch["dispatch_id"],
                "state": status.get("state"),
                "report": "recorded",
                "awaiting": "execution-exit",
            }
        report_json, auto_accept_policy = _record_report(
            repo, ledger, root, batch, dispatch, report, role, config, report_relay
        )
    response: JsonObject = {
        "dispatch_id": dispatch["dispatch_id"],
        "state": "reported",
        "report": str(report_json),
        **({"report_relay": report_relay} if report_relay else {}),
    }
    # Acceptance belongs to the approved snapshot; progression belongs to a newly validated
    # transition. Never invite resubmission of evidence already durably accepted.
    try:
        current_config = core_config._config(repo)
        current_project = getattr(current_config, "project_snapshot", None)
        if not isinstance(current_project, dict):
            current_project = core_config._project(repo)
    except CoordinatorError as exc:
        response.update(
            {
                "transition_blocked": True,
                "diagnostic": exc.message,
                "remedy": exc.remedy,
            }
        )
        return response
    if dict(current_config) != dict(config) or current_project != pinned["project"]:
        response.update(
            {
                "transition_blocked": True,
                "diagnostic": "configuration changed since dispatch approval",
                "remedy": "review the pending report and approve the next transition under current policy",
            }
        )
        return response
    if rebase_check is not None and not compact:
        # The patch-id comparison of a rebase-fix-forward report (issue #504), for delta-review.
        response["rebase_check"] = rebase_check
    if auto_accept_policy is None:
        if not compact:
            from harness.orchestration.workflow.decisions import decision_packet

            response["decision_packet"] = decision_packet(
                argparse.Namespace(
                    repo=str(repo),
                    state_dir=getattr(args, "state_dir", None),
                    batch=batch["batch_id"],
                    dispatch=dispatch["dispatch_id"],
                )
            )
        if approvals.auto_active(config, batch):
            # Under `auto` the policy decides a report its chain does not accept (issue #643).
            response["next_coordinator_command"] = (
                "python .harness/orchestration/coordinator.py --repo . batch auto-decide "
                f"--batch {batch['batch_id']}"
            )
        elif compact:
            response["next_coordinator_command"] = (
                "python .harness/orchestration/coordinator.py --repo . batch decision-packet "
                f"--batch {batch['batch_id']} --dispatch {dispatch['dispatch_id']}"
            )
        return response
    # The policy decision, risk assessment and next dispatch run after the ledger lock is released,
    # each as an ordinary command revalidated against the persisted report.  The report is
    # recorded whatever happens next, so a stopped chain is answered with its completion route
    # instead of an error that would invite submitting the report again.
    from harness.orchestration.workflow.completion import _completion, _run_policy_chain

    state_dir = getattr(args, "state_dir", None)
    chain = _run_policy_chain(repo, state_dir, dispatch["dispatch_id"])
    response.update(
        {
            "auto_accepted": chain["auto_accepted"],
            "next_action": chain["next_action"],
            "next_dispatch_id": chain["next_dispatch_id"],
        }
    )
    if chain["failed_step"] is not None:
        response["report_sha256"] = next(
            item["report_sha256"]
            for item in batch["dispatches"]
            if item["dispatch_id"] == dispatch["dispatch_id"]
        )
        response["completion"] = _completion(chain, dispatch["dispatch_id"], state_dir)
    return response
