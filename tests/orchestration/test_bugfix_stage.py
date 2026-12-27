"""The stage machine of a bugfix batch (ADR 0052, section 1): forward moves one stage at a time,
an audited rewind to ``diagnose`` or ``developer``, and a batch lifecycle that stays shared."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from harness.orchestration.core.constants import (
    BUGFIX_REWIND_STAGES,
    PLAN_FIELDS,
    BugfixStage,
)
from harness.fmea.ids import FmeaId
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger.lifecycle import BatchRecord, PlanRecord
from harness.orchestration.ledger.records import LedgerError, _validate_record_state
from harness.orchestration.ledger.state_machine import BugfixStageMachine
from harness.orchestration.workflow import bugfix, decisions
from tests.fmea._helpers import assert_fmea
from tests.orchestration.legacy_state import seed_file_ledger

BUG = "integration/epic-x"
HOTFIX = "release/1.2"
APPROVAL = {
    "approved_at": "2026-12-18T00:00:00+00:00",
    "approved_by": "operator",
    "reason": "the confirmed cause was wrong",
}


def _batch(stage: str, target: str = BUG, state: str = "active") -> JsonObject:
    return {
        "batch_id": "batch-1",
        "state": state,
        "kind": "bugfix",
        "bugfix": {"qa_scope": "ticket-impact", "target": target},
        "bugfix_stage": stage,
    }


def _decision(before: str, after: str, move: str) -> JsonObject:
    entry: JsonObject = {"from_stage": before, "move": move, "to_stage": after}
    if move == "rewind":
        entry.update(APPROVAL)
    return {"decision": "bugfix-stage", "bugfix_stage": entry}


def _expected(order: tuple[BugfixStage, ...], before: int, after: int) -> str | None:
    if after == before + 1:
        return "advance"
    if after < before and order[after] in BUGFIX_REWIND_STAGES:
        return "rewind"
    return None


def test_a_bug_ends_at_publish_and_a_hotfix_passes_the_release_gate() -> None:
    assert BugfixStageMachine.stages(BUG) == tuple(BugfixStage)[:-1]
    assert BugfixStageMachine.stages(HOTFIX) == tuple(BugfixStage)


@pytest.mark.parametrize("target", [BUG, HOTFIX])
def test_every_pair_of_stages_allows_only_the_next_stage_or_a_rewind(
    target: str,
) -> None:
    order = BugfixStageMachine.stages(target)
    for (before, source), (after, destination) in itertools.product(
        enumerate(order), repeat=2
    ):
        expected = _expected(order, before, after)
        if expected is None:
            with pytest.raises(LedgerError):
                BugfixStageMachine.move(source, destination, target)
            continue
        assert BugfixStageMachine.move(source, destination, target) == expected
        BugfixStageMachine.validate_transition(
            _batch(source, target),
            _batch(destination, target),
            _decision(source, destination, expected),
        )


def test_a_rewind_to_another_stage_is_refused() -> None:
    for destination in ("confirm-cause", "code-review", "changelog"):
        with pytest.raises(LedgerError):
            BugfixStageMachine.validate_transition(
                _batch("publish"),
                _batch(destination),
                _decision("publish", destination, "rewind"),
            )


def test_the_release_gate_of_a_bug_is_refused() -> None:
    with pytest.raises(LedgerError):
        BugfixStageMachine.move("publish", "release-gate", BUG)
    with pytest.raises(LedgerError):
        _validate_record_state("batches", _batch("release-gate", BUG))


@pytest.mark.parametrize("missing", ["approved_by", "approved_at", "reason"])
def test_a_rewind_without_its_approval_is_refused(missing: str) -> None:
    decision = _decision("qa", "developer", "rewind")
    entry = decision["bugfix_stage"]
    assert isinstance(entry, dict)
    del entry[missing]

    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            _batch("qa"), _batch("developer"), decision
        )


def test_a_move_without_its_decision_or_with_another_one_is_refused() -> None:
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            _batch("diagnose"), _batch("confirm-cause"), None
        )
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            _batch("diagnose"),
            _batch("confirm-cause"),
            _decision("diagnose", "developer", "advance"),
        )
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            _batch("diagnose"),
            _batch("diagnose"),
            _decision("diagnose", "confirm-cause", "advance"),
        )


@pytest.mark.parametrize(
    "state", ["completed", "not-required", "abandoned", "deleting"]
)
def test_a_closed_batch_never_moves_its_stage(state: str) -> None:
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            _batch("diagnose", state=state),
            _batch("confirm-cause", state=state),
            _decision("diagnose", "confirm-cause", "advance"),
        )


def test_the_kind_and_bugfix_of_a_batch_are_immutable() -> None:
    changed = _batch("diagnose")
    changed["bugfix"] = {"qa_scope": "full", "target": BUG}
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(_batch("diagnose"), changed, None)
    plain: JsonObject = {"batch_id": "batch-1", "state": "active"}
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(plain, _batch("diagnose"), None)
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(_batch("diagnose"), plain, None)


def test_a_resolver_batch_keeps_its_own_kind_outside_the_bugfix_rules() -> None:
    """A resolver batch names ``kind: resolver`` after its creation (``workflow/resolver.py``)."""
    plain: JsonObject = {"batch_id": "batch-1", "state": "planned"}
    resolver: JsonObject = {**plain, "kind": "resolver"}
    _validate_record_state("batches", resolver)
    BugfixStageMachine.validate_transition(plain, resolver, None)
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(resolver, _batch("diagnose"), None)


def test_an_ordinary_batch_passes_and_refuses_a_stage_decision() -> None:
    plain: JsonObject = {"batch_id": "batch-1", "state": "active"}
    BugfixStageMachine.validate_transition(plain, dict(plain), None)
    BugfixStageMachine.validate_transition(plain, dict(plain), {"decision": "accept"})
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_transition(
            plain, dict(plain), _decision("diagnose", "confirm-cause", "advance")
        )


@pytest.mark.parametrize(
    "broken",
    [
        {"kind": "bugfix"},
        {
            "kind": "other",
            "bugfix": {"qa_scope": "full", "target": BUG},
            "bugfix_stage": "qa",
        },
        {
            "kind": "bugfix",
            "bugfix": {"qa_scope": "some", "target": BUG},
            "bugfix_stage": "qa",
        },
        {
            "kind": "bugfix",
            "bugfix": {"qa_scope": "full", "target": "main"},
            "bugfix_stage": "qa",
        },
        {
            "kind": "bugfix",
            "bugfix": {"qa_scope": "full", "target": "release/"},
            "bugfix_stage": "qa",
        },
        {"kind": "bugfix", "bugfix": {"qa_scope": "full"}, "bugfix_stage": "qa"},
        {
            "kind": "bugfix",
            "bugfix": {"qa_scope": "full", "target": BUG},
            "bugfix_stage": "nope",
        },
    ],
)
def test_a_malformed_bugfix_record_is_refused(broken: JsonObject) -> None:
    with pytest.raises(LedgerError):
        _validate_record_state(
            "batches", {"batch_id": "b", "state": "active", **broken}
        )


def test_a_new_bugfix_batch_starts_at_diagnose() -> None:
    BugfixStageMachine.validate_new(_batch("diagnose"))
    BugfixStageMachine.validate_new({"batch_id": "batch-1", "state": "planned"})
    with pytest.raises(LedgerError):
        BugfixStageMachine.validate_new(_batch("developer"))


@pytest.mark.fmea
def test_a_code_review_at_the_developer_stage_recovers_after_an_accepted_verification() -> (
    None
):
    """#1603: the route asks for the code review while the stage lags at ``developer``; the
    refusal names the failure mode, and the accepted verification moves the stage on."""
    batch = _batch(BugfixStage.DEVELOPER.value)
    verification: JsonObject = {"role": "verification", "purpose": "work"}

    refusal = bugfix.stage_gate(batch, "code-review", "work", "developer")
    assert refusal is not None
    assert_fmea(refusal, FmeaId.BUGFIX_STAGE_BEHIND_ROUTE)

    later = decisions._later_bugfix_stage(
        batch, verification, {"role": "verification"}, {"decision": "accept"}
    )
    assert later == BugfixStage.CODE_REVIEW.value
    batch["bugfix_stage"] = later
    assert bugfix.stage_gate(batch, "code-review", "work", "developer") is None


@pytest.mark.parametrize("decision", ["retry", "block"])
def test_a_verification_that_is_not_accepted_keeps_the_developer_stage(
    decision: str,
) -> None:
    batch = _batch(BugfixStage.DEVELOPER.value)
    verification: JsonObject = {"role": "verification", "purpose": "work"}

    assert (
        decisions._later_bugfix_stage(
            batch, verification, {"role": "verification"}, {"decision": decision}
        )
        is None
    )


def test_a_refusal_after_the_developer_stage_names_the_next_step() -> None:
    refusal = bugfix.stage_gate(
        _batch(BugfixStage.CHANGELOG.value), "qa", "work", "developer"
    )

    assert refusal is not None
    assert refusal.fmea is None
    assert refusal.remedy == "run `batch changelog` to commit the changelog fragment"


def test_a_qa_accept_routed_to_rebase_keeps_the_qa_stage(tmp_path: Path) -> None:
    """#1661: when an accepted QA report routes to ``rebase`` because the integration base moved,
    ``bugfix_stage`` must stay at ``qa`` so the post-rebase QA dispatch passes ``stage_gate``."""
    ledger = seed_file_ledger(tmp_path)
    batch = _batch(BugfixStage.DIAGNOSE.value, state="awaiting-approval")
    record = BatchRecord.from_dict(batch)
    plan_fields = {
        key: value
        for key, value in record.to_dict().items()
        if key in (*PLAN_FIELDS, "kind", "bugfix")
    }
    ledger.write_record(PlanRecord.from_dict(plan_fields))
    ledger.write_record(record)
    for next_stage in (
        BugfixStage.CONFIRM_CAUSE.value,
        BugfixStage.DEVELOPER.value,
        BugfixStage.CODE_REVIEW.value,
        BugfixStage.CHANGELOG.value,
        BugfixStage.QA.value,
    ):
        bugfix.move_stage_locked(ledger, batch, next_stage, approver=None, reason=None)

    decisions._move_bugfix_stage_after(
        ledger,
        batch,
        {"role": "qa", "purpose": "work"},
        {"role": "qa"},
        {"decision": "accept"},
        {
            "route": "rebase",
            "next_action": "rebase",
            "next_role": "rebaser",
        },
    )

    assert batch["bugfix_stage"] == BugfixStage.QA.value
    assert bugfix.stage_gate(batch, "qa", "work", "developer") is None


@pytest.mark.fmea
def test_a_qa_dispatch_at_the_publish_stage_refuses_with_fmea() -> None:
    """#1661: when a batch is stranded at ``publish`` while the route asks for ``qa``,
    ``stage_gate`` refuses with ``BUGFIX_STAGE_AHEAD_OF_ROUTE`` and advises rewinding to ``qa``
    instead of dispatching publish."""
    refusal = bugfix.stage_gate(_batch(BugfixStage.PUBLISH.value), "qa", "work", "developer")

    assert refusal is not None
    assert_fmea(refusal, FmeaId.BUGFIX_STAGE_AHEAD_OF_ROUTE)
    assert "batch rewind --batch <id> --to qa" in refusal.remedy
    assert "dispatch the publish" not in refusal.remedy


def test_a_qa_override_warning_routed_to_rebase_keeps_the_qa_stage() -> None:
    """#1661: ``override-warning`` routed to ``rebase`` keeps ``bugfix_stage`` at ``qa`` too."""
    batch = _batch(BugfixStage.QA.value)

    later = decisions._later_bugfix_stage(
        batch,
        {"role": "qa", "purpose": "work"},
        {"role": "qa"},
        {"decision": "override-warning"},
        {"route": "rebase", "next_action": "rebase", "next_role": "rebaser"},
    )

    assert later is None


def test_a_code_review_accept_routed_to_rebase_moves_to_changelog() -> None:
    """#1661: ``code-review`` routed to ``rebase`` still advances to ``changelog``, where
    ``stage_gate`` allows ``rebaser/work``."""
    batch = _batch(BugfixStage.CODE_REVIEW.value)

    later = decisions._later_bugfix_stage(
        batch,
        {"role": "code-review", "purpose": "work"},
        {"role": "code-review"},
        {"decision": "accept"},
        {"route": "rebase", "next_action": "rebase", "next_role": "rebaser"},
    )

    assert later == BugfixStage.CHANGELOG.value
    batch["bugfix_stage"] = later
    assert bugfix.stage_gate(batch, "rebaser", "work", "developer") is None


@pytest.mark.parametrize("target", [BUG, HOTFIX])
def test_a_rewind_from_publish_to_qa_is_allowed_with_approval(target: str) -> None:
    """#1661: ``qa`` is a valid rewind target from ``publish`` with recorded approval."""
    assert BugfixStageMachine.move("publish", "qa", target) == "rewind"
    BugfixStageMachine.validate_transition(
        _batch("publish", target),
        _batch("qa", target),
        _decision("publish", "qa", "rewind"),
    )
