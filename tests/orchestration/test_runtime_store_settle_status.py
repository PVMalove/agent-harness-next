"""A batch closed by abandon or by not-required closes the status record of each open dispatch in
the runtime store too, as it did in the file ledger (#814: found by the clean-room on the store).

Both commands asked ``Path.exists`` whether the status record was there; in the store epoch the
record has no file, so the status stayed ``dispatched`` beside a batch that says otherwise.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from harness.json_types import JsonObject
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.ledger.lifecycle import LifecycleLedger, _canonical

from .runtime_store_support import (
    ServingRuntime,
    Store,
    coordinator_with,
    migrate,
    store_call,
    store_records,
    write_coordinator_state,
)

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


def _closed_with_a_live_dispatch(tmp_path: Path) -> tuple[Path, str, str]:
    """A file ledger an older coordinator left: the batch closed beside an ``approved`` status.

    The store refuses both audited ways there (closing a batch with a live dispatch, and giving a
    dispatch of a closed batch a live status again, #1370), so the inconsistency is written into
    the file ledger, with its audit record, before the cutover imports it."""
    repo, ids = write_coordinator_state(tmp_path, report=False)
    ledger = LifecycleLedger(repo / STATE_REL)
    path = ledger.records_root() / f"batches/{ids['batch_id']}.json"
    before = json.loads(path.read_text(encoding="utf-8"))
    closed: JsonObject = {
        **before,
        "state": "abandoned",
        "abandoned": {
            "approved_by": "operator",
            "approved_at": "2026-11-13T09:00:00Z",
            "reason": "the worker died",
        },
    }
    generation, relative = ledger._selected_path(path)
    before_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    ledger._atomic_write(path, closed)
    ledger._append_audit(
        generation,
        "transition",
        {
            "path": relative,
            "before_sha256": before_sha,
            "from": before["state"],
            "to": "abandoned",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
    )
    migrated = migrate(repo)
    assert migrated.returncode == 0, migrated.stderr
    return repo, ids["batch_id"], ids["dispatch_id"]


@pytest.mark.parametrize("full", [False, True], ids=["incremental", "full"])
def test_ledger_validate_warns_about_a_closed_batch_with_a_live_dispatch(
    tmp_path: Path, full: bool
) -> None:
    """An inconsistency an older runtime left behind (#1097, #1100, #1101) is a warning: the
    ledger stays valid and the warning names the batch, the dispatch and the status."""
    repo, batch, dispatch = _closed_with_a_live_dispatch(tmp_path)
    runtime = ServingRuntime(repo)
    try:
        done = coordinator_with(
            repo, runtime, "ledger", "validate", *(["--full"] if full else [])
        )
    finally:
        runtime.stop()

    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["valid"] is True
    assert result["warnings"] == [
        {
            "check": "closed_batch_live_dispatch",
            "batch_id": batch,
            "batch_state": "abandoned",
            "dispatch_id": dispatch,
            "dispatch_status": "approved",
        }
    ]
