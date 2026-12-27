"""Append-only scope extension of a batch (issue #1330, ADR 0045).

A role that needs a path outside the batch ``allowed_paths`` names it in its report's
``scope_extension`` instead of the batch being abandoned and superseded. The extension is appended to
the batch's ``scope_extensions`` list under an approval: the approval policy's when the batch runs
under ``approval_policy: auto`` and the paths stay inside the writer's write ceiling, a human's
otherwise. The plan's ``allowed_paths`` never changes; the next dispatch gets the plan scope plus
every extension (``core.scope.effective_allowed_paths``).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from harness.fmea.ids import FmeaId
from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.constants import batch_writer_role
from harness.orchestration.core.scope import effective_allowed_paths, scope_extensions
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _repo,
)
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow.approval import AUTO_POLICY, _approval
from harness.orchestration.workflow.reports import scope_extension_paths


def requested_paths(batch: JsonObject, report: JsonObject) -> list[str]:
    """The paths of ``report``'s ``scope_extension`` that the batch's effective scope lacks."""
    paths = scope_extension_paths(report)
    scope = effective_allowed_paths(batch)
    if not paths or scope is None:
        return []
    return plan_rules.outside_scope(paths, scope)


def check_ceiling(
    repo: Path, config: JsonObject, batch: JsonObject, paths: list[str]
) -> None:
    """Refuse an extension that would take the scope beyond the writer's write ceiling."""
    from harness.orchestration.workflow.batch import _reject_role_ceiling_overflow

    _reject_role_ceiling_overflow(
        repo,
        config,
        [*(effective_allowed_paths(batch) or []), *paths],
        batch_writer_role(batch),
    )


def append(
    ledger: LifecycleLedger,
    batch: JsonObject,
    paths: list[str],
    reason: str,
    approval: JsonObject,
    approver: str,
    dispatch_id: str | None,
) -> JsonObject:
    """Append one extension to ``batch`` and write it; the caller holds the ledger lock."""
    entry = _entry(paths, reason, approval, approver, dispatch_id)
    batch["scope_extensions"] = [*scope_extensions(batch), entry]
    _replace_record(
        ledger,
        BatchRecord.from_dict(batch),
        decision={
            "decision": "scope-extension",
            "approver": {"kind": approver, "name": approval["approved_by"]},
            "approved_at": approval["approved_at"],
            "paths": entry["paths"],
            "reason": reason,
        },
    )
    return batch


def _entry(
    paths: list[str],
    reason: str,
    approval: JsonObject,
    approver: str,
    dispatch_id: str | None,
) -> JsonObject:
    return {
        "paths": list(dict.fromkeys(paths)),
        "reason": reason,
        "approved_by": approval["approved_by"],
        "approved_at": approval["approved_at"],
        "approver": approver,
        "dispatch_id": dispatch_id,
        "extended_at": utils._now(),
    }


def policy_preview(
    batch: JsonObject, paths: list[str], reason: str, dispatch_id: str | None
) -> JsonObject:
    """A copy of ``batch`` with the extension the approval policy would append; nothing is
    written. The closed list of stops judges a pending report on this view (issue #1345)."""
    entry = _entry(paths, reason, policy_approval(), "policy", dispatch_id)
    return {**batch, "scope_extensions": [*scope_extensions(batch), entry]}


def policy_approval() -> JsonObject:
    """The approval the approval policy records for an extension it takes itself."""
    return {"approved_by": f"policy:{AUTO_POLICY}", "approved_at": utils._now()}


def _pending_extension(root: Path, batch: JsonObject) -> tuple[str, JsonObject] | None:
    from harness.orchestration.workflow.history import _pending_report

    for entry in active_dispatches(batch):
        if entry.get("state") == "reported" and "decision" not in entry:
            report = _pending_report(root, batch, entry)
            if report.get("scope_extension") is not None:
                return entry["dispatch_id"], report
    return None


def extend_scope(args: argparse.Namespace) -> JsonObject:
    """``batch extend-scope``: append the paths a pending report's ``scope_extension`` asks for
    (or ``--add-allowed-path``) to the batch scope under a human approval."""
    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    approval = _approval(args)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        if batch.get("state") in {"completed", "abandoned", "failed"}:
            raise CoordinatorError(
                f"batch {args.batch} is {batch['state']}; its scope can no longer be extended",
                remedy="extend the scope of an open batch only",
            )
        pending = _pending_extension(root, batch)
        explicit = list(getattr(args, "add_allowed_path", None) or [])
        reported = scope_extension_paths(pending[1]) if pending is not None else []
        scope = effective_allowed_paths(batch)
        if scope is None:
            raise CoordinatorError(
                f"batch {args.batch} was planned before explicit scopes and has no allowed_paths",
                remedy="plan a new batch with --allowed-path for this work",
            )
        paths = plan_rules.outside_scope(
            list(dict.fromkeys([*reported, *explicit])), scope
        )
        if not paths:
            raise CoordinatorError(
                "nothing to extend: every requested path is already inside the batch scope",
                remedy="name a path outside the batch scope with --add-allowed-path, or decide "
                "the pending report as it is",
            )
        reason = (getattr(args, "reason", None) or "").strip() or (
            str(pending[1]["scope_extension"]["reason"]) if pending is not None else ""
        )
        if not _non_empty(reason):
            raise CoordinatorError(
                "a scope extension requires a recorded reason",
                remedy="pass --reason, or extend from a pending report whose scope_extension "
                "states its reason",
            )
        check_ceiling(repo, config, batch, paths)
        batch = append(
            ledger,
            batch,
            paths,
            reason,
            approval,
            "human",
            pending[0] if pending is not None else None,
        )
    return {
        "batch_id": batch["batch_id"],
        "added_paths": paths,
        "allowed_paths": effective_allowed_paths(batch),
        "scope_extensions": len(scope_extensions(batch)),
        "next_action": batch.get("next_action"),
    }


def pending_error(paths: list[str]) -> CoordinatorError:
    """The refusal of a manual accept while the report's scope extension is not applied."""
    return CoordinatorError(
        "the pending report asks for a scope extension that the batch has not applied: "
        + ", ".join(paths),
        fmea=FmeaId.SCOPE_EXTENSION_PENDING,
    )
