"""Coordinator commands answer when a whole collection would not fit one frame.

The runtime refuses a ``state.read`` answer larger than one frame. A store with a long batch
history holds more dispatch records than one frame carries, so reading the whole collection failed
with ``AnswerTooLarge`` and the coordinator route could not start: ``dispatch status`` without a
filter (#1276), and every ``dispatch-status`` write and batch closure, which checked single records
by loading their whole collection (#1380).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from harness.orchestration.core import state_view
from harness.orchestration.ledger import ledger_ops
from harness.orchestration.workflow import batch, delivery, reports

from .runtime_store_support import Store, store_records

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the seam tests drive a Unix-socket runtime"
)

TOO_LARGE = {"dispatch-status", "dispatches"}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    opened = Store(tmp_path)
    yield opened
    opened.stop_runtime()


class _RefusingRead(ledger_ops._SnapshotRead):
    """The runtime read, refusing an unfiltered read of ``TOO_LARGE`` as an oversized frame."""

    def __call__(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
        /,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        if filter_ is None and TOO_LARGE.intersection(collections):
            raise state_view.AnswerTooLarge("the answer would not fit one frame")
        return super().__call__(collections, paths, revision, filter_)


def test_status_without_a_filter_answers_when_a_whole_collection_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(ledger_ops, "_runtime_fetch", _RefusingRead)
    args = argparse.Namespace(
        repo=str(store.repo),
        state_dir=None,
        dispatch=None,
        batch=None,
        stale_after=None,
    )

    status = delivery.dispatch_status(args)

    assert [entry["dispatch_id"] for entry in status["dispatches"]] == [store.dispatch]
    assert status["dispatches"][0]["batch_id"] == store.batch


def test_a_dispatch_status_write_answers_when_a_whole_collection_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``dispatch-status`` write checks the batch of its dispatch by point reads (#1380).

    The closed-batch guard of #1379 checked that the dispatch record exists by loading the whole
    ``dispatches`` collection, so every status write in a store with a long history failed."""
    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(ledger_ops, "_runtime_fetch", _RefusingRead)
    args = argparse.Namespace(
        repo=str(store.repo),
        state_dir=None,
        dispatch=store.dispatch,
        note="none",
        context_tokens=None,
        context_source=None,
    )

    beat = reports.heartbeat_dispatch(args)

    status = store_records(store.repo, store.runtime, store.status_path)[
        store.status_path
    ]
    assert status["heartbeat_at"] == beat["heartbeat_at"]
    assert status["state"] == "working"


def test_a_batch_closes_when_a_whole_collection_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing a batch checks the live status of each of its dispatches by point reads (#1380)."""
    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(ledger_ops, "_runtime_fetch", _RefusingRead)
    args = argparse.Namespace(
        repo=str(store.repo),
        state_dir=None,
        batch=store.batch,
        approved_by="operator",
        approved_at="2026-11-13T09:00:00Z",
        reason="the worker died",
    )

    batch.abandon_batch(args)

    records = store_records(
        store.repo, store.runtime, store.batch_path, store.status_path
    )
    assert records[store.batch_path]["state"] == "abandoned"
    assert records[store.status_path]["state"] == "abandoned"


class _RefusingBatchesRead(_RefusingRead):
    """The runtime read, also refusing an unfiltered read of the whole ``batches``."""

    def __call__(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
        /,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        if filter_ is None and "batches" in collections:
            raise state_view.AnswerTooLarge("the answer would not fit one frame")
        return super().__call__(collections, paths, revision, filter_)


def test_status_without_a_filter_answers_when_the_whole_batches_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batches of a long history outgrow one frame too: the view reads them by path, through
    the immutable plan every batch has under its own id."""
    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(ledger_ops, "_runtime_fetch", _RefusingBatchesRead)
    args = argparse.Namespace(
        repo=str(store.repo),
        state_dir=None,
        dispatch=None,
        batch=None,
        stale_after=None,
    )

    status = delivery.dispatch_status(args)

    assert [entry["dispatch_id"] for entry in status["dispatches"]] == [store.dispatch]
    assert status["dispatches"][0]["batch_id"] == store.batch
