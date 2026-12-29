"""Every batch is read through its immutable plan, never as the whole ``batches`` collection.

The runtime refuses a ``state.read`` answer larger than one frame (``MAX_ANSWER_BYTES``), and the
``batches`` of a long-lived project grow toward it. Every batch has its plan under the same id, and
a plan is about a tenth of its batch: a reader that needs every batch reads the plans whole and the
batches by path, ``BATCH_PATH_CHUNK`` paths per read. These tests replay the refusal through a fake
read, so they run where no ``harness-runtime`` binary is built.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from harness.orchestration.core import state_view

BATCH_IDS = [f"batch-{index:03}" for index in range(state_view.BATCH_PATH_CHUNK + 1)]


class _Store:
    """Batches with their plans and one dispatch status; a read of ``batches`` whole is refused."""

    def __init__(self) -> None:
        self.records: dict[str, JsonObject] = {}
        for batch_id in BATCH_IDS:
            self.records[f"batches/{batch_id}.json"] = {
                "batch_id": batch_id,
                "state": "completed",
            }
            self.records[f"plans/{batch_id}.json"] = {"batch_id": batch_id}
        self.records["dispatch-status/dispatch-1.json"] = {"dispatch_id": "dispatch-1"}
        self.calls: list[tuple[list[str], list[str]]] = []

    def read(
        self, collections: Sequence[str], paths: Sequence[str]
    ) -> Mapping[str, object]:
        self.calls.append((list(collections), list(paths)))
        if "batches" in collections:
            raise state_view.AnswerTooLarge("the answer would not fit one frame")
        return {
            path: record
            for path, record in self.records.items()
            if path.partition("/")[0] in collections or path in paths
        }

    def fetch(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        found = self.read(collections, paths)
        return (
            {
                path: dict(record)
                for path, record in found.items()
                if isinstance(record, dict)
            },
            1,
            {},
        )


def test_every_batch_is_read_by_path_through_its_plan() -> None:
    store = _Store()

    records = state_view.read_with_batches(store.read, ["dispatch-status"])

    assert sorted(path for path in records if path.startswith("batches/")) == [
        f"batches/{batch_id}.json" for batch_id in BATCH_IDS
    ]
    assert "dispatch-status/dispatch-1.json" in records
    assert not any(path.startswith("plans/") for path in records)
    assert store.calls[0] == (["dispatch-status", "plans"], [])
    assert (
        max(len(paths) for _collections, paths in store.calls)
        == state_view.BATCH_PATH_CHUNK
    )


def test_the_plans_stay_in_the_answer_when_the_reader_asks_for_them() -> None:
    store = _Store()

    records = state_view.read_with_batches(store.read, ["plans"])

    assert store.calls[0] == (["plans"], [])
    assert len([path for path in records if path.startswith("plans/")]) == len(
        BATCH_IDS
    )


def test_the_view_lists_the_batches_through_their_plans_when_the_collection_is_too_large(
    tmp_path: Path,
) -> None:
    store = _Store()
    view = state_view.StateView(tmp_path, store.fetch)

    names = view.names("batches")

    assert names == [f"{batch_id}.json" for batch_id in BATCH_IDS]
    assert view.read(f"batches/{BATCH_IDS[0]}.json") == {
        "batch_id": BATCH_IDS[0],
        "state": "completed",
    }
    assert (
        max(len(paths) for _collections, paths in store.calls)
        == state_view.BATCH_PATH_CHUNK
    )


@pytest.mark.parametrize("name", ["dispatches", "reports"])
def test_another_collection_too_large_for_one_frame_stays_an_error(
    tmp_path: Path, name: str
) -> None:
    class Refusing(_Store):
        def read(
            self, collections: Sequence[str], paths: Sequence[str]
        ) -> Mapping[str, object]:
            if name in collections:
                raise state_view.AnswerTooLarge("the answer would not fit one frame")
            return super().read(collections, paths)

    view = state_view.StateView(tmp_path, Refusing().fetch)

    with pytest.raises(state_view.AnswerTooLarge):
        view.names(name)
