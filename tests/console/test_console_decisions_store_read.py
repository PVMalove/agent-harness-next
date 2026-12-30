"""The decisions snapshot never asks the runtime store for the whole ``reports`` or ``dispatches``.

These collections hold every report and brief of the project and outgrow one runtime frame
(``the answer would not fit one frame``); the decisions read by path only the reports of the
active reported dispatches without a decision and the dispatches of the live statuses that carry
an adapter receipt or wait on a project hook.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.console.backend.infrastructure import ledger
from harness.orchestration import runtime_permissions
from harness.orchestration.core.state_view import PATH_CHUNK
from harness.orchestration.runtime_client import RuntimeClientError, StateRead

STORE: dict[str, object] = {
    "batches/b-1.json": {
        "batch_id": "b-1",
        "state": "running",
        "dispatches": [
            {"dispatch_id": "d-rep", "role": "developer", "state": "reported"},
            {
                "dispatch_id": "d-ok",
                "role": "qa",
                "state": "reported",
                "decision": "accept",
            },
        ],
    },
    "plans/b-1.json": {"batch_id": "b-1"},
    "reports/d-rep.json": {"dispatch_id": "d-rep", "outcome": "completed"},
    "reports/d-old.json": {"dispatch_id": "d-old"},
    "dispatch-status/d-live.json": {
        "dispatch_id": "d-live",
        "state": "working",
        "adapter_receipt": {"runtime": "claude"},
    },
    "dispatch-status/d-done.json": {"dispatch_id": "d-done", "state": "reported"},
    "dispatch-status/d-bare.json": {"dispatch_id": "d-bare", "state": "working"},
    "dispatches/d-live.json": {"dispatch_id": "d-live", "batch_id": "b-1"},
    "dispatches/d-done.json": {"dispatch_id": "d-done", "batch_id": "b-1"},
}


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, list[str]]]:
    seen: list[dict[str, list[str]]] = []

    def read_state(
        _client: object, payload: dict[str, list[str]], **_: object
    ) -> StateRead:
        seen.append(payload)
        collections = payload.get("collections", [])
        if {"batches", "dispatches", "reports"} & set(collections):
            raise RuntimeClientError(
                "malformed_request",
                "the answer would not fit one frame",
                remedy="-",
                domain="tooling",
            )
        paths = set(payload.get("paths", []))
        records = {
            path: record
            for path, record in STORE.items()
            if path.partition("/")[0] in collections or path in paths
        }
        return StateRead(records, {}, None, 1, 1)

    from harness.orchestration.ledger import repository

    monkeypatch.setattr(repository, "store_is_authority", lambda _state: True)
    monkeypatch.setattr(ledger, "RuntimeClient", lambda _repo: object())
    monkeypatch.setattr(ledger, "read_state", read_state)
    monkeypatch.setattr(
        ledger, "_native_items", lambda _repo, statuses, _batches, dispatches, asking: []
    )
    return seen


def test_the_store_read_never_asks_for_the_whole_reports_or_dispatches(
    requests: list[dict[str, list[str]]], tmp_path: Path
) -> None:
    snapshot = ledger.collect_decisions(tmp_path)

    assert not snapshot.unavailable
    assert not any(
        {"dispatches", "reports"} & set(request.get("collections", []))
        for request in requests
    )
    assert [item.dispatch_id for item in snapshot.items] == ["d-rep"]


def test_only_the_dispatches_that_can_wait_on_a_permission_are_read(
    requests: list[dict[str, list[str]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger.collect_decisions(tmp_path)

    assert [request.get("paths", []) for request in requests] == [
        [],
        ["batches/b-1.json"],
        ["dispatches/d-live.json", "reports/d-rep.json"],
    ]
    # A worker without an adapter receipt is read while a project hook asks for it.
    asking: dict[str, list[object]] = {"d-bare": [], "d-done": []}
    monkeypatch.setattr(runtime_permissions, "hook_requests", lambda: asking)
    ledger.collect_decisions(tmp_path)
    assert requests[-1]["paths"] == [
        "dispatches/d-bare.json",
        "dispatches/d-live.json",
        "reports/d-rep.json",
    ]


def test_the_reports_are_read_in_bounded_chunks(
    requests: list[dict[str, list[str]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A batch with many reported dispatches never asks for all their reports in one read."""
    ids = [f"d-{index:03}" for index in range(PATH_CHUNK + 1)]
    monkeypatch.setitem(
        STORE,
        "batches/b-1.json",
        {
            "batch_id": "b-1",
            "state": "running",
            "dispatches": [
                {"dispatch_id": identifier, "role": "developer", "state": "reported"}
                for identifier in ids
            ],
        },
    )

    snapshot = ledger.collect_decisions(tmp_path)

    assert snapshot.total == len(ids)
    report_reads = [
        [path for path in request.get("paths", []) if path.startswith("reports/")]
        for request in requests
    ]
    assert sorted(path for paths in report_reads for path in paths) == [
        f"reports/{identifier}.json" for identifier in ids
    ]
    assert max(len(request.get("paths", [])) for request in requests) == PATH_CHUNK
