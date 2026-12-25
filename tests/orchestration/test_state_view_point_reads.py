"""The store view never asks for a whole collection that holds one large record per dispatch.

``dispatches`` holds the brief of every dispatch and ``context-packages`` the package of every
dispatch: on a long-lived project each is larger than one runtime frame, and the runtime builds
the whole answer before it refuses it. The view reads their records by path instead, and a
command that needs many of them reads them in bounded chunks. A fake fetch records the requests,
so these tests run where no ``harness-runtime`` binary is built.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from harness.orchestration.core import state_view

IDS = [f"dispatch-{index:03}" for index in range(state_view.PATH_CHUNK + 1)]


class _Store:
    def __init__(self) -> None:
        self.records: dict[str, JsonObject] = {}
        for identifier in IDS:
            for name in ("dispatches", "context-packages", "dispatch-status"):
                self.records[f"{name}/{identifier}.json"] = {"dispatch_id": identifier}
        self.calls: list[tuple[list[str], list[str]]] = []

    def fetch(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        self.calls.append((list(collections), list(paths)))
        found = {
            path: record
            for path, record in self.records.items()
            if path.partition("/")[0] in collections or path in paths
        }
        return found, 1, {}


@pytest.mark.parametrize("name", ["dispatches", "context-packages"])
def test_many_point_reads_never_ask_for_the_whole_collection(
    tmp_path: Path, name: str
) -> None:
    store = _Store()
    view = state_view.StateView(tmp_path, store.fetch)

    for identifier in IDS[: state_view.BULK_AFTER + 2]:
        assert view.read(f"{name}/{identifier}.json") == {"dispatch_id": identifier}

    assert not any(collections for collections, _ in store.calls)


def test_a_small_collection_is_still_read_whole_after_a_few_point_reads(
    tmp_path: Path,
) -> None:
    store = _Store()
    view = state_view.StateView(tmp_path, store.fetch)

    for identifier in IDS[: state_view.BULK_AFTER + 2]:
        view.read(f"dispatch-status/{identifier}.json")

    assert (["dispatch-status"], []) in store.calls


def test_the_records_of_many_paths_are_read_in_bounded_chunks(tmp_path: Path) -> None:
    store = _Store()
    view = state_view.StateView(tmp_path, store.fetch)
    known = f"dispatches/{IDS[0]}.json"
    view.read(known)
    paths = [f"dispatches/{identifier}.json" for identifier in IDS] + [
        "dispatches/missing.json"
    ]

    records = view.records(paths)

    assert sorted(records) == sorted(paths[:-1])
    asked = [path for _, chunk in store.calls[1:] for path in chunk]
    assert sorted(asked) == sorted(paths[1:])
    assert max(len(chunk) for _, chunk in store.calls) <= state_view.PATH_CHUNK
    assert view.records(paths) == records
    assert len(store.calls) == 1 + 1 + len(IDS) // state_view.PATH_CHUNK
