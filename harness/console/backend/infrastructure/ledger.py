"""Pending human decisions read from the project's ledger.

In the runtime-store epoch one Rust IPC read supplies the records; legacy installations read JSON
without the ledger lock, which a coordinator command can hold for minutes. A listed decision can
therefore be stale: the console never decides from it. Each item names commands executed through
``job.start`` with prefilled ``values``; the coordinator and the runtime recheck the live state
(the transition digest, the batch state, the request digest) when the command runs.

Kinds: ``batch-approval`` (a planned batch), ``dispatch-approval`` (a batch awaiting approval with
nothing else open: ``dispatch-propose`` shows the transition, ``dispatch-create`` approves it),
``report-decision`` (a completion report without a coordinator decision), ``attention`` (a batch
that needs attention) and ``native-permission`` (a request a live worker waits on: its runtime or
a project hook staged it).
"""

from __future__ import annotations

import uuid
from collections.abc import Container, Mapping, Sequence
from pathlib import Path
from typing import cast

from harness.orchestration.core.constants import LIVE_DISPATCH_STATES, STATE_REL
from harness.orchestration.core.state_view import PATH_CHUNK, read_with_batches
from harness.orchestration.ledger.lifecycle import (
    JsonObject,
    LifecycleLedger,
)
from harness.orchestration.ledger.repository import open_state_repository
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.runtime_client import (
    RuntimeClient,
    RuntimeClientError,
    read_state,
)

from ...kernel.coordinator_catalog import COORDINATOR_COMMANDS
from ...kernel.json_fields import text
from ..domain.approvals import (
    DecisionItem,
    DecisionsSnapshot,
    batch_items,
    bounded_decisions,
    native_permission_item,
)
from .native_permission import NATIVE_PERMISSION_COMMANDS

_REVERSIBILITY = {
    **{entry.key: entry.reversibility.value for entry in COORDINATOR_COMMANDS},
    **{entry.key: entry.reversibility.value for entry in NATIVE_PERMISSION_COMMANDS},
}
_NATIVE_COMMANDS = [entry.key for entry in NATIVE_PERMISSION_COMMANDS]
_COLLECTIONS = ("batches", "reports", "dispatches", "dispatch-status")
# The collection read whole from the runtime store. `reports` and `dispatches` hold every report
# and brief of the project and outgrow one runtime frame: they are read by path. So do the
# `batches` of a long-lived project: they are read by path through their plans.
_BULK_COLLECTIONS = ("dispatch-status",)


def _may_wait(status: Mapping[str, object], asking: Container[str]) -> bool:
    """Can this live worker wait on a permission: its adapter has a channel for the requests of
    its runtime, or a project hook asks on its behalf (`asking` holds such dispatches)."""
    live = {state.value for state in LIVE_DISPATCH_STATES}
    return status.get("state") in live and (
        isinstance(status.get("adapter_receipt"), dict)
        or text(status.get("dispatch_id")) in asking
    )


def _record_paths(
    records: Mapping[str, object], asking: Container[str] = ()
) -> list[str]:
    """The store paths of the reports and dispatches the decisions read: the report of every
    active reported dispatch without a decision (`batch_items`) and the dispatch of every worker
    that can wait on a permission (`_native_items`)."""
    found: set[str] = set()
    for path, record in records.items():
        if not isinstance(record, dict):
            continue
        if path.startswith("batches/") and isinstance(
            record.get("dispatches", []), list
        ):
            for entry in _active(record):
                if entry.get("state") == "reported" and "decision" not in entry:
                    found.add(f"reports/{text(entry.get('dispatch_id'))}.json")
        elif path.startswith("dispatch-status/") and _may_wait(record, asking):
            found.add(f"dispatches/{text(record.get('dispatch_id'))}.json")
    # An id that is empty or not one path segment is no record the store can name.
    return sorted(
        path
        for path in found
        if "/" not in path.partition("/")[2] and path.partition("/")[2] != ".json"
    )


def _records(root: Path, directory: str) -> list[JsonObject]:
    records: list[JsonObject] = []
    for path in sorted((root / directory).glob("*.json")):
        record = LifecycleLedger.read_record_lenient(path)
        if record is not None:
            records.append(record)
    return records


def _active(batch: Mapping[str, object]) -> list[JsonObject]:
    return active_dispatches(cast(JsonObject, batch))


def _native_items(
    repo: Path,
    statuses: Sequence[JsonObject],
    batches: dict[str, JsonObject],
    dispatches: dict[str, JsonObject],
    asking: Container[str],
) -> list[DecisionItem]:
    from harness.orchestration.runtime_permissions import pending_requests

    items: list[DecisionItem] = []
    for status in statuses:
        dispatch = dispatches.get(text(status.get("dispatch_id")))
        if dispatch is None or not _may_wait(status, asking):
            continue
        batch = batches.get(text(dispatch.get("batch_id")), {})
        batch = {**batch, "batch_id": text(dispatch.get("batch_id"))}
        try:
            requests = pending_requests(repo, dispatch, status)
        except ValueError:
            continue  # the receipt points outside the project's worker log storage
        for request in requests:
            items.append(
                native_permission_item(
                    batch, dispatch, request, _NATIVE_COMMANDS, _REVERSIBILITY
                )
            )
    return items


def collect_decisions(repo: Path) -> DecisionsSnapshot:
    """The project's pending decisions, at most ``MAX_DECISIONS``; ``total`` counts them all."""
    from harness.orchestration.runtime_permissions import hook_requests

    state, asking = repo / STATE_REL, hook_requests()
    if open_state_repository(state).is_runtime_store:
        # Authoritative reads only: never open runtime.db in Python or fall back to the archived
        # file generation, even when the runtime cannot answer. The statuses whole and the
        # batches by path through their plans, then by path only the reports and dispatches the
        # decisions use.
        client = RuntimeClient(repo)

        def read(
            collections: Sequence[str], paths: Sequence[str]
        ) -> Mapping[str, object]:
            return read_state(
                client,
                {"collections": list(collections), "paths": list(paths)},
                operation_id=f"console.decisions-{uuid.uuid4().hex}",
                timeout_seconds=2,
            ).records

        try:
            raw = read_with_batches(read, _BULK_COLLECTIONS)
            paths = _record_paths(raw, asking)
            for start in range(0, len(paths), PATH_CHUNK):
                raw = {**raw, **read([], paths[start : start + PATH_CHUNK])}
        except RuntimeClientError as exc:
            return DecisionsSnapshot(unavailable=True, error_code=exc.code)
        collections = {
            directory: [
                record
                for path, record in raw.items()
                if path.startswith(f"{directory}/") and isinstance(record, dict)
            ]
            for directory in _COLLECTIONS
        }
    else:
        root = LifecycleLedger(state).records_root_lenient()
        if root is None:
            return DecisionsSnapshot(unavailable=True)
        collections = {
            directory: _records(root, directory) for directory in _COLLECTIONS
        }
    batches: dict[str, JsonObject] = {}
    for record in collections["batches"]:
        batch_id = record.get("batch_id")
        if isinstance(batch_id, str) and isinstance(record.get("dispatches", []), list):
            batches[batch_id] = record
    reports = {
        text(report.get("dispatch_id")): report for report in collections["reports"]
    }
    dispatches = {
        text(record.get("dispatch_id")): record for record in collections["dispatches"]
    }
    found: list[DecisionItem] = []
    for batch in batches.values():
        try:
            found.extend(batch_items(batch, reports, _active, _REVERSIBILITY))
        except (KeyError, TypeError, AttributeError):
            continue  # a malformed record is not a decision the console can offer
    found.extend(
        _native_items(
            repo, collections["dispatch-status"], batches, dispatches, asking
        )
    )
    return bounded_decisions(found)
