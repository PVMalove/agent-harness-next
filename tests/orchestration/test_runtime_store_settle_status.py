"""A batch closed by abandon or by not-required closes the status record of each open dispatch in
the runtime store too, as it did in the file ledger (#814: found by the clean-room on the store).

Both commands asked ``Path.exists`` whether the status record was there; in the store epoch the
record has no file, so the status stayed ``dispatched`` beside a batch that says otherwise.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from harness.json_types import JsonObject
from harness.orchestration.ledger.lifecycle import _canonical

from .runtime_store_support import Store, store_call, store_records

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the seam tests drive a Unix-socket runtime"
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    opened = Store(tmp_path)
    yield opened
    opened.stop_runtime()


def _status(store: Store) -> str:
    record = store_records(store.repo, store.runtime, store.status_path)[store.status_path]
    return str(record["state"])


def test_abandon_closes_the_status_record_of_an_open_dispatch(store: Store) -> None:
    assert _status(store) in {"dispatched", "working"}

    done = store.run(
        "batch",
        "abandon",
        "--batch",
        store.batch,
        "--approved-by",
        "operator",
        "--approved-at",
        "2026-11-13T09:00:00Z",
        "--reason",
        "the worker died",
    )

    assert done.returncode == 0, done.stderr
    assert _status(store) == "abandoned"


def test_not_required_cancels_the_status_record_of_an_open_dispatch(store: Store) -> None:
    done = store.run(
        "batch",
        "not-required",
        "--batch",
        store.batch,
        "--approved-by",
        "operator",
        "--approved-at",
        "2026-11-13T09:00:00Z",
        "--reason",
        "the change is already on the base",
    )

    assert done.returncode == 0, done.stderr
    assert _status(store) == "cancelled"


def _settle_entry_only(store: Store, state: str) -> None:
    """Seed the shape #1097, #1100 and #1101 left behind: the batch entry of the dispatch is
    settled while its status record stays live. The write is audited, so ``validate --full``
    still holds."""
    revision = store.revisions(store.batch_path)[store.batch_path]
    batch = store_records(store.repo, store.runtime, store.batch_path)[store.batch_path]
    for entry in cast(list[JsonObject], batch["dispatches"]):
        if entry["dispatch_id"] == store.dispatch:
            entry["state"] = state
    store_call(
        store.repo,
        store.runtime,
        "state.write",
        {
            "mutations": [
                {
                    "op": "replace",
                    "path": store.batch_path,
                    "content": _canonical(batch),
                    "expected_revision": revision,
                }
            ]
        },
        batch_id=store.batch,
    )


def _closing_audit(store: Store, since: int) -> list[str]:
    """The paths the audit records after ``since`` name."""
    with sqlite3.connect(store.database) as connection:
        rows = connection.execute(
            "SELECT details_json FROM audit WHERE seq > ? ORDER BY seq", (since,)
        ).fetchall()
    return [str(json.loads(row[0]).get("path")) for row in rows]


def test_abandon_closes_a_live_status_whose_batch_entry_is_already_settled(
    store: Store,
) -> None:
    """The audit path of #1097 and #1100: ``batch abandon`` picked the statuses to close by the
    batch entry, so a settled entry left a ``working`` status beside an abandoned batch."""
    _settle_entry_only(store, "abandoned")
    assert _status(store) == "working"
    before = store.audit_records()

    done = store.run(
        "batch",
        "abandon",
        "--batch",
        store.batch,
        "--approved-by",
        "operator",
        "--approved-at",
        "2026-11-13T09:00:00Z",
        "--reason",
        "the worker died",
    )

    assert done.returncode == 0, done.stderr
    assert _status(store) == "abandoned"
    assert store.status_path in _closing_audit(store, before)
    assert store.validate(full=True)["valid"] is True


def test_not_required_cancels_a_live_status_whose_batch_entry_is_already_settled(
    store: Store,
) -> None:
    _settle_entry_only(store, "cancelled")

    done = store.run(
        "batch",
        "not-required",
        "--batch",
        store.batch,
        "--approved-by",
        "operator",
        "--approved-at",
        "2026-11-13T09:00:00Z",
        "--reason",
        "the change is already on the base",
    )

    assert done.returncode == 0, done.stderr
    assert _status(store) == "cancelled"


def _set_status(store: Store, state: str) -> None:
    """Move the status record with one audited write, as an older runtime could."""
    revision = store.revisions(store.status_path)[store.status_path]
    status = store_records(store.repo, store.runtime, store.status_path)[store.status_path]
    status["state"] = state
    store_call(
        store.repo,
        store.runtime,
        "state.write",
        {
            "mutations": [
                {
                    "op": "replace",
                    "path": store.status_path,
                    "content": _canonical(status),
                    "expected_revision": revision,
                }
            ]
        },
        batch_id=store.batch,
    )


@pytest.mark.parametrize("full", [False, True], ids=["incremental", "full"])
def test_ledger_validate_warns_about_a_closed_batch_with_a_live_dispatch(
    store: Store, full: bool
) -> None:
    """An inconsistency an older runtime left behind (#1097, #1100, #1101) is a warning: the
    ledger stays valid and the warning names the batch, the dispatch and the status."""
    _set_status(store, "blocked")
    closed = store.run(
        "batch",
        "abandon",
        "--batch",
        store.batch,
        "--approved-by",
        "operator",
        "--approved-at",
        "2026-11-13T09:00:00Z",
        "--reason",
        "the worker died",
    )
    assert closed.returncode == 0, closed.stderr
    _set_status(store, "working")

    done = store.run("ledger", "validate", *(["--full"] if full else []))

    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["valid"] is True
    assert result["warnings"] == [
        {
            "check": "closed_batch_live_dispatch",
            "batch_id": store.batch,
            "batch_state": "abandoned",
            "dispatch_id": store.dispatch,
            "dispatch_status": "working",
        }
    ]
