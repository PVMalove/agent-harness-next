"""The ``audit`` of a long history is read a page at a time (ADR 0049).

The runtime refuses a ``state.read`` answer larger than one frame. The ``audit`` collection grows
with every write of the store, and its readers read it whole: ``startup.validate`` and
``recovery_events.validate_events`` of the coordinator, and the first write timestamps of the
console's report view. A paged read (``page``, protocol minor 10) answers it in parts; a runtime
that negotiated an older minor is read whole, as before.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from harness.orchestration import runtime_client
from harness.orchestration.core import state_view
from harness.orchestration.ledger import ledger_ops
from harness.orchestration.runtime_client import (
    PAGE_PROTOCOL_MINOR,
    RuntimeClientError,
    RuntimeReply,
    read_state,
    read_state_pages,
)

from .runtime_store_support import Store


def _size(path: str, record: object) -> int:
    return len(path) + len(str(record))


def _refusal(code: str, facts: JsonObject) -> RuntimeClientError:
    return RuntimeClientError(
        code, "refused", remedy="read again", domain="tooling", facts=facts
    )


TOO_LARGE: JsonObject = {"reason": "answer_too_large"}


class _PagingRuntime:
    """A ``state.read`` peer over ``records`` whose answer holds at most ``frame`` bytes.

    ``minor`` is the negotiated protocol minor: below ``PAGE_PROTOCOL_MINOR`` a paged request is
    refused as ``RuntimeClient`` refuses it. ``moves`` names the pages after which the store gets
    one more record, as another command's write would."""

    def __init__(
        self,
        records: dict[str, JsonObject],
        *,
        frame: int,
        minor: int = PAGE_PROTOCOL_MINOR,
        moves: tuple[int, ...] = (),
    ) -> None:
        self.records = dict(records)
        self.frame = frame
        self.minor = minor
        self.moves = list(moves)
        self.revision = 1
        self.payloads: list[JsonObject] = []
        self.answered: list[int] = []

    def call(
        self,
        operation: str,
        *,
        operation_id: str,
        payload: JsonObject | None = None,
        timeout_seconds: float,
        requires_minor: int = 0,
    ) -> RuntimeReply:
        assert operation == "state.read" and payload is not None
        if requires_minor > self.minor:
            raise _refusal(
                "protocol_unsupported",
                {"negotiated_minor": self.minor, "required_minor": requires_minor},
            )
        self.payloads.append(payload)
        prefixes = tuple(f"{name}/" for name in payload["collections"])
        found = {
            path: r
            for path, r in sorted(self.records.items())
            if path.startswith(prefixes)
        }
        page = payload.get("page")
        result: JsonObject = {"records": {}, "generation_revision": 1}
        if "snapshot" in payload:
            result["snapshot"] = "snapshot-1"
        if not isinstance(page, dict):
            if sum(_size(path, record) for path, record in found.items()) > self.frame:
                raise _refusal("malformed_request", TOO_LARGE)
            result["records"] = dict(found)
            return RuntimeReply(hello={}, result=result, revision=self.revision)
        after = page.get("after")
        kept: dict[str, JsonObject] = {}
        size = 0
        result["next"] = None
        for path, record in found.items():
            if isinstance(after, str) and path <= after:
                continue
            if size + _size(path, record) > self.frame:
                result["next"] = max(kept)
                break
            size += _size(path, record)
            kept[path] = record
        result["records"] = dict(kept)
        self.answered.append(size)
        reply = RuntimeReply(hello={}, result=result, revision=self.revision)
        if len(self.answered) in self.moves:
            self.revision += 1
            self.records[f"audit/audit-chain-{self.revision:012}.json"] = {
                "seq": self.revision
            }
        return reply


def _audit(count: int) -> dict[str, JsonObject]:
    return {
        f"audit/audit-chain-{seq:012}.json": {"seq": seq, "details": {"path": "x" * 40}}
        for seq in range(1, count + 1)
    }


def _pages(peer: _PagingRuntime, payload: JsonObject) -> runtime_client.StateRead:
    return read_state_pages(peer, payload, operation_id="op", timeout_seconds=1)


def test_a_collection_larger_than_one_frame_is_read_a_page_at_a_time() -> None:
    records = _audit(40)
    peer = _PagingRuntime(records, frame=1_000)
    with pytest.raises(RuntimeClientError):
        read_state(
            peer, {"collections": ["audit"]}, operation_id="op", timeout_seconds=1
        )

    read = _pages(peer, {"collections": ["audit"]})

    assert read.records == records
    assert read.revision == 1
    assert len(peer.answered) > 2
    assert max(peer.answered) <= peer.frame


def test_a_runtime_of_an_older_minor_is_read_whole() -> None:
    records = _audit(3)
    peer = _PagingRuntime(records, frame=10_000, minor=PAGE_PROTOCOL_MINOR - 1)

    read = _pages(peer, {"collections": ["audit"]})

    assert read.records == records
    assert peer.payloads == [{"collections": ["audit"]}]


def test_a_store_that_moves_between_two_pages_is_read_again_from_the_start() -> None:
    peer = _PagingRuntime(_audit(40), frame=1_000, moves=(1,))

    read = _pages(peer, {"collections": ["audit"]})

    assert read.records == peer.records
    assert read.revision == 2
    assert [payload["page"] for payload in peer.payloads].count({}) == 2


def test_a_store_that_keeps_moving_is_a_retryable_revision_conflict() -> None:
    peer = _PagingRuntime(_audit(40), frame=1_000, moves=tuple(range(1, 100)))

    with pytest.raises(RuntimeClientError) as refused:
        _pages(peer, {"collections": ["audit"]})

    assert refused.value.code == "revision_conflict"
    assert refused.value.retryable


def test_the_later_pages_name_the_snapshot_the_first_page_opened() -> None:
    peer = _PagingRuntime(_audit(40), frame=1_000)

    read = _pages(peer, {"collections": ["audit"], "snapshot": "open"})

    assert read.snapshot == "snapshot-1"
    assert [payload["snapshot"] for payload in peer.payloads[:2]] == [
        "open",
        "snapshot-1",
    ]


# -- the readers against a real runtime ----------------------------------------------------------

unix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="the seam tests drive a Unix-socket runtime"
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    opened = Store(tmp_path)
    yield opened
    opened.stop_runtime()


def _refuse_whole_audit(monkeypatch: pytest.MonkeyPatch) -> list[JsonObject]:
    """Refuse every ``state.read`` of the whole ``audit`` as an oversized frame, and read pages
    of two records; returns the payloads of the paged audit reads."""
    paged: list[JsonObject] = []
    call = runtime_client.RuntimeClient.call

    def refusing(
        self: runtime_client.RuntimeClient, operation: str, **kwargs: object
    ) -> RuntimeReply:
        payload = kwargs.get("payload")
        if operation == "state.read" and isinstance(payload, dict):
            if "audit" in payload.get("collections", ()):
                if "page" not in payload:
                    raise _refusal("malformed_request", TOO_LARGE)
                paged.append(payload)
        return call(self, operation, **kwargs)  # type: ignore[arg-type]

    orig_read_pages = runtime_client.read_state_pages

    def limited_read_pages(
        client: object,
        payload: JsonObject,
        *,
        operation_id: str,
        timeout_seconds: float,
        page_limit: int | None = None,
    ) -> object:
        return orig_read_pages(
            client,  # type: ignore[arg-type]
            payload,
            operation_id=operation_id,
            timeout_seconds=timeout_seconds,
            page_limit=2 if page_limit is None else page_limit,
        )

    monkeypatch.setattr(runtime_client.RuntimeClient, "call", refusing)
    monkeypatch.setattr(runtime_client, "read_state_pages", limited_read_pages)
    return paged


@unix_only
def test_a_command_reads_the_audit_by_pages_when_the_whole_audit_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``startup.validate`` and ``recovery_events.validate_events`` read the audit through
    ``state_view.glob``: the view of the command reads it by pages of one snapshot."""
    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    args = argparse.Namespace(repo=str(store.repo), state_dir=None)
    with ledger_ops.command_state(args):
        view = state_view.current_view()
        assert view is not None
        whole = state_view.glob(view.virtual_root / "audit", "*.json")
    paged = _refuse_whole_audit(monkeypatch)

    with ledger_ops.command_state(args):
        view = state_view.current_view()
        assert view is not None
        assert view.read(store.batch_path) is not None
        audits = state_view.glob(view.virtual_root / "audit", "*.json")
        records = [view.read(view.relative(path) or "") for path in audits]

    assert audits == whole
    assert all(record is not None for record in records)
    assert len(paged) > 1
    # Every page comes from the one snapshot of the command.
    assert len({payload["snapshot"] for payload in paged} - {"open"}) == 1


@unix_only
def test_the_report_view_keeps_its_write_times_when_the_whole_audit_is_too_large(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The console's report view reads the audit by pages: its first write times stay."""
    from harness.console.kernel import reports

    for name, value in store.runtime.environ.items():
        monkeypatch.setenv(name, value)
    whole = reports.load_ledger_view(store.repo)
    paged = _refuse_whole_audit(monkeypatch)

    view = reports.load_ledger_view(store.repo)

    assert view.unavailable is None
    assert len(paged) > 1
    assert whole._audit
    assert view._audit == whole._audit
