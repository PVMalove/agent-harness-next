"""Shared lock-free ledger/runtime-store record reader for console infrastructure."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

from harness.json_types import JsonObject
from harness.orchestration.core.constants import STATE_REL
from harness.orchestration.ledger.repository import open_state_repository
from harness.orchestration.runtime_client import (
    RuntimeClient,
    RuntimeClientError,
    StateRead,
    read_state,
)


class _StateReader(Protocol):
    def __call__(
        self,
        client: RuntimeClient,
        payload: JsonObject,
        *,
        operation_id: str,
        timeout_seconds: float,
    ) -> StateRead: ...


def read_store_records(
    repo: Path,
    paths: Sequence[str],
    *,
    operation_prefix: str,
    timeout_seconds: float,
    unavailable_error: type[Exception],
    client_factory: Callable[[Path], RuntimeClient] = RuntimeClient,
    state_reader: _StateReader = read_state,
) -> dict[str, Mapping[str, object]]:
    """Read existing JSON-object ledger records at ``paths`` without acquiring the ledger lock.

    In the runtime-store epoch (ADR 0020) reads go through ``state.read`` and translate
    ``RuntimeClientError`` into ``unavailable_error``; otherwise records are read leniently from
    the selected file generation.
    """
    state = repo / STATE_REL
    state_repo = open_state_repository(state)
    if state_repo.is_runtime_store:
        try:
            raw = state_reader(
                client_factory(repo),
                {"collections": [], "paths": list(paths)},
                operation_id=f"{operation_prefix}-{uuid.uuid4().hex}",
                timeout_seconds=timeout_seconds,
            ).records
        except RuntimeClientError as exc:
            raise unavailable_error(f"{exc.code}: {exc.message}") from None
        return {
            path: record
            for path, record in raw.items()
            if path in paths and isinstance(record, dict)
        }
    return dict(
        state_repo.read_named_records(
            repo,
            paths,
            operation_prefix=operation_prefix,
            unavailable_error="",
            timeout_seconds=timeout_seconds,
            client_factory=client_factory,
            state_reader=state_reader,
        )
    )
