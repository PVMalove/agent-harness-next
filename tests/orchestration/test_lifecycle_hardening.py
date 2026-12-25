"""Hardening tests for the lifecycle ledger (`ledger/lifecycle.py`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration import qa_lane
from harness.orchestration.ledger.lifecycle import LedgerError, LifecycleLedger
from tests.orchestration.legacy_state import seed_file_ledger

_LIVE = "dispatch-0001"
_ORPHAN = "dispatch-0002"


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _generation(tmp_path: Path) -> tuple[LifecycleLedger, Path]:
    # The file ledger itself (generation files, clean, pointer): a 1.x ledger (ADR 0036, section 5).
    ledger = seed_file_ledger(tmp_path / "state")
    return ledger, ledger.records_root()


def _live_batch(root: Path) -> None:
    _write(
        root / "batches/batch-0001.json",
        {
            "batch_id": "batch-0001",
            "state": "active",
            "dispatches": [{"dispatch_id": _LIVE}],
            "checkpoints": [{"checkpoint_id": "checkpoint-0001", "dispatch_id": _LIVE}],
        },
    )
    for directory in ("dispatches", "dispatch-status", "reports"):
        _write(
            root / directory / f"{_LIVE}.json",
            {"dispatch_id": _LIVE, "state": "working"},
        )
    _write(root / "checkpoints/checkpoint-0001.json", {"dispatch_id": _LIVE})


def test_clean_keeps_the_checkpoints_of_a_referenced_dispatch(tmp_path: Path) -> None:
    ledger, root = _generation(tmp_path)
    _live_batch(root)
    # A checkpoint written before its batch pointer, and one of an orphaned dispatch.
    _write(root / "checkpoints/checkpoint-0002.json", {"dispatch_id": _LIVE})
    _write(
        root / f"dispatches/{_ORPHAN}.json",
        {"dispatch_id": _ORPHAN, "state": "proposed"},
    )
    _write(root / "checkpoints/checkpoint-0003.json", {"dispatch_id": _ORPHAN})

    result = ledger.clean()

    assert result["cleaned"] == 2
    assert sorted(path.name for path in (root / "checkpoints").iterdir()) == [
        "checkpoint-0001.json",
        "checkpoint-0002.json",
    ]
    assert not (root / f"dispatches/{_ORPHAN}.json").exists()
    for directory in ("dispatches", "dispatch-status", "reports"):
        assert (root / directory / f"{_LIVE}.json").is_file()


@pytest.mark.parametrize(
    ("batch_text", "message"),
    [
        pytest.param("{not json", "batch record is not valid JSON", id="unreadable"),
        pytest.param(
            json.dumps(
                {
                    "batch_id": "batch-0002",
                    "state": "active",
                    "dispatches": "dispatch-0002",
                }
            ),
            "batch dispatches are invalid",
            id="dispatches-not-a-list",
        ),
    ],
)
def test_clean_refuses_to_delete_while_a_batch_cannot_name_its_evidence(
    tmp_path: Path, batch_text: str, message: str
) -> None:
    ledger, root = _generation(tmp_path)
    _live_batch(root)
    (root / "batches/batch-0002.json").write_text(batch_text, encoding="utf-8")
    _write(
        root / f"dispatches/{_ORPHAN}.json",
        {"dispatch_id": _ORPHAN, "state": "proposed"},
    )
    before = sorted(path.relative_to(root) for path in root.rglob("*.json"))

    with pytest.raises(LedgerError) as caught:
        ledger.clean()

    assert message in caught.value.message
    assert "batch-0002.json" in caught.value.remedy
    assert sorted(path.relative_to(root) for path in root.rglob("*.json")) == before


def test_a_pointer_without_a_string_generation_is_an_internal_invariant() -> None:
    with pytest.raises(LedgerError) as caught:
        LifecycleLedger._pointer_generation({"generation": 3})

    assert caught.value.remedy == INTERNAL_INVARIANT_REMEDY


@pytest.mark.parametrize(
    "generation", ["generation-../../outside", "generation-..\\..\\outside"]
)
def test_a_pointer_generation_never_leaves_the_state_root(
    tmp_path: Path, generation: str
) -> None:
    ledger, _ = _generation(tmp_path)
    _write(
        ledger.pointer_path,
        {"version": 3, "generation": generation, "selected_at": "2026-10-08"},
    )

    with pytest.raises(LedgerError) as caught:
        ledger.records_root()

    assert caught.value.message == "ledger pointer has an invalid generation"
    assert "one directory name" in caught.value.remedy


def _batch_with_status(root: Path, status: str) -> Path:
    path = root / "batches/batch-0001.json"
    _write(
        path,
        {
            "batch_id": "batch-0001",
            "state": "active",
            "dispatches": [{"dispatch_id": _LIVE}],
        },
    )
    _write(root / "plans/batch-0001.json", {"batch_id": "batch-0001"})
    for directory in ("dispatches", "dispatch-status"):
        _write(
            root / directory / f"{_LIVE}.json",
            {"dispatch_id": _LIVE, "batch_id": "batch-0001", "state": status},
        )
    return path


@pytest.mark.parametrize("status", ["working", "approved"])
def test_a_batch_never_closes_while_a_dispatch_keeps_a_live_status(
    tmp_path: Path, status: str
) -> None:
    """Invariant I2 (ADR 0048): the refusal names each live dispatch and its status."""
    ledger, root = _generation(tmp_path)
    path = _batch_with_status(root, status)
    closed = {**json.loads(path.read_text(encoding="utf-8")), "state": "completed"}

    with pytest.raises(LedgerError) as caught:
        ledger.replace(path, closed)

    assert f"{_LIVE} ({status})" in caught.value.message
    assert "batch abandon" in caught.value.remedy
    assert json.loads(path.read_text(encoding="utf-8"))["state"] == "active"


def _closed_batch_with_status(root: Path, closed: str, status: str) -> Path:
    """A ``closed`` batch whose dispatch keeps ``status``; returns the status record path."""
    path = _batch_with_status(root, status)
    _write(path, {**json.loads(path.read_text(encoding="utf-8")), "state": closed})
    return root / f"dispatch-status/{_LIVE}.json"


@pytest.mark.parametrize(
    ("closed", "live"),
    [
        ("completed", "approved"),
        ("abandoned", "working"),
        ("not-required", "dispatched"),
    ],
)
def test_a_dispatch_of_a_closed_batch_never_takes_a_live_status_again(
    tmp_path: Path, closed: str, live: str
) -> None:
    """Invariant I2 the other way round (#1370): the refusal names the batch and its state."""
    ledger, root = _generation(tmp_path)
    path = _closed_batch_with_status(root, closed, "blocked")
    revived = {**json.loads(path.read_text(encoding="utf-8")), "state": live}

    with pytest.raises(LedgerError) as caught:
        ledger.replace(path, revived)

    assert "batch-0001" in caught.value.message
    assert repr(closed) in caught.value.message
    assert "new batch" in caught.value.remedy
    assert json.loads(path.read_text(encoding="utf-8"))["state"] == "blocked"


def test_a_live_status_record_is_never_created_for_a_dispatch_of_a_closed_batch(
    tmp_path: Path,
) -> None:
    ledger, root = _generation(tmp_path)
    path = _closed_batch_with_status(root, "completed", "blocked")
    path.unlink()

    with pytest.raises(LedgerError) as caught:
        ledger.write_immutable(path, {"dispatch_id": _LIVE, "state": "approved"})

    assert "batch-0001" in caught.value.message
    assert "'completed'" in caught.value.message
    assert not path.exists()


@pytest.mark.parametrize("settled", ["failed", "blocked", "abandoned"])
def test_a_dispatch_of_a_closed_batch_still_settles(
    tmp_path: Path, settled: str
) -> None:
    ledger, root = _generation(tmp_path)
    path = _closed_batch_with_status(root, "abandoned", "blocked")

    ledger.replace(
        path, {**json.loads(path.read_text(encoding="utf-8")), "state": settled}
    )

    assert json.loads(path.read_text(encoding="utf-8"))["state"] == settled


class _RecordOps:
    """The two loads ``_restore_approved`` makes, straight from the generation files."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _load_batch(self, _root: Path, batch_id: str) -> object:
        return json.loads(
            (self.root / f"batches/{batch_id}.json").read_text(encoding="utf-8")
        )

    def _load_dispatch_status(self, _root: Path, dispatch_id: str) -> object:
        return json.loads(
            (self.root / f"dispatch-status/{dispatch_id}.json").read_text(
                encoding="utf-8"
            )
        )


def test_restoring_an_approved_qa_dispatch_of_a_closed_batch_is_refused(
    tmp_path: Path,
) -> None:
    """``_restore_approved`` ends a QA run without a report; once the batch closed in the
    meantime, it must not bring the dispatch back to ``approved`` (#1370)."""
    ledger, root = _generation(tmp_path)
    status = _closed_batch_with_status(root, "abandoned", "abandoned")
    batch = root / "batches/batch-0001.json"
    dispatch = {"dispatch_id": _LIVE, "batch_id": "batch-0001"}

    with pytest.raises(LedgerError) as caught:
        qa_lane._restore_approved(
            ledger, root, dispatch, cast(qa_lane.QaWorkflowOps, _RecordOps(root))
        )

    assert "batch-0001" in caught.value.message
    assert "'abandoned'" in caught.value.message
    assert "new batch" in caught.value.remedy
    assert json.loads(status.read_text(encoding="utf-8"))["state"] == "abandoned"
    assert json.loads(batch.read_text(encoding="utf-8"))["state"] == "abandoned"
    assert "state" not in json.loads(batch.read_text(encoding="utf-8"))["dispatches"][0]


@pytest.mark.parametrize("status", ["blocked", "failed"])
def test_a_blocked_or_failed_dispatch_does_not_hold_its_batch_open(
    tmp_path: Path, status: str
) -> None:
    ledger, root = _generation(tmp_path)
    path = _batch_with_status(root, status)
    closed = {**json.loads(path.read_text(encoding="utf-8")), "state": "completed"}

    ledger.replace(path, closed)

    assert json.loads(path.read_text(encoding="utf-8"))["state"] == "completed"
