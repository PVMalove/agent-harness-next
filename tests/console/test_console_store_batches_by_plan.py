"""The console and CLI readers never ask the runtime store for the whole ``batches`` collection.

The batches of a long-lived project outgrow one runtime frame (``the answer would not fit one
frame``). Every batch has its immutable plan under the same id, so these readers read the plans
whole and the batches by path, a bounded number per read.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness import cleanup
from harness.console.backend.infrastructure import ledger
from harness.console.backend.infrastructure.orchestration_reader import ProjectReader
from harness.console.kernel.reports import load_ledger_view
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.core.state_view import BATCH_PATH_CHUNK
from harness.orchestration.ledger.lifecycle import STORE_LEDGER_VERSION
from harness.orchestration.runtime_client import RuntimeClientError, StateRead
from harness.reporting import delivery_stats

BATCH_IDS = [f"batch-{index:03}" for index in range(BATCH_PATH_CHUNK + 1)]


def _refused() -> RuntimeClientError:
    return RuntimeClientError(
        "malformed_request",
        "the answer would not fit one frame",
        remedy="-",
        domain="tooling",
        facts={"reason": "answer_too_large"},
    )


class Store:
    """``state.read`` over records by path; the whole ``batches`` is refused as too large."""

    def __init__(self) -> None:
        self.records: dict[str, object] = {}
        for index, batch_id in enumerate(BATCH_IDS):
            self.records[f"batches/{batch_id}.json"] = {
                "batch_id": batch_id,
                "ticket": "#1417",
                "state": "active" if index == 0 else "completed",
                "created_at": f"2026-12-01T09:{index % 60:02}:00+00:00",
                "branch": "feature/issue-1417-x",
                "worktree": f"/tmp/wt-{batch_id}",
                "dispatches": [
                    {
                        "dispatch_id": f"d-{batch_id}",
                        "role": "developer",
                        "state": "reported",
                    }
                ],
            }
            self.records[f"plans/{batch_id}.json"] = {"batch_id": batch_id}
            self.records[f"dispatches/d-{batch_id}.json"] = {
                "dispatch_id": f"d-{batch_id}",
                "batch_id": batch_id,
            }
        self.calls: list[tuple[list[str], list[str]]] = []

    def __call__(
        self, collections: Sequence[str], paths: Sequence[str]
    ) -> Mapping[str, object]:
        self.calls.append((list(collections), list(paths)))
        if "batches" in collections:
            raise _refused()
        return {
            path: record
            for path, record in self.records.items()
            if path in paths or path.split("/", 1)[0] in collections
        }

    def read_state(
        self, _client: object, payload: Mapping[str, list[str]], **_: object
    ) -> StateRead:
        records = self(payload.get("collections", []), payload.get("paths", []))
        return StateRead(dict(records), {}, None, 1, 1)

    def assert_batches_read_by_path(self) -> None:
        assert not any("batches" in collections for collections, _ in self.calls)
        batch_reads = [
            [path for path in paths if path.startswith("batches/")]
            for _, paths in self.calls
        ]
        assert max(len(paths) for paths in batch_reads) == BATCH_PATH_CHUNK


@pytest.fixture
def store() -> Store:
    return Store()


def _store_epoch(repo: Path) -> None:
    state = repo / STATE_REL
    state.mkdir(parents=True)
    (state / "ledger.json").write_text(
        json.dumps({"version": STORE_LEDGER_VERSION}), encoding="utf-8"
    )


def test_the_ledger_view_reads_every_batch_by_path(
    store: Store, tmp_path: Path
) -> None:
    _store_epoch(tmp_path)

    view = load_ledger_view(tmp_path, store_read=store)

    assert view.unavailable is None
    assert sorted(batch.batch_id for batch in view.batches) == BATCH_IDS
    store.assert_batches_read_by_path()


def test_the_event_reader_reads_every_batch_by_path(
    store: Store, tmp_path: Path
) -> None:
    def fetch(
        collections: Sequence[str], paths: Sequence[str]
    ) -> tuple[Mapping[str, object], int | None]:
        return store(collections, paths), 7

    observation = ProjectReader(tmp_path, store_fetch=fetch)._read_store()

    assert sorted(observation.batches) == BATCH_IDS
    store.assert_batches_read_by_path()


def test_the_decisions_read_every_batch_by_path(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.orchestration.ledger import repository

    monkeypatch.setattr(repository, "store_is_authority", lambda _state: True)
    monkeypatch.setattr(ledger, "RuntimeClient", lambda _repo: object())
    monkeypatch.setattr(ledger, "read_state", store.read_state)
    monkeypatch.setattr(
        ledger, "_native_items", lambda _repo, statuses, _batches, dispatches: []
    )

    snapshot = ledger.collect_decisions(tmp_path)

    assert not snapshot.unavailable
    assert [item.batch_id for item in snapshot.items] == [BATCH_IDS[0]]
    store.assert_batches_read_by_path()


def test_cleanup_reads_every_batch_by_path(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".harness" / "orchestration" / "state").mkdir(parents=True)
    from harness.orchestration.ledger import repository

    monkeypatch.setattr(repository, "store_is_authority", lambda _state: True)
    monkeypatch.setattr(cleanup, "RuntimeClient", lambda _repo: object())
    monkeypatch.setattr(cleanup, "read_state", store.read_state)

    batches = cleanup._read_batches(tmp_path / ".harness")

    assert isinstance(batches, dict)
    assert sorted(batches) == BATCH_IDS
    store.assert_batches_read_by_path()


def test_delivery_stats_materialize_every_batch_by_path(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def store_call(_repo: Path, payload: Mapping[str, list[str]]) -> dict[str, object]:
        try:
            return dict(store(payload.get("collections", []), payload.get("paths", [])))
        except RuntimeClientError as exc:
            raise delivery_stats._StoreUnavailable(exc.code) from exc

    monkeypatch.setattr(delivery_stats, "_store_call", store_call)

    assert delivery_stats._materialize_store(tmp_path, tmp_path / "copy") is None

    assert (
        sorted(path.stem for path in (tmp_path / "copy" / "batches").glob("*.json"))
        == BATCH_IDS
    )
    assert len(list((tmp_path / "copy" / "dispatches").glob("*.json"))) == len(
        BATCH_IDS
    )
    assert not (tmp_path / "copy" / "plans").exists()
    store.assert_batches_read_by_path()
