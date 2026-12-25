"""Application service for building redacted batch log zip archives."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from ..domain.batch_logs import BatchLogArchive, BatchLogInvalid
from ..domain.worker_steps import valid_dispatch_id

BatchLogsBuilder = Callable[[Path, str], BatchLogArchive]


class BatchLogsQuery:
    """Validates the batch id and builds the redacted zip archive off the event loop."""

    def __init__(self, repo: Path, builder: BatchLogsBuilder) -> None:
        self._repo = repo
        self._builder = builder

    async def archive(self, batch_id: str) -> BatchLogArchive:
        if not valid_dispatch_id(batch_id):
            raise BatchLogInvalid(f"invalid batch id: {batch_id!r}")
        return await asyncio.to_thread(self._builder, self._repo, batch_id)
