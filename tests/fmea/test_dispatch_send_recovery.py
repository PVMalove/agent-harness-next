"""FMEA dispatch-not-sendable: `dispatch send` names a dispatch that is no longer approved (ADR 0041)."""

from __future__ import annotations

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.json_types import JsonObject
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow.delivery import _unsent_entry


def _batch(*entries: JsonObject) -> JsonObject:
    return {"batch_id": "b", "dispatches": list(entries)}


@pytest.mark.fmea
def test_dispatch_not_sendable_recovers_by_sending_only_the_approved_dispatch() -> None:
    sent: JsonObject = {"dispatch_id": "d-1", "state": "dispatched"}
    approved: JsonObject = {"dispatch_id": "d-2", "state": "approved"}
    batch = _batch(sent, approved)

    with pytest.raises(CoordinatorError) as caught:
        _unsent_entry(
            batch, {"dispatch_id": "d-1"}, {"state": "dispatched"}, relaunch=False
        )
    entry = find_entry(FmeaId.DISPATCH_NOT_SENDABLE)
    assert entry is not None
    assert caught.value.fmea is FmeaId.DISPATCH_NOT_SENDABLE
    assert caught.value.remedy == entry.recovery
    assert "d-1 is dispatched" in caught.value.message

    # Recovery: the dispatched one is waited for; only the approved dispatch is sent.
    assert (
        _unsent_entry(
            batch, {"dispatch_id": "d-2"}, {"state": "approved"}, relaunch=False
        )
        == approved
    )
