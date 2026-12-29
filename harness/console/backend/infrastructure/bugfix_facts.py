"""The console view of one bugfix batch (ADR 0052, #1543), built from ledger records that are
already read. No I/O: the reader fetches ``paths_for(batch)`` and hands the records in."""

from __future__ import annotations

from collections.abc import Mapping

from harness.orchestration.core.constants import (
    ACCEPTED_DECISIONS,
    BUGFIX_HOTFIX_TARGET_PREFIX,
    INTEGRATION_SHA_PATTERN,
    BugfixStage,
)
from harness.orchestration.ledger.lifecycle import IntegrationPairRecord, JsonObject
from harness.orchestration.ledger.records import bugfix_stages
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow.release_gate import (
    FIRST_PAIR_RECORD_CONTRACT,
    PAIR_RECORD_CONTRACT,
    PAIR_SELECTIONS,
    SELECTION_FULL,
    pair_id,
    selection_confirms,
)

_PAIR_FIELDS = {
    "pair_id",
    "contract",
    "candidate_sha",
    "target_sha",
    "candidate_tree_sha",
}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _last(batch: JsonObject, role: str) -> JsonObject | None:
    found = [entry for entry in active_dispatches(batch) if entry.get("role") == role]
    return found[-1] if found else None


def _accepted(entry: JsonObject) -> bool:
    decision = entry.get("decision")
    return (
        entry.get("state") == "reported"
        and isinstance(decision, dict)
        and decision.get("decision") in ACCEPTED_DECISIONS
    )


def _last_accepted_qa(batch: JsonObject) -> JsonObject | None:
    found = [
        entry
        for entry in active_dispatches(batch)
        if entry.get("role") == "qa" and _accepted(entry)
    ]
    return found[-1] if found else None


def _target_sha(batch: JsonObject) -> str:
    return _text(batch.get("integration_base_commit")) or _text(
        batch.get("base_commit")
    )


def _dispatch_path(dispatch_id: str) -> str:
    return f"dispatches/{dispatch_id}.json"


def _report_path(dispatch_id: str) -> str:
    return f"reports/{dispatch_id}.json"


def _pair_path(candidate: str, target: str) -> str:
    return f"{IntegrationPairRecord.directory}/{pair_id(candidate, target)}.json"


def is_bugfix(batch: JsonObject) -> bool:
    return batch.get("kind") == "bugfix"


def paths_for(batch: JsonObject) -> list[str]:
    """The ledger records ``bugfix_batch`` needs beside the batch: the last QA dispatch and its
    report, and the dispatch of the last accepted QA (whose candidate names the pair)."""
    paths: list[str] = []
    for entry in (_last(batch, "qa"), _last_accepted_qa(batch)):
        dispatch_id = _text(entry.get("dispatch_id")) if entry else ""
        if dispatch_id:
            for path in (_dispatch_path(dispatch_id), _report_path(dispatch_id)):
                if path not in paths:
                    paths.append(path)
    return paths


def pair_path(batch: JsonObject, records: Mapping[str, JsonObject]) -> str | None:
    """The pair record path of the last accepted QA candidate, once its dispatch is read."""
    accepted = _last_accepted_qa(batch)
    if accepted is None:
        return None
    dispatch = records.get(_dispatch_path(_text(accepted.get("dispatch_id"))))
    candidate = _text(dispatch.get("candidate_commit")) if dispatch else ""
    target = _target_sha(batch)
    if not candidate or not target:
        return None
    return _pair_path(candidate, target)


def _red_test_base(batch: JsonObject) -> JsonObject | None:
    diagnostician = _last(batch, "diagnostician")
    if diagnostician is None:
        return None
    checks = batch.get("red_test_checks")
    found = [
        check
        for check in (checks if isinstance(checks, list) else [])
        if isinstance(check, dict)
        and check.get("dispatch_id") == diagnostician.get("dispatch_id")
    ]
    return found[-1] if found else None


def _selects(plan: object, test_file: str) -> bool:
    """Whether a QA verification plan ran ``test_file``: a pytest stage selects everything or
    names the file; a dispatch without a plan ran the full suite."""
    if not isinstance(plan, dict):
        return True
    stages = plan.get("stages")
    for stage in stages if isinstance(stages, list) else []:
        if not isinstance(stage, dict) or stage.get("kind") != "pytest":
            continue
        if stage.get("selection") == SELECTION_FULL:
            return True
        nodeids = stage.get("nodeids")
        if isinstance(nodeids, list) and any(
            isinstance(node, str) and node.split("::")[0] == test_file
            for node in nodeids
        ):
            return True
    return False


def _red_test_candidate(
    batch: JsonObject, records: Mapping[str, JsonObject], test_id: str | None
) -> JsonObject | None:
    qa = _last(batch, "qa")
    if qa is None:
        return None
    dispatch_id = _text(qa.get("dispatch_id"))
    dispatch = records.get(_dispatch_path(dispatch_id)) or {}
    report = records.get(_report_path(dispatch_id))
    if report is None:
        result = "pending"
    elif test_id is None or not _selects(
        dispatch.get("verification_plan"), test_id.split("::")[0]
    ):
        result = "not-selected"
    else:
        result = "green" if report.get("outcome") == "completed" else "failed"
    return {
        "result": result,
        "commit": _text(dispatch.get("candidate_commit")),
        "qa_dispatch_id": dispatch_id,
    }


def _recorded_pair(
    batch: JsonObject, records: Mapping[str, JsonObject]
) -> JsonObject | None:
    """The recorded pair of the last accepted QA candidate; a record that is not exactly what the
    writer produces is not shown (fail-closed, as ``release_gate.pair_selection``)."""
    path = pair_path(batch, records)
    stored = records.get(path) if path else None
    if stored is None:
        return None
    candidate = _text(stored.get("candidate_sha"))
    target = _text(stored.get("target_sha"))
    contract = stored.get("contract")
    selection: object
    if contract == FIRST_PAIR_RECORD_CONTRACT:
        fields, selection = _PAIR_FIELDS, SELECTION_FULL
    elif contract == PAIR_RECORD_CONTRACT:
        fields, selection = _PAIR_FIELDS | {"selection"}, stored.get("selection")
    else:
        return None
    if (
        set(stored) != fields
        or selection not in PAIR_SELECTIONS
        or stored.get("pair_id") != pair_id(candidate, target)
        or path != _pair_path(candidate, target)
        or INTEGRATION_SHA_PATTERN.fullmatch(_text(stored.get("candidate_tree_sha")))
        is None
    ):
        return None
    return {"candidate_sha": candidate, "target_sha": target, "selection": selection}


def bugfix_batch(
    batch: JsonObject, records: Mapping[str, JsonObject], required: str
) -> JsonObject | None:
    """The console view of ``batch``, or ``None`` for an ordinary batch. ``records`` holds the
    records of ``paths_for`` and ``pair_path`` by path; ``required`` is
    ``release_gate.required_selection`` of the batch."""
    if not is_bugfix(batch):
        return None
    bugfix = batch.get("bugfix")
    bugfix = bugfix if isinstance(bugfix, dict) else {}
    target = _text(bugfix.get("target"))
    stage = _text(batch.get("bugfix_stage"))
    hotfix = target.startswith(BUGFIX_HOTFIX_TARGET_PREFIX)
    base = _red_test_base(batch)
    test_id = _text(base.get("test_id")) or None if base else None
    recorded = _recorded_pair(batch, records)
    if not hotfix:
        gate = "not-applicable"
    elif stage != BugfixStage.RELEASE_GATE.value:
        gate = "waiting"
    elif recorded is not None and selection_confirms(
        str(recorded["selection"]), required
    ):
        gate = "pair-recorded"
    else:
        gate = "awaiting-pair"
    return {
        "batch_id": _text(batch.get("batch_id")),
        "stage": stage,
        "stages": [item.value for item in bugfix_stages(target)],
        "target": target,
        "hotfix": hotfix,
        "qa_scope": _text(bugfix.get("qa_scope")),
        "red_test": {
            "test_id": test_id,
            "base": None
            if base is None
            else {
                "result": _text(base.get("result")),
                "commit": _text(base.get("commit_sha")),
                "base_commit": _text(base.get("base_commit")),
                "checked_at": _text(base.get("checked_at")),
            },
            "candidate": _red_test_candidate(batch, records, test_id),
        },
        "pair": {"required": required, "recorded": recorded},
        "release_gate": gate,
    }
