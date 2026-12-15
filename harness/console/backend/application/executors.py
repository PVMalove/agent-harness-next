"""Bounded thread-pool bulkhead isolating slow/external blocking calls from fast UI reads."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")

# Cap concurrent slow external calls (CLI advisor, online health, tracker) so they can never
# starve the default asyncio thread pool used by live WebSocket streams and local UI snapshots.
DEFAULT_SLOW_POOL_WORKERS = 4


class BlockingPool:
    """Dedicated bounded ThreadPoolExecutor with explicit shutdown."""

    def __init__(
        self,
        *,
        max_workers: int = DEFAULT_SLOW_POOL_WORKERS,
        name: str = "console-slow",
    ) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix=name
        )

    async def run(self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        loop = asyncio.get_running_loop()
        call = functools.partial(fn, *args, **kwargs)
        return await loop.run_in_executor(self._executor, call)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


async def run_blocking(
    pool: BlockingPool | None,
    fn: Callable[P, R],
    *args: P.args,
    **kwargs: P.kwargs,
) -> R:
    """Run blocking `fn` on `pool` when configured, otherwise on the default asyncio thread pool."""
    if pool is not None:
        return await pool.run(fn, *args, **kwargs)
    return await asyncio.to_thread(fn, *args, **kwargs)
