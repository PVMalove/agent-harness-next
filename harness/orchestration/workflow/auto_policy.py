"""``approval_policy: auto``: the decision ``batch auto-decide`` takes on a pending report.

The coordinator computes every path decision itself (issue #643). The table is a pure function of
ledger facts and of the bounded inputs the session passes because they need judgement: a findings
file, the architect's commit plan, a bug ticket for a blocking tool, and the fact of a block
bypass. ``category`` picks accept or retry and the retry's reason category; ``finish`` maps the one
routing record ``_decide_retry_route`` computes (the same record ``route_preview`` shows) to a
retry, a stop or a refusal. The policy never chooses override-warning, block, fail or abandon, and
every decision it takes goes through ``decide_batch`` with its validation unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

from harness.fmea.ids import FmeaId
from harness.orchestration.mutation_phase import checks_are_settled
from harness.orchestration.core import git_utils, utils
from harness.orchestration.core.scope import effective_allowed_paths
from harness.orchestration.core.config import (
    _auto_retry_min_severity,
    _continuation_policy,
    _reject_sensitive,
)
from harness.orchestration.core.check_results import (
    check_counts_as_success,
    parse_check_result,
)
from harness.orchestration.core.report_evidence import (
    deferred_environment_criteria,
    evidence_is_none,
)
from harness.orchestration.core.constants import (
    RUNNER_OWNED_ROLES,
    BUGFIX_HOTFIX_TARGET_PREFIX,
    PLANNING_ROLES,
    RetryReason,
    AUTO_RETRY_SEVERITY_RANKS,
    AUTO_STOP_REASONS,
    BLOCK_BYPASS_REASON_CATEGORY,
    BLOCK_BYPASS_STAGES,
    INCOMPLETE_ITEM_TARGET_ROLES,
    TERMINAL_BATCH_STATES,
    FailureDomain,
    RecoveryRoute,
    ReportCheckResult,
    ReviewRecommendation,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _repo,
    _safe_id,
)
from harness.orchestration.core.workspace import _validate_harness_runtime_snapshot
from harness.orchestration.ledger.ledger_ops import (
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow import carried_items
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow import red_test
from harness.orchestration.workflow import scope_extension
from harness.orchestration.workflow import (
    decisions,
    failure_classifier,
    failure_domains,
    resolver_state,
)
from harness.orchestration.workflow.attention import _attention_findings, _held
from harness.orchestration.workflow.history import (
    _latest_developer_candidate,
    _pending_report,
    _settled,
)
from harness.orchestration.workflow.models import PlanCheckRow
from harness.orchestration.workflow.reports import (
    _continuation_counts,
    report_scope_warnings,
)
from harness.orchestration.workflow.toolchain_heuristics import (
    PLAN_CONFIGURATION_REMEDY as PLAN_CONFIGURATION_REMEDY,
    QA_ENVIRONMENT_REMEDIES as QA_ENVIRONMENT_REMEDIES,
    QA_ENVIRONMENT_REMEDY as QA_ENVIRONMENT_REMEDY,
    USAGE_ERROR_EXIT as USAGE_ERROR_EXIT,
    is_pytest_usage_error_row,
    qa_environment_remedy,
)

if TYPE_CHECKING:
    from harness.orchestration.workflow.flow_execution import RetrySafetyVerdict

# An attention reason is a stop of the closed list: the automatic path never resolves attention.
ATTENTION_STOPS = {
    # The runtime store holds the batch (ADR 0026): recovery resume, never an abandon.
    "operational-hold": ("integrity-failure", "operational-hold"),
    "stale-dispatch": ("integrity-failure", "stale"),
    "stale-evidence": ("integrity-failure", "stale"),
    "retry-queued-too-long": ("integrity-failure", "stale"),
    "infrastructure-retry-repeated": (
        "budget-exhausted",
        "attention_policy.max_infrastructure_retries",
    ),
    "tooling-retry-repeated": ("budget-exhausted", "tooling-retry-repeated"),
    "unknown-reason": ("no-automatic-route", "unknown-reason"),
}
# Detection order: an untrustworthy ledger or runtime first, then a spent budget, then a dead end.
# Spelled out: the key order of ``AUTO_STOP_REASONS`` lists the budget first.
STOP_ORDER = ("integrity-failure", "budget-exhausted", "no-automatic-route")
PLAN_REPEATED_REMEDY = (
    "a verification plan stage failed with the same evidence as its previous run, so another "
    "developer retry would fail the same way: a human reads the evidence; if the stage itself "
    "is wrong, fix verification_plan_policy and plan the batch again with batch abandon and "
    "batch create --supersedes, otherwise decide with batch decide and a --note"
)
NARROWED_REPEATED_REMEDY = (
    "a narrowed retry reported the same incomplete items with the same evidence as the narrowed "
    "retry before it on the same candidate, so another narrowed retry would loop: a human "
    "removes the cause the evidence names (a tool or environment limit), then decides with "
    "batch decide --decision retry --narrowed, or ends the stage with batch decide --decision "
    "block or batch abandon"
)
REVIEW_CHECK_REMEDY = (
    "the code-review found no defect in the diff, and its only obstacle is a check that did not "
    "pass, so a developer retry has nothing to fix: a human reads the check evidence; if the "
    "environment caused it (a toolchain, a tool, a timeout), fix the environment and repeat the "
    "review with batch decide --decision retry; if the diff caused it, name the cause with "
    "batch decide --decision retry --reason-category code"
)
# Code-review retries in a row with findings before the next one stops for a human (issue #1438).
REVIEW_RETRY_LIMIT = 2
REVIEW_REPEATED_REMEDY = (
    "code-review retries in a row keep finding new defects, so another fix-forward may not "
    "converge: a human reads the findings history; if the findings repeat a residual risk the "
    "architect accepted or need a design change, rewind with batch rewind --to architect; if the "
    "remaining risk is acceptable, decide batch decide --decision override-warning; otherwise "
    "decide batch decide --decision retry for one more fix-forward"
)
REVIEW_LATE_REMEDY = (
    "every finding of this delta-review at or above the retry threshold points at code the "
    "fix-forward did not change, so it is a late finding in code an earlier review already judged, "
    "not a regression of the fix: a human reads the findings; to fix them, decide batch decide "
    "--decision retry (it spends a developer retry); to accept the remaining risk, decide batch "
    "decide --decision override-warning; if they need a design change, rewind with batch rewind "
    "--to architect"
)
# The obstacles a review's findings alone raise; any other obstacle keeps the table's route.
REVIEW_FINDING_OBSTACLES = (
    "a review axis has warning/blocker severity",
    "the review has findings at or above the",
    "the review recommendation is not accept",
)
# A `path:line` or `path:first-last` reference in a finding's text, such as `seed.rs:468-477`.
LOCATION = re.compile(
    r"(?<![\w./-])([\w.-]+(?:/[\w.-]+)*\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?"
)
CLEAN_BASIS = (
    "the report is clean: completed, no blockers, every check passed, and nothing is left "
    "uncovered, unclosed, open or outside the approved scope"
)


@dataclass(frozen=True)
class Inputs:
    """What the session passes to ``batch auto-decide``: only facts that need judgement."""

    findings_file: str | None = None
    commit_plan_file: str | None = None
    bug_ticket: str | None = None
    block_bypass: bool = False
    note: str | None = None
    ticket_rca_file: str | None = None


@dataclass(frozen=True)
class Choice:
    """The table's first half: accept or retry, and how."""

    decision: str
    reason_category: str | None
    narrowed: bool
    carry_incomplete: bool
    basis: str


@dataclass(frozen=True)
class Stop:
    """One condition of the closed stop list, with the facts that showed it."""

    category: str
    reason: str
    evidence: JsonObject

    def __post_init__(self) -> None:
        if self.reason not in AUTO_STOP_REASONS.get(self.category, ()):
            raise CoordinatorError(
                f"auto stop {self.category}/{self.reason} is not on the closed stop list",
                remedy="name a stop from AUTO_STOP_REASONS",
            )


@dataclass(frozen=True)
class EarlierReport:
    """A report the coordinator already decided, with its brief and the decision on it: what an
    earlier run showed."""

    dispatch: JsonObject
    report: JsonObject
    decision: JsonObject = field(default_factory=dict)


@dataclass(frozen=True)
class Resolution:
    """What ``batch auto-decide`` does with the pending report: decide or stop."""

    fields: JsonObject = field(default_factory=dict)
    choice: Choice | None = None
    stop: Stop | None = None


def inputs_from(args: argparse.Namespace) -> Inputs:
    """The validated session inputs of ``batch auto-decide``."""
    note = args.note.strip() if _non_empty(getattr(args, "note", None)) else None
    if note is not None and note.lower() == "none":
        note = None
    block_bypass = bool(getattr(args, "block_bypass", False))
    if block_bypass and note is None:
        raise CoordinatorError(
            "--block-bypass requires a --note naming the violation",
            remedy="pass --note (other than 'none') naming the hook or tool block the role "
            "worked around and how",
        )
    ticket = getattr(args, "bug_ticket", None)
    ticket = ticket.strip() if _non_empty(ticket) else None
    _reject_sensitive({"note": note, "bug_ticket": ticket}, "auto-decide input")
    return Inputs(
        findings_file=getattr(args, "findings_file", None),
        commit_plan_file=getattr(args, "commit_plan_file", None),
        bug_ticket=ticket,
        block_bypass=block_bypass,
        note=note,
        ticket_rca_file=getattr(args, "ticket_rca_file", None),
    )


NOT_CLOSED_OBSTACLE = "carried items are not closed"
CHECK_OBSTACLE = "a check did not pass"


def _own_incomplete(stage: str, report: JsonObject) -> list[JsonObject]:
    return [
        item
        for item in report.get("incomplete_items") or []
        if isinstance(item, dict) and item.get("target_role") == stage
    ]


def accept_obstacles(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
    in_review_gate_chain: bool = False,
) -> list[str]:
    """Why the policy cannot accept this report; none means it accepts (no I/O).

    Every report content ``batch decide`` refuses for a plain accept is an obstacle here; so are
    a review axis that names blockers and a block bypass the session found: the policy accepts
    only what is clean.
    """
    obstacles = []
    if report.get("outcome") != "completed":
        obstacles.append(f"outcome is {report.get('outcome')}")
    if not evidence_is_none(report.get("blockers")):
        obstacles.append("the report names blockers")
    for check in report.get("checks_run", []):
        result = check.get("result") if isinstance(check, dict) else None
        if not check_counts_as_success(result) and not checks_are_settled(report):
            obstacles.append(f"{CHECK_OBSTACLE} ({result})")
            break
    if plan_rules.not_covered(report):
        obstacles.append("definition-of-done items are not covered")
    if carried_items.carried_gap(report, dispatch):
        obstacles.append(NOT_CLOSED_OBSTACLE)
    if scope_warnings:
        obstacles.append("files changed outside the approved scope")
    review = report.get("review")
    if isinstance(review, dict):
        ranks = AUTO_RETRY_SEVERITY_RANKS
        threshold = ranks[auto_retry_min_severity]
        recommendation = review.get("recommendation")
        actionable = False
        for axis in ("standards", "spec"):
            evidence = review.get(axis)
            if not isinstance(evidence, dict):
                continue
            axis_severity = evidence.get("severity")
            if axis_severity in {"warning", "blocker"}:
                # Plain accept must pass the same warning/blocker guard as batch decide,
                # even when the configured finding threshold is higher.
                obstacles.append("a review axis has warning/blocker severity")
            if any(
                isinstance(finding, dict)
                and ranks.get(str(finding.get("severity")), -1) >= threshold
                and not (
                    finding.get("severity") == "info"
                    and recommendation == ReviewRecommendation.ACCEPT
                    and axis_severity == "clean"
                )
                for finding in evidence.get("findings", [])
            ):
                actionable = True
        if actionable:
            obstacles.append(
                f"the review has findings at or above the {auto_retry_min_severity} retry threshold"
            )
        if recommendation == ReviewRecommendation.RETRY or (
            auto_retry_min_severity != "info"
            and recommendation != ReviewRecommendation.ACCEPT
        ):
            obstacles.append("the review recommendation is not accept")
        if deferred_environment_criteria(report, dispatch):
            obstacles.append(DEFERRED_EVIDENCE_OBSTACLE)
    if isinstance(review, dict) and any(
        isinstance(review.get(axis), dict)
        and not evidence_is_none(review[axis].get("blockers"))
        for axis in ("standards", "spec")
    ):
        # A clean severity does not hide blockers an axis names (as for the policy auto-accept).
        obstacles.append("a review axis names blockers")
    review_axis = report.get("review_axis")
    if isinstance(review_axis, dict):
        if not evidence_is_none(review_axis.get("blockers")):
            obstacles.append("a review axis names blockers")
        if not in_review_gate_chain:
            if review_axis.get("severity") in {"warning", "blocker"}:
                obstacles.append("a review axis has warning/blocker severity")
            if review_axis.get("recommendation") == ReviewRecommendation.RETRY:
                obstacles.append("the review recommendation is not accept")
    if _own_incomplete(stage, report):
        obstacles.append(f"incomplete items target the {stage} role itself")
    if block_bypass:
        obstacles.append("the role worked around a hook or tool block")
    return obstacles


def category(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    candidate_moved: bool,
    pressure_recorded: bool,
    auto_retry_min_severity: str = "info",
    in_review_gate_chain: bool = False,
) -> Choice:
    """The first half of the auto decision table (no I/O)."""
    obstacles = accept_obstacles(
        stage,
        report,
        dispatch,
        scope_warnings=scope_warnings,
        block_bypass=block_bypass,
        auto_retry_min_severity=auto_retry_min_severity,
        in_review_gate_chain=in_review_gate_chain,
    )
    if not obstacles:
        # Incomplete items left here all target later roles: their briefs carry them.
        return Choice(
            "accept", None, False, bool(report.get("incomplete_items")), CLEAN_BASIS
        )
    found = "; ".join(obstacles)
    if block_bypass:
        reason = (
            BLOCK_BYPASS_REASON_CATEGORY if stage in BLOCK_BYPASS_STAGES else "code"
        )
        return Choice(
            "retry", reason, False, False, f"{found}; its report is no evidence"
        )
    if (
        _own_incomplete(stage, report)
        and stage in INCOMPLETE_ITEM_TARGET_ROLES
        and decisions._retry_evidence(report, candidate_moved) is None
    ):
        return Choice(
            "retry",
            None,
            True,
            False,
            f"{found}; nothing else needs a change, so the same role retries those items",
        )
    if (
        stage == "developer"
        and report.get("outcome") == "completed"
        and (
            plan_rules.not_covered(report)
            or scope_warnings
            or carried_items.carried_gap(report, dispatch)
        )
    ):
        return Choice(
            "retry",
            "requirements",
            False,
            False,
            f"{found}; the developer must finish the requirements",
        )
    if pressure_recorded and report.get("outcome") == "blocked":
        return Choice(
            "retry",
            "context-pressure",
            False,
            False,
            f"{found}; a critical context_pressure observation exists for the dispatch",
        )
    return Choice(
        "retry", None, False, False, f"{found}; the structured report data routes it"
    )


def not_closed_stop(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
    repeated: list[str] | None = None,
) -> Stop | None:
    """The stop for a developer-retry report whose only obstacle is the carried items it records
    as not_closed with a reason (no I/O, issue #1265).

    A retry cannot close an item the developer reasoned code does not close, so it would only
    spend the budget; a human decides override-warning with a note, or retry. A failed check
    does not hide the stop when every unsuccessful check is a plan stage in ``repeated``: a stage
    that also failed on its previous run, which the retry did not change either (issue #1272).
    """
    if stage != "developer":
        return None
    gap = carried_items.carried_gap(report, dispatch)
    reasons = carried_items.not_closed_reasons(report)
    if not gap or not set(gap) <= set(reasons):
        return None
    obstacles = accept_obstacles(
        stage,
        report,
        dispatch,
        scope_warnings=scope_warnings,
        block_bypass=block_bypass,
        auto_retry_min_severity=auto_retry_min_severity,
    )
    failing = [row["stage_id"] for row in _unsuccessful_checks(report, dispatch)]
    if failing and set(failing) <= set(repeated or []):
        obstacles = [item for item in obstacles if not item.startswith(CHECK_OBSTACLE)]
    if obstacles != [NOT_CLOSED_OBSTACLE]:
        return None
    evidence: JsonObject = {
        "carried_items_gap": gap,
        "not_closed": {item_id: reasons[item_id] for item_id in gap},
        "remedy": "a human reads the reasons, then runs batch decide with "
        "--decision override-warning and a --note, or --decision retry",
    }
    if failing:
        evidence["repeated_stage_failures"] = failing
    return Stop("no-automatic-route", "carried-items-not-closed", evidence)


def _plan_checks(report: JsonObject, dispatch: JsonObject) -> list[JsonObject]:
    """The report's checks, each with the verification plan stage it ran: ``stage_id`` is
    ``None`` for a command that is no stage of the brief's plan (no I/O)."""
    plan = dispatch.get("verification_plan")
    stages = plan.get("stages") if isinstance(plan, dict) else None
    by_command = {
        shlex.join(stage["argv"]): stage
        for stage in (stages if isinstance(stages, list) else [])
        if isinstance(stage, dict) and isinstance(stage.get("argv"), list)
    }
    rows = []
    for check in report.get("checks_run") or []:
        if not isinstance(check, dict):
            continue
        stage = by_command.get(str(check.get("command")), {})
        rows.append(
            {
                "stage_id": stage.get("stage_id"),
                "kind": stage.get("kind"),
                "command": check.get("command"),
                "result": parse_check_result(check.get("result")),
                "evidence": str(check.get("evidence", "")),
            }
        )
    return rows


def _unsuccessful_checks(report: JsonObject, dispatch: JsonObject) -> list[JsonObject]:
    return [
        row
        for row in _plan_checks(report, dispatch)
        if row["result"] != ReportCheckResult.PASS
    ]


def _repeated_failures(
    report: JsonObject,
    dispatch: JsonObject,
    earlier: list[EarlierReport],
    *,
    identical: bool,
) -> list[JsonObject]:
    """The failed plan stages of the report whose previous run (the newest earlier report that
    ran the stage) failed too; with ``identical``, with the same evidence up to whitespace."""
    found = []
    for row in _unsuccessful_checks(report, dispatch):
        if row["stage_id"] is None or row["result"] != ReportCheckResult.FAIL:
            continue
        previous = next(
            (
                {**other, "dispatch_id": item.dispatch.get("dispatch_id")}
                for item in earlier
                for other in _plan_checks(item.report, item.dispatch)
                if other["stage_id"] == row["stage_id"]
            ),
            None,
        )
        if previous is None or previous["result"] != ReportCheckResult.FAIL:
            continue
        if identical and row["evidence"].split() != previous["evidence"].split():
            continue
        found.append({**row, "previous_dispatch_id": previous["dispatch_id"]})
    return found


def _stage_evidence(rows: list[JsonObject]) -> list[JsonObject]:
    return [PlanCheckRow.from_dict(row).to_evidence_dict() for row in rows]


def configuration_stop(report: JsonObject, dispatch: JsonObject) -> Stop | None:
    """The stop for a pytest plan stage that ended with exit code 4, a usage error before any
    test ran (no I/O, issue #1272): the stage's frozen configuration failed, not the code."""
    failed = [
        row for row in _plan_checks(report, dispatch) if is_pytest_usage_error_row(row)
    ]
    if not failed:
        return None
    return Stop(
        "no-automatic-route",
        "verification-plan-failure",
        {
            "sign": "configuration",
            "stages": _stage_evidence(failed),
            "remedy": PLAN_CONFIGURATION_REMEDY,
            "fmea": FmeaId.VERIFICATION_PLAN_PATH_REJECTED.value,
        },
    )


def repeated_stop(
    report: JsonObject, dispatch: JsonObject, earlier: list[EarlierReport]
) -> Stop | None:
    """The stop for a plan stage that failed with the same evidence as its previous run (no
    I/O, issue #1272), as ``tooling-retry-repeated`` stops a repeated tooling block."""
    repeated = _repeated_failures(report, dispatch, earlier, identical=True)
    if not repeated:
        return None
    return Stop(
        "no-automatic-route",
        "verification-plan-failure",
        {
            "sign": "repeated",
            "stages": _stage_evidence(repeated),
            "previous_dispatch_id": repeated[0]["previous_dispatch_id"],
            "remedy": PLAN_REPEATED_REMEDY,
        },
    )


def _narrowed_source(dispatch: JsonObject) -> str | None:
    """The dispatch whose report a narrowed retry brief re-runs; ``None`` for any other brief."""
    section = dispatch.get("carried_items")
    items = (
        section.get(carried_items.INCOMPLETE_ITEM)
        if isinstance(section, dict)
        else None
    )
    for item in items if isinstance(items, list) else []:
        source = item.get("source") if isinstance(item, dict) else None
        if (
            isinstance(source, dict)
            and source.get("route") == RecoveryRoute.NARROWED_RETRY
        ):
            return str(source.get("dispatch_id"))
    return None


def _narrowed_signature(
    stage: str, report: JsonObject, dispatch: JsonObject
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """The report's own incomplete items and unsuccessful checks, up to whitespace and order."""
    return (
        sorted(
            (
                " ".join(str(item.get("brief_item")).split()),
                " ".join(str(item.get("reason")).split()),
            )
            for item in _own_incomplete(stage, report)
        ),
        sorted(
            (str(row["command"]), str(row["result"]), " ".join(row["evidence"].split()))
            for row in _unsuccessful_checks(report, dispatch)
        ),
    )


def narrowed_repeat_stop(
    stage: str,
    routing: JsonObject,
    report: JsonObject,
    dispatch: JsonObject,
    earlier: list[EarlierReport],
) -> Stop | None:
    """The stop for a narrowed retry that would loop (no I/O, issue #1434), as
    ``tooling-retry-repeated`` stops a repeated tooling block.

    The pending report comes from a narrowed retry of an earlier report that itself came from a
    narrowed retry, on the same candidate; it repeats that report's own incomplete items and
    unsuccessful checks with the same evidence (up to whitespace). The first narrowed retry never
    stops: it runs fewer items than the full run and may finish them.
    """
    if routing.get("route") != RecoveryRoute.NARROWED_RETRY:
        return None
    source = _narrowed_source(dispatch)
    previous = next(
        (item for item in earlier if item.dispatch.get("dispatch_id") == source), None
    )
    if (
        previous is None
        or _narrowed_source(previous.dispatch) is None
        or previous.dispatch.get("candidate_commit") != dispatch.get("candidate_commit")
    ):
        return None
    signature = _narrowed_signature(stage, report, dispatch)
    if signature != _narrowed_signature(stage, previous.report, previous.dispatch):
        return None
    return Stop(
        "budget-exhausted",
        "narrowed-retry-repeated",
        {
            "previous_dispatch_id": source,
            "candidate_commit": dispatch.get("candidate_commit"),
            "incomplete_items": _own_incomplete(stage, report),
            "checks": [
                {key: row[key] for key in ("command", "result", "evidence")}
                for row in _unsuccessful_checks(report, dispatch)
            ],
            "remedy": NARROWED_REPEATED_REMEDY,
        },
    )


def _review_findings(report: JsonObject) -> list[JsonObject]:
    """The findings of both review axes, standards first."""
    review = report.get("review")
    found: list[JsonObject] = []
    for axis in ("standards", "spec"):
        evidence = review.get(axis) if isinstance(review, dict) else None
        findings = evidence.get("findings") if isinstance(evidence, dict) else None
        found.extend(item for item in findings or [] if isinstance(item, dict))
    return found


def review_repeat_stop(
    stage: str,
    routing: JsonObject,
    report: JsonObject,
    dispatch: JsonObject,
    earlier: list[EarlierReport],
) -> Stop | None:
    """The stop for a code-review fix-forward that would not converge (no I/O, issue #1438), as
    ``tooling-retry-repeated`` stops a repeated tooling block.

    The pending code-review routes to fix-forward, and the ``REVIEW_RETRY_LIMIT`` code-reviews
    before it in the active chain were retried by the policy to fix-forward too. Writer reports
    between them do not break the run; any other decision on a code-review, a human decision or
    an architect report does: a human or a new design already looked at the findings.
    """
    if stage != "code-review" or routing.get("route") != RecoveryRoute.FIX_FORWARD:
        return None
    reviews: list[EarlierReport] = []
    for item in earlier:
        if item.report.get("role") == "architect":
            break
        if decisions._reporting_stage(item.dispatch, item.report) != "code-review":
            continue
        routed = item.decision.get("routing")
        if (
            item.decision.get("decision") != "retry"
            or item.decision.get("approved_by") != approvals.AUTO_APPROVER
            or not isinstance(routed, dict)
            or routed.get("route") != RecoveryRoute.FIX_FORWARD
        ):
            break
        reviews.append(item)
        if len(reviews) == REVIEW_RETRY_LIMIT:
            break
    if len(reviews) < REVIEW_RETRY_LIMIT:
        return None
    return Stop(
        "budget-exhausted",
        "review-retry-repeated",
        {
            "reviews": [
                {
                    "dispatch_id": item.dispatch.get("dispatch_id"),
                    "candidate_commit": item.dispatch.get("candidate_commit"),
                    "findings": _review_findings(item.report),
                }
                for item in [*reversed(reviews), EarlierReport(dispatch, report)]
            ],
            "remedy": REVIEW_REPEATED_REMEDY,
            "fmea": FmeaId.REVIEW_RETRY_NO_CONVERGENCE.value,
        },
    )


def _locations(finding: JsonObject) -> list[tuple[str, int, int]]:
    """The ``path:line`` references of a finding's summary and evidence."""
    text = f"{finding.get('summary') or ''} {finding.get('evidence') or ''}"
    return [
        (match.group(1), int(match.group(2)), int(match.group(3) or match.group(2)))
        for match in LOCATION.finditer(text)
    ]


def _in_changed(
    location: tuple[str, int, int], changed: dict[str, list[tuple[int, int]]]
) -> bool:
    """Whether a reference names a changed line: its path equals a changed file or ends it."""
    name, first, last = location
    return any(
        (path == name or path.endswith(f"/{name}"))
        and any(first <= high and low <= last for low, high in ranges)
        for path, ranges in changed.items()
    )


def late_review_stop(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    changed: dict[str, list[tuple[int, int]]] | None,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
) -> Stop | None:
    """The stop for a delta-review whose findings are all late (no I/O, issue #1438).

    The brief scoped the review to the commits a fix-forward added (``delta_review_scope`` with
    ``mode: delta``), ``changed`` holds the candidate lines those commits changed, and the only
    obstacles are the review's findings. When every finding at or above the retry threshold names
    a ``path:line`` and none of its references touches a changed line, the findings concern code an
    earlier review already judged: they are late, not regressions of the fix, so a human decides
    whether to spend a developer retry on them. A finding without a reference, or one inside the
    fix, keeps the fix-forward.
    """
    scope = dispatch.get("delta_review_scope")
    if (
        stage != "code-review"
        or changed is None
        or not isinstance(scope, dict)
        or scope.get("mode") != "delta"
    ):
        return None
    obstacles = accept_obstacles(
        stage,
        report,
        dispatch,
        scope_warnings=scope_warnings,
        block_bypass=block_bypass,
        auto_retry_min_severity=auto_retry_min_severity,
    )
    if not obstacles or not all(
        item.startswith(REVIEW_FINDING_OBSTACLES) for item in obstacles
    ):
        return None
    threshold = AUTO_RETRY_SEVERITY_RANKS[auto_retry_min_severity]
    actionable = [
        finding
        for finding in _review_findings(report)
        if AUTO_RETRY_SEVERITY_RANKS.get(str(finding.get("severity")), -1) >= threshold
    ]
    if not actionable or any(
        not _locations(finding)
        or any(_in_changed(location, changed) for location in _locations(finding))
        for finding in actionable
    ):
        return None
    return Stop(
        "no-automatic-route",
        "review-late-findings",
        {
            "candidate_commit": dispatch.get("candidate_commit"),
            "delta_base": scope.get("delta_base"),
            "delta_commits": scope.get("delta_commits"),
            "changed_lines": {
                path: [[low, high] for low, high in ranges]
                for path, ranges in changed.items()
            },
            "findings": actionable,
            "remedy": REVIEW_LATE_REMEDY,
            "fmea": FmeaId.REVIEW_RETRY_NO_CONVERGENCE.value,
        },
    )


def _delta_changed_lines(
    repo: Path, dispatch: JsonObject
) -> dict[str, list[tuple[int, int]]] | None:
    """The candidate lines the commits of a delta-review brief changed; ``None`` without a delta
    scope or when Git cannot tell."""
    scope = dispatch.get("delta_review_scope")
    base = scope.get("delta_base") if isinstance(scope, dict) else None
    candidate = dispatch.get("candidate_commit")
    if (
        not isinstance(scope, dict)
        or scope.get("mode") != "delta"
        or not isinstance(base, str)
        or not isinstance(candidate, str)
    ):
        return None
    try:
        return git_utils._changed_new_lines(repo, base, candidate)
    except CoordinatorError:
        return None


def review_check_stop(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
) -> Stop | None:
    """The stop for a code-review report without findings whose only obstacle is a check that
    did not pass (no I/O, issue #1437): no code defect is proven, so a developer retry that
    spends the budget would not fix it; a human names the cause."""
    review = report.get("review")
    if stage != "code-review" or not isinstance(review, dict):
        return None
    axes = [review.get(axis) for axis in ("standards", "spec")]
    if any(isinstance(axis, dict) and axis.get("findings") for axis in axes):
        return None
    obstacles = [
        item
        for item in accept_obstacles(
            stage,
            report,
            dispatch,
            scope_warnings=scope_warnings,
            block_bypass=block_bypass,
            auto_retry_min_severity=auto_retry_min_severity,
        )
        if item != "the review recommendation is not accept"
    ]
    if len(obstacles) != 1 or not obstacles[0].startswith(CHECK_OBSTACLE):
        return None
    return Stop(
        "no-automatic-route",
        "unknown-reason",
        {
            "sign": "read-only-check",
            "checks": [
                {key: row[key] for key in ("command", "result", "evidence")}
                for row in _unsuccessful_checks(report, dispatch)
            ],
            "remedy": REVIEW_CHECK_REMEDY,
        },
    )


DEFERRED_EVIDENCE_OBSTACLE = (
    "spec review has criteria deferred to an unavailable environment"
)
DEFERRED_EVIDENCE_REMEDY = (
    "run batch resume-stop --resume-auto, then record batch decide --decision override-warning "
    "with a note naming the deferred environment evidence (for example the CI job that runs on "
    "the integration-to-master PR)"
)


def deferred_evidence_stop(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
) -> Stop | None:
    """The stop for a code-review report with ``recommendation: accept`` whose only blocking
    criteria/findings are deferred to an unavailable environment (no I/O, issue #1479).

    Pauses *before* spending a budgeted developer-retry so a human can record ``override-warning``
    naming the deferred CI/environment proof instead of wasting a retry that cannot produce it.
    """
    if stage != "code-review" or report.get("outcome") != "completed":
        return None
    review = report.get("review")
    if (
        not isinstance(review, dict)
        or review.get("recommendation") != ReviewRecommendation.ACCEPT
    ):
        return None
    deferred = deferred_environment_criteria(report, dispatch)
    if not deferred:
        return None
    if (
        not evidence_is_none(report.get("blockers"))
        or scope_warnings
        or block_bypass
        or _own_incomplete(stage, report)
        or carried_items.carried_gap(report, dispatch)
    ):
        return None
    for check in report.get("checks_run", []):
        result = check.get("result") if isinstance(check, dict) else None
        if not check_counts_as_success(result):
            return None
    spec = review.get("spec")
    standards = review.get("standards")
    if not (isinstance(spec, dict) and isinstance(standards, dict)):
        return None
    if not evidence_is_none(standards.get("blockers")) or not evidence_is_none(
        spec.get("blockers")
    ):
        return None
    if (
        standards.get("severity") in {"warning", "blocker"}
        or spec.get("severity") == "blocker"
    ):
        return None
    rows = spec.get("criteria")
    if isinstance(rows, list) and any(
        isinstance(row, dict)
        and row.get("status") != "met"
        and not (
            row.get("status") == "unverified"
            and row.get("unverified_reason") == "environment"
        )
        for row in rows
    ):
        return None
    ranks = AUTO_RETRY_SEVERITY_RANKS
    threshold = ranks[auto_retry_min_severity]
    # A finding about a criterion that QA still verifies is no reason for a retry either (#1715).
    deferred_texts = [
        str(row["criterion"])
        for row in cast(list[JsonObject], rows)
        if row["status"] != "met"
    ]
    for finding in standards.get("findings", []):
        if not isinstance(finding, dict):
            continue
        severity = str(finding.get("severity", ""))
        if severity in {"warning", "blocker"} or ranks.get(severity, -1) >= threshold:
            return None
    for finding in spec.get("findings", []):
        if not isinstance(finding, dict):
            continue
        severity = str(finding.get("severity", ""))
        if severity in {"warning", "blocker"} or ranks.get(severity, -1) >= threshold:
            summary = str(finding.get("summary", ""))
            if not any(text in summary for text in deferred_texts):
                return None
    return Stop(
        "no-automatic-route",
        "review-deferred-evidence",
        {
            "deferred_criteria": [
                {
                    "criterion": row["criterion"],
                    "evidence": row["evidence"],
                }
                for row in deferred
            ],
            "remedy": DEFERRED_EVIDENCE_REMEDY,
            "fmea": FmeaId.REVIEW_UNVERIFIABLE_CRITERION_DEVELOPER_RETRY.value,
        },
    )


def report_stop(
    stage: str,
    report: JsonObject,
    dispatch: JsonObject,
    earlier: list[EarlierReport],
    *,
    scope_warnings: list[str],
    block_bypass: bool,
    auto_retry_min_severity: str = "info",
) -> Stop | None:
    """The stop the pending report shows before the table would retry it (no I/O): a plan stage
    configuration failure, then deferred review environment evidence, then carried items left
    not_closed, then a plan stage that failed alike on its previous run, then a code-review
    without findings that only a check holds. ``earlier`` lists the batch's decided reports,
    newest first."""
    return (
        configuration_stop(report, dispatch)
        or deferred_evidence_stop(
            stage,
            report,
            dispatch,
            scope_warnings=scope_warnings,
            block_bypass=block_bypass,
            auto_retry_min_severity=auto_retry_min_severity,
        )
        or not_closed_stop(
            stage,
            report,
            dispatch,
            scope_warnings=scope_warnings,
            block_bypass=block_bypass,
            auto_retry_min_severity=auto_retry_min_severity,
            repeated=[
                str(row["stage_id"])
                for row in _repeated_failures(
                    report, dispatch, earlier, identical=False
                )
            ],
        )
        or repeated_stop(report, dispatch, earlier)
        or review_check_stop(
            stage,
            report,
            dispatch,
            scope_warnings=scope_warnings,
            block_bypass=block_bypass,
            auto_retry_min_severity=auto_retry_min_severity,
        )
    )


def earlier_reports(
    root: Path, batch: JsonObject, dispatch: JsonObject
) -> list[EarlierReport]:
    """The decided reports of the batch's active chain before ``dispatch``, newest first; a
    report that cannot be read is left out."""
    entries = active_dispatches(batch)
    ids = [entry.get("dispatch_id") for entry in entries]
    if dispatch.get("dispatch_id") in ids:
        entries = entries[: ids.index(dispatch.get("dispatch_id"))]
    found = []
    for entry in reversed(entries):
        if entry.get("state") != "reported" or not isinstance(
            entry.get("decision"), dict
        ):
            continue
        try:
            found.append(
                EarlierReport(
                    _load_dispatch(root, entry["dispatch_id"]),
                    _pending_report(root, batch, entry),
                    entry["decision"],
                )
            )
        except CoordinatorError:
            continue
    return found


ENVIRONMENT_PREPARATION_REMEDY = (
    "QA environment preparation failed on a confirmed infrastructure cause (for example DNS or "
    "egress-proxy failure), so a developer retry cannot fix it: restore the QA preparation "
    "environment, DNS resolution, or egress proxy, then a human re-runs QA on the same candidate "
    "with batch rewind --to qa"
)


def environment_stop(stage: str, report: JsonObject, repo: Path) -> Stop | None:
    """The stop for a QA stage that failed on its environment, not on the code (no I/O, #769).

    A failure domain the runtime recorded on a failed ``gate`` or ``preparation`` stage (a tooling
    or timeout ending, #1096) decides by itself. For ``gate`` without a runtime domain, only the
    stage's recorded diagnostics are read; ``failure_classifier`` keeps every code-defect sign and
    every other failed test on the developer-retry path. For ``preparation`` without a runtime
    domain, only independent probe + project-file check confirmation
    (``FailureDomain.ENVIRONMENT_PREPARATION``) qualifies; unconfirmed preparation failures and
    project defects return ``None``.
    """
    stages = report.get("qa_stages")
    failed_stage = stages.get("failed_stage") if isinstance(stages, dict) else None
    if (
        stage != "qa"
        or not isinstance(stages, dict)
        or failed_stage not in {"gate", "preparation"}
    ):
        return None
    failed = next(
        (
            entry
            for entry in stages.get("stages", [])
            if isinstance(entry, dict)
            and entry.get("stage") == failed_stage
            and entry.get("result") == "fail"
        ),
        None,
    )
    if failed is None:
        return None
    domain = failed.get("domain")
    failure = failure_domains.of_qa_stages(stages, repo=repo)
    if failed_stage == "preparation":
        if domain is not None:
            category = str(domain)
        elif (
            failure is not None
            and failure.domain == FailureDomain.ENVIRONMENT_PREPARATION
        ):
            category = str(FailureDomain.ENVIRONMENT_PREPARATION)
        else:
            return None
        found: JsonObject = {"method": "structured", "category": category}
        remedy = (
            ENVIRONMENT_PREPARATION_REMEDY
            if category == str(FailureDomain.ENVIRONMENT_PREPARATION)
            else qa_environment_remedy(category)
        )
    else:
        # A domain the runtime recorded on the stage is structured; otherwise only the diagnostics speak.
        detected = (
            {"method": "structured", "category": str(domain)}
            if domain is not None
            else failure_classifier.classify_environment(failed.get("diagnostics"), repo)
        )
        if detected is None:
            return None
        found = detected
        remedy = qa_environment_remedy(str(found["category"]))
    return Stop(
        "no-automatic-route",
        "qa-environment-failure",
        {
            "command": failed.get("command"),
            "classification": found,
            "remedy": remedy,
            "failure": failure.to_json()
            if failure is not None
            else failure_domains.unrecognised(
                f"the failed {failed_stage} stage is not in qa_stages", "qa_stages"
            ).to_json(),
        },
    )


def flow_retry_stop(
    verdict: RetrySafetyVerdict, dispatch: JsonObject, report: JsonObject, inputs: Inputs
) -> Stop:
    """The stop of a flow stage whose automatic retry ``assess_retry_safety`` refused."""
    evidence: JsonObject = {
        "dispatch_id": dispatch["dispatch_id"],
        "verdict": verdict.to_dict(),
    }
    if inputs.block_bypass:
        evidence["note"] = inputs.note
    if verdict.reason == "max-visits-exhausted":
        return Stop("budget-exhausted", "flow.max_visits", evidence)
    if verdict.ambiguous_external_action or report.get("outcome") != "blocked":
        return Stop("no-automatic-route", "flow.retry-unsafe", evidence)
    return Stop("no-automatic-route", "flow.blocked", evidence)


def finish(
    routing: JsonObject | None,
    refusal: CoordinatorError | None,
    *,
    budget_exhausted: bool,
    bug_ticket: str | None,
) -> Stop | None:
    """The second half of the table: ``None`` retries with ``routing`` (no I/O).

    A route the coordinator refuses and an unknown reason are dead ends a human resolves; an
    exhausted developer-retry budget stops too. A refusal because no code defect is proven
    (``UnprovenFailureError``) is the ``unknown-reason`` stop and keeps its failure domain, so the
    human sees that naming the cause (``--reason-category``) is the way on. A developer-retry whose
    failure domain is ``unknown`` stops the same way even when a classifier hint named a category:
    it would spend no developer retry, so nothing else would bound it. A tooling-retry without a
    bug ticket for the blocking tool is refused instead: the session can create one and run the
    command again.
    """
    if isinstance(refusal, decisions.UnprovenFailureError):
        evidence: JsonObject = {
            "refused": refusal.message,
            "remedy": refusal.remedy,
            "failure": refusal.failure.to_json(),
        }
        if refusal.fmea is not None:
            evidence["fmea"] = refusal.fmea.value
        return Stop(
            "no-automatic-route",
            "unknown-reason",
            evidence,
        )
    if refusal is not None or routing is None:
        return Stop(
            "no-automatic-route",
            "abandon-dead-end",
            {
                "refused": refusal.message if refusal else None,
                "remedy": refusal.remedy if refusal else None,
            },
        )
    if routing.get("reason_category") == "unknown" or (
        routing.get("next_action") == "developer-retry"
        and failure_domains.domain_of(routing) == FailureDomain.UNKNOWN
    ):
        return Stop(
            "no-automatic-route",
            "unknown-reason",
            {"route_preview": routing, "failure": routing.get("failure")},
        )
    if routing["route"] == "tooling-retry" and bug_ticket is None:
        raise CoordinatorError(
            "a tooling-retry under approval_policy auto needs a bug ticket for the blocking tool",
            remedy="create or reuse a bug ticket for the tool named in the tooling_blocker "
            "through the tracker CLI, then run batch auto-decide again with --bug-ticket",
        )
    if decisions.spends_developer_budget(routing) and budget_exhausted:
        return Stop(
            "budget-exhausted",
            "retry_policy.max_developer_retries",
            {"route_preview": routing},
        )
    return None


def attention_stops(batch: JsonObject, findings: list[dict[str, str]]) -> list[Stop]:
    """The stops the batch's attention state shows: the persisted flag and every finding not
    acknowledged by a human (no I/O)."""
    acknowledged = set(batch.get("attention_acknowledged", []))
    keys = {
        finding["reason"]: finding["key"]
        for finding in findings
        if finding["key"] not in acknowledged
    }
    if batch.get("needs_attention") is True:
        keys.setdefault(str(batch.get("attention_reason")), "needs_attention")
    stops = []
    for reason, key in keys.items():
        if reason in ATTENTION_STOPS:
            category_name, stop_reason = ATTENTION_STOPS[reason]
            stops.append(
                Stop(category_name, stop_reason, {"attention": reason, "key": key})
            )
    return stops


def _status_stops(
    root: Path, batch: JsonObject, *, repo: Path | None = None
) -> list[Stop]:
    """An open dispatch whose worker ran another model or another worktree than its brief
    approved; a dispatch a human already settled (abandoned on resume) is no stop."""
    stops = []
    for entry in batch.get("dispatches", []):
        if _settled(entry):
            continue
        try:
            status = _load_dispatch_status(root, entry["dispatch_id"])
        except CoordinatorError:
            continue
        model = status.get("model_self_report")
        failure = status.get("runtime_failure", {})
        from harness.orchestration.workflow.startup import assess_startup

        startup = assess_startup(
            _load_dispatch(root, entry["dispatch_id"]), status, repo=repo
        )
        early_exit = (
            startup["worker_state"] == "stopped"
            and startup["classification"] == "runtime-crash"
        )
        if early_exit or (
            failure.get("kind") == "runtime-unavailable"
            and failure.get("worker_started") is False
        ):
            stops.append(
                Stop(
                    "integrity-failure",
                    "runtime-unavailable",
                    {
                        "dispatch_id": entry["dispatch_id"],
                        "runtime_failure": failure,
                        "startup": startup,
                    },
                )
            )
        if isinstance(model, dict) and model.get("match") is False:
            stops.append(
                Stop(
                    "integrity-failure",
                    "model-mismatch",
                    {
                        "dispatch_id": entry["dispatch_id"],
                        "reported_model": model.get("reported_model"),
                        "expected_model": model.get("expected_model"),
                    },
                )
            )
        worktree = status.get("worktree_attestation")
        if isinstance(worktree, dict) and worktree.get("match") is False:
            stops.append(
                Stop(
                    "integrity-failure",
                    "worktree-mismatch",
                    {
                        "dispatch_id": entry["dispatch_id"],
                        "error": worktree.get("error"),
                    },
                )
            )
    return stops


def _continuation_stops(config: JsonObject, batch: JsonObject) -> list[Stop]:
    """A checkpointed or rate-limited dispatch whose continuation budget is spent."""
    policy = _continuation_policy(config)
    stops = []
    for entry in batch.get("dispatches", []):
        if entry.get("state") not in {"checkpointed", "rate_limited"}:
            continue
        spent, automatic = _continuation_counts(batch, entry["dispatch_id"])
        evidence = {
            "dispatch_id": entry["dispatch_id"],
            "continuations": spent,
            "rate_limit_resumes": automatic,
        }
        if spent >= policy["max_continuations"]:
            stops.append(
                Stop(
                    "budget-exhausted",
                    "continuation_policy.max_continuations",
                    evidence,
                )
            )
        elif (
            entry.get("state") == "rate_limited"
            and automatic >= policy["max_rate_limit_resumes"]
        ):
            stops.append(
                Stop(
                    "budget-exhausted",
                    "continuation_policy.max_rate_limit_resumes",
                    evidence,
                )
            )
    return stops


def fact_stops(
    repo: Path, root: Path, config: JsonObject, batch: JsonObject, moment: str
) -> list[Stop]:
    """Every stop the ledger facts of a validated batch and its operational hold show, in
    detection order."""
    stops: list[Stop] = []
    if (held := _held(root, batch.get("batch_id"))) is not None:
        stops.append(
            Stop("integrity-failure", "operational-hold", {"hold": held.to_dict()})
        )
    try:
        _validate_harness_runtime_snapshot(repo, batch)
    except CoordinatorError as exc:
        stops.append(
            Stop(
                "integrity-failure",
                "harness-snapshot-changed",
                {"refused": exc.message},
            )
        )
    stops.extend(_status_stops(root, batch, repo=repo))
    findings = (
        []
        if batch.get("state") in TERMINAL_BATCH_STATES
        else _attention_findings(repo, root, config, batch, moment)
    )
    stops.extend(attention_stops(batch, findings))
    stops.extend(_continuation_stops(config, batch))
    if batch.get("state") in {"blocked", "failed"}:
        stops.append(
            Stop("no-automatic-route", "abandon-dead-end", {"state": batch["state"]})
        )
    if batch.get("state") == "abandoned":
        stops.append(
            Stop(
                "no-automatic-route",
                "supersede-dead-end",
                {"state": "abandoned", "next": "batch create --supersedes, by a human"},
            )
        )
    return sorted(stops, key=lambda stop: STOP_ORDER.index(stop.category))


def validation_stop(repo: Path, batch: JsonObject, refusal: CoordinatorError) -> Stop:
    """The stop a failed revalidation of the pending report or its dispatch shows."""
    try:
        _validate_harness_runtime_snapshot(repo, batch)
    except CoordinatorError as exc:
        return Stop(
            "integrity-failure", "harness-snapshot-changed", {"refused": exc.message}
        )
    return Stop(
        "integrity-failure",
        "deterministic-gate-failed",
        {"gate": "report-revalidation", "refused": refusal.message},
    )


def ledger_stop(refusal: CoordinatorError) -> Stop:
    """A ledger that fails validation: the stop is shown and never recorded in that ledger."""
    return Stop(
        "integrity-failure", "ledger-validation-failed", {"refused": refusal.message}
    )


def ledger_stop_error(refusal: CoordinatorError) -> CoordinatorError:
    return CoordinatorError(
        "the automatic path stops (integrity-failure: ledger-validation-failed); the stop is "
        f"not recorded because the ledger failed validation: {refusal.message}",
        remedy=f"a human inspects the ledger before any further step: {refusal.remedy}",
    )


def record_stop(
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    stop: Stop,
    *,
    detected_by: str,
    moment: str,
) -> JsonObject:
    """Record ``stop`` and the final report on the batch once: after it, every step needs a
    human. Only the in-memory batch changes; the caller writes it."""
    from harness.orchestration.workflow import auto_report

    stop_record = approvals.sealed(
        {
            "category": stop.category,
            "reason": stop.reason,
            "detected_at": moment,
            "detected_by": detected_by,
            "evidence": stop.evidence,
        }
    )
    if "auto_stop" not in batch:
        batch["auto_stop"] = stop_record
    from harness.orchestration.workflow import recovery_events

    recovery_events.pause(root, batch, stop_record, moment)
    auto_report.record(repo, root, config, batch, moment)
    return cast(JsonObject, batch["auto_stop"])


def persist_stop(
    ledger: LifecycleLedger,
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    stop: Stop,
    *,
    detected_by: str,
) -> JsonObject:
    """Record ``stop`` with the final report and write the batch; the caller holds the lock."""
    record_stop(
        repo, root, config, batch, stop, detected_by=detected_by, moment=utils._now()
    )
    _safe_id(batch["batch_id"], "batch")
    from harness.orchestration.ledger.recovery_chain import event_audit

    _replace_record(
        ledger,
        BatchRecord.from_dict(batch),
        decision=event_audit(batch["recovery_events"][-1]),
    )
    return batch


def pending_stop(
    repo: Path, root: Path, config: JsonObject, batch: JsonObject
) -> Stop | None:
    """The stop the decision table shows for the pending report without session inputs."""
    pending = [
        item
        for item in batch.get("dispatches", [])
        if item.get("state") == "reported" and "decision" not in item
    ]
    if len(pending) != 1:
        return None
    report = _pending_report(root, batch, pending[0])
    dispatch = _load_dispatch(root, pending[0]["dispatch_id"])
    try:
        decisions._revalidate_pending(repo, root, config, batch, dispatch, report)
    except CoordinatorError as exc:
        return validation_stop(repo, batch, exc)
    # The decision appends the report's scope extension inside the writer's ceiling before its
    # gates (issue #1345): judge the report on that scope, not on the scope without it.
    requested = scope_extension.requested_paths(batch, report)
    if requested:
        try:
            scope_extension.check_ceiling(repo, config, batch, requested)
        except CoordinatorError as exc:
            return validation_stop(repo, batch, exc)
        batch = scope_extension.policy_preview(
            batch,
            requested,
            str(report["scope_extension"]["reason"]),
            pending[0]["dispatch_id"],
        )
    try:
        return resolve(repo, root, config, batch, dispatch, report, Inputs()).stop
    except CoordinatorError:
        # A refusal the session can fix (a bug ticket, a resolver for a human) is no stop.
        return None


def run_review_gate_if_ready(
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    *,
    moment: str | None = None,
) -> JsonObject | None:
    """Deterministically evaluate and advance a flow batch positioned at `review-gate`.

    Never passes `override_warning`. If the gate outcome is `blocked`, records the `flow.blocked`
    auto-stop so the automatic path pauses for human resolution.
    """
    from harness.orchestration.workflow import flow_execution, three_axis_review

    if not flow_execution.has_flow(batch):
        return None
    state = batch.get("flow_state")
    stage = flow_execution.current_stage(batch)
    if (
        not isinstance(state, dict)
        or state.get("status") != "running"
        or not isinstance(stage, dict)
        or stage.get("kind") != "gate"
        or stage.get("gate") != "review-gate"
    ):
        return None
    timestamp = moment or utils._now()
    result = three_axis_review.apply_review_gate_decision(
        repo,
        root,
        batch,
        approved_by=approvals.AUTO_APPROVER,
        approved_at=timestamp,
        override_warning=False,
        note="automatic deterministic review-gate evaluation",
        identity_kind="policy",
    )
    if result["outcome"] == "blocked":
        record_stop(
            repo,
            root,
            config,
            batch,
            Stop(
                "no-automatic-route",
                "flow.blocked",
                {
                    "halt_reason": result.get("halt_reason") or "blocked_awaiting_resolution",
                    "blocking_reasons": list(result.get("blocking_reasons") or []),
                },
            ),
            detected_by="batch auto-decide",
            moment=timestamp,
        )
    return result


def derive_stop(
    repo: Path, root: Path, config: JsonObject, batch: JsonObject
) -> Stop | None:
    """The first stop of the closed list a validated batch shows now: its ledger facts, then
    the decision table on its pending report."""
    from harness.orchestration.workflow import flow_execution

    flow_stop = flow_execution.auto_stop_for_flow(batch)
    if flow_stop is not None:
        return Stop(*flow_stop)
    stops = fact_stops(repo, root, config, batch, utils._now())
    return stops[0] if stops else pending_stop(repo, root, config, batch)


def _note(choice: Choice, inputs: Inputs) -> str:
    note = f"policy:auto {choice.decision}: {choice.basis}"
    return f"{note}; {inputs.note}" if inputs.note else note


def resolve(
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    inputs: Inputs,
) -> Resolution:
    """The auto decision on the pending report, computed under the ``decide_batch`` lock."""
    if not approvals.auto_configured(config, batch):
        raise CoordinatorError(
            "batch auto-decide applies only to a batch planned under approval_policy auto in a "
            "project that still chooses it",
            remedy="decide the report with batch decide and --approved-by",
        )
    if not approvals.auto_resumed(batch):
        raise CoordinatorError(
            "the automatic path of this batch stopped, so a human decides every later step "
            "until a human recovery hands it back with --resume-auto",
            remedy="show batch auto-report to a human; the human decides with batch decide and "
            "--approved-by, or recovers the stop with batch resume-stop --resume-auto",
        )
    if dispatch.get("role") == resolver_state.RESOLVER_ROLE:
        raise CoordinatorError(
            "a conflict-resolver report is outside the automatic path",
            remedy="a human decides it with batch decide and --approved-by",
        )
    stops = fact_stops(repo, root, config, batch, utils._now())
    if stops:
        return Resolution(stop=stops[0])
    stage = decisions._reporting_stage(dispatch, report)
    environment = environment_stop(stage, report, repo)
    if environment is not None:
        return Resolution(stop=environment)
    scope = (
        report_scope_warnings(report, dispatch)
        if report.get("role") != "architect"
        else []
    )
    auto_retry_min_severity = _auto_retry_min_severity(config, batch)
    earlier = earlier_reports(root, batch, dispatch)
    held = report_stop(
        stage,
        report,
        dispatch,
        earlier,
        scope_warnings=scope,
        block_bypass=inputs.block_bypass,
        auto_retry_min_severity=auto_retry_min_severity,
    )
    if held is not None:
        return Resolution(stop=held)
    late = late_review_stop(
        stage,
        report,
        dispatch,
        _delta_changed_lines(repo, dispatch) if stage == "code-review" else None,
        scope_warnings=scope,
        block_bypass=inputs.block_bypass,
        auto_retry_min_severity=auto_retry_min_severity,
    )
    if late is not None:
        return Resolution(stop=late)
    try:
        current: str | None = _latest_developer_candidate(repo, root, batch)
    except CoordinatorError:
        current = None
    from harness.orchestration.workflow import flow_execution, three_axis_review

    in_review_gate_chain = (
        flow_execution.has_flow(batch)
        and three_axis_review.axis_advances_to_review_chain(batch)
    )
    choice = category(
        stage,
        report,
        dispatch,
        scope_warnings=scope,
        block_bypass=inputs.block_bypass,
        candidate_moved=stage in {"code-review", *RUNNER_OWNED_ROLES}
        and dispatch.get("candidate_commit") != current,
        pressure_recorded=any(
            item.get("dispatch_id") == dispatch["dispatch_id"]
            and item.get("level") == "critical"
            for item in batch.get("context_pressure", [])
        ),
        auto_retry_min_severity=auto_retry_min_severity,
        in_review_gate_chain=in_review_gate_chain,
    )
    confirmation: JsonObject | None = None
    if stage == red_test.ROLE and choice.decision == "accept":
        verdict = confirm_cause(repo, batch, dispatch, report, inputs)
        if isinstance(verdict, Stop):
            return Resolution(stop=verdict)
        if isinstance(verdict, Choice):
            choice = verdict
        else:
            confirmation = verdict
    fields: JsonObject = {
        "decision": choice.decision,
        "note": _note(choice, inputs),
        "reason": None,
        "reason_category": choice.reason_category,
        "retry_role": None,
        "narrowed": choice.narrowed,
        "carry_incomplete": choice.carry_incomplete,
        "findings_file": inputs.findings_file,
        "commit_plan_file": inputs.commit_plan_file,
    }
    if confirmation is not None:
        fields["_cause_confirmation"] = confirmation
    if choice.decision == "accept":
        if report.get("role") in PLANNING_ROLES:
            # A plan file that cannot be read is a session input error: the command refuses and
            # records nothing. The plan in the file or in the report goes through the gate.
            document = (
                decisions._commit_plan_document(repo, inputs.commit_plan_file)
                if inputs.commit_plan_file is not None
                else None
            )
            try:
                plan = decisions.accepted_commit_plan(batch, report, document)
            except CoordinatorError as exc:
                return Resolution(
                    stop=Stop(
                        "integrity-failure",
                        "deterministic-gate-failed",
                        {"gate": "commit-plan", "refused": exc.message},
                    )
                )
            outside = plan_rules.paths_outside_scope(
                plan or [], effective_allowed_paths(batch)
            )
            if outside:
                return Resolution(
                    stop=Stop(
                        "integrity-failure",
                        "deterministic-gate-failed",
                        {"gate": "commit-plan", "paths_outside_scope": outside},
                    )
                )
        return Resolution(fields=fields, choice=choice)
    from harness.orchestration.workflow import flow_execution

    if flow_execution.has_flow(batch):
        retry_verdict = flow_execution.assess_retry_safety(
            repo,
            root,
            batch,
            dispatch,
            status=_load_dispatch_status(root, dispatch["dispatch_id"]),
            report=report,
            config=config,
            reason_category=choice.reason_category,
        )
        if not retry_verdict.safe:
            return Resolution(stop=flow_retry_stop(retry_verdict, dispatch, report, inputs))
        return Resolution(fields=fields, choice=choice)
    refusal: CoordinatorError | None = None
    routing: JsonObject | None = None
    try:
        routing = decisions._decide_retry_route(
            repo,
            root,
            batch,
            dispatch,
            report,
            argparse.Namespace(
                reason_category=choice.reason_category,
                narrowed=choice.narrowed,
                retry_role=None,
                approved_by=approvals.AUTO_APPROVER,
            ),
        )
    except CoordinatorError as exc:
        refusal = exc
    stop = finish(
        routing,
        refusal,
        budget_exhausted=decisions._developer_retry_budget_exhausted(config, batch),
        bug_ticket=inputs.bug_ticket,
    )
    if stop is None and routing is not None:
        stop = narrowed_repeat_stop(
            stage, routing, report, dispatch, earlier
        ) or review_repeat_stop(stage, routing, report, dispatch, earlier)
    if stop is not None:
        return Resolution(stop=stop)
    return Resolution(fields={**fields, "_auto_routing": routing}, choice=choice)


RCA_DONE_LABEL = "rca::done"
TICKET_RCA_FIELDS = frozenset({"ticket", "labels", "root_cause"})


def normalize_cause(text: str) -> str:
    """The comparable form of a root cause: collapsed whitespace, stripped, case-folded."""
    return " ".join(text.split()).casefold()


def _ticket_rca(path: str | None) -> tuple[JsonObject, str] | None:
    """The ticket RCA file the session wrote and its sha256, or ``None`` when there is none."""
    if path is None:
        return None
    try:
        raw = Path(path).read_bytes()
        document = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CoordinatorError(
            f"--ticket-rca-file {path} is not a readable JSON file: {exc}",
            remedy='write {"ticket", "labels", "root_cause"} from the bug ticket and run '
            "batch auto-decide again",
        ) from exc
    if (
        not isinstance(document, dict)
        or set(document) != TICKET_RCA_FIELDS
        or not isinstance(document["ticket"], str)
        or not isinstance(document["labels"], list)
        or not all(isinstance(label, str) for label in document["labels"])
        or not isinstance(document["root_cause"], str)
    ):
        raise CoordinatorError(
            f'--ticket-rca-file {path} must be {{"ticket": str, "labels": [str], '
            '"root_cause": str}',
            remedy="write the ticket, its labels and its verbatim Root cause section",
        )
    return document, hashlib.sha256(raw).hexdigest()


def confirm_cause(
    repo: Path,
    batch: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    inputs: Inputs,
) -> JsonObject | Choice | Stop:
    """The confirm-cause decision of a clean diagnostician report under ``auto`` (ADR 0052, R5).

    The policy confirms the cause (the returned ``cause_confirmation`` fields) only outside a
    hotfix, with a ``red`` record of the red test, and when the ticket has ``rca::done`` and its
    root cause equals the reported one. A ``green`` or ``not-runnable`` record retries the
    diagnosis; every other case stops for a human."""
    del repo

    def stop(reason: str, **evidence: object) -> Stop:
        return Stop(
            "no-automatic-route",
            "cause-confirmation-required",
            {"reason": reason, **evidence},
        )

    entry = next(
        item
        for item in batch.get("dispatches", [])
        if item.get("dispatch_id") == dispatch["dispatch_id"]
    )
    record = red_test.check_for(batch, entry.get("report_sha256"))
    if record is not None and record.get("result") in {"green", "not-runnable"}:
        return Choice(
            "retry",
            RetryReason.REQUIREMENTS.value,
            False,
            False,
            f"the red_test of the diagnostician report is {record['result']} on the base",
        )
    target = str((batch.get("bugfix") or {}).get("target", ""))
    if target.startswith(BUGFIX_HOTFIX_TARGET_PREFIX):
        return stop("hotfix", target=target)
    if record is None or record.get("result") != "red":
        return stop("red-test-unchecked", red_test=record)
    found = _ticket_rca(inputs.ticket_rca_file)
    if found is None:
        # The session can fix this one: it reads the ticket and runs the command again.
        raise CoordinatorError(
            "confirming the cause of a diagnostician report under approval_policy auto needs "
            "the ticket RCA",
            remedy='write {"ticket", "labels", "root_cause"} from `gh issue view` of the '
            "bug ticket to a file and run batch auto-decide again with --ticket-rca-file",
        )
    rca, digest = found
    if rca["ticket"] != batch.get("ticket") or RCA_DONE_LABEL not in rca["labels"]:
        return stop(
            "rca-missing",
            ticket=batch.get("ticket"),
            rca_ticket=rca["ticket"],
            labels=rca["labels"],
        )
    cause = report["root_cause"]
    if cause.get("source") != "ticket-rca" or normalize_cause(
        str(cause.get("statement", ""))
    ) != normalize_cause(rca["root_cause"]):
        return stop(
            "rca-mismatch", source=cause.get("source"), ticket_rca_sha256=digest
        )
    return {"rca_match": True, "ticket_rca_sha256": digest}


def accepted_risks(
    batch: JsonObject, dispatch: JsonObject, report: JsonObject
) -> list[JsonObject]:
    """The risks an accept takes on: the report's own, its triggers, the candidate's matched
    triggers and the review axes' risks (no I/O)."""
    risks: list[JsonObject] = []
    if not evidence_is_none(report.get("risks")):
        risks.append({"source": "report", "risks": report["risks"]})
    if report.get("risk_triggers"):
        risks.append({"source": "risk_triggers", "triggers": report["risk_triggers"]})
    candidate = dispatch.get("candidate_commit")
    matched = sorted(
        {
            trigger
            for item in batch.get("risk_assessments", [])
            if isinstance(candidate, str) and item.get("candidate_commit") == candidate
            for trigger in item.get("matched_triggers") or []
        }
    )
    if matched:
        risks.append({"source": "risk-assessment", "triggers": matched})
    review = report.get("review")
    for axis in ("standards", "spec"):
        evidence = review.get(axis) if isinstance(review, dict) else None
        if isinstance(evidence, dict) and not evidence_is_none(evidence.get("risks")):
            risks.append({"source": f"review-{axis}", "risks": evidence["risks"]})
    return risks


def record_decision(
    batch: JsonObject,
    entry: JsonObject,
    dispatch: JsonObject,
    report: JsonObject,
    decision: JsonObject,
    choice: Choice | None,
    inputs: Inputs | None,
) -> JsonObject:
    """Record a ``policy:auto`` decision with its route, reason and evidence."""
    routing = decision.get("routing")
    route = routing if isinstance(routing, dict) else None
    item_ids = (
        (route.get("carried_item_ids") or route.get("retry_item_ids"))
        if route
        else None
    )
    return approvals.record_auto(
        batch,
        kind="decision",
        dispatch_id=entry["dispatch_id"],
        rationale=decision["note"],
        evidence={
            "decision": decision["decision"],
            "report_sha256": entry["report_sha256"],
            "route_preview": route,
            "reason_category": route.get("reason_category") if route else None,
            "basis": choice.basis if choice is not None else CLEAN_BASIS,
            "accepted_risks": accepted_risks(batch, dispatch, report)
            if decision["decision"] == "accept"
            else [],
            "commit_plan_sha256": decision.get("commit_plan_sha256"),
            "bug_ticket": inputs.bug_ticket if inputs is not None else None,
            "carried_item_ids": list(item_ids or []),
        },
        moment=decision["approved_at"],
    )


def auto_decide(args: argparse.Namespace) -> JsonObject:
    """``batch auto-decide``: the policy decision on the batch's pending report, or the stop of
    the closed list it shows."""
    inputs = inputs_from(args)
    repo = _repo(args)
    before = len(
        _load_batch(_state_root(args, repo), args.batch).get("auto_decisions", [])
    )
    batch = decisions.decide_batch(
        argparse.Namespace(
            **{
                **vars(args),
                "decision": None,
                "approved_by": None,
                "approved_at": None,
                "note": None,
                "reason": None,
                "reason_category": None,
                "retry_role": None,
                "narrowed": False,
                "carry_incomplete": False,
                "findings_file": None,
                "commit_plan_file": None,
                "_policy_auto": inputs,
            }
        )
    )
    record = next(
        (
            item
            for item in batch.get("auto_decisions", [])[before:]
            if item["kind"] == "decision"
        ),
        None,
    )
    route = record["evidence"]["route_preview"] if record is not None else None
    stop = approvals.current_stop(batch)
    return {
        "batch_id": batch["batch_id"],
        "outcome": "stopped" if stop is not None else "decided",
        "dispatch_id": record["dispatch_id"] if record is not None else None,
        "decision": record["evidence"]["decision"] if record is not None else None,
        "route": route.get("route") if isinstance(route, dict) else None,
        "auto_decision": record,
        "stop": stop,
        "batch_state": batch["state"],
        "next_action": "show the final auto report (batch auto-report) to a human; every "
        "later step of this batch needs --approved-by until the human recovers the stop with "
        "batch resume-stop --resume-auto"
        if stop is not None
        else batch.get("next_action"),
    }


@dataclass(frozen=True)
class AutopilotProfileRules:
    """Risk-acceptance and ticket-failure rules for an ``auto_pilot`` deployment profile."""

    profile: str
    allowed_failure_actions: frozenset[str]
    blocked_risk_triggers: frozenset[str]


_AUTOPILOT_PROFILES: dict[str, AutopilotProfileRules] = {
    "dev": AutopilotProfileRules(
        profile="dev",
        allowed_failure_actions=frozenset({"stop", "defer", "skip"}),
        blocked_risk_triggers=frozenset(),
    ),
    "stage": AutopilotProfileRules(
        profile="stage",
        allowed_failure_actions=frozenset({"stop", "defer"}),
        blocked_risk_triggers=frozenset({"authorization-security"}),
    ),
    "prod": AutopilotProfileRules(
        profile="prod",
        allowed_failure_actions=frozenset({"stop", "defer"}),
        blocked_risk_triggers=frozenset(
            {
                "authorization-security",
                "data-migration",
                "schema-change",
                "transactions",
            }
        ),
    ),
}


def profile_rules(profile: str) -> AutopilotProfileRules:
    """Return the validated rule set for ``dev``, ``stage``, or ``prod``."""
    rules = _AUTOPILOT_PROFILES.get(profile)
    if rules is None:
        raise CoordinatorError(
            f"unknown auto_pilot profile {profile!r}",
            remedy="configure autopilot_policy.profile as dev, stage, or prod",
        )
    return rules


@dataclass(frozen=True)
class EpicReconcileResult:
    """Outcome of reconciling an epic's PR snapshot against ``veto_breaker_threshold``."""

    outcome: str
    veto_count: int
    in_flight_prs: tuple[int, ...]
    reason: str | None = None
    breaker: str | None = None


def reconcile_epic(
    prs: list[JsonObject],
    *,
    veto_count: int,
    threshold: int,
) -> EpicReconcileResult:
    """Evaluate PR states for ``epic_reconcile``.

    In-flight PRs return ``soft_defer`` and never consume ``veto_breaker``. Hard vetoes
    increment ``veto_count``; reaching ``threshold`` trips ``veto_breaker``.
    """
    in_flight: list[int] = []
    hard_veto_reason: str | None = None
    for pr in prs:
        status = pr.get("status")
        if status == "in_flight":
            in_flight.append(int(pr["pr_number"]))
        elif status == "hard_veto" and hard_veto_reason is None:
            hard_veto_reason = str(pr.get("reason") or "hard veto")
    if hard_veto_reason is not None:
        next_count = veto_count + 1
        if next_count >= threshold:
            return EpicReconcileResult(
                outcome="breaker_tripped",
                veto_count=next_count,
                in_flight_prs=tuple(in_flight),
                reason=hard_veto_reason,
                breaker="veto_breaker",
            )
        return EpicReconcileResult(
            outcome="hard_veto",
            veto_count=next_count,
            in_flight_prs=tuple(in_flight),
            reason=hard_veto_reason,
        )
    if in_flight:
        return EpicReconcileResult(
            outcome="soft_defer",
            veto_count=veto_count,
            in_flight_prs=tuple(in_flight),
        )
    return EpicReconcileResult(
        outcome="clear",
        veto_count=veto_count,
        in_flight_prs=(),
    )


@dataclass(frozen=True)
class PlatformFailureObservation:
    """Single failure observation fed into the cross-batch ``platform_breaker``."""

    batch_id: str
    ticket_id: str
    reason: str
    is_infrastructure: bool
    timestamp_secs: float


@dataclass(frozen=True)
class PlatformBreakerResult:
    """Evaluation result of the sliding-window cross-batch ``platform_breaker``."""

    tripped: bool
    count: int
    threshold: int
    window_seconds: int
    batches: tuple[str, ...]
    reason: str | None = None
    breaker: str | None = None


def evaluate_platform_breaker(
    observations: list[PlatformFailureObservation],
    *,
    enabled: bool,
    failure_threshold: int,
    window_seconds: int,
    now_secs: float | None = None,
) -> PlatformBreakerResult:
    """Correlate infrastructure failures across distinct batches inside ``window_seconds``."""
    if not enabled:
        return PlatformBreakerResult(
            tripped=False,
            count=0,
            threshold=failure_threshold,
            window_seconds=window_seconds,
            batches=(),
        )
    infra = [obs for obs in observations if obs.is_infrastructure]
    if not infra:
        return PlatformBreakerResult(
            tripped=False,
            count=0,
            threshold=failure_threshold,
            window_seconds=window_seconds,
            batches=(),
        )
    anchor = max(obs.timestamp_secs for obs in infra) if now_secs is None else now_secs
    window_start = anchor - window_seconds
    in_window = [obs for obs in infra if window_start <= obs.timestamp_secs <= anchor]
    batches = tuple(sorted({obs.batch_id for obs in in_window}))
    tripped = len(batches) >= failure_threshold
    return PlatformBreakerResult(
        tripped=tripped,
        count=len(batches),
        threshold=failure_threshold,
        window_seconds=window_seconds,
        batches=batches,
        reason=in_window[-1].reason if tripped and in_window else None,
        breaker="platform_breaker" if tripped else None,
    )


def evaluate_fix_forward_gate(
    *,
    author: str,
    author_association: str,
    trusted_actors: list[str],
    steps_taken: int,
    max_fix_chain_steps: int,
) -> JsonObject:
    """Validate both trusted fix-forward provenance and ``max_fix_chain_steps``."""
    from harness.orchestration.workflow import fix_forward

    trusted = fix_forward.verify_trusted_fix_source(
        author=author,
        author_association=author_association,
        trusted_actors=trusted_actors,
    )
    if not trusted:
        return {
            "allowed": False,
            "reason": "untrusted_fix_source",
            "steps_taken": steps_taken,
            "max_fix_chain_steps": max_fix_chain_steps,
        }
    return fix_forward.check_fix_chain_limit(
        steps_taken=steps_taken,
        max_fix_chain_steps=max_fix_chain_steps,
    )
