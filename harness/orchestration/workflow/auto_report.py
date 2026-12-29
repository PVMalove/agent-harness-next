"""The final report of an ``approval_policy: auto`` batch, for the human before any PR (#643).

``build`` is a pure function of the batch and the facts read for it: every ``policy:auto``
decision with its route, reason and evidence, the accepted risks and findings, the retries and
spent budget, the definition-of-done coverage per commit plan, the review and QA results, and the
stop reason when there is one. The report is recorded once as ``batch.auto_report`` -- at the
accepted publish or at a stop -- and ``batch auto-report`` renders it. Opening a pull request
always needs an explicit human confirmation; auto-merge is forbidden.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable
from functools import partial
from pathlib import Path

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration import operational_guards
from harness.orchestration.core import config as core_config
from harness.orchestration.core.config import (
    _attention_policy,
    _continuation_policy,
    _retry_policy,
)
from harness.orchestration.core.constants import (
    ACCEPTED_DECISIONS,
    AUTO_REPORT_FIELDS,
    CONTINUATION_DECISIONS,
    OPERATIONAL_REASON_CATEGORIES,
    RATE_LIMIT_RESUME_DECISIONS,
    REVIEW_AXIS_ROLES,
)
from harness.orchestration.core.git_utils import _candidate_commit
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _repo
from harness.orchestration.ledger.ledger_ops import (
    read_state,
    _load_batch,
    _load_dispatch,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import LifecycleLedger
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow import carried_items
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow import decisions
from harness.orchestration.workflow.history import (
    _latest_developer_candidate,
    _pending_report,
    _validate_batch_integrity,
)

SCHEMA_VERSION = 1
PR_RULE = (
    "open a pull request only after an explicit human confirmation (/to-pull-requests); "
    "auto-merge is forbidden"
)

# One reported dispatch: its batch entry, its brief and its report (None while unreported).
Row = tuple[JsonObject, JsonObject, JsonObject | None]


def _decided(entry: JsonObject) -> str | None:
    decision = entry.get("decision")
    return decision.get("decision") if isinstance(decision, dict) else None


def _accepted_risks(batch: JsonObject) -> list[JsonObject]:
    return [
        {"dispatch_id": record["dispatch_id"], **risk}
        for record in batch.get("auto_decisions", [])
        if record["kind"] == "decision"
        for risk in record["evidence"]["accepted_risks"]
    ]


def _findings(
    batch: JsonObject, rows: list[Row], settled: set[str]
) -> list[JsonObject]:
    """Every item a brief of the batch carried, then every coordinator finding no brief carried
    yet (a stop can come before the review brief), once, with its source and state."""
    carried = [
        (source, item)
        for _, dispatch, _ in rows
        for source, items in (dispatch.get("carried_items") or {}).items()
        for item in items
    ]
    attached = [
        (carried_items.COORDINATOR_FINDING, record)
        for record in batch.get("carried_items", [])
    ]
    seen: dict[str, JsonObject] = {}
    for source, item in [*carried, *attached]:
        seen.setdefault(
            item["item_id"],
            {
                "item_id": item["item_id"],
                "source": source,
                "summary": item.get("summary") or item.get("brief_item"),
                "state": "settled" if item["item_id"] in settled else "open",
            },
        )
    return list(seen.values())


def _retries(batch: JsonObject) -> list[JsonObject]:
    return [
        {
            "dispatch_id": decision["dispatch_id"],
            "route": decision["routing"].get("route"),
            "reason_category": decision["routing"].get("reason_category"),
            "previous_role": decision["routing"].get("previous_role"),
            "next_role": decision["routing"].get("next_role"),
            "approved_by": decision.get("approved_by"),
        }
        for decision in batch.get("coordinator_decisions", [])
        if decision.get("decision") == "retry"
        and isinstance(decision.get("routing"), dict)
    ]


def _highest(keys: Iterable[object]) -> int:
    """The largest number of times one key occurs; 0 for none."""
    return max(Counter(keys).values(), default=0)


def _budget(config: JsonObject, batch: JsonObject) -> JsonObject:
    """The spent budgets; a per-dispatch or per-candidate budget reports its fullest dispatch or
    candidate, so ``spent`` compares with its ``max``."""
    recorded = batch.get("coordinator_decisions", [])
    continuations = [
        item for item in recorded if item.get("decision") in CONTINUATION_DECISIONS
    ]
    continuation = _continuation_policy(config)
    return {
        "developer_retries": {
            "spent": decisions._developer_retry_count(batch),
            "max": _retry_policy(config)["max_developer_retries"],
        },
        "continuations": {
            "spent": _highest(item.get("dispatch_id") for item in continuations),
            "max_per_dispatch": continuation["max_continuations"],
        },
        "rate_limit_resumes": {
            "spent": _highest(
                item.get("dispatch_id")
                for item in continuations
                if item["decision"] in RATE_LIMIT_RESUME_DECISIONS
            ),
            "max_per_dispatch": continuation["max_rate_limit_resumes"],
        },
        "infrastructure_retries": {
            # Attention counts operational retries per candidate commit (attention.py).
            "spent": _highest(
                item["routing"]["candidate_commit"]
                for item in recorded
                if isinstance(item.get("routing"), dict)
                and item["routing"].get("reason_category")
                in OPERATIONAL_REASON_CATEGORIES
                and isinstance(item["routing"].get("candidate_commit"), str)
            ),
            "max_per_candidate": _attention_policy(config)[
                "max_infrastructure_retries"
            ],
        },
        "tooling_streak": {
            "spent": operational_guards.tooling_retry_streak(recorded),
            "max": operational_guards.MAX_CONSECUTIVE_TOOLING_RETRIES,
        },
    }


def _plan(batch: JsonObject) -> tuple[JsonObject, list[JsonObject]]:
    pinned = batch.get("commit_plan")
    if isinstance(pinned, list) and pinned:
        return {
            "source": "pinned",
            "sha256": plan_rules.accepted_plan_sha256(batch),
            "entries": [entry["id"] for entry in pinned],
        }, pinned
    plan = plan_rules.default_plan(
        batch["definition_of_done"], list(batch.get("allowed_paths") or [])
    )
    return {
        "source": "default",
        "sha256": None,
        "entries": [entry["id"] for entry in plan],
    }, plan


def _dod_coverage(
    batch: JsonObject,
    plan: list[JsonObject],
    coverage: dict[int, list[str]],
    verified: set[int],
) -> list[JsonObject]:
    return [
        {
            "dod_item": position,
            "text": text,
            "plan_entries": [
                entry["id"] for entry in plan if position in entry.get("covers", [])
            ],
            "commits": coverage.get(position, []),
            "covered": bool(coverage.get(position)) or position in verified,
        }
        for position, text in enumerate(batch["definition_of_done"], start=1)
    ]


def _qa_verified(rows: list[Row]) -> set[int]:
    """The definition-of-done items the developer left to QA whose command an accepted QA passed."""
    left: dict[int, str] = {}
    passed: set[str] = set()
    for entry, _, report in rows:
        if report is None or _decided(entry) not in ACCEPTED_DECISIONS:
            continue
        for record in report.get("dod_coverage") or []:
            if "qa_command" in record:
                left[record["dod_item"]] = record["qa_command"]
            else:
                left.pop(record["dod_item"], None)
        if entry.get("role") == "qa":
            passed.update(
                check["command"]
                for check in report["checks_run"]
                if check["result"] == "pass"
            )
    return {item for item, command in left.items() if command in passed}


def _reviews(rows: list[Row]) -> list[JsonObject]:
    results = []
    for entry, dispatch, report in rows:
        if report is None:
            continue
        review = report.get("review")
        if entry.get("role") == "code-review" and isinstance(review, dict):
            axes = {
                axis: review[axis]
                for axis in ("standards", "spec")
                if isinstance(review.get(axis), dict)
            }
            results.append(
                {
                    "dispatch_id": entry["dispatch_id"],
                    "candidate_commit": dispatch.get("candidate_commit"),
                    "decision": _decided(entry),
                    "severity": {
                        axis: value.get("severity") for axis, value in axes.items()
                    },
                    "findings": sum(
                        len(value.get("findings") or []) for value in axes.values()
                    ),
                }
            )
            continue
        review_axis = report.get("review_axis")
        if entry.get("role") in REVIEW_AXIS_ROLES and isinstance(review_axis, dict):
            axis_name = str(review_axis.get("axis") or "")
            results.append(
                {
                    "dispatch_id": entry["dispatch_id"],
                    "candidate_commit": dispatch.get("candidate_commit"),
                    "decision": _decided(entry),
                    "axis": axis_name,
                    "severity": {axis_name: review_axis.get("severity")},
                    "findings": len(review_axis.get("findings") or []),
                }
            )
    return results


def _qa(rows: list[Row]) -> list[JsonObject]:
    return [
        {
            "dispatch_id": entry["dispatch_id"],
            "candidate_commit": dispatch.get("candidate_commit"),
            "decision": _decided(entry),
            "outcome": report.get("outcome"),
            "checks": [
                {"command": check.get("command"), "result": check.get("result")}
                for check in report.get("checks_run", [])
                if isinstance(check, dict)
            ],
            "qa_stages": report.get("qa_stages"),
        }
        for entry, dispatch, report in rows
        if entry.get("role") == "qa" and report is not None
    ]


def _unenforced_restrictions(rows: list[Row]) -> list[JsonObject]:
    items: list[JsonObject] = []
    for entry, dispatch, _ in rows:
        raw = entry.get("unenforced_restrictions") or dispatch.get("unenforced_restrictions")
        if not isinstance(raw, list):
            continue
        for item in raw:
            if isinstance(item, dict):
                items.append({"dispatch_id": entry["dispatch_id"], **item})
    return items


def build(
    batch: JsonObject,
    rows: list[Row],
    config: JsonObject,
    *,
    stop: JsonObject | None,
    candidate: str | None,
    settled: set[str],
    coverage: dict[int, list[str]],
    recorded_at: str | None,
) -> JsonObject:
    """The final auto report of ``batch`` (no I/O); ``recorded_at`` is None for a live view."""
    plan_summary, plan = _plan(batch)
    if stop is not None:
        outcome = "stopped"
        action = (
            f"resolve the stop ({stop['category']}: {stop['reason']}); every later step of "
            "this batch needs --approved-by until a human recovers it with batch resume-stop "
            f"--resume-auto; {PR_RULE}"
        )
    elif batch.get("state") == "completed":
        outcome = "completed"
        action = f"review this report; {PR_RULE}"
    elif approvals.auto_active(config, batch):
        outcome = "in-progress"
        action = f"continue the automatic path with batch auto-decide; {PR_RULE}"
    elif approvals.auto_configured(config, batch):
        # A human recovered the stop without handing the batch back (ADR 0047).
        outcome = "in-progress"
        action = (
            "a human recovered the stop without --resume-auto, so every later step of this "
            "batch needs --approved-by until a human recovery hands it back with "
            f"--resume-auto; {PR_RULE}"
        )
    else:
        # The project left `auto`: batch auto-decide refuses this batch.
        outcome = "in-progress"
        action = (
            "the project no longer chooses approval_policy auto, so every later step of this "
            f"batch needs --approved-by; {PR_RULE}"
        )
    report: JsonObject = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch["batch_id"],
        "ticket": batch.get("ticket"),
        "branch": batch.get("branch"),
        "outcome": outcome,
        "stop": stop,
        "candidate_commit": candidate,
        "decisions": list(batch.get("auto_decisions", [])),
        "accepted_risks": _accepted_risks(batch),
        "findings": _findings(batch, rows, settled),
        "retries": _retries(batch),
        "budget": _budget(config, batch),
        "commit_plan": plan_summary,
        "dod_coverage": _dod_coverage(batch, plan, coverage, _qa_verified(rows)),
        "review": _reviews(rows),
        "qa": _qa(rows),
        "unenforced_restrictions": _unenforced_restrictions(rows),
        "next_human_action": action,
        "recorded_at": recorded_at,
    }
    if set(report) | {"record_sha256"} != AUTO_REPORT_FIELDS:
        raise CoordinatorError(
            "the final auto report does not carry exactly the AUTO_REPORT_FIELDS",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    return report


def _rows(root: Path, batch: JsonObject) -> list[Row]:
    return [
        (
            entry,
            _load_dispatch(root, entry["dispatch_id"]),
            _pending_report(root, batch, entry) if entry.get("report") else None,
        )
        for entry in batch.get("dispatches", [])
    ]


def _coverage(repo: Path, rows: list[Row]) -> dict[int, list[str]]:
    """Covering commits per definition-of-done item, from accepted developer work reports."""
    covered: dict[int, list[str]] = {}
    for entry, dispatch, report in rows:
        if (
            entry.get("role") != "developer"
            or dispatch.get("purpose") != "work"
            or report is None
            or _decided(entry) not in ACCEPTED_DECISIONS
        ):
            continue
        records, _ = plan_rules.coverage(
            report, dispatch, partial(_candidate_commit, repo)
        )
        for record in records or []:
            commits = covered.setdefault(record["dod_item"], [])
            commits.extend(
                sha for sha in record.get("commits", []) if sha not in commits
            )
    return covered


def live(
    repo: Path,
    root: Path,
    config: JsonObject,
    batch: JsonObject,
    recorded_at: str | None,
) -> JsonObject:
    """``build`` on the facts read for ``batch`` from the ledger and Git."""
    rows = _rows(root, batch)
    try:
        candidate: str | None = _latest_developer_candidate(repo, root, batch)
    except CoordinatorError:
        candidate = None
    stop = batch.get("auto_stop")
    if batch.get("recovery_events"):
        stop = (
            batch["recovery_events"][-1]["evidence"].get("stop")
            if batch.get("state") == "paused"
            else None
        )
    return build(
        batch,
        rows,
        config,
        stop=stop,
        candidate=candidate,
        settled=carried_items._settled_item_ids(root, batch),
        coverage=_coverage(repo, rows),
        recorded_at=recorded_at,
    )


def record(
    repo: Path, root: Path, config: JsonObject, batch: JsonObject, moment: str
) -> JsonObject:
    """Record the final report on the batch once; the caller writes the batch."""
    if "auto_report" not in batch:
        batch["auto_report"] = approvals.sealed(live(repo, root, config, batch, moment))
    return dict(batch["auto_report"])


def auto_report(args: argparse.Namespace) -> JsonObject:
    """Render recorded or live evidence and an observed stop without mutating the ledger."""
    from harness.orchestration.workflow import auto_policy

    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    ledger = LifecycleLedger(root)
    if not root.exists():
        _load_batch(root, args.batch)  # refusal must not create a ledger directory
    with read_state(ledger, repo):
        batch = _load_batch(root, args.batch)
        try:
            _validate_batch_integrity(root, batch)
        except CoordinatorError as exc:
            stop = auto_policy.ledger_stop(exc)
            return {
                "batch_id": args.batch,
                "recorded": False,
                "stop": {
                    "category": stop.category,
                    "reason": stop.reason,
                    "evidence": stop.evidence,
                },
                "report": None,
                "next_action": "a human inspects the ledger before any further step; "
                + PR_RULE,
            }
        if (
            "auto_report" not in batch
            and batch.get("approval_policy") not in approvals.AUTO_POLICIES
        ):
            raise CoordinatorError(
                "batch auto-report applies only to a batch planned under approval_policy auto or auto_pilot",
                remedy="render this batch's evidence with batch decision-packet",
            )
        found = (
            auto_policy.derive_stop(repo, root, config, batch)
            if approvals.auto_active(config, batch)
            else None
        )
        observed = (
            {
                "category": found.category,
                "reason": found.reason,
                "evidence": found.evidence,
            }
            if found
            else None
        )
        events = batch.get("recovery_events", [])
        current_pause = (
            events
            and events[-1]["kind"] == "pause"
            and batch["state"] == "paused"
            and events[-1]["evidence"].get("stop")
            == batch.get("auto_report", {}).get("stop")
        )
        if "auto_report" in batch and (not events or current_pause):
            envelope: JsonObject = {
                "batch_id": batch["batch_id"],
                "recorded": True,
                "report": batch["auto_report"],
                "next_action": batch["auto_report"]["next_human_action"],
                "observed_stop": observed,
                "state": batch["state"],
                "abandoned": batch.get("abandoned"),
            }
            if batch.get("approval_policy") == approvals.AUTO_PILOT_POLICY:
                envelope.update(_autopilot_envelope(batch))
            return envelope
        report = live(repo, root, config, batch, None)
    envelope = {
        "batch_id": batch["batch_id"],
        "recorded": False,
        "report": report,
        "next_action": report["next_human_action"],
        "observed_stop": observed,
        "historical_report": batch.get("auto_report"),
        "state": batch["state"],
        "abandoned": batch.get("abandoned"),
    }
    if batch.get("approval_policy") == approvals.AUTO_PILOT_POLICY:
        envelope.update(_autopilot_envelope(batch))
    return envelope


def build_stage_strip(stage_events: Iterable[JsonObject]) -> JsonObject:
    """Summarize stage events; returns ``known: False`` when no stage events exist."""
    buckets: dict[str, dict[str, object]] = {}
    rank = {
        "failed": 4,
        "compensating": 3,
        "compensated": 3,
        "completed": 2,
        "skipped": 2,
        "running": 1,
        "pending": 1,
    }
    for event in stage_events:
        if not isinstance(event, dict):
            continue
        stage = event.get("stage") or event.get("step_name")
        if not isinstance(stage, str) or not stage.strip():
            continue
        status = str(event.get("status") or event.get("state") or "unknown")
        ts = event.get("timestamp") or event.get("updated_at")
        bucket = buckets.get(stage)
        if bucket is None:
            buckets[stage] = {
                "stage": stage,
                "status": status,
                "count": 1,
                "last_timestamp": ts if isinstance(ts, str) else None,
            }
        else:
            if rank.get(status, 0) > rank.get(str(bucket["status"]), 0):
                bucket["status"] = status
            raw_count = bucket["count"]
            bucket["count"] = (raw_count if isinstance(raw_count, int) else 0) + 1
            if isinstance(ts, str) and ts:
                bucket["last_timestamp"] = ts
    if not buckets:
        return {"known": False, "stages": [], "reason": "no_stage_events"}
    return {"known": True, "stages": list(buckets.values())}


def build_autopilot_report(
    batch: JsonObject,
    *,
    saga_id: str | None = None,
    correlation_id: str | None = None,
    stage_events: Iterable[JsonObject] = (),
    audit_events: Iterable[JsonObject] = (),
) -> JsonObject:
    """Build the ``auto_pilot`` observability envelope without altering ``AUTO_REPORT_FIELDS``."""
    resolved_saga_id = saga_id or batch.get("saga_id")
    resolved_corr_id = correlation_id or batch.get("correlation_id")
    strip = build_stage_strip(stage_events)
    autopilot_audit = [
        event
        for event in audit_events
        if isinstance(event, dict)
        and event.get("action") in {"autopilot-stop", "autopilot-breaker", "saga-pivot"}
    ]
    return {
        "batch_id": batch.get("batch_id"),
        "saga_id": resolved_saga_id if isinstance(resolved_saga_id, str) else None,
        "correlation_id": resolved_corr_id
        if isinstance(resolved_corr_id, str)
        else None,
        "stage_strip": strip,
        "autopilot_audit": autopilot_audit,
    }


def _autopilot_envelope(batch: JsonObject) -> JsonObject:
    events = batch.get("stage_events")
    stage_events = events if isinstance(events, list) else []
    audit_records = batch.get("autopilot_audit")
    audit_events = audit_records if isinstance(audit_records, list) else []
    return {
        "saga_id": batch.get("saga_id"),
        "correlation_id": batch.get("correlation_id"),
        "stage_strip": build_stage_strip(stage_events),
        "autopilot_audit": [
            item
            for item in audit_events
            if isinstance(item, dict)
            and item.get("action")
            in {"autopilot-stop", "autopilot-breaker", "saga-pivot"}
        ],
    }
