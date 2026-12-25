"""The human approval a coordinator decision carries.

An approval is explicit and current: it names who approved and when, and a project may require it
to be typed on the controlling terminal rather than merely passed on the command line.  Every
lifecycle transition that needs a human goes through here.
"""

from __future__ import annotations

import argparse
import os
from contextlib import ExitStack
from datetime import UTC, datetime

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration.core import config as core_config
from harness.orchestration.core.config import (
    _approval_ttl,
    _human_approval_gate,
    _reject_sensitive,
)
from harness.orchestration.core.constants import (
    APPROVAL_CLOCK_SKEW_SECONDS,
    AUTO_DECISION_KINDS,
    AUTO_EVIDENCE_FIELDS,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _moment,
    _non_empty,
    _repo,
)
from harness.orchestration.core.utils import sealed as sealed

AUTO_POLICY = "auto"
AUTO_PILOT_POLICY = "auto_pilot"
AUTO_POLICIES = frozenset({AUTO_POLICY, AUTO_PILOT_POLICY})
AUTO_APPROVER = f"policy:{AUTO_POLICY}"
# The approver of `batch mark-delete --after-merge`: the merge into the base branch (ADR 0048).
AFTER_MERGE_APPROVER = "policy:after-merge"


def auto_configured(config: JsonObject, batch: JsonObject) -> bool:
    """Whether both the project config and the batch plan chose ``auto`` or ``auto_pilot``.

    A batch planned under another policy keeps it, and a project that left the policy stops
    approving by policy, so both must agree (issue #643, #1596).
    """
    policy = config.get("approval_policy")
    return policy in AUTO_POLICIES and batch.get("approval_policy") == policy


def is_auto_pilot(config: JsonObject, batch: JsonObject) -> bool:
    """Whether both the project config and the batch plan chose ``approval_policy: auto_pilot``."""
    return (
        config.get("approval_policy") == AUTO_PILOT_POLICY
        and batch.get("approval_policy") == AUTO_PILOT_POLICY
    )


# The evidence key of a human recovery event that hands the batch back to ``auto`` (ADR 0047).
RESUME_POLICY = "resume_policy"
RECOVERY_KINDS = frozenset({"resume-stop", "rewind"})


def auto_resumed(batch: JsonObject) -> bool:
    """Whether the batch is on its automatic path now, read from its sealed history.

    A batch that never stopped is. Each ``pause`` event stops it; a human ``resume-stop`` or
    ``rewind`` restarts it only when its evidence carries ``resume_policy: auto``, otherwise the
    batch stays ``manual_all`` until the next human recovery that hands it back (ADR 0047).
    """
    resumed = "auto_stop" not in batch and not batch.get("manual_recovery")
    for event in batch.get("recovery_events", []):
        if not isinstance(event, dict):
            return False
        kind = event.get("kind")
        evidence = event.get("evidence")
        if kind == "pause":
            resumed = False
        elif kind in RECOVERY_KINDS:
            resumed = (
                isinstance(evidence, dict)
                and evidence.get(RESUME_POLICY) == AUTO_POLICY
            )
    return resumed


def current_stop(batch: JsonObject) -> JsonObject | None:
    """The stop that holds the automatic path now: the last pause's, else the recorded one."""
    if auto_resumed(batch):
        return None
    pauses = [
        event
        for event in batch.get("recovery_events", [])
        if event.get("kind") == "pause"
    ]
    if pauses and isinstance(pauses[-1].get("evidence"), dict):
        stop = pauses[-1]["evidence"].get("stop")
        if isinstance(stop, dict):
            return stop
    stop = batch.get("auto_stop")
    return stop if isinstance(stop, dict) else None


def auto_active(config: JsonObject, batch: JsonObject) -> bool:
    """Whether ``auto`` approves this batch's next step: configured and not stopped now.

    A stop pauses the automatic path until a human recovery hands the batch back with
    ``--resume-auto``; without it every later step needs a human (ADR 0047).
    """
    return auto_configured(config, batch) and auto_resumed(batch)


def resume_evidence(args: object, config: JsonObject, batch: JsonObject) -> JsonObject:
    """The ``resume_policy`` evidence of a human recovery, or nothing without ``--resume-auto``."""
    if not getattr(args, "resume_auto", False):
        return {}
    if not auto_configured(config, batch):
        raise CoordinatorError(
            "--resume-auto applies only to a batch planned under approval_policy auto in a "
            "project that still chooses it",
            remedy="omit --resume-auto; every later step of this batch needs --approved-by",
        )
    return {RESUME_POLICY: AUTO_POLICY}


def record_auto(
    batch: JsonObject,
    *,
    kind: str,
    dispatch_id: str | None,
    rationale: str,
    evidence: JsonObject,
    moment: str,
) -> JsonObject:
    """Append one hashed ``policy:auto`` approval to ``batch.auto_decisions`` and return it.

    Only the in-memory batch changes; the caller persists it in the same ledger write as the
    approval it records.
    """
    if kind not in AUTO_DECISION_KINDS or set(evidence) != AUTO_EVIDENCE_FIELDS[kind]:
        raise CoordinatorError(
            f"auto decision {kind!r} has an invalid evidence shape",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    records = batch.setdefault("auto_decisions", [])
    record = sealed(
        {
            "sequence": len(records) + 1,
            "kind": kind,
            "dispatch_id": dispatch_id,
            "approved_by": AUTO_APPROVER,
            "approved_at": moment,
            "rationale": rationale,
            "evidence": evidence,
        }
    )
    _reject_sensitive(record, "auto decision")
    records.append(record)
    return record


def _confirm_on_terminal(
    approved_by: str, transition_digest: str | None = None
) -> None:
    """Take the approval from the controlling terminal instead of from the calling session.

    `--approved-by` and `--approved-at` are only claims: a coordinator session holding a shell can
    type them itself, which is exactly how a gate gets advanced without the human ever seeing the
    decision packet. A line read from the real terminal cannot be produced by a non-interactive
    tool call, so under this gate the approval is the operator's or it does not happen.
    """
    bound = f" (transition {transition_digest[:12]})" if transition_digest else ""
    prompt = f"Type 'approve' to record this decision as {approved_by}{bound}: "
    reader, writer = (
        ("CONIN$", "CONOUT$") if os.name == "nt" else ("/dev/tty", "/dev/tty")
    )
    # The stack closes the input handle as well when the output handle cannot be opened.
    with ExitStack() as handles:
        try:
            stream = handles.enter_context(open(reader, "r", encoding="utf-8"))
            sink = handles.enter_context(open(writer, "w", encoding="utf-8"))
        except OSError as exc:
            raise CoordinatorError(
                "human_approval_gate is 'tty': this decision must be confirmed by a human on the "
                "terminal, and this session has none. Show the decision packet and have the "
                "operator run the same command in their own terminal.",
                remedy="show the decision packet and have a human operator run this same command in their own terminal",
            ) from exc
        sink.write(prompt)
        sink.flush()
        answer = stream.readline().strip().lower()
    if answer != "approve":
        raise CoordinatorError(
            "human approval was not confirmed on the terminal",
            remedy="run this same decision command in a real interactive terminal so it can prompt for confirmation",
        )


def _require_current_approval(approved_at: str, config: JsonObject) -> None:
    """Fail closed on an approval outside its window; nothing here ever re-asks or re-uses one."""
    ttl = _approval_ttl(config)
    if ttl is None:
        return
    age = (datetime.now(UTC) - _moment(approved_at, "approved-at")).total_seconds()
    if age > ttl:
        raise CoordinatorError(
            f"approval expired: approved-at is {int(age)}s old and approval_ttl_seconds is {ttl}",
            remedy="obtain a fresh human approval for the current transition; an expired approval is never reused",
        )
    if age < -APPROVAL_CLOCK_SKEW_SECONDS:
        raise CoordinatorError(
            "approval is dated in the future",
            remedy="pass the real time of the approval in --approved-at",
        )


def _approval(
    args: argparse.Namespace, transition_digest: str | None = None
) -> JsonObject:
    approved_by = getattr(args, "approved_by", None)
    approved_at = getattr(args, "approved_at", None)
    if not _non_empty(approved_by) or not _non_empty(approved_at):
        raise CoordinatorError(
            "explicit coordinator approval requires approved-by and approved-at",
            remedy="pass --approved-by and --approved-at for this decision",
        )
    result = {"approved_by": approved_by.strip(), "approved_at": approved_at.strip()}
    if result["approved_by"].startswith("policy:"):
        raise CoordinatorError(
            "explicit approval must name a human, not a policy",
            remedy="pass the operator's name; policy approvals are generated by their authorized coordinator path",
        )
    _reject_sensitive(result, "coordinator approval")
    try:
        config = core_config._config(_repo(args))
    except CoordinatorError:
        config = {}
    _require_current_approval(result["approved_at"], config)
    if _human_approval_gate(config) == "tty":
        _confirm_on_terminal(result["approved_by"], transition_digest)
    return result
