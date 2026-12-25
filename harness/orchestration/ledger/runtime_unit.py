"""Runtime-store unit-of-work and snapshot-read primitives shared by ``repository`` and ``ledger_ops``."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, cast

from harness.orchestration.core import state_view
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger.lifecycle import LifecycleLedger

if TYPE_CHECKING:
    from harness.orchestration.runtime_client import RuntimeClient, RuntimeReply

READ_TIMEOUT_SECONDS = 30.0
WRITE_TIMEOUT_SECONDS = 30.0
_PAGED_COLLECTIONS = frozenset({"audit"})


class LedgerBusyError(CoordinatorError):
    """Another coordinator operation holds the ledger lock."""


class SandboxDeniedError(CoordinatorError):
    """The environment forbids writing the ledger; classify as infrastructure, not the task."""


class _LazyClient:
    """The runtime client of a repository, created at the first request."""

    def __init__(self, repo: Path, *, keep: bool = False) -> None:
        self._repo = repo
        self._keep = keep
        self._client: RuntimeClient | None = None

    def release(self) -> None:
        """Close the kept connection; the next request opens a new one."""
        client, self._client = self._client, None
        if client is not None and self._keep:
            client.__exit__(None, None, None)

    def call(
        self,
        operation: str,
        *,
        operation_id: str,
        payload: JsonObject | None = None,
        expected_revision: int | None = None,
        batch_id: str | None = None,
        timeout_seconds: float,
        requires_minor: int = 0,
    ) -> RuntimeReply:
        if self._client is None:
            from harness.orchestration.runtime_client import RuntimeClient

            self._client = RuntimeClient(self._repo)
            if self._keep:
                self._client.__enter__()
        return self._client.call(
            operation,
            operation_id=operation_id,
            payload=payload,
            expected_revision=expected_revision,
            batch_id=batch_id,
            timeout_seconds=timeout_seconds,
            requires_minor=requires_minor,
        )


def _runtime_commit(repo: Path) -> state_view.Commit:
    """``state.write`` through ``runtime_client``."""
    from harness.orchestration.operational_guards import _digest
    from harness.orchestration.runtime_client import RuntimeClientError

    client = _LazyClient(repo)

    def commit(
        batch_id: str | None,
        expected_revision: int | None,
        mutations: list[JsonObject],
        /,
        *,
        guard: state_view.Guard | None = None,
        answer: list[JsonObject] | None = None,
    ) -> dict[str, int]:
        payload: JsonObject = {"mutations": mutations}
        if guard is not None and guard.expected is not None:
            payload["expected_generation_revision"] = guard.expected
        try:
            reply = client.call(
                "state.write",
                operation_id=_digest(
                    [batch_id, expected_revision, "state.write", _digest(payload)]
                ),
                payload=payload,
                expected_revision=expected_revision,
                batch_id=batch_id,
                timeout_seconds=WRITE_TIMEOUT_SECONDS,
            )
        except RuntimeClientError as exc:
            if exc.code == "store_busy":
                raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
            raise
        if answer is not None:
            answer.append(reply.result)
        generation = reply.result.get("generation_revision")
        if guard is not None and isinstance(generation, int):
            guard.expected = generation
        revisions = reply.result.get("revisions")
        return {
            path: revision
            for path, revision in (
                revisions if isinstance(revisions, dict) else {}
            ).items()
            if isinstance(revision, int)
        }

    return commit


class _SnapshotRead:
    """``state.read`` through ``runtime_client``, from one read snapshot of the store."""

    def __init__(self, repo: Path) -> None:
        self._client = _LazyClient(repo, keep=True)
        self._snapshot: str | None = None
        self._generation: int | None = None

    @property
    def generation_revision(self) -> int | None:
        return self._generation

    def __call__(
        self,
        collections: Sequence[str],
        paths: Sequence[str],
        revision: int | None,
        filter_: state_view.Filter | None = None,
        /,
    ) -> tuple[dict[str, JsonObject], int | None, dict[str, int]]:
        from harness.orchestration.runtime_client import (
            FILTER_PROTOCOL_MINOR,
            RuntimeClientError,
            read_state,
            read_state_pages,
        )

        payload: JsonObject = {
            "collections": list(collections),
            "paths": list(paths),
            "snapshot": self._snapshot or "open",
        }
        if filter_ is not None:
            payload["filter"] = filter_.payload()
        paged = (
            filter_ is None
            and not paths
            and bool(collections)
            and _PAGED_COLLECTIONS.issuperset(collections)
        )
        try:
            if paged:
                read = read_state_pages(
                    self._client,
                    payload,
                    operation_id=f"state.read-{uuid.uuid4().hex}",
                    timeout_seconds=READ_TIMEOUT_SECONDS,
                )
            else:
                read = read_state(
                    self._client,
                    payload,
                    operation_id=f"state.read-{uuid.uuid4().hex}",
                    timeout_seconds=READ_TIMEOUT_SECONDS,
                    requires_minor=FILTER_PROTOCOL_MINOR if filter_ is not None else 0,
                )
        except RuntimeClientError as exc:
            if exc.facts.get("reason") in {"snapshot_expired", "snapshot_limit"}:
                self._snapshot, self._generation = None, None
            if exc.code in {"store_busy", "revision_conflict"}:
                raise LedgerBusyError(exc.message, remedy=exc.remedy) from exc
            if exc.facts.get("reason") == "answer_too_large":
                raise state_view.AnswerTooLarge(exc.message) from exc
            raise
        if self._snapshot is None and read.snapshot is not None:
            self._snapshot = read.snapshot
            self._generation = read.generation_revision
        return (
            cast(dict[str, JsonObject], read.records),
            read.revision,
            {
                path: revision
                for path, revision in read.revisions.items()
                if isinstance(revision, int)
            },
        )

    def close(self) -> None:
        snapshot, self._snapshot, self._generation = self._snapshot, None, None
        if snapshot is None:
            self._client.release()
            return
        from harness.orchestration.runtime_client import RuntimeClientError

        try:
            self._client.call(
                "state.read",
                operation_id=f"state.read-{uuid.uuid4().hex}",
                payload={"snapshot": snapshot, "close": True},
                timeout_seconds=READ_TIMEOUT_SECONDS,
            )
        except RuntimeClientError:
            pass
        finally:
            self._client.release()


def _runtime_fetch(repo: Path) -> state_view.SnapshotFetch:
    """``state.read`` through ``runtime_client`` from one snapshot."""
    return _SnapshotRead(repo)


def _active_runtime_fetch(repo: Path) -> state_view.SnapshotFetch:
    """Resolve the active runtime fetch factory, honoring monkeypatches on ``ledger_ops._runtime_fetch``."""
    ledger_ops = sys.modules.get("harness.orchestration.ledger.ledger_ops")
    patched = getattr(ledger_ops, "_runtime_fetch", None)
    if callable(patched) and patched is not _runtime_fetch:
        return cast(state_view.SnapshotFetch, patched(repo))
    return _runtime_fetch(repo)


@contextmanager
def _store_unit(ledger: LifecycleLedger) -> Iterator[None]:
    """The store unit of one command: reads from the view, writes staged until a clean exit."""
    view = state_view.current_view()
    if view is not None and view.root != ledger.root:
        view = None
    if view is not None and view.unit is not None:
        yield
        return
    repo = ledger.repository()
    owned = view is None
    if view is None:
        view = state_view.StateView(ledger.root, _active_runtime_fetch(repo))
    else:
        view.refresh()
    unit = view.begin_unit(_runtime_commit(repo))
    with state_view.bind(view) if owned else nullcontext():
        try:
            yield
        except BaseException:
            unit.abort()
            raise
        unit.flush()


def persist_writes(ledger: LifecycleLedger) -> None:
    """Keep what the running ``_ledger_lock`` block wrote when the block raises next."""
    unit = state_view.current_unit()
    if unit is not None and unit.view.root == ledger.root:
        unit.persist()
