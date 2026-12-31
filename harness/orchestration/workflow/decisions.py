"""The coordinator's decision on a completed dispatch, and where the batch goes next.

A decision is the only place a batch's `next_action` moves.  Retry routing is deliberately narrow:
only operational evidence (verification infrastructure, transport, context pressure) may re-run a
read-only role on the same candidate; anything about the code itself goes back to a developer.
"""

from __future__ import annotations

import argparse
import hashlib
from functools import partial
from pathlib import Path
from typing import cast

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.fmea.ids import FmeaId
from harness.orchestration import (
    extensions,
    mutation_phase,
    operational_hold,
    qa_lane,
)
from harness.orchestration.contract import low_risk_eligible
from harness.orchestration.core import config as core_config
from harness.orchestration.core import state_view, utils
from harness.orchestration.core.config import (
    _extension_names,
    _reject_sensitive,
    _retry_policy,
    _role,
    _worker_attestation_required,
)
from harness.orchestration.core.check_results import check_counts_as_success
from harness.orchestration.core.report_evidence import (
    deferred_environment_criteria,
    evidence_is_none,
)
from harness.orchestration.core.constants import (
    BatchState,
    MUTATION_QA_ROLE,
    RUNNER_OWNED_ROLES,
    PLANNING_ROLES,
    BATCH_WRITER_ROLES,
    batch_writer_role,
    FailureDomain,
    BLOCK_BYPASS_REASON_CATEGORY,
    BLOCK_BYPASS_STAGES,
    DEVELOPER_REASON_CATEGORIES,
    DEVELOPER_RETRY_DECISIONS,
    INCOMPLETE_ITEM_TARGET_ROLES,
    dispatch_role_for_action,
    OPEN_DISPATCH_STATUSES,
    OPERATIONAL_REASON_CATEGORIES,
    RETRY_REASON_CATEGORIES,
    RecoveryRoute,
    RetryReason,
    ReviewRecommendation,
    TOOLING_REASON_CATEGORY,
)
from harness.orchestration.core.git_utils import (
    _candidate_commit,
    _changed_files_between,
    _fetch_ref_tip,
    _git_is_ancestor,
    _remote_branch_tip,
)
from harness.orchestration.core.scope import effective_allowed_paths
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _read_object,
    _repo,
    _safe_id,
)
from harness.orchestration.core.workspace import (
    _agent_authored_file,
    _agent_inbox,
    _integration_ref,
)
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    read_state,
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _records_root,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
)
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow.approval import (
    _approval,
)
from harness.orchestration.workflow import carried_items, conditions, failure_domains
from harness.orchestration.workflow import execution_reaction
from harness.orchestration.workflow.failure_domains import Failure
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow import rebase
from harness.orchestration.workflow import rebaser
from harness.orchestration.workflow import red_test
from harness.orchestration.workflow import resolver_state
from harness.orchestration.workflow import supersede
from harness.orchestration.workflow import scope_extension
from harness.orchestration.workflow.attention import (
    _apply_attention,
    _attention_findings,
)
from harness.orchestration.workflow.history import (
    _dispatch_entry,
    _latest_developer_candidate,
    _pending_report,
    _require_route,
    _risk_for_candidate,
    _settled,
    _superseding_start_commit,
    _validate_batch_integrity,
    _validate_dispatch,
)
from harness.orchestration.workflow.reports import (
    _validate_report_in_batch,
    report_scope_warnings,
    scope_extension_paths,
)

AUTO_ACCEPT_RATIONALE = "Auto-accepted due to low_risk policy and clean report"
MILESTONE_AUTO_ACCEPT_RATIONALE = (
    "Auto-accepted due to milestone policy and clean non-milestone report"
)
AUTO_POLICY_ACCEPT_RATIONALE = (
    "Auto-accepted due to auto policy and clean report without risk triggers"
)


def _blank_note(args: argparse.Namespace) -> bool:
    """Whether the decision carries no recorded note: absent, blank or ``none``."""
    return not _non_empty(args.note) or args.note.strip().lower() == "none"


def _require_bypass_note(args: argparse.Namespace) -> None:
    """Refuse a ``block-bypass`` retry whose note does not name the violation."""
    if getattr(args, "reason_category", None) == BLOCK_BYPASS_REASON_CATEGORY and _blank_note(args):
        raise CoordinatorError(
            "a block-bypass retry requires a recorded note naming the violation",
            remedy="pass --note (other than 'none') naming the hook or tool block the role worked around and how",
        )


def _autopilot_allows_triggers(config: JsonObject, triggers: list[object]) -> bool:
    if not triggers:
        return True
    from harness.orchestration.workflow import auto_policy

    ap = config.get("autopilot_policy")
    policy = ap if isinstance(ap, dict) else {}
    profile = str(policy.get("profile", "prod"))
    rules = auto_policy.profile_rules(profile)
    configured = set(policy.get("auto_accept_risk_triggers") or [])
    for item in triggers:
        if (
            not isinstance(item, str)
            or item not in configured
            or item in rules.blocked_risk_triggers
        ):
            return False
    return True


def _auto_accept_policy(
    config: JsonObject, batch: JsonObject, dispatch: JsonObject, report: JsonObject
) -> str | None:
    """Return the policy authorized to decide this clean, non-milestone report."""
    if not approvals.auto_resumed(batch):
        return None
    policy = config.get("approval_policy")
    if policy != batch.get("approval_policy") or policy not in {
        "low_risk",
        "milestone",
        "auto",
        approvals.AUTO_PILOT_POLICY,
    }:
        return None
    # A stop holds the batch until a human recovery hands it back with --resume-auto (ADR 0047).
    if policy in approvals.AUTO_POLICIES and not approvals.auto_resumed(batch):
        return None
    report_triggers = report.get("risk_triggers") or []
    if policy == approvals.AUTO_PILOT_POLICY:
        triggers_ok = _autopilot_allows_triggers(config, list(report_triggers))
    else:
        triggers_ok = not report_triggers
    if (
        report.get("outcome") != "completed"
        or not evidence_is_none(report.get("blockers"))
        or not evidence_is_none(report.get("risks"))
        or not triggers_ok
        or dispatch.get("purpose") == "publish"
        # A conflict resolution changes code the target never reviewed: a human decides it.
        or dispatch.get("role") == resolver_state.RESOLVER_ROLE
        # The accept of a diagnostician report confirms the cause: only a human, or
        # `batch auto-decide` under its own conditions, decides it (ADR 0052).
        or dispatch.get("role") == red_test.ROLE
        # A not-covered definition-of-done item is never clean; a justified divergence is.
        or plan_rules.not_covered(report)
        # Nor is a review that left a carried item omitted, unverified or open (issue #499).
        or carried_items.carried_gap(report, dispatch)
        # Nor is a read-only report that left brief items undone (issue #501): only a human
        # carries them forward or narrows a retry to them.
        or report.get("incomplete_items")
        # Nor is a developer report that changed files outside the approved scope (issue #633).
        or report_scope_warnings(report, dispatch)
    ):
        return None
    if policy == "low_risk" and not low_risk_eligible(config, batch):
        return None
    if policy in {"milestone", *approvals.AUTO_POLICIES}:
        # `auto` and `auto_pilot` also decide a clean QA report; milestone keeps it for a human.
        if (policy == "milestone" and dispatch.get("role") == "qa") or batch.get(
            "risk_reassessment_required"
        ):
            return None
        candidate = dispatch.get("candidate_commit")
        if isinstance(candidate, str):
            matched_triggers: list[object] = [
                trigger
                for item in batch.get("risk_assessments", [])
                if item.get("candidate_commit") == candidate
                for trigger in (item.get("matched_triggers") or [])
            ]
            if matched_triggers and (
                policy != approvals.AUTO_PILOT_POLICY
                or not _autopilot_allows_triggers(config, matched_triggers)
            ):
                return None
    for check in report.get("checks_run", []):
        result = check.get("result") if isinstance(check, dict) else None
        if not check_counts_as_success(result) and not mutation_phase.checks_are_settled(
            report
        ):
            return None
    review = report.get("review")
    if review is not None:
        if not isinstance(review, dict):
            return None
        for axis in ("standards", "spec"):
            evidence = review.get(axis)
            if (
                not isinstance(evidence, dict)
                or evidence.get("severity") != "clean"
                or evidence.get("findings") != []
                or not evidence_is_none(evidence.get("blockers"))
                or not evidence_is_none(evidence.get("risks"))
            ):
                return None
    return cast(str, policy)


def _packet_scope_warnings(
    repo: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject | None,
    entry: JsonObject,
    plan_file: str | None,
) -> list[str]:
    """What ``batch decide`` records as ``scope_warnings`` for this report, or already recorded."""
    if report is None:
        return []
    if "decision" in entry:
        return list(entry["decision"].get("scope_warnings", []))
    plan = (
        _read_commit_plan(repo, batch, plan_file)
        if plan_file and report.get("role") == "architect"
        else None
    )
    return _scope_warnings(batch, dispatch, report, plan)


def decision_packet(args: argparse.Namespace) -> JsonObject:
    """Return concise approval evidence, with immutable report and diff paths kept in the ledger."""
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with read_state(ledger, repo):
        batch = _load_batch(root, args.batch)
        _validate_batch_integrity(root, batch)
        held = operational_hold.current_hold(root, args.batch)
        entry = None
        if args.dispatch:
            entry = _dispatch_entry(batch, args.dispatch)
            if entry is None:
                raise CoordinatorError(
                    "decision packet dispatch does not belong to this batch",
                    remedy="the decision-packet dispatch does not belong to this batch -- "
                    + INTERNAL_INVARIANT_REMEDY,
                )
        else:
            pending = [
                item
                for item in active_dispatches(batch)
                if item.get("state") == "reported" and "decision" not in item
            ]
            entry = pending[0] if len(pending) == 1 else None
        if entry is None:
            from harness.orchestration.workflow import flow_execution

            flow_packet = flow_execution.gate_decision_packet(batch, root=root)
            if flow_packet is not None:
                return _hold_options(flow_packet, batch, held)
            next_packet: JsonObject = {
                "batch_id": batch["batch_id"],
                "ticket": batch["ticket"],
                "action": "approve next dispatch",
                "branch": batch["branch"],
                "worktree": batch["worktree"],
                "base_sha": batch["base_commit"],
                "snapshot_sha": batch["base_commit"],
                "candidate_sha": None,
                "changed_files": [],
                "checks": [],
                "risks": {"status": "present", "details": "not assessed yet"},
                "blockers": {"status": "none", "details": ""},
                "report": None,
                "diff": None,
                "worker_attestation_required": _worker_attestation_required(
                    core_config._config(repo)
                ),
                "needs_attention": bool(batch.get("needs_attention", False)),
                "route_preview": {
                    "carry-over": _carry_over_preview(repo, root, batch, None, args)
                }
                if getattr(args, "findings_file", None) is not None
                else None,
                "approval_reason": "the next immutable dispatch has not been created",
                "options": ["accept", "block", "full review"],
            }
            return _hold_options(next_packet, batch, held)
        dispatch = _load_dispatch(root, entry["dispatch_id"])
        report = (
            _pending_report(root, batch, entry)
            if entry.get("state") == "reported"
            else None
        )
        candidate = dispatch.get("candidate_commit")
        changed = (
            report.get("changed_files", [])
            if report
            else dispatch.get("review_scope", [])
        )
        risk = (
            _risk_for_candidate(root, batch, candidate)
            if isinstance(candidate, str)
            else None
        )
        resolve = partial(_candidate_commit, repo)
        coverage, coverage_source = (
            plan_rules.coverage(report, dispatch, resolve) if report else (None, None)
        )
        route_preview: JsonObject | None = None
        if report is not None and "decision" not in entry and held is not None:
            # Nothing is decided on a held batch: recovery comes first, never an abandon.
            route_preview = {"hold": held.to_dict()}
        elif report is not None and "decision" not in entry:
            # The same computation ``batch decide`` runs, with the same flags; nothing is written.
            try:
                retry_preview = _decide_retry_route(
                    repo, root, batch, dispatch, report, args
                )
            except CoordinatorError as exc:
                # ``batch decide --decision retry`` refuses with this error; the packet still renders.
                retry_preview = {
                    "route": None,
                    "refused": exc.message,
                    "remedy": exc.remedy,
                }
                if isinstance(exc, UnprovenFailureError):
                    retry_preview["failure"] = exc.failure.to_json()
            route_preview = {"retry": retry_preview, "abandon": {"route": "abandon"}}
            if (
                getattr(args, "findings_file", None) is None
                and not report.get("incomplete_items")
                and report.get("outcome") == "completed"
            ):
                # What an accept records when the integration base moved (issue #1010).
                accept_rebase = _accept_rebase_routing(
                    repo, core_config._config(repo), batch, dispatch, report
                )
                if accept_rebase is not None:
                    route_preview["accept"] = accept_rebase
        if getattr(args, "findings_file", None) is not None:
            route_preview = {
                **(route_preview or {}),
                "carry-over": _carry_over_preview(
                    repo,
                    root,
                    batch,
                    (dispatch, report)
                    if report is not None and "decision" not in entry
                    else None,
                    args,
                ),
            }
        elif (
            report is not None
            and "decision" not in entry
            and report.get("incomplete_items")
        ):
            # What ``batch decide --decision accept --carry-incomplete`` would record (issue #501).
            route_preview = {
                **(route_preview or {}),
                "carry-over": _incomplete_carry_preview(batch, dispatch, report),
            }
        packet: JsonObject = {
            "batch_id": batch["batch_id"],
            "ticket": batch["ticket"],
            "action": "decide completion report"
            if report
            else "approve and send dispatch",
            "dispatch_id": dispatch["dispatch_id"],
            "role": dispatch["role"],
            "runtime": dispatch["resolved_runtime"],
            "branch": dispatch["branch"],
            "worktree": dispatch["worktree"],
            "base_sha": batch["base_commit"],
            "snapshot_sha": dispatch.get("snapshot_commit", batch["base_commit"]),
            "candidate_sha": candidate,
            "changed_files": changed,
            "scope": dispatch["write_paths"] or dispatch.get("review_scope", []),
            "worker_attestation_required": dispatch.get(
                "worker_attestation_required", False
            ),
            "needs_attention": bool(batch.get("needs_attention", False)),
            "route_preview": route_preview,
            "transition_digest": dispatch.get("transition_digest"),
            "summary": report.get("output") if report else "immutable brief prepared",
            "checks": report.get("checks_run", [])
            if report
            else [
                {"command": command, "result": "pending"}
                for command in dispatch["verification_commands"]
            ],
            "risks": report.get("risks")
            if report
            else (risk.get("matched_triggers") if risk else "not assessed yet"),
            "blockers": report.get("blockers") if report else "none",
            "dod_coverage": coverage,
            "dod_coverage_source": coverage_source,
            "carried_items": carried_items.packet_items(dispatch, report),
            "carried_items_gap": carried_items.carried_gap(report, dispatch)
            if report
            else [],
            "scope_warnings": _packet_scope_warnings(
                repo,
                batch,
                dispatch,
                report,
                entry,
                getattr(args, "commit_plan_file", None),
            ),
            "incomplete_items": report.get("incomplete_items", []) if report else [],
            "commit_plan_divergence": (
                plan_rules.divergence(report, dispatch, resolve) if report else None
            )
            if dispatch["role"] != "code-review"
            else dispatch.get("commit_plan_divergence"),
            "rebase_check": rebase.rebase_check(repo, report, dispatch)
            if report
            else None,
            "unenforced_restrictions": list(dispatch.get("unenforced_restrictions") or []),
            "report": str(_records_root(root) / entry["report"]) if report else None,
            "diff": f"git diff {rebase.batch_base(repo, batch)}..{candidate}"
            if candidate
            else None,
            "approval_reason": "a human decision is required before the ledger may advance this gate",
            "options": [
                "accept",
                "retry",
                "block",
                "abandon",
                "full review",
                "delta-review",
            ],
        }
        if report and "qa_stages" in report:
            packet["qa_stages"] = report["qa_stages"]
        if report and report.get("outcome") == "blocked":
            blocked_options = ["retry", "block", "abandon"]
            packet["options"] = blocked_options
            packet["recovery_route"] = {
                "decision": "retry",
                "options": blocked_options,
                "approval_required": True,
                "next_role": dispatch.get("role"),
            }
        return _hold_options(packet, batch, held)


def _hold_options(
    packet: JsonObject, batch: JsonObject, held: operational_hold.Hold | None
) -> JsonObject:
    """The packet with the batch's operational hold: a held batch offers no option, only the
    recovery route (ADR 0026)."""
    packet["operational_hold"] = None if held is None else held.to_dict()
    if held is None:
        return packet
    batch_id = batch["batch_id"]
    # Recovery never resolves attention, so a raised one is resolved before resume.
    resolve = (
        [f"batch attention resolve --batch {batch_id}"]
        if batch.get("needs_attention") is True
        else []
    )
    packet["options"] = []
    packet["approval_reason"] = (
        "the runtime store holds this batch; recovery comes before any decision"
    )
    packet["recovery_route"] = {
        "decision": None,
        "options": [],
        "approval_required": True,
        "commands": [
            f"recovery status --batch {batch_id}",
            *resolve,
            f"recovery resume --batch {batch_id}",
        ],
    }
    return packet


def _carry_over_preview(
    repo: Path,
    root: Path,
    batch: JsonObject,
    pending: tuple[JsonObject, JsonObject] | None,
    args: argparse.Namespace,
) -> JsonObject:
    """The carry-over routing record ``--findings-file`` would record now; nothing is written.

    With a pending report (its brief and report), that is ``batch decide --decision accept
    --findings-file``; without one, ``batch carry-over``. A refusal renders as the error the command
    refuses with, like the retry preview.
    """
    try:
        if pending is None:
            return carried_items.carry_over_preview(
                repo, root, batch, args.findings_file
            )
        dispatch, report = pending
        if report.get("outcome") != "completed":
            raise CoordinatorError(
                "a non-completed role report cannot be accepted or warning-overridden",
                remedy="only accept or warning-override a completed role report",
            )
        findings = _decision_findings(
            repo,
            dispatch,
            report,
            argparse.Namespace(**{**vars(args), "decision": "accept"}),
        )
        return carried_items.carry_over_routing(
            _candidate_commit(repo, report["commit_sha"]),
            carried_items.next_item_ids(batch, len(findings)),
        )
    except CoordinatorError as exc:
        return {"route": None, "refused": exc.message, "remedy": exc.remedy}


class UnprovenFailureError(failure_domains.FailureRefusal):
    """A retry that would send a developer back to fix code although no code defect is proven.

    ``failure`` is the one failure domain the report shows; the refusal writes nothing."""


# A read-only stage (and the publish boundary) never sends a developer back on its own say.
UNPROVEN_REFUSAL_STAGES = frozenset({*BLOCK_BYPASS_STAGES, MUTATION_QA_ROLE, "publish"})


def _spends_developer_retry(routing: object) -> bool:
    """Whether a retry's routing record spends ``retry_policy.max_developer_retries``.

    Only a proven code defect (``failure.domain == code_test``) does. A record written before
    failure domains existed has no ``failure`` and counts as it always did."""
    if not isinstance(routing, dict) or "failure" not in routing:
        return True
    return failure_domains.domain_of(routing) == FailureDomain.CODE_TEST


def spends_developer_budget(routing: JsonObject) -> bool:
    """Whether a retry's routing spends ``retry_policy.max_developer_retries``: a developer-retry
    that is not a ``tooling-retry`` and whose failure domain is ``code_test`` (or has none).

    The one predicate ``batch decide`` and the auto policy share, so the budget stops agree."""
    if routing["route"] == RecoveryRoute.DIAGNOSE_RETRY:
        # A new diagnosis of a bugfix batch spends the developer budget (ADR 0052).
        return True
    return (
        routing["next_action"] == "developer-retry"
        and routing["route"] != "tooling-retry"
        and _spends_developer_retry(routing)
    )


def _developer_retry_count(batch: JsonObject) -> int:
    """Count approved retry decisions that spend the developer budget, not ordinary initial
    developer dispatches. A ``tooling-retry`` re-runs work a tool blocked, so it spends no
    developer retry (issue #500); neither does a retry whose failure domain is not ``code_test``
    (infrastructure, environment_preparation, policy, tooling, timeout, cancelled, unknown)."""
    return sum(
        1
        for decision in batch.get("coordinator_decisions", [])
        if decision.get("decision") in DEVELOPER_RETRY_DECISIONS
        and (
            (
                decision.get("next_role") == batch_writer_role(batch)
                and not (
                    isinstance(decision.get("routing"), dict)
                    and decision["routing"].get("route") == "tooling-retry"
                )
                and _spends_developer_retry(decision.get("routing"))
            )
            or (
                isinstance(decision.get("routing"), dict)
                and decision["routing"].get("route") == RecoveryRoute.DIAGNOSE_RETRY
            )
        )
    )


def _developer_retry_budget_exhausted(config: JsonObject, batch: JsonObject) -> bool:
    return (
        _developer_retry_count(batch) >= _retry_policy(config)["max_developer_retries"]
    )


def _review_severity(review: JsonObject) -> dict[str, str]:
    return {axis: review[axis]["severity"] for axis in ("standards", "spec")}


QA_INFRASTRUCTURE_CATEGORY = RetryReason.VERIFICATION_INFRASTRUCTURE


def _qa_preparation_failure(report: JsonObject) -> Failure | None:
    """The failure domain of a QA report whose preparation stage failed (issue #618); ``None`` for
    any other report.

    The facts come from the structured ``qa_stages`` the clean-room runner recorded, never from
    the stage alone (``failure_domains.of_qa_stages`` holds the rules).
    """
    stages = report.get("qa_stages")
    if not isinstance(stages, dict) or stages.get("failed_stage") != "preparation":
        return None
    return failure_domains.of_qa_stages(stages)


def _runtime_domain_commands(report: JsonObject) -> set[str]:
    """The commands of a QA report's failed gate stages whose ending the runtime classified: their
    exit code is no result of the command itself, so their failed check proves no code defect."""
    stages = report.get("qa_stages")
    entries = stages.get("stages") if isinstance(stages, dict) else None
    return {
        str(entry.get("command"))
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
        and entry.get("stage") == "gate"
        and entry.get("result") == "fail"
        and entry.get("domain") is not None
    }


def _qa_runtime_failure(report: JsonObject) -> Failure | None:
    """The structured tooling or timeout domain the runtime recorded on a QA report's failed
    stage; ``None`` for any other report."""
    failure = failure_domains.of_qa_stages(report.get("qa_stages"))
    if (
        failure is not None
        and failure.method == failure_domains.STRUCTURED
        and failure.domain in {FailureDomain.TOOLING, FailureDomain.TIMEOUT}
    ):
        return failure
    return None


# The failure domain of each reason a blocked mutation-qa report names. None of them judges the
# code, so none sends a developer back.
_MUTATION_DOMAINS = {
    mutation_phase.REASON_PREPARATION: FailureDomain.ENVIRONMENT_PREPARATION,
    mutation_phase.REASON_TOOL: FailureDomain.TOOLING,
    mutation_phase.REASON_BASELINE: FailureDomain.INFRASTRUCTURE,
    mutation_phase.REASON_PARTIAL: FailureDomain.TIMEOUT,
    mutation_phase.REASON_UNDECIDED: FailureDomain.TOOLING,
}


def _mutation_failure(report: JsonObject) -> Failure | None:
    """The structured failure of a blocked mutation-qa report; ``None`` for any other report."""
    section = report.get("mutation")
    reason = section.get("reason") if isinstance(section, dict) else None
    domain = _MUTATION_DOMAINS.get(str(reason))
    if domain is None or report.get("outcome") != "blocked":
        return None
    return failure_domains.structured(domain, f"mutation.reason={reason}")


def _require_mutation_budget(
    batch: JsonObject, dispatch: JsonObject, routing: JsonObject
) -> None:
    """Refuse a repeat of the mutation phase beyond its own budget on one candidate."""
    if (
        dispatch.get("role") != MUTATION_QA_ROLE
        or routing.get("next_action") != MUTATION_QA_ROLE
    ):
        return
    used = sum(
        1
        for decision in batch.get("coordinator_decisions", [])
        if mutation_phase.is_retry_of_phase(decision.get("routing"))
        and decision["routing"].get("next_action") == MUTATION_QA_ROLE
        and decision["routing"].get("candidate_commit") == routing.get("candidate_commit")
    )
    _refuse_exhausted_mutation_budget(
        dispatch, used, f"pass --retry-role {batch_writer_role(batch)}"
    )


def _flow_mutation_repeats(batch: JsonObject, candidate: object) -> int:
    """How many repeats of the mutation phase a ``retry`` already gave one candidate of a flow."""
    return sum(
        1
        for entry in batch["flow_state"]["history"]
        if entry.get("outcome") == "stage_retry"
        and entry.get("decision") == "retry"
        and entry["gate"]["name"] == MUTATION_QA_ROLE
        and entry["run_context"]["candidate_commit"] == candidate
    )


def _refuse_exhausted_mutation_budget(dispatch: JsonObject, used: int, to_writer: str) -> None:
    """Refuse one more repeat of the mutation phase after ``used`` repeats on its candidate.

    The limit is the one the dispatch pinned, ``operations.mutation_qa.max_infrastructure_retries``;
    it is apart from the infrastructure retries of qa and from the developer retries. ``to_writer``
    tells the approver how this batch returns the work to its writer.
    """
    from harness.orchestration.pinned_configuration import read_snapshot

    limit = mutation_phase.operation_limits(
        read_snapshot(dispatch)["config"]
    ).max_infrastructure_retries
    if used >= limit:
        raise CoordinatorError(
            f"the {MUTATION_QA_ROLE} retry budget is exhausted for this candidate: {used} of "
            f"{limit} repeats ran",
            remedy="fix the cause the report names, then block or abandon this batch, or "
            f"{to_writer} when the code or the tests are at fault",
        )


def _retry_evidence(
    report: JsonObject, candidate_moved: bool
) -> tuple[RetryReason, str, Failure] | None:
    """The reason category a report's structured data dictates by itself, what showed it and the
    failure domain it proves.

    Findings, an explicit reviewer retry, a warning/blocker severity, a failed check and a moved
    candidate all mean the work itself has to change. Free text (``blockers``, ``output``) is never
    consulted: a sentence that merely mentions infrastructure proves nothing.
    """
    review = report.get("review")
    if isinstance(review, dict):
        for axis in ("standards", "spec"):
            evidence = review.get(axis)
            if isinstance(evidence, dict) and (
                evidence.get("findings")
                or evidence.get("severity") in {"warning", "blocker"}
            ):
                field = "findings" if evidence.get("findings") else "severity"
                return (
                    (RetryReason.REQUIREMENTS if axis == "spec" else RetryReason.CODE),
                    f"the {axis} axis carries a finding or a warning/blocker severity",
                    failure_domains.structured(
                        FailureDomain.CODE_TEST, f"review.{axis}.{field}"
                    ),
                )
        if review.get("recommendation") == ReviewRecommendation.RETRY:
            return (
                RetryReason.CODE,
                "the reviewer explicitly recommends another developer pass",
                failure_domains.structured(
                    FailureDomain.CODE_TEST,
                    f"review.recommendation={ReviewRecommendation.RETRY}",
                ),
            )
    if carried_items.marks_open(report):
        return (
            RetryReason.CODE,
            "the review confirms a carried item is still open",
            failure_domains.structured(
                FailureDomain.CODE_TEST, "carried item still open"
            ),
        )
    checks = report.get("checks_run")
    runtime_ended = _runtime_domain_commands(report)
    if isinstance(checks, list):
        for index, check in enumerate(checks):
            if (
                isinstance(check, dict)
                and check.get("result") == "fail"
                and check.get("command") not in runtime_ended
            ):
                return (
                    RetryReason.CODE,
                    "a verification check failed",
                    failure_domains.structured(
                        FailureDomain.CODE_TEST, f"checks_run[{index}].result=fail"
                    ),
                )
    resolver = report.get("resolver")
    if isinstance(resolver, dict) and resolver.get("cause") == "task-defect":
        return (
            RetryReason.CODE,
            "the conflict resolver found a defect in the ticket's own change",
            failure_domains.structured(
                FailureDomain.CODE_TEST, "resolver.cause=task-defect"
            ),
        )
    preparation = _qa_preparation_failure(report)
    if preparation is not None and preparation.domain == FailureDomain.CODE_TEST:
        return (
            RetryReason.CODE,
            "QA preparation failed on a confirmed defect in the project files and no code check started",
            preparation,
        )
    if candidate_moved:
        # By decision (accepted architect risk 4) a moved candidate maps to ``code_test``: the
        # work itself changed, the route stays a developer retry and spends the budget as before.
        # It is the one ``code_test`` the ledger proves, not a defect a report names.
        return (
            RetryReason.CANDIDATE_CHANGE,
            "the candidate changed after the dispatch was pinned",
            failure_domains.structured(
                FailureDomain.CODE_TEST,
                "candidate_commit moved after the dispatch was pinned",
                "ledger",
            ),
        )
    return None


def _named_failure(
    domain: FailureDomain,
    approver_matched: str,
    classifier_matched: str,
    by_classifier: bool,
    explicit_by: str,
) -> Failure:
    """The failure of a reason category that someone named, not a structured fact.

    A classifier hint proves nothing, so it is ``unknown``; any other namer is the approver's own
    evidence."""
    if by_classifier:
        return failure_domains.unrecognised(classifier_matched, explicit_by)
    return failure_domains.approver(domain, approver_matched, explicit_by)


def _operational_failure(
    category: RetryReason, by_classifier: bool, explicit_by: str
) -> Failure:
    """The failure of a blocked report whose operational category was named.

    A critical ``context_pressure`` observation shows itself; a classifier hint proves nothing; any
    other named category is the approver's own evidence."""
    if category == RetryReason.CONTEXT_PRESSURE:
        return failure_domains.structured(
            FailureDomain.INFRASTRUCTURE, "context_pressure.level=critical", "ledger"
        )
    return _named_failure(
        FailureDomain.INFRASTRUCTURE,
        f"--reason-category {category}; outcome=blocked",
        f"{category} named by a classifier hint",
        by_classifier,
        explicit_by,
    )


def _retry_routing(
    stage: str,
    report: JsonObject,
    *,
    dispatch_candidate: str | None,
    current_candidate: str | None,
    explicit_category: object,
    pressure_recorded: bool = False,
    narrowed: bool = False,
    explicit_by: str = "approver",
    developer_forced: bool = False,
    writer_role: str = "developer",
    scope_extended: bool = False,
) -> JsonObject:
    """Decide where a ``retry`` goes, from structured report data only (no I/O).

    The routing record carries ``failure``: the one ADR 0019 failure domain with its structured
    evidence (``failure_domains.Failure``). ``explicit_by`` names who gave ``explicit_category``:
    the approver, or ``classifier:<name>`` for a classifier hint, which never proves a code defect.
    A route that sends a developer back from a read-only stage needs ``code_test`` evidence: with
    any other domain it raises ``UnprovenFailureError``, unless ``developer_forced`` says the
    approver took the developer retry on their own decision (``--retry-role developer``). A
    blocked developer whose cause is unproven runs again without spending the budget (its domain
    is ``unknown``, so the auto policy stops there).

    ``stage`` is the pipeline stage that reported: architect, developer, code-review, qa or
    publish. A read-only stage (or the publish boundary) is re-run on the *same* candidate only
    when the report was blocked and nothing but an operational reason -- verification
    infrastructure or transport -- explains it. Any finding, failed check or moved candidate
    routes to a developer retry; an unclear reason routes there only from a developer stage and
    is refused from a read-only one (see above). ``context-pressure``
    is operational only when a critical ``context_pressure`` observation was recorded for the reported
    dispatch (``pressure_recorded``); a claim without that observation is ``unknown``. ``tooling``
    comes only from a blocked report's structured ``tooling_blocker`` (an approver may name it, never
    replace it) and routes ``tooling-retry``: the same stage again, a developer from its last commit.
    ``block-bypass`` comes only from an approver, for a read-only stage whose role worked around a
    block: the report is no evidence, so only a moved candidate overrides its ``bypass-rerun``.
    ``narrowed`` (``--narrowed``) re-runs a read-only stage on its report's incomplete items only.
    """
    if explicit_category is not None and (
        not isinstance(explicit_category, str) or explicit_category not in RetryReason
    ):
        raise CoordinatorError(
            f"unknown retry reason category {explicit_category!r}",
            remedy=f"pass --reason-category as one of: {', '.join(RETRY_REASON_CATEGORIES)}",
        )
    if explicit_category is not None:
        explicit_category = RetryReason(explicit_category)
    if narrowed:
        return _narrowed_routing(
            stage,
            report,
            dispatch_candidate=dispatch_candidate,
            current_candidate=current_candidate,
            explicit_category=explicit_category,
        )
    bypass_named = explicit_category == BLOCK_BYPASS_REASON_CATEGORY
    if bypass_named and stage not in BLOCK_BYPASS_STAGES:
        raise CoordinatorError(
            f"{BLOCK_BYPASS_REASON_CATEGORY} re-runs only a read-only {', '.join(BLOCK_BYPASS_STAGES)} report, not a {stage} report",
            remedy=f"retry a {stage} that worked around a hook or tool block with a developer reason category ({', '.join(DEVELOPER_REASON_CATEGORIES)}), or block the batch",
        )
    candidate_bound = stage in {"code-review", *RUNNER_OWNED_ROLES, "publish"}
    unchanged = (
        dispatch_candidate is not None and dispatch_candidate == current_candidate
    )
    outcome = report.get("outcome")
    structured = _retry_evidence(
        {} if bypass_named else report, candidate_bound and not unchanged
    )
    by_classifier = explicit_by.startswith("classifier:")
    # A classifier hint is no proof, so a structured fact of the report outranks it.
    if explicit_category in DEVELOPER_REASON_CATEGORIES and not (
        by_classifier and structured is not None
    ):
        category, basis = explicit_category, "the approver named this reason category"
        failure = _named_failure(
            FailureDomain.CODE_TEST,
            f"--reason-category {explicit_category}",
            f"classifier hint {explicit_category} is no proof of a code defect",
            by_classifier,
            explicit_by,
        )
    elif structured is not None:
        category, basis, failure = structured
    elif (
        stage == "qa"
        and not bypass_named
        and explicit_category in {None, QA_INFRASTRUCTURE_CATEGORY}
        and outcome == "blocked"
        and (preparation := _qa_preparation_failure(report)) is not None
        and preparation.domain == FailureDomain.ENVIRONMENT_PREPARATION
    ):
        category = QA_INFRASTRUCTURE_CATEGORY
        basis = "QA preparation failed on a confirmed infrastructure cause and no code check started, so the candidate code was not verified"
        failure = preparation
    elif (
        stage == "qa"
        and not bypass_named
        and explicit_category in {None, QA_INFRASTRUCTURE_CATEGORY}
        and outcome == "blocked"
        and (runtime := _qa_runtime_failure(report)) is not None
    ):
        category = QA_INFRASTRUCTURE_CATEGORY
        basis = (
            f"the runtime classified the ending of a QA command as {runtime.domain}, so the "
            "candidate code was not judged"
        )
        failure = runtime
    elif (
        explicit_category in {None, QA_INFRASTRUCTURE_CATEGORY}
        and (unjudged := _mutation_failure(report)) is not None
    ):
        category = QA_INFRASTRUCTURE_CATEGORY
        basis = (
            f"the mutation run gave no verdict ({unjudged.matched}), so neither the code nor its "
            "tests were judged"
        )
        failure = unjudged
    elif (
        stage == "qa"
        and explicit_category is None
        and not bypass_named
        and outcome == "blocked"
        and (unconfirmed := _qa_preparation_failure(report)) is not None
    ):
        raise UnprovenFailureError(
            "QA preparation failed with a cause the coordinator could not confirm, so the report needs triage before any retry",
            fmea=FmeaId.QA_PREPARATION_UNCONFIRMED,
            failure=unconfirmed,
        )
    elif bypass_named:
        category = BLOCK_BYPASS_REASON_CATEGORY
        basis = "the approver found that the role worked around a hook or tool block, so its findings, checks and outcome are no evidence"
        failure = _named_failure(
            FailureDomain.POLICY,
            f"--reason-category {BLOCK_BYPASS_REASON_CATEGORY}",
            f"classifier hint {BLOCK_BYPASS_REASON_CATEGORY} is no proof that the role "
            "worked around a block",
            by_classifier,
            explicit_by,
        )
    elif (
        explicit_category in {None, TOOLING_REASON_CATEGORY}
        and outcome == "blocked"
        and "tooling_blocker" in report
    ):
        category = TOOLING_REASON_CATEGORY
        basis = "the blocked report carries a structured tooling_blocker (tool, command, message)"
        failure = failure_domains.structured(FailureDomain.TOOLING, "tooling_blocker")
    elif (
        explicit_category is None
        and stage == "developer"
        and outcome == "blocked"
        and scope_extended
    ):
        # Issue #1377: the developer stopped for a path outside the batch scope and asked for it
        # in scope_extension, and the batch scope now holds every requested path (the auto policy
        # or `batch extend-scope` appended them). The developer runs again on the requirements
        # with the wider scope. The code_test domain spends a developer retry, so the budget
        # bounds a developer that keeps asking. Without the extension the cause stays unknown.
        category = RetryReason.REQUIREMENTS
        basis = "the blocked developer report carries a structured scope_extension, and the batch scope now holds its paths"
        failure = failure_domains.structured(FailureDomain.CODE_TEST, "scope_extension")
    elif explicit_category == TOOLING_REASON_CATEGORY:
        category = RetryReason.UNKNOWN
        basis = f"the approver named tooling, but outcome={outcome} carries no structured tooling_blocker"
        failure = failure_domains.unrecognised(
            f"--reason-category tooling without a tooling_blocker (outcome={outcome})",
            explicit_by,
        )
    elif explicit_category == "context-pressure" and not pressure_recorded:
        category = RetryReason.UNKNOWN
        basis = "context-pressure was named, but no critical context_pressure observation exists for the reported dispatch"
        failure = failure_domains.unrecognised(
            "--reason-category context-pressure without a critical context_pressure observation",
            explicit_by,
        )
    elif explicit_category in OPERATIONAL_REASON_CATEGORIES and outcome == "blocked":
        category = explicit_category
        basis = f"the report is blocked with no finding, no failed check and an unchanged candidate, and the approver named {category}"
        failure = _operational_failure(category, by_classifier, explicit_by)
    elif explicit_category in OPERATIONAL_REASON_CATEGORIES:
        category = RetryReason.UNKNOWN
        basis = f"the approver named {explicit_category}, but outcome={outcome} does not show a blocked run"
        failure = failure_domains.unrecognised(
            f"--reason-category {explicit_category} with outcome={outcome}", explicit_by
        )
    else:
        category, basis = (
            RetryReason.UNKNOWN,
            "no structured evidence classifies the cause",
        )
        failure = failure_domains.unrecognised(
            "no structured evidence classifies the cause", "report"
        )
    if category == TOOLING_REASON_CATEGORY:
        next_action = (
            "developer-retry"
            if stage == "developer"
            else rebaser.REBASE_NEXT_ACTION
            if stage == rebaser.REBASER_ROLE
            else "diagnose"
            if stage == "diagnostician"
            else stage
        )
        route = RecoveryRoute.TOOLING_RETRY
        restart = (
            "continues from the developer's last commit"
            if stage == "developer"
            else "repeats the stage on the same SHA"
        )
        outcome_sentence = (
            f"a new {stage} dispatch {restart}; it spends no developer retry and the "
            "earlier brief, report and tooling blocker stay as audit evidence"
        )
    elif category == BLOCK_BYPASS_REASON_CATEGORY:
        next_action, route = stage, RecoveryRoute.BYPASS_RERUN
        outcome_sentence = (
            f"a new independent {stage} dispatch runs on the same SHA under an explicit approval; "
            "the bypassing report is neither accepted nor overridden and stays only as audit evidence"
        )
    elif stage == "architect":
        next_action, route = "architect", RecoveryRoute.ARCHITECT_RETRY
        outcome_sentence = "a new architect dispatch runs; no developer starts before an architect report is accepted"
    elif stage == "diagnostician":
        next_action, route = "diagnose", RecoveryRoute.DIAGNOSE_RETRY
        outcome_sentence = (
            "a new diagnostician dispatch runs and spends one developer retry; no developer "
            "starts before a confirm-cause decision is accepted"
        )
    elif (
        stage == resolver_state.RESOLVER_ROLE
        and (report.get("resolver") or {}).get("cause") != "task-defect"
    ):
        # An integration incompatibility continues with a resolver; the ticket's own defect falls
        # through to a regular developer retry below.
        next_action, route = (
            resolver_state.RESOLVER_NEXT_ACTION,
            RecoveryRoute.SAME_CANDIDATE_RERUN,
        )
        outcome_sentence = "a new conflict-resolver dispatch retries the same target; it is a fix on that target and spends no cycle"
    elif stage == rebaser.REBASER_ROLE and category in OPERATIONAL_REASON_CATEGORIES:
        # An operational failure of the rebaser repeats the same rebase (issue #1010).
        next_action, route = (
            rebaser.REBASE_NEXT_ACTION,
            RecoveryRoute.SAME_CANDIDATE_RERUN,
        )
        outcome_sentence = (
            "a new rebaser dispatch carries the same accepted candidate onto the same target; "
            "it spends no developer retry"
        )
    elif candidate_bound and category in OPERATIONAL_REASON_CATEGORIES:
        next_action, route = stage, RecoveryRoute.SAME_CANDIDATE_RERUN
        outcome_sentence = (
            f"a new independent {stage} dispatch runs on the unchanged candidate; "
            "the earlier brief, report and blocker stay as audit evidence"
        )
    else:
        if (
            stage in UNPROVEN_REFUSAL_STAGES
            and failure.domain != FailureDomain.CODE_TEST
            and not developer_forced
        ):
            raise UnprovenFailureError(
                f"the {stage} report proves no code defect (failure domain {failure.domain}: "
                f"{failure.matched}), so a developer retry would spend the retry budget without a cause",
                remedy="name the cause with --reason-category: one of "
                f"{', '.join(DEVELOPER_REASON_CATEGORIES)} when the code is at fault, or an "
                "operational one (verification-infrastructure, transport, tooling) with its "
                f"structured evidence; pass --retry-role {writer_role} to take a writer retry on your "
                "own approval; or block the batch",
                failure=failure,
            )
        next_action, route = (
            "developer-retry",
            RecoveryRoute.DEVELOPER_RETRY,
        )
        outcome_sentence = "a developer retry must produce a new candidate commit, which needs a new risk assessment"
    return {
        "route": route,
        "previous_role": stage,
        "reason_category": RetryReason(category),
        "next_role": {
            "developer-retry": "developer",
            "diagnose": "diagnostician",
            resolver_state.RESOLVER_NEXT_ACTION: resolver_state.RESOLVER_ROLE,
            rebaser.REBASE_NEXT_ACTION: rebaser.REBASER_ROLE,
        }.get(next_action, next_action),
        "next_action": next_action,
        "rationale": f"{stage} reported outcome={outcome}: {basis}; {outcome_sentence}.",
        "candidate_commit": dispatch_candidate if unchanged else None,
        "failure": failure.to_json(),
    }


def _narrowed_routing(
    stage: str,
    report: JsonObject,
    *,
    dispatch_candidate: str | None,
    current_candidate: str | None,
    explicit_category: str | None,
) -> JsonObject:
    """A retry of the same read-only stage on the incomplete items its report listed (issue #501).

    The items alone decide the route: ``narrowed-retry``, or ``tooling-retry`` (category
    ``tooling``) when any item carries a ``tooling_blocker``. Structured evidence that the work
    itself must change (a finding, a warning/blocker severity, an open carried item, a failed
    check, a moved candidate) is never set aside by narrowing. No developer retry is spent.
    """
    if stage not in INCOMPLETE_ITEM_TARGET_ROLES:
        raise CoordinatorError(
            f"--narrowed re-runs only a {', '.join(INCOMPLETE_ITEM_TARGET_ROLES)} report, "
            f"not a {stage} report",
            remedy="drop --narrowed; the retry then routes by the report's structured evidence",
        )
    items = report.get("incomplete_items") or []
    if not items:
        raise CoordinatorError(
            f"--narrowed needs a {stage} report that lists incomplete_items",
            remedy="drop --narrowed; the retry then routes by the report's structured evidence",
        )
    if explicit_category is not None:
        raise CoordinatorError(
            "--narrowed takes no --reason-category: the incomplete items decide the route",
            remedy="drop --reason-category; an item's tooling_blocker makes the narrowed retry "
            "a tooling-retry",
        )
    unchanged = (
        dispatch_candidate is not None and dispatch_candidate == current_candidate
    )
    structured = _retry_evidence(report, stage == "code-review" and not unchanged)
    if structured is not None:
        raise CoordinatorError(
            f"a narrowed retry cannot set aside structured evidence: {structured[1]}",
            remedy=f"drop --narrowed; the retry then routes by that evidence "
            f"(reason category {structured[0]})",
        )
    tooled = sum(1 for item in items if "tooling_blocker" in item)
    if tooled:
        category: RetryReason | None = TOOLING_REASON_CATEGORY
        route = RecoveryRoute.TOOLING_RETRY
        basis = f"{tooled} of its {len(items)} incomplete items carry a tooling_blocker"
        failure = failure_domains.structured(
            FailureDomain.TOOLING, "incomplete_items[].tooling_blocker"
        )
    else:
        category, route = None, RecoveryRoute.NARROWED_RETRY
        basis = f"it lists {len(items)} incomplete items"
        failure = failure_domains.unrecognised(
            "incomplete_items carry no proof of a cause", "report"
        )
    return {
        "route": route,
        "previous_role": stage,
        "reason_category": category,
        "next_role": stage,
        "next_action": stage,
        "rationale": f"{stage} reported outcome={report.get('outcome')}: {basis}; a new {stage} "
        "dispatch on the same SHA carries only those items and spends no developer retry; the "
        "earlier brief and report stay as audit evidence.",
        "candidate_commit": dispatch_candidate if unchanged else None,
        "failure": failure.to_json(),
    }


def _reporting_stage(dispatch: JsonObject, report: JsonObject) -> str:
    """Identify the lifecycle stage that a completion report closes.

    Args:
        dispatch: Approved brief that sets the dispatch purpose.
        report: Completion report whose role matches the dispatch.

    Returns:
        ``publish`` for a publication, ``developer`` for implementation work by any writer,
        or the reporting role for other stages.
    """
    if dispatch.get("purpose") == "publish":
        return "publish"
    return (
        "developer"
        if report["role"] in BATCH_WRITER_ROLES
        else cast(str, report["role"])
    )


def _record_condition(
    repo: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    stage: str,
    decision: JsonObject,
    approver: str,
) -> None:
    """Record what a conditional accept leaves open, after proving what can be proven.

    A work stage must name a real candidate commit. A publish is an external effect, so the remote
    branch tip must already be the candidate; that evidence closes its condition at once.
    """
    work = stage in {"developer", "conflict-resolver", "rebaser"}
    candidate = (
        _candidate_commit(repo, report["commit_sha"])
        if work or stage == "publish"
        else dispatch.get("candidate_commit")
    )
    closed_by = None
    if stage == "publish":
        if _remote_branch_tip(repo, "origin", dispatch["branch"]) != candidate:
            raise CoordinatorError(
                "the remote branch does not resolve to the published candidate",
                remedy="push the accepted candidate to origin, or retry the publish dispatch",
            )
        closed_by = "remote-branch-tip"
    elif stage == MUTATION_QA_ROLE and mutation_phase.is_advisory(batch):
        # An advisory phase never holds the publish, so nothing later has to cover it.
        closed_by = "mutation-mode:advisory"
    decision.setdefault(
        "routing",
        {
            "route": "accept-conditional",
            "stage": stage,
            "candidate_commit": candidate,
        },
    )
    decision["condition"] = conditions.record(
        batch,
        dispatch_id=dispatch["dispatch_id"],
        stage=stage,
        candidate=candidate,
        approver=approver,
        moment=decision["approved_at"],
        note=decision["note"],
        closed_by=closed_by,
    )


def _abandon_routing(stage: str, report: JsonObject, moment: str) -> JsonObject:
    """The routing record of an ``abandon`` decision (no I/O).

    It has the shape of a retry's record but starts nothing, so it names no reason, role, action or
    candidate. Its rationale holds structural facts only; the approver's ``--reason`` stays the
    decision note.
    """
    return {
        "route": _require_route("abandon"),
        "previous_role": stage,
        "reason_category": None,
        "next_role": None,
        "next_action": None,
        "candidate_commit": None,
        "rationale": f"{stage} reported outcome={report.get('outcome')}: the batch is abandoned; "
        "no next dispatch starts and every brief, report and candidate stays as audit evidence.",
        "decided_at": moment,
    }


def _close_open_statuses(
    repo: Path,
    ledger: LifecycleLedger,
    root: Path,
    batch: JsonObject,
    state: str,
    moment: str,
) -> None:
    """Move every live ``dispatch_status`` of the batch to ``state`` (invariant I2, ADR 0048).

    The status row decides, not the batch entry: an entry the batch already counts as settled
    can still have a live status, and a batch closed over it would break the invariant.
    A worker that may still run is a refusal; only the mark ``deleting`` does not wait for it.
    """
    for entry in batch.get("dispatches", []):
        status_path = (
            _records_root(root)
            / DispatchStatusRecord.directory
            / f"{_safe_id(entry['dispatch_id'], 'dispatch')}.json"
        )
        # The store epoch has no file behind the path: ask the view.
        if not state_view.exists(status_path):
            continue
        status = _load_dispatch_status(root, entry["dispatch_id"])
        if status.get("state") not in OPEN_DISPATCH_STATUSES:
            continue
        if state != BatchState.DELETING.value:
            execution_reaction.require_closable(repo, root, entry["dispatch_id"])
        status.update({"state": state, "updated_at": moment})
        _replace_record(ledger, DispatchStatusRecord.from_dict(status))


def _abandon_open_dispatches(
    repo: Path, ledger: LifecycleLedger, root: Path, batch: JsonObject, moment: str
) -> list[str]:
    """Mark every dispatch that can no longer settle as ``abandoned``; nothing is deleted."""
    abandoned = []
    for entry in batch.get("dispatches", []):
        if _settled(entry):
            continue
        entry["state"] = "abandoned"
        abandoned.append(entry["dispatch_id"])
    _close_open_statuses(repo, ledger, root, batch, "abandoned", moment)
    return abandoned


def _discard_batch_leftovers(
    repo: Path, ledger: LifecycleLedger, batch: JsonObject, abandoned: list[str]
) -> list[str]:
    """Delete what an abandoned batch left behind that is not audit evidence.

    That is the staged copy of each report in the agent inbox (the immutable, hash-checked report
    lives in the ledger) and the QA queue entry of a dispatch that will never run, which would
    otherwise hold every later QA run behind it. Briefs, reports, Context Packages, the worktree
    and the candidate are never touched.
    """
    inbox = _agent_inbox(repo)
    removed = []
    for entry in batch.get("dispatches", []):
        staged = inbox / f"{_safe_id(entry['dispatch_id'], 'dispatch')}.json"
        if staged.is_file():
            staged.unlink()
            removed.append(staged.name)
    removed.extend(qa_lane.release_queue(ledger, abandoned))
    return removed


def _last_accepted(repo: Path, root: Path, batch: JsonObject) -> JsonObject | None:
    """The newest accepted stage of a batch: the point a fresh batch can be built from.

    Its candidate is the latest accepted developer candidate. A superseding batch without one
    still holds the candidate it started from (``supersedes.start_commit``), so a batch that
    supersedes it in turn resumes there too (issue #506)."""
    entry = next(
        (
            item
            for item in reversed(active_dispatches(batch))
            if item.get("state") == "reported"
            and isinstance(item.get("decision"), dict)
            and item["decision"].get("decision") in {"accept", "override-warning"}
        ),
        None,
    )
    if entry is None:
        return None
    try:
        candidate: str | None = _latest_developer_candidate(repo, root, batch)
    except CoordinatorError:
        candidate = _superseding_start_commit(batch)
    return {
        "dispatch_id": entry["dispatch_id"],
        "role": entry["role"],
        "candidate_commit": candidate,
    }


def _record_abandon(
    repo: Path,
    root: Path,
    batch: JsonObject,
    approval: JsonObject,
    reason: str,
    moment: str,
    open_dispatches: list[str],
) -> None:
    """The common operator-refusal boundary, including the accepted resume point."""
    batch["state"] = "abandoned"
    batch.pop("next_action", None)
    batch.pop("required_next_role", None)
    batch["abandoned"] = {
        "approved_by": approval["approved_by"],
        "approved_at": approval["approved_at"],
        "abandoned_at": moment,
        "reason": reason,
        "open_dispatches": open_dispatches,
        "last_accepted": _last_accepted(repo, root, batch),
    }


def _pinned_commit_plan(
    repo: Path, batch: JsonObject, report: JsonObject, args: argparse.Namespace
) -> list[JsonObject] | None:
    """The operator-supplied commit plan an architect accept pins on the batch, validated.

    An accepted architect report that carries its own ``commit_plan`` pins that plan; a plan file
    passed beside it must hold the same plan (issue #1015).
    """
    plan_file = getattr(args, "commit_plan_file", None)
    if plan_file is None:
        return (
            accepted_commit_plan(batch, report, None)
            if args.decision == "accept"
            else None
        )
    if args.decision != "accept" or report.get("role") not in PLANNING_ROLES:
        raise CoordinatorError(
            "--commit-plan-file is only valid when accepting an architect report",
            remedy="drop --commit-plan-file, or pass it with --decision accept on the pending architect report",
        )
    return accepted_commit_plan(batch, report, _commit_plan_document(repo, plan_file))


def accepted_commit_plan(
    batch: JsonObject, report: JsonObject, document: JsonObject | None
) -> list[JsonObject] | None:
    """The validated plan an architect accept pins: the plan file's ``document`` or the report's
    own ``commit_plan``; when both are given they must agree. ``None`` when neither is."""
    reported = (
        _pin_commit_plan(batch, {"commit_plan": report["commit_plan"]})
        if report.get("role") in PLANNING_ROLES and "commit_plan" in report
        else None
    )
    if document is None:
        return reported
    plan = _pin_commit_plan(batch, document)
    if reported is not None and plan != reported:
        raise CoordinatorError(
            "the --commit-plan-file plan differs from the commit_plan of the architect report",
            remedy="drop --commit-plan-file to pin the reported plan, or ask the architect to "
            "resubmit the report with the intended commit_plan",
        )
    return plan


def _read_commit_plan(
    repo: Path, batch: JsonObject, plan_file: str
) -> list[JsonObject]:
    return _pin_commit_plan(batch, _commit_plan_document(repo, plan_file))


def _commit_plan_document(repo: Path, plan_file: str) -> JsonObject:
    """The commit plan file as a JSON object; a path, read or syntax error is an input error."""
    return _read_object(
        _agent_authored_file(repo, plan_file, "a commit plan"), "commit plan"
    )


def _pin_commit_plan(batch: JsonObject, document: JsonObject) -> list[JsonObject]:
    """The plan in ``document``, validated against the batch Definition of Done."""
    _reject_sensitive(document, "commit plan")
    return plan_rules.pinned_plan(document, batch["definition_of_done"])


def _scope_warnings(
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    plan: list[JsonObject] | None,
) -> list[str]:
    """The paths outside the batch's approved scope that a decision on this report must surface.

    An architect accept with a pinned plan reports the plan's ``expected_paths`` outside the batch
    ``allowed_paths``; a completed developer report reports its ``changed_files`` outside the
    brief's ``write_paths`` (issue #633). Neither is a refusal by itself.
    """
    if report.get("role") == "architect":
        return (
            plan_rules.paths_outside_scope(plan, effective_allowed_paths(batch))
            if plan is not None
            else []
        )
    return report_scope_warnings(report, dispatch)


def _scope_finding(paths: list[str]) -> JsonObject:
    """The carried item an override of out-of-scope developer changes hands to code-review."""
    return {
        "summary": "The developer changed files outside the approved write_paths and the "
        "coordinator accepted them with override-warning.",
        "files": paths,
        "expected_evidence": "Confirm each listed file change is necessary for the ticket, "
        "stays within its intent and breaks no boundary the approved scope protected.",
    }


def _decision_findings(
    repo: Path, dispatch: JsonObject, report: JsonObject, args: argparse.Namespace
) -> list[JsonObject]:
    """The coordinator findings an accept of a developer work report carries into review.

    The policy auto-accept builds its own namespace without ``findings_file``, so it never carries
    any; ``batch carry-over`` attaches them after such an accept.
    """
    findings_file = getattr(args, "findings_file", None)
    if findings_file is None:
        return []
    if (
        args.decision not in {"accept", "override-warning"}
        or report.get("role") != "developer"
        or dispatch.get("purpose") != "work"
    ):
        raise CoordinatorError(
            "--findings-file is only valid when accepting a completed developer work report",
            remedy="drop --findings-file; to carry findings into review after a developer "
            "report is accepted, run batch carry-over --batch <batch-id> --findings-file <path> "
            "before its code-review dispatch is created",
        )
    return carried_items.read_findings(repo, findings_file)


def _incomplete_carry(
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    args: argparse.Namespace,
) -> JsonObject | None:
    """The carry-over routing record an accept with ``--carry-incomplete`` records (issue #501).

    A read-only report that left brief items undone is never accepted as if it were whole: a plain
    accept or override-warning is refused, and the items go either into their target roles'
    briefs (``--carry-incomplete``) or into a narrowed retry of the same stage. ``None`` means the
    decision carries nothing.
    """
    items = report.get("incomplete_items") or []
    carry = bool(getattr(args, "carry_incomplete", False))
    accepting = args.decision in {"accept", "override-warning"}
    if carry and (not accepting or not items):
        raise CoordinatorError(
            "--carry-incomplete is only valid when accepting a report that lists incomplete_items",
            remedy="drop --carry-incomplete; it carries the incomplete items of a pending "
            "read-only report into later briefs with --decision accept or override-warning",
        )
    if not accepting or not items:
        return None
    stage = _reporting_stage(dispatch, report)
    if not carry:
        raise CoordinatorError(
            f"the {stage} report left {len(items)} brief item(s) undone, so a plain "
            f"{args.decision} would drop them",
            remedy="pass --carry-incomplete to carry the items into the briefs of their target "
            "roles, or retry the same role on these items only with --decision retry --narrowed",
        )
    own = [
        position
        for position, item in enumerate(items, start=1)
        if item["target_role"] == stage
    ]
    if own:
        raise CoordinatorError(
            f"incomplete items {own} target the {stage} role itself, so no later brief can "
            "carry them",
            remedy=f"retry the {stage} on its incomplete items with --decision retry --narrowed",
        )
    candidate = dispatch.get("candidate_commit")
    return carried_items.incomplete_carry_routing(
        stage,
        candidate if isinstance(candidate, str) else None,
        items,
        carried_items.next_incomplete_item_ids(batch, len(items)),
    )


def _incomplete_carry_preview(
    batch: JsonObject, dispatch: JsonObject, report: JsonObject
) -> JsonObject:
    """The carry-over record ``batch decide --decision accept --carry-incomplete`` would record
    now, or the refusal it would raise; nothing is written."""
    try:
        if report.get("outcome") != "completed":
            raise CoordinatorError(
                "a non-completed role report cannot be accepted or warning-overridden",
                remedy="only accept or warning-override a completed role report",
            )
        return cast(
            JsonObject,
            _incomplete_carry(
                batch,
                dispatch,
                report,
                argparse.Namespace(decision="accept", carry_incomplete=True),
            ),
        )
    except CoordinatorError as exc:
        return {"route": None, "refused": exc.message, "remedy": exc.remedy}


def _revalidate_pending(
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
) -> None:
    """Validate the pending report and its brief again, as every decision on them does."""
    from harness.orchestration.workflow import flow_execution

    _validate_dispatch(repo, config, root, batch, dispatch)
    role_manifest = (
        flow_execution.pinned_role_manifest(batch, dispatch["role"])
        if flow_execution.has_flow(batch)
        else None
    ) or _role(repo, dispatch["role"])
    _validate_report_in_batch(repo, root, batch, dispatch, report, role_manifest)


def decide_batch(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    # `batch auto-decide` (issue #643): the policy computes the decision under this lock and it
    # then passes every check a human decision passes; a stop of the closed list is recorded.
    auto_inputs = getattr(args, "_policy_auto", None)
    auto_choice = None
    if auto_inputs is not None:
        from harness.orchestration.workflow import auto_policy
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        if auto_inputs is None or not approvals.auto_active(
            core_config._config(repo), batch
        ):
            # A held batch is decided on nothing; the active automatic path records its
            # operational-hold stop below instead, and never decides or abandons it.
            operational_hold.require_no_hold(root, args.batch)
        try:
            _validate_batch_integrity(root, batch)
        except CoordinatorError as exc:
            if auto_inputs is None:
                raise
            raise auto_policy.ledger_stop_error(exc) from exc
        if batch.get("state") == "paused":
            if auto_inputs is not None:
                return batch
            raise CoordinatorError(
                "batch is paused",
                remedy="use batch resume-stop or batch rewind with explicit human approval",
            )
        if auto_inputs is not None and approvals.auto_active(
            core_config._config(repo), batch
        ):
            found = auto_policy.derive_stop(
                repo, root, core_config._config(repo), batch
            )
            if found is not None:
                return auto_policy.persist_stop(
                    ledger,
                    repo,
                    root,
                    core_config._config(repo),
                    batch,
                    found,
                    detected_by="batch auto-decide",
                )
        pending = [
            item
            for item in active_dispatches(batch)
            if item.get("state") == "reported" and "decision" not in item
        ]
        if len(pending) != 1:
            if (
                auto_inputs is not None
                and len(pending) == 0
                and approvals.auto_active(core_config._config(repo), batch)
            ):
                gate_result = auto_policy.run_review_gate_if_ready(
                    repo, root, core_config._config(repo), batch
                )
                if gate_result is not None:
                    _replace_record(ledger, BatchRecord.from_dict(batch))
                    return batch
            raise CoordinatorError(
                "batch has no single completion report awaiting a coordinator decision",
                remedy="wait for exactly one completion report to be awaiting a coordinator decision on this batch",
            )
        report = _pending_report(root, batch, pending[0])
        dispatch = _load_dispatch(root, pending[0]["dispatch_id"])
        config = core_config._config(repo)
        try:
            _revalidate_pending(repo, root, config, batch, dispatch, report)
        except CoordinatorError as exc:
            if auto_inputs is None or not approvals.auto_active(config, batch):
                raise
            return auto_policy.persist_stop(
                ledger,
                repo,
                root,
                config,
                batch,
                auto_policy.validation_stop(repo, batch, exc),
                detected_by="batch auto-decide",
            )
        # A report that names a scope extension (issue #1330): the approval policy appends it
        # inside the writer's ceiling; a manual accept waits for 'batch extend-scope'.
        requested = scope_extension.requested_paths(batch, report)
        by_policy = auto_inputs is not None or getattr(
            args, "_policy_auto_accept", False
        )
        if requested and by_policy and approvals.auto_active(config, batch):
            try:
                scope_extension.check_ceiling(repo, config, batch, requested)
            except CoordinatorError as exc:
                return auto_policy.persist_stop(
                    ledger,
                    repo,
                    root,
                    config,
                    batch,
                    auto_policy.validation_stop(repo, batch, exc),
                    detected_by="batch auto-decide",
                )
            batch = scope_extension.append(
                ledger,
                batch,
                requested,
                str(report["scope_extension"]["reason"]),
                scope_extension.policy_approval(),
                "policy",
                pending[0]["dispatch_id"],
            )
        elif requested and args.decision in {"accept", "override-warning"}:
            raise scope_extension.pending_error(requested)
        if auto_inputs is not None:
            resolution = auto_policy.resolve(
                repo, root, config, batch, dispatch, report, auto_inputs
            )
            if resolution.stop is not None:
                return auto_policy.persist_stop(
                    ledger,
                    repo,
                    root,
                    config,
                    batch,
                    resolution.stop,
                    detected_by="batch auto-decide",
                )
            args = argparse.Namespace(**{**vars(args), **resolution.fields})
            auto_choice = resolution.choice
        # A human attestation of an infrastructure failure accepts a blocked report as an
        # ordinary accept would, but leaves an open condition (see ``conditions``).
        conditional = args.decision == "accept-conditional"
        if conditional:
            condition_approver = conditions.attest(args, report)
            args = argparse.Namespace(**{**vars(args), "decision": "accept"})
        if (
            report.get("outcome") != "completed"
            and not conditional
            and args.decision
            in {
                "accept",
                "override-warning",
            }
        ):
            raise CoordinatorError(
                "a non-completed role report cannot be accepted or warning-overridden",
                remedy="only accept or warning-override a completed role report",
            )
        red_record = (
            red_test.require_red(batch, pending[0])
            if report.get("role") == red_test.ROLE
            and args.decision in {"accept", "override-warning", "accept-conditional"}
            else None
        )
        if getattr(args, "narrowed", False) and args.decision != "retry":
            raise CoordinatorError(
                "--narrowed is only valid with --decision retry",
                remedy="drop --narrowed, or pass it with --decision retry to re-run the same "
                "read-only role on its incomplete items only",
            )
        note = getattr(args, "note", None)
        if (
            args.decision == "retry"
            and report.get("role") == "architect"
            and note is not None
            and (not _non_empty(note) or note.strip().lower() == "none")
        ):
            raise CoordinatorError(
                "architect retry requires a non-empty recorded reason",
                remedy="provide an actionable --note; the report remains pending",
            )
        pinned_plan = _pinned_commit_plan(repo, batch, report, args)
        scope_warnings = _scope_warnings(batch, dispatch, report, pinned_plan)
        developer_scope = bool(scope_warnings) and report.get("role") == "developer"
        findings = _decision_findings(repo, dispatch, report, args)
        incomplete_carry = _incomplete_carry(batch, dispatch, report, args)
        uncovered = plan_rules.not_covered(report)
        gap = carried_items.carried_gap(report, dispatch)
        if developer_scope:
            if args.decision == "accept":
                raise CoordinatorError(
                    f"the report changed files outside the approved scope {scope_warnings}, so it is not clean",
                    remedy="retry the developer, or pass --decision override-warning with a "
                    "--note (other than 'none') and --approved-by explaining why the "
                    "out-of-scope changes may be accepted",
                )
            if args.decision == "override-warning" and (_blank_note(args)):
                raise CoordinatorError(
                    "overriding changes outside the approved scope requires a recorded note",
                    remedy="pass --note (other than 'none') explaining why the files outside "
                    "the approved scope may be accepted",
                )
        if report.get("role") == "code-review":
            severities = _review_severity(report["review"])
            warned = any(value == "warning" for value in severities.values())
            if any(value == "blocker" for value in severities.values()):
                if _developer_retry_budget_exhausted(config, batch):
                    if args.decision not in {"block", "fail", "abandon"}:
                        raise CoordinatorError(
                            "a review blocker cannot be accepted and the developer retry budget is exhausted for this batch",
                            remedy="block, fail, or abandon (with --reason) this batch, then split or re-plan the work",
                        )
                elif args.decision not in {"retry", "abandon"}:
                    raise CoordinatorError(
                        "a review blocker requires a new developer retry",
                        remedy="start a new developer retry dispatch to address the review blocker, or abandon (with --reason) this batch",
                    )
            elif warned or gap or deferred_environment_criteria(report, dispatch):
                deferred_env = bool(deferred_environment_criteria(report, dispatch))
                if args.decision == "accept" and warned:
                    raise CoordinatorError(
                        "a review warning requires override-warning or retry",
                        remedy="pass --decision override-warning (with --note) or retry for a review warning",
                    )
                if args.decision == "accept" and gap:
                    raise CoordinatorError(
                        f"the review did not close carried items {gap}, so the report is not clean",
                        remedy="retry the developer, or pass --decision override-warning with a "
                        "--note explaining why the omitted, unverified or open items may be accepted",
                    )
                if args.decision == "accept" and deferred_env:
                    raise CoordinatorError(
                        "spec review has criteria deferred to an unavailable environment, so the report is not clean",
                        remedy="pass --decision override-warning with a --note naming the deferred environment evidence, or retry",
                    )
                if args.decision == "override-warning" and gap and (_blank_note(args)):
                    raise CoordinatorError(
                        "overriding carried items the review did not close requires a recorded note",
                        remedy="pass --note (other than 'none') explaining why the carried items "
                        "the review did not close may be accepted",
                    )
                if (
                    args.decision == "override-warning"
                    and deferred_env
                    and (_blank_note(args))
                ):
                    raise CoordinatorError(
                        "overriding deferred environment criteria requires a recorded note",
                        remedy="pass --note (other than 'none') naming the deferred environment evidence",
                    )
                if args.decision == "override-warning" and not _non_empty(args.note):
                    raise CoordinatorError(
                        "warning override requires a recorded note",
                        remedy="pass --note explaining the warning override",
                    )
            elif args.decision == "override-warning":
                raise CoordinatorError(
                    "override-warning requires a review warning",
                    remedy="only use override-warning to resolve a recorded review warning",
                )
        elif uncovered:
            items = [record["dod_item"] for record in uncovered]
            if args.decision == "accept":
                raise CoordinatorError(
                    f"definition-of-done items {items} are not covered, so the report is not clean",
                    remedy="retry the developer, or pass --decision override-warning with a --note "
                    "explaining why the uncovered items may be accepted",
                )
            if args.decision == "override-warning" and (_blank_note(args)):
                raise CoordinatorError(
                    "overriding not-covered definition-of-done items requires a recorded note",
                    remedy="pass --note (other than 'none') explaining why the uncovered items may be accepted",
                )
        elif gap:
            # A developer-retry report that leaves a carried item not_closed (issue #503).
            if args.decision == "accept":
                raise CoordinatorError(
                    f"carried items {gap} are not closed, so the report is not clean",
                    remedy="retry the developer, or pass --decision override-warning with a "
                    "--note explaining why the items that are not closed may be accepted",
                )
            if args.decision == "override-warning" and (_blank_note(args)):
                raise CoordinatorError(
                    "overriding carried items that are not closed requires a recorded note",
                    remedy="pass --note (other than 'none') explaining why the carried items "
                    "that are not closed may be accepted",
                )
        elif args.decision == "override-warning" and not developer_scope:
            raise CoordinatorError(
                "only a recorded review warning, a not-covered definition-of-done item, a carried item that is not closed or a change outside the approved scope can be overridden",
                remedy="only override a recorded review warning, a not-covered definition-of-done item, a carried item that is not closed or a change outside the approved scope",
            )
        from harness.orchestration.workflow import flow_execution, three_axis_review

        is_flow = flow_execution.has_flow(batch)
        if (
            report.get("role") in three_axis_review.REVIEW_AXIS_ROLES
            and isinstance(report.get("review_axis"), dict)
            and not (is_flow and three_axis_review.axis_advances_to_review_chain(batch))
        ):
            axis_sev = report["review_axis"].get("severity")
            if axis_sev == "blocker" and args.decision in {"accept", "override-warning"}:
                raise CoordinatorError(
                    "a review axis blocker cannot be accepted outside a sequential review-gate chain",
                    remedy="route this axis report through a review-gate stage or retry the writer",
                )
            if axis_sev == "warning" and args.decision == "accept":
                raise CoordinatorError(
                    "a review axis warning requires override-warning or retry outside a review-gate chain",
                    remedy="pass --decision override-warning (with --note) or retry for a review warning",
                )
        routing: JsonObject | None = None
        if args.decision == "retry" and not is_flow:
            routing = getattr(args, "_auto_routing", None) or _decide_retry_route(
                repo, root, batch, dispatch, report, args
            )
            _require_bypass_note(args)
            routing["decided_at"] = utils._now()
            if routing["next_action"] == resolver_state.RESOLVER_NEXT_ACTION:
                resolver_state.require_fix_budget(root, config, batch)
            if routing["route"] == "verification":
                # The digest the ledger checks the report against: the runtime store has no report
                # file to hash (ADR 0020), so the file epoch uses the same value.
                batch.setdefault("candidate_registrations", []).append(
                    {
                        "candidate_commit": routing["candidate_commit"],
                        "source_dispatch_id": dispatch["dispatch_id"],
                        "source_report_sha256": pending[0]["report_sha256"],
                        "reason_category": routing["reason_category"],
                        "registered_at": routing["decided_at"],
                    }
                )
            if spends_developer_budget(routing) and _developer_retry_budget_exhausted(
                config, batch
            ):
                raise CoordinatorError(
                    "developer retry budget is exhausted for this batch; block, fail, or abandon it instead of starting another worker",
                    remedy="block, fail, or abandon (with --reason) this batch, then split or re-plan the work",
                )
        elif args.decision == "retry":
            _require_bypass_note(args)
        if (
            not is_flow
            and routing is None
            and args.decision in {"accept", "override-warning"}
            and not conditional
            and not findings
            and incomplete_carry is None
        ):
            # A moved integration base after an accepted review or QA is carried by the rebaser
            # instead of a QA or publish on the old base (issue #1010).
            routing = _accept_rebase_routing(repo, config, batch, dispatch, report)
            if routing is not None:
                routing["decided_at"] = utils._now()
        abandon_reason = ""
        abandon_routing: JsonObject | None = None
        if args.decision == "abandon":
            abandon_reason = (
                args.reason.strip() if _non_empty(getattr(args, "reason", None)) else ""
            )
            if not abandon_reason:
                raise CoordinatorError(
                    "abandoning a batch requires a recorded reason",
                    remedy="pass --reason explaining why this batch is abandoned",
                )
            _reject_sensitive({"reason": abandon_reason}, "abandon reason")
            abandon_routing = _abandon_routing(
                _reporting_stage(dispatch, report), report, utils._now()
            )
        policy_auto_accept = getattr(args, "_policy_auto_accept", False)
        policy_retry = getattr(args, "_policy_infrastructure_retry", False)
        if is_flow and args.decision == "retry" and (auto_inputs is not None or policy_retry):
            verdict = flow_execution.assess_retry_safety(
                repo,
                root,
                batch,
                dispatch,
                status=_load_dispatch_status(root, dispatch["dispatch_id"]),
                report=report,
                config=config,
                reason_category=getattr(args, "reason_category", None),
            )
            if not verdict.safe:
                if auto_inputs is not None:
                    return auto_policy.persist_stop(
                        ledger,
                        repo,
                        root,
                        config,
                        batch,
                        auto_policy.flow_retry_stop(verdict, dispatch, report, auto_inputs),
                        detected_by="batch auto-decide",
                    )
                raise CoordinatorError(
                    f"policy retry refused for flow stage ({verdict.reason}): {verdict.details}",
                    remedy="resolve the blocker or ambiguous external outcome manually before retrying",
                )
        # Set only by the policy auto-accept branch below, which names the accepting policy.
        accepted_policy: str | None = None
        if auto_inputs is not None:
            approval = {
                "approved_by": approvals.AUTO_APPROVER,
                "approved_at": utils._now(),
            }
            approver = {"kind": "policy", "name": approvals.AUTO_POLICY}
        elif policy_retry:
            from harness.orchestration.infrastructure_retry import authorize

            if args.decision != "retry":
                raise CoordinatorError(
                    "policy infrastructure continuation requires retry",
                    remedy="use an explicit coordinator decision",
                )
            readiness = authorize(repo, root, batch, dispatch, report)
            if routing is None and not is_flow:
                raise CoordinatorError(
                    "a policy infrastructure retry has no retry routing record",
                    remedy=INTERNAL_INVARIANT_REMEDY,
                )
            if routing is not None:
                routing["infrastructure_readiness"] = readiness
                routing["source_report_sha256"] = pending[0]["report_sha256"]
            approval = {
                "approved_by": "policy:infrastructure-retry",
                "approved_at": utils._now(),
            }
            approver = {"kind": "policy", "name": "infrastructure-retry"}
        elif policy_auto_accept:
            accepted_policy = _auto_accept_policy(config, batch, dispatch, report)
            if args.decision != "accept" or accepted_policy is None:
                raise CoordinatorError(
                    "policy auto-accept requires a clean non-milestone completed report",
                    remedy="leave this report for an explicit coordinator decision",
                )
            policy_name = (
                approvals.AUTO_POLICY
                if accepted_policy in approvals.AUTO_POLICIES
                else accepted_policy
            )
            approval = {
                "approved_by": f"policy:{policy_name}",
                "approved_at": utils._now(),
            }
            approver = {"kind": "policy", "name": policy_name}
        else:
            approval = _approval(args)
            approver = {"kind": "human", "name": approval["approved_by"]}
        decision = {
            "decision": args.decision,
            "approved_by": approval["approved_by"],
            "approved_at": approval["approved_at"],
            "note": (
                AUTO_ACCEPT_RATIONALE
                if accepted_policy == "low_risk"
                else AUTO_POLICY_ACCEPT_RATIONALE
                if accepted_policy in approvals.AUTO_POLICIES
                else MILESTONE_AUTO_ACCEPT_RATIONALE
            )
            if accepted_policy is not None
            else abandon_reason
            or (args.note.strip() if _non_empty(args.note) else "none"),
        }
        if conditional:
            decision["decision"] = "accept-conditional"
        if routing is not None:
            decision["routing"] = routing
            if (
                routing.get("reason_category") == "unknown"
                and approver["kind"] == "human"
                and decision["note"].strip().lower() != "none"
            ):
                # The human has reviewed this exact unknown route and explained the retry.
                # Other attention reasons and policy retries still require their own evidence.
                decision["unknown_reason_acknowledged"] = True
        elif abandon_routing is not None:
            decision["routing"] = abandon_routing
        if args.decision in {"accept", "override-warning"}:
            divergence = plan_rules.divergence(
                report, dispatch, partial(_candidate_commit, repo)
            )
            if divergence is not None:
                decision["commit_plan_divergence"] = divergence
            if uncovered and args.decision == "override-warning":
                decision["dod_not_covered"] = uncovered
            if gap and args.decision == "override-warning":
                decision["carried_items_gap"] = gap
            if scope_warnings:
                decision["scope_warnings"] = scope_warnings
            check = rebase.rebase_check(repo, report, dispatch) or report.get(
                rebaser.REPORT_FIELD
            )
            if check is not None:
                # Audit evidence for a later delta-review of the rebased copies (issue #504).
                decision["rebase_check"] = check
        if pinned_plan is not None:
            batch["commit_plan"] = pinned_plan
            decision["commit_plan_sha256"] = plan_rules.plan_sha256(pinned_plan)
        if red_record is not None:
            # The accept of a diagnostician report is the confirm-cause decision (ADR 0052).
            decision["cause_confirmation"] = cause_confirmation(
                red_record, getattr(args, "_cause_confirmation", None)
            )
        if (
            developer_scope
            and args.decision == "override-warning"
            and dispatch.get("purpose") == "work"
        ):
            # The accepted warning becomes an item the next code-review brief must settle.
            findings = [*findings, _scope_finding(scope_warnings)]
        if findings:
            candidate = _candidate_commit(repo, report["commit_sha"])
            records = carried_items.attach(
                batch,
                findings,
                source=carried_items.coordinator_source(pending[0], candidate),
                attached_at=decision["approved_at"],
                attached_by=decision["approved_by"],
            )
            # Recorded for audit only: ``next_action`` moves through risk assessment as on any
            # developer accept, and the open findings send the candidate to code-review there.
            decision["routing"] = carried_items.carry_over_routing(
                candidate, [record["item_id"] for record in records]
            )
        if incomplete_carry is not None:
            # Recorded, not applied: ``next_action`` moves as on any accept of this stage, and
            # each target role's brief reads the items back from the report.
            decision["routing"] = incomplete_carry
        pending[0]["decision"] = decision
        stage = _reporting_stage(dispatch, report)
        if conditional:
            _record_condition(
                repo, batch, dispatch, report, stage, decision, condition_approver
            )
        elif args.decision in {"accept", "override-warning"}:
            if stage == "publish":
                conditions.require_closed(batch)
            conditions.close_covered(
                batch, stage, dispatch["dispatch_id"], decision["approved_at"]
            )
        if decision["approved_by"] == approvals.AUTO_APPROVER:
            from harness.orchestration.workflow import auto_policy

            auto_policy.record_decision(
                batch, pending[0], dispatch, report, decision, auto_choice, auto_inputs
            )
        decision_entry = {"dispatch_id": pending[0]["dispatch_id"], **decision}
        if routing is not None:
            decision_entry["next_role"] = routing["next_role"]
        batch.setdefault("coordinator_decisions", []).append(decision_entry)
        flow_decision: JsonObject | None = None
        if is_flow:
            if args.decision == "abandon":
                batch.pop("next_action", None)
                batch.pop("required_next_role", None)
                batch["state"] = "abandoned"
            else:
                effective_decision = "accept-conditional" if conditional else args.decision
                outcome = flow_execution.resolve_role_report_outcome(
                    batch,
                    dispatch,
                    report,
                    effective_decision,
                    reason_category=getattr(args, "reason_category", None),
                )
                blocker_reason = (
                    flow_execution.extract_blocker_reason(report, note=decision["note"])
                    if outcome in {"blocked", "stage_retry"}
                    else None
                )
                if (
                    outcome == "stage_retry"
                    and getattr(args, "reason_category", None) == BLOCK_BYPASS_REASON_CATEGORY
                ):
                    # The report is no evidence, so the approver's note is the reason of the rerun.
                    blocker_reason = f"{BLOCK_BYPASS_REASON_CATEGORY}: {decision['note']}"
                gate_meta: JsonObject = {
                    "kind": "role-report",
                    "name": str(report.get("role") or dispatch.get("role") or stage),
                }
                if outcome == "stage_retry":
                    if dispatch.get("role") == MUTATION_QA_ROLE:
                        _refuse_exhausted_mutation_budget(
                            dispatch,
                            _flow_mutation_repeats(batch, dispatch.get("candidate_commit")),
                            "run 'batch rewind' to the stage that writes the code",
                        )
                    adv = flow_execution.prepare_stage_retry(
                        batch,
                        moment=decision["approved_at"],
                        approver=decision["approved_by"],
                        note=decision["note"],
                        reason=blocker_reason,
                        dispatch_id=pending[0]["dispatch_id"],
                        gate_kind=str(gate_meta["kind"]),
                        gate_name=str(gate_meta["name"]),
                        decision=decision["decision"],
                        candidate_commit=cast(str | None, dispatch.get("candidate_commit")),
                        identity_kind=approver["kind"],
                    )
                    flow_decision = cast(JsonObject | None, adv.get("flow_decision"))
                elif outcome is not None:
                    bound_candidate = cast(str | None, dispatch.get("candidate_commit"))
                    if outcome == "completed" and isinstance(batch.get("worktree"), str):
                        role_name = str(report.get("role") or dispatch.get("role") or stage)
                        if flow_execution._role_mode(batch, role_name) == "write" and isinstance(
                            report.get("commit_sha"), str
                        ):
                            commit_sha = _candidate_commit(repo, report["commit_sha"])
                            flow_execution.verify_clean_worktree(
                                repo, batch["worktree"], expected_commit=commit_sha
                            )
                            flow_state_now = cast(JsonObject, batch["flow_state"])
                            prev_candidate = flow_state_now.get("candidate_commit")
                            if (
                                flow_state_now.get("review_gate_findings")
                                and isinstance(prev_candidate, str)
                                and (
                                    commit_sha == prev_candidate
                                    or not _git_is_ancestor(repo, prev_candidate, commit_sha)
                                )
                            ):
                                raise CoordinatorError(
                                    f"fix stage after review-gate must produce a new commit on top of "
                                    f"rejected candidate {prev_candidate} (got {commit_sha})",
                                    remedy="create a new fix-forward commit addressing review_gate_findings "
                                    "and re-submit the report",
                                )
                            flow_execution.bind_candidate(
                                batch,
                                commit_sha,
                                superseded_at=decision["approved_at"],
                                reason="write-candidate-updated",
                            )
                            bound_candidate = commit_sha
                        elif role_name == "pr-preparation":
                            from harness.orchestration.workflow import pr_preparation

                            head = flow_execution.require_clean_delivery_state(repo, batch)
                            if isinstance(bound_candidate, str) and bound_candidate != head:
                                raise CoordinatorError(
                                    f"dispatch candidate_commit {bound_candidate} does not match "
                                    f"clean worktree HEAD {head}",
                                    remedy="re-run pr-preparation on the current candidate commit",
                                )
                            pr_payload = pr_preparation.validate_report(
                                report, dispatch, batch=batch, repo=repo
                            )
                            if pr_payload is None:
                                raise CoordinatorError(
                                    "completed pr-preparation report is missing pr_preparation payload",
                                    remedy="re-run pr-preparation and include report.pr_preparation",
                                )
                            flow_state = cast(JsonObject, batch["flow_state"])
                            cur_stage = str(flow_state.get("current_stage") or stage)
                            ev_record = flow_execution.record_delivery_evidence(
                                batch,
                                stage_id=cur_stage,
                                visit=flow_execution._stage_visit(flow_state, cur_stage),
                                kind="pr-preparation",
                                role_or_gate="pr-preparation",
                                candidate_commit=head,
                                dispatch_id=pending[0]["dispatch_id"],
                                report_sha256=cast(str | None, pending[0].get("report_sha256")),
                                outcome="accepted",
                                approved_by=decision["approved_by"],
                                approved_at=decision["approved_at"],
                            )
                            ev_record["pr_payload_sha256"] = pr_preparation.pr_payload_sha256(
                                pr_payload
                            )
                            ev_record["branch"] = pr_payload["branch"]
                            ev_record["target_branch"] = pr_payload["target_branch"]
                            ev_record["title"] = pr_payload["title"]
                            ev_record["ticket"] = pr_payload["ticket"]
                            bound_candidate = head
                        elif role_name in {
                            "code-review",
                            *RUNNER_OWNED_ROLES,
                            "verification",
                            *three_axis_review.REVIEW_AXIS_ROLES,
                        }:
                            head = flow_execution.require_clean_delivery_state(repo, batch)
                            if isinstance(bound_candidate, str) and bound_candidate != head:
                                raise CoordinatorError(
                                    f"dispatch candidate_commit {bound_candidate} does not match "
                                    f"clean worktree HEAD {head}",
                                    remedy="re-run the delivery gate on the current candidate commit",
                                )
                            flow_state = cast(JsonObject, batch["flow_state"])
                            cur_stage = str(flow_state.get("current_stage") or stage)
                            if role_name in three_axis_review.REVIEW_AXIS_ROLES:
                                raw_axis = report.get("review_axis")
                                axis_payload = raw_axis if isinstance(raw_axis, dict) else {}
                                ev_record = flow_execution.record_delivery_evidence(
                                    batch,
                                    stage_id=cur_stage,
                                    visit=flow_execution._stage_visit(flow_state, cur_stage),
                                    kind="review-axis",
                                    role_or_gate=role_name,
                                    candidate_commit=head,
                                    dispatch_id=pending[0]["dispatch_id"],
                                    report_sha256=cast(str | None, pending[0].get("report_sha256")),
                                    outcome="accepted",
                                    approved_by=decision["approved_by"],
                                    approved_at=decision["approved_at"],
                                )
                                ev_record["axis"] = axis_payload.get("axis")
                                ev_record["severity"] = axis_payload.get("severity")
                            else:
                                flow_execution.record_delivery_evidence(
                                    batch,
                                    stage_id=cur_stage,
                                    visit=flow_execution._stage_visit(flow_state, cur_stage),
                                    kind="role",
                                    role_or_gate=role_name,
                                    candidate_commit=head,
                                    dispatch_id=pending[0]["dispatch_id"],
                                    report_sha256=cast(str | None, pending[0].get("report_sha256")),
                                    outcome="accepted",
                                    approved_by=decision["approved_by"],
                                    approved_at=decision["approved_at"],
                                )
                            bound_candidate = head
                    failure_info = report.get("failure")
                    failure_domain = (
                        failure_info.get("domain")
                        if isinstance(failure_info, dict)
                        and isinstance(failure_info.get("domain"), str)
                        else None
                    )
                    adv = flow_execution.advance(
                        batch,
                        outcome=outcome,
                        dispatch_id=pending[0]["dispatch_id"],
                        moment=decision["approved_at"],
                        approver=decision["approved_by"],
                        reason=blocker_reason,
                        note=decision["note"],
                        gate=gate_meta,
                        decision=decision["decision"],
                        candidate_commit=bound_candidate,
                        identity_kind=approver["kind"],
                        report_sha256=cast(str | None, pending[0].get("report_sha256")),
                        failure_domain=failure_domain,
                        repo=repo,
                        unenforced_restrictions=cast(
                            list[JsonObject] | None,
                            dispatch.get("unenforced_restrictions"),
                        ),
                    )
                    flow_decision = cast(JsonObject | None, adv.get("flow_decision"))
                if flow_decision is not None:
                    decision_entry["gate"] = flow_decision["gate"]
                    decision_entry["timestamp"] = flow_decision["timestamp"]
                    decision_entry["identity"] = flow_decision["identity"]
                    decision_entry["run_context"] = flow_decision["run_context"]
                    decision_entry["reason"] = flow_decision["reason"]
                if auto_inputs is not None:
                    flow_stop = flow_execution.auto_stop_for_flow(batch)
                    if flow_stop is not None:
                        auto_policy.record_stop(
                            repo,
                            root,
                            config,
                            batch,
                            auto_policy.Stop(*flow_stop),
                            detected_by="batch auto-decide",
                            moment=utils._now(),
                        )
        elif routing is not None:
            next_action = routing["next_action"]
            batch["required_next_role"] = dispatch_role_for_action(batch, next_action)
            batch["retry_candidate_required"] = (
                routing["next_action"] == "developer-retry"
            )
            batch["next_action"] = routing["next_action"]
        elif args.decision in {"accept", "override-warning"}:
            if report["role"] in BATCH_WRITER_ROLES:
                if batch.get("base_rebase_required"):
                    # Only legacy batches imported from ledger 1.x by `harness-runtime migrate`
                    # carry this flag; 2.x code never sets it (ADR 0014 removed the gate).
                    #
                    # Pin the tip the accepted candidate was verified to contain; a batch blocked
                    # before the target was recorded falls back to the fetched tip.
                    target = batch.pop("rebase_target_commit", None)
                    if not isinstance(target, str):
                        target = _fetch_ref_tip(repo, _integration_ref(repo, batch))
                    batch["integration_base_commit"] = target
                    batch["base_rebase_required"] = False
                if dispatch.get("purpose", "work") == "work":
                    # The accepted candidate sits on a human-approved rebase target newer than
                    # the pinned base (issue #504): pin it, so review needs no rebase dispatch.
                    approved = rebase.approved_target(
                        repo,
                        root,
                        batch,
                        _candidate_commit(repo, report["commit_sha"]),
                    )
                    if approved is not None:
                        batch["integration_base_commit"] = approved
                if dispatch.get("purpose") == "publish":
                    batch.pop("next_action", None)
                    batch["state"] = "completed"
                else:
                    batch["next_action"] = "risk-assessment"
            elif report["role"] == rebaser.REBASER_ROLE:
                # Narrow route (issue #1010): the rebased candidate is assessed against the new
                # base, and the accepted review of its origin covers it, so QA follows.
                rebaser.record(repo, batch, dispatch, report, decision["approved_at"])
                batch["next_action"] = "risk-assessment"
            elif report["role"] == resolver_state.RESOLVER_ROLE:
                # Narrow route: the resolution is assessed like a candidate, but its review is
                # waived and QA of the new pair still runs (see ``assess_risk``).
                batch["next_action"] = "risk-assessment"
                resolver_state.record_resolution(
                    ledger, repo, root, batch, report, config
                )
            elif report["role"] == red_test.ROLE:
                # The confirmed cause starts the first developer at the reported commit.
                batch["next_action"] = "developer"
            elif report["role"] == "architect":
                # A superseding batch whose start commit needs a rebase starts with a
                # developer-retry (issue #506); every other batch with the initial developer.
                batch["next_action"] = supersede.developer_next_action(batch)
            elif report["role"] == "verification":
                # A verified candidate may sit on a rebase target newer than the pinned base: the
                # rebaser's HEAD a check-only developer retry continued (issue #1306). Pin it as
                # an accepted writer candidate pins it.
                verified = dispatch.get("candidate_commit")
                if isinstance(verified, str):
                    approved = rebase.approved_target(repo, root, batch, verified)
                    if approved is not None:
                        batch["integration_base_commit"] = approved
                batch["next_action"] = "risk-assessment"
            elif report["role"] == "code-review":
                batch["next_action"] = "qa"
            elif report["role"] in RUNNER_OWNED_ROLES:
                batch["next_action"] = _action_after(batch, report["role"])
        if args.decision == "retry":
            # A retry that cannot be trusted to loop safely halts automatic dispatch creation for a human.
            _apply_attention(
                config,
                batch,
                _attention_findings(repo, root, config, batch, utils._now()),
                utils._now(),
            )
            if auto_inputs is not None:
                # Under `auto` that attention is a stop of the closed list (issue #643).
                stops = auto_policy.attention_stops(batch, [])
                if stops:
                    auto_policy.record_stop(
                        repo,
                        root,
                        config,
                        batch,
                        stops[0],
                        detected_by="batch auto-decide",
                        moment=utils._now(),
                    )
        abandoned: list[str] = []
        if not is_flow:
            if args.decision in {"block", "fail", "abandon"}:
                # A terminal decision starts nothing: no next action is left behind to be picked up.
                batch.pop("next_action", None)
                batch.pop("required_next_role", None)
                batch["state"] = {
                    "block": "blocked",
                    "fail": "failed",
                    "abandon": "abandoned",
                }[args.decision]
            elif batch.get("state") not in {"completed", "paused"}:
                batch["state"] = "awaiting-approval"
        if args.decision == "abandon":
            moment = utils._now()
            abandoned = _abandon_open_dispatches(repo, ledger, root, batch, moment)
            _record_abandon(
                repo, root, batch, approval, abandon_reason, moment, abandoned
            )
        if auto_inputs is not None and batch.get("state") == "completed":
            # The accepted publish ends the automatic path: its final report is recorded now.
            from harness.orchestration.workflow import auto_report

            auto_report.record(repo, root, config, batch, decision["approved_at"])
        _safe_id(batch["batch_id"], "batch")
        from harness.orchestration.ledger.recovery_chain import event_audit

        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision=event_audit(batch["recovery_events"][-1])
            if batch.get("state") == "paused"
            else _decision_audit(pending[0], decision, approver, flow_decision=flow_decision),
        )
        _move_bugfix_stage_after(ledger, batch, dispatch, report, decision, routing)
        if args.decision == "abandon":
            _discard_batch_leftovers(repo, ledger, batch, abandoned)
        if is_flow and batch.get("state") in {"completed", "abandoned"}:
            flow_execution.release_flow_pins(repo, batch)
    return batch


def cause_confirmation(red_record: JsonObject, auto: JsonObject | None) -> JsonObject:
    """``decision.cause_confirmation`` of an accepted diagnostician report: a human accept, or
    the auto policy's accept with its ticket-RCA evidence (``auto``)."""
    confirmation: JsonObject = {
        "mode": "human",
        "red_test_check": hashlib.sha256(
            utils._canonical(red_record).encode("utf-8")
        ).hexdigest(),
        "rca_match": None,
    }
    if auto is not None:
        confirmation.update({"mode": "auto", **auto})
    return confirmation


def _later_bugfix_stage(
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    decision: JsonObject,
    routing: JsonObject | None = None,
) -> str | None:
    """The stage an accept moves a bugfix batch to after ``developer`` (#1542), or ``None``.

    Each move needs the stage it leaves: an accepted writer work report leaves ``developer``, an
    accepted code review ``code-review`` and an accepted QA ``qa`` — unless the QA accept routes
    the batch to ``rebase`` (#1661), where the batch stays at ``qa`` until QA runs on the rebased
    candidate. ``changelog`` moves only through ``batch changelog``; the accepted publish completes
    the batch and moves nothing.

    An accepted ``verification`` report also leaves ``developer`` (#1603): it accepts the writer
    candidate an infrastructure retry registered, unchanged, so the review of that candidate
    follows, as the general route's ``risk-assessment`` already says."""
    if decision.get("decision") not in {"accept", "override-warning"}:
        return None
    stage = batch.get("bugfix_stage")
    role = report.get("role")
    writer_work = (
        role == batch_writer_role(batch) and dispatch.get("purpose", "work") == "work"
    )
    if (writer_work or role == "verification") and stage == "developer":
        return "code-review"
    if role == "code-review" and stage == "code-review":
        return "changelog"
    if role == "qa" and stage == "qa":
        if (
            isinstance(routing, dict)
            and routing.get("next_action") == rebaser.REBASE_NEXT_ACTION
        ):
            return None
        return "publish"
    return None


def _move_bugfix_stage_after(
    ledger: LifecycleLedger,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    decision: JsonObject,
    routing: JsonObject | None,
) -> None:
    """Move the bugfix stage after a decision on a diagnostician report: its accept confirms the
    cause (``confirm-cause`` to ``developer``); a human retry of a red report rewinds the stage to
    ``diagnose`` with the decision's approval and note (ADR 0052).

    After ``developer`` an accept moves the stage forward and a decision that routes to
    ``developer-retry`` rewinds it to ``developer`` (#1542)."""
    if not isinstance(batch.get("bugfix_stage"), str):
        return
    from harness.orchestration.workflow.bugfix import move_stage_locked

    later = _later_bugfix_stage(batch, dispatch, report, decision, routing)
    if later is not None:
        move_stage_locked(ledger, batch, later, approver=None, reason=None)
        return
    if (
        isinstance(routing, dict)
        and routing.get("next_action") == "developer-retry"
        and batch.get("bugfix_stage") in {"code-review", "changelog", "qa", "publish"}
    ):
        note = decision.get("note")
        move_stage_locked(
            ledger,
            batch,
            "developer",
            approver={
                "approved_by": decision["approved_by"],
                "approved_at": decision["approved_at"],
            },
            reason=str(
                note
                if _non_empty(note) and note != "none"
                else routing.get("rationale") or "developer-retry"
            ),
        )
        return
    if (
        report.get("role") != red_test.ROLE
        or batch.get("bugfix_stage") != "confirm-cause"
    ):
        return
    if "cause_confirmation" in decision:
        move_stage_locked(ledger, batch, "developer", approver=None, reason=None)
    elif (
        isinstance(routing, dict)
        and routing.get("route") == RecoveryRoute.DIAGNOSE_RETRY
        and not str(decision["approved_by"]).startswith("policy:")
    ):
        move_stage_locked(
            ledger,
            batch,
            "diagnose",
            approver={
                "approved_by": decision["approved_by"],
                "approved_at": decision["approved_at"],
            },
            reason=str(decision["note"]),
        )


def _decision_audit(
    entry: JsonObject,
    decision: JsonObject,
    approver: JsonObject,
    *,
    flow_decision: JsonObject | None = None,
) -> JsonObject:
    """The ``decision`` detail stored on the batch transition audit record (no I/O).

    ``route`` is the recorded recovery route, or ``None`` for a decision that routes nothing. The
    evidence references the immutable report by its ledger path and integrity hash. ``approver``
    is ``{"kind": "policy" | "human", "name": ...}``, set by the path that approved the decision.
    """
    routing = decision.get("routing")
    audit: JsonObject = {
        "dispatch_id": entry["dispatch_id"],
        "decision": decision["decision"],
        "route": _require_route(routing["route"])
        if isinstance(routing, dict)
        else None,
        "evidence": {
            "dispatch_id": entry["dispatch_id"],
            "report": entry["report"],
            "report_sha256": entry["report_sha256"],
        },
        "approver": approver,
        "approved_at": decision["approved_at"],
    }
    if flow_decision is not None:
        audit["gate"] = flow_decision["gate"]
        audit["timestamp"] = flow_decision["timestamp"]
        audit["identity"] = flow_decision["identity"]
        audit["run_context"] = flow_decision["run_context"]
        audit["reason"] = flow_decision["reason"]
        audit["note"] = flow_decision["note"]
    return audit


def _approver_source(approved_by: object) -> str:
    """Who named a reason category: ``approver`` (the decision records the human), or the policy.

    The routing record is also the preview a packet shows before anyone is named, so a human's
    name never enters it; ``decision.approved_by`` keeps that."""
    if isinstance(approved_by, str) and approved_by.startswith("policy:"):
        return approved_by
    return "approver"


def _continues_a_candidate(
    repo: Path, batch: JsonObject, dispatch: JsonObject, report: JsonObject
) -> bool:
    """Whether a writer report that created no commit stopped on a candidate, not on the base.

    A developer retry that only reruns its checks reports its unchanged ``snapshot_commit`` with
    empty ``changed_files``; that snapshot is still a candidate a read-only verification can
    judge (issue #1306). An early stop of the initial writer stays on the base — including
    ``rebase.batch_base(repo, batch)`` (``branch_start_commit`` for a follow-up batch, issue #1505)
    — and has an empty diff from that base, so it cannot pass risk assessment after verification."""
    snapshot = dispatch.get("snapshot_commit")
    batch_base = rebase.batch_base(repo, batch)
    if not isinstance(snapshot, str) or snapshot in {
        batch.get("base_commit"),
        batch.get("integration_base_commit"),
        batch_base,
    }:
        return False
    if _candidate_commit(repo, report["commit_sha"]) != snapshot:
        return False
    if batch_base is None:
        return True
    return bool(_changed_files_between(repo, batch_base, snapshot))


def _decide_retry_route(
    repo: Path,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    args: argparse.Namespace,
) -> JsonObject:
    """Where the batch goes after a ``retry`` decision on the pending report."""
    forced = getattr(args, "retry_role", None)
    owner = batch_writer_role(batch)
    if forced not in {None, owner}:
        raise CoordinatorError(
            f"--retry-role only accepts the planned writer {owner}",
            remedy=f"omit --retry-role or pass {owner} to force a writer retry",
        )
    force_writer = forced is not None
    narrowed = bool(getattr(args, "narrowed", False))
    if narrowed and forced is not None:
        raise CoordinatorError(
            "--narrowed re-runs the same stage, so it cannot force a developer retry",
            remedy="drop --retry-role to retry the stage on its incomplete items only, or drop "
            "--narrowed to force a developer retry",
        )
    try:
        current_candidate: str | None = _latest_developer_candidate(repo, root, batch)
    except CoordinatorError:
        current_candidate = None
    stage = _reporting_stage(dispatch, report)
    explicit_category = getattr(args, "reason_category", None)
    # A narrowed retry is routed by its incomplete items alone, so no classifier is asked.
    hint = (
        _classifier_hint(core_config._config(repo), dispatch, stage, report)
        if explicit_category is None and not narrowed
        else None
    )
    routing = _retry_routing(
        stage,
        report,
        dispatch_candidate=dispatch.get("candidate_commit"),
        current_candidate=current_candidate,
        explicit_category=hint.category if hint is not None else explicit_category,
        explicit_by=(
            f"classifier:{_extension_names(core_config._config(repo))['retry_reason_classifier']}"
            if hint is not None
            else _approver_source(getattr(args, "approved_by", None))
        ),
        pressure_recorded=any(
            item.get("dispatch_id") == dispatch["dispatch_id"]
            and item.get("level") == "critical"
            for item in batch.get("context_pressure", [])
        ),
        narrowed=narrowed,
        developer_forced=force_writer,
        writer_role=owner,
        scope_extended=bool(scope_extension_paths(report))
        and not scope_extension.requested_paths(batch, report),
    )
    if (
        force_writer
        and not (
            stage == "developer" and routing["route"] == RecoveryRoute.TOOLING_RETRY
        )
        and failure_domains.domain_of(routing) != FailureDomain.CODE_TEST
    ):
        # A human who takes the developer retry on their own decision is the proof of it. Only a
        # developer's own tooling-retry stays one, with its tooling failure: it spends no budget.
        # A tooling-blocked read-only stage sent to a developer is a developer retry and spends it.
        routing = {
            **routing,
            "failure": failure_domains.approver(
                FailureDomain.CODE_TEST,
                f"--retry-role {owner}",
                _approver_source(getattr(args, "approved_by", None)),
            ).to_json(),
        }
    if narrowed:
        # The ids the new brief carries the items under; the items stay in the immutable report.
        routing = {
            **routing,
            "carried_item_ids": carried_items.next_incomplete_item_ids(
                batch, len(report["incomplete_items"])
            ),
        }
    if (
        stage == "developer"
        and routing["reason_category"] in OPERATIONAL_REASON_CATEGORIES
        and report.get("outcome") == "blocked"
        and (
            report.get("changed_files")
            or _continues_a_candidate(repo, batch, dispatch, report)
        )
    ):
        candidate = _candidate_commit(repo, report["commit_sha"])
        routing = {
            **routing,
            "route": "verification",
            "next_role": "verification",
            "next_action": "verification",
            "candidate_commit": candidate,
            "rationale": (
                f"{routing['rationale']} The blocked developer candidate is registered "
                "append-only and must pass a new read-only verification dispatch before risk assessment."
            ),
        }
    if stage == "developer" and routing["route"] == "tooling-retry":
        # The developer restarts from its last commit: record it, so the audit and the tooling
        # streak name the candidate the retry continues.
        routing = {
            **routing,
            "candidate_commit": _candidate_commit(repo, report["commit_sha"]),
        }
    if stage == "verification" and routing["route"] in {
        "tooling-retry",
        "bypass-rerun",
        "narrowed-retry",
    }:
        # Verification re-runs on the registered candidate its brief pinned; no accepted
        # candidate names it, so record the pin for the audit (and the tooling streak).
        routing = {**routing, "candidate_commit": dispatch.get("candidate_commit")}
    if hint is not None:
        routing["classifier_hint"] = {"category": hint.category, "basis": hint.basis}
    if force_writer and routing["next_action"] != "developer-retry":
        routing = {
            **routing,
            "route": "developer-retry",
            "next_role": owner,
            "next_action": "developer-retry",
            "rationale": f"{routing['rationale']} The approver forced a writer retry with --retry-role {owner}.",
        }
    if routing["next_action"] == "developer-retry":
        # The closed list the developer-retry brief carries (issue #503), recorded with the route.
        # A developer-retry with items is a fix-forward; a tooling-retry keeps its own route.
        entry = _dispatch_entry(batch, dispatch["dispatch_id"])
        if entry is None:
            raise CoordinatorError(
                f"retried dispatch {dispatch['dispatch_id']} is not registered in its batch",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        item_ids = carried_items.section_item_ids(
            carried_items.retry_section(root, batch, entry)
        )
        routing = {**routing, "retry_item_ids": item_ids}
        if item_ids and routing["route"] == "developer-retry":
            routing = {
                **routing,
                "route": "fix-forward",
                "rationale": f"{routing['rationale']} It is a fix-forward: new commits on top of "
                f"the candidate close the carried items {', '.join(item_ids)} without rewriting "
                "history.",
            }
    if routing["next_action"] == rebaser.REBASE_NEXT_ACTION:
        # A repeated rebase keeps the target its retried brief carried (issue #1010).
        routing = {
            **routing,
            "rebase_target_commit": dispatch.get("rebase_target_commit"),
            "integration_base_commit": batch.get("integration_base_commit"),
        }
    if routing["route"] in {"developer-retry", "fix-forward"}:
        routing = _rebase_routing(
            repo,
            batch,
            routing,
            stage,
            report,
            current_candidate,
            developer_forced=force_writer,
        )
    if routing["next_action"] == "developer-retry":
        routing["next_role"] = owner
    if stage == "developer":
        routing["previous_role"] = dispatch["role"]
    _require_mutation_budget(batch, dispatch, routing)
    _require_route(routing["route"])
    return routing


def _action_after(batch: JsonObject, stage: str) -> str:
    """The action after an accepted ``qa`` or ``mutation-qa``: the mutation phase stands between qa
    and publish only when the batch froze its policy (ADR 0054, section 1)."""
    if stage == "qa" and mutation_phase.POLICY_FIELD in batch:
        return MUTATION_QA_ROLE
    return "publish"


def _accept_rebase_routing(
    repo: Path,
    config: JsonObject,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
) -> JsonObject | None:
    """The ``rebase`` routing record an accept of a code-review, QA or mutation report takes when
    ``origin/<integration_ref>`` moved past the reviewed candidate (issue #1010), else ``None``."""
    stage = _reporting_stage(dispatch, report)
    candidate = dispatch.get("candidate_commit")
    if stage not in {"code-review", *RUNNER_OWNED_ROLES} or not isinstance(candidate, str):
        return None
    instead = "QA" if stage == "code-review" else _action_after(batch, stage)
    return rebaser.routing(
        repo,
        config,
        batch,
        previous_role=stage,
        candidate=candidate,
        reason_category=None,
        rationale=f"{stage} accepted the candidate; instead of {instead} on the old "
        "integration base,",
    )


def _rebase_routing(
    repo: Path,
    batch: JsonObject,
    routing: JsonObject,
    stage: str,
    report: JsonObject,
    current_candidate: str | None,
    *,
    developer_forced: bool = False,
) -> JsonObject:
    """A developer-retry whose integration base moved ahead becomes ``rebase-fix-forward`` (issue
    #504): the routing record proposes the fetched tip as the rebase target. The candidate the
    retry continues is a retried developer report's own, else the latest accepted one.

    A ``candidate-change`` retry of an accepted candidate's read-only stage that carries no item
    and forces no developer has nothing to fix: it becomes ``rebase`` (issue #1010), and the
    rebaser carries the candidate onto the tip without spending a developer retry."""
    if (
        stage in {"code-review", *RUNNER_OWNED_ROLES, "publish"}
        and not developer_forced
        and not routing.get("retry_item_ids")
        and routing.get("reason_category") == RetryReason.CANDIDATE_CHANGE
        and current_candidate is not None
    ):
        carried = rebaser.routing(
            repo,
            core_config._config(repo),
            batch,
            previous_role=stage,
            candidate=current_candidate,
            reason_category=routing["reason_category"],
            rationale=routing["rationale"],
        )
        if carried is not None:
            return {**carried, "failure": routing.get("failure")}
    # A rebaser rebases in the issue branch, so its report's commit is the history the retry
    # continues, as a developer report's is (issue #1306).
    snapshot = (
        _candidate_commit(repo, report["commit_sha"])
        if stage in {"developer", "rebaser"}
        else current_candidate
    ) or batch["base_commit"]
    target = rebase.propose_target(repo, batch, snapshot)
    if target is None:
        return routing
    base = batch["integration_base_commit"]
    return {
        **routing,
        "route": "rebase-fix-forward",
        "rebase_target_commit": target,
        "integration_base_commit": base,
        "rationale": f"{routing['rationale']} It is a rebase-fix-forward: "
        f"origin/{_integration_ref(repo, batch)} moved from {base} to {target}, so the "
        f"developer-retry rebases the candidate onto {target} and fixes on top of it in the same "
        "dispatch, which needs an explicit approval.",
    }


def _classifier_hint(
    config: JsonObject,
    dispatch: JsonObject,
    stage: str,
    report: JsonObject,
) -> extensions.ReasonHint | None:
    """Ask the configured retry-reason classifier for a hint from structured runtime facts.

    The hint is only a proposed category: it goes through the same routing guards as one an
    approver names, so a plugin can never route around a finding, a failed check or a moved candidate.
    """
    names = _extension_names(config)
    try:
        facts = extensions.ClassificationFacts(
            stage=stage,
            outcome=str(report.get("outcome")),
            transport=extensions.transport_health(names["transport_health"]).probe(
                dispatch["dispatch_id"]
            ),
            verification=extensions.verification_environment_health(
                names["verification_environment_health"]
            ).probe(dispatch["dispatch_id"]),
        )
        hint = extensions.retry_reason_classifier(
            names["retry_reason_classifier"]
        ).classify(facts)
    except extensions.ExtensionError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    if hint is not None and (
        not isinstance(hint.category, str) or hint.category not in RetryReason
    ):
        raise CoordinatorError(
            f"the retry reason classifier proposed an unknown category {hint.category!r}",
            remedy=f"fix the classifier to return one of: {', '.join(RETRY_REASON_CATEGORIES)}",
        )
    return (
        extensions.ReasonHint(RetryReason(hint.category), hint.basis)
        if hint is not None
        else None
    )
