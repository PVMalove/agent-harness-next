"""The default job executor: runs catalog commands via native asyncio subprocesses (0 threads)."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from io import IncrementalNewlineDecoder
from pathlib import Path

from ...kernel.process_tree import (
    CommandCancelled,
    WindowsJobObject,
    _CANCEL_GRACE_SECONDS,
    _POLL_SECONDS,
    is_windows,
)

_READ_CHUNK_BYTES = 65536


def _attach_windows_job(
    process: asyncio.subprocess.Process,
) -> WindowsJobObject | None:
    """Attach a Windows Job Object to the underlying Popen handle when available."""
    if not is_windows():
        return None
    transport = getattr(process, "_transport", None)
    popen = (
        transport.get_extra_info("subprocess")
        if transport is not None and hasattr(transport, "get_extra_info")
        else None
    )
    if not isinstance(popen, subprocess.Popen):
        return None
    try:
        return WindowsJobObject(popen)
    except OSError:
        return None


async def _stop_process_tree(
    process: asyncio.subprocess.Process,
    job_object: WindowsJobObject | None,
    *,
    force: bool,
) -> None:
    """Stop the command and its descendants softly (SIGTERM) or forcibly (SIGKILL / taskkill)."""
    if sys.platform == "win32":
        if job_object is not None and job_object.terminate():
            return
        with contextlib.suppress(OSError, TimeoutError):
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(killer.wait(), timeout=5)
            if killer.returncode == 0:
                return
        with contextlib.suppress(OSError):
            process.kill()
        return

    try:
        os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
    except OSError:
        with contextlib.suppress(OSError):
            (process.kill if force else process.terminate)()


async def _drain_stream(
    stream: asyncio.StreamReader,
    channel: str,
    on_output: Callable[[str, str], None],
) -> None:
    decoder = IncrementalNewlineDecoder(
        codecs.getincrementaldecoder("utf-8")("replace"), translate=True
    )
    while chunk := await stream.read(_READ_CHUNK_BYTES):
        text = decoder.decode(chunk)
        if text:
            on_output(channel, text)
    tail = decoder.decode(b"", final=True)
    if tail:
        on_output(channel, tail)


async def run_command(
    argv: Sequence[str],
    *,
    cwd: Path,
    on_output: Callable[[str, str], None],
    cancel_event: threading.Event,
) -> int:
    """Execute `argv` without occupying worker threads; streams UTF-8 stdout/stderr and honours cancel."""
    if not argv:
        raise ValueError("command argv must not be empty")
    child_env = dict(os.environ)
    child_env.setdefault("PYTHONUTF8", "1")
    child_env.setdefault("PYTHONUNBUFFERED", "1")

    process = await asyncio.create_subprocess_exec(
        argv[0],
        *argv[1:],
        cwd=cwd,
        env=child_env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=sys.platform != "win32",
    )
    assert process.stdout is not None and process.stderr is not None
    job_object = _attach_windows_job(process)
    stdout_task = asyncio.create_task(
        _drain_stream(process.stdout, "stdout", on_output)
    )
    stderr_task = asyncio.create_task(
        _drain_stream(process.stderr, "stderr", on_output)
    )
    wait_task = asyncio.create_task(process.wait())
    completion = asyncio.gather(stdout_task, stderr_task, wait_task)

    cancelled = False
    try:
        while not completion.done():
            if cancel_event.is_set():
                cancelled = True
                await _stop_process_tree(process, job_object, force=False)
                try:
                    await asyncio.wait_for(
                        asyncio.shield(completion), timeout=_CANCEL_GRACE_SECONDS
                    )
                except TimeoutError:
                    await _stop_process_tree(process, job_object, force=True)
                    await completion
                raise CommandCancelled
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    asyncio.shield(completion), timeout=_POLL_SECONDS
                )
        await completion
        if cancelled:
            raise CommandCancelled
        return int(process.returncode or 0)
    except asyncio.CancelledError:
        if process.returncode is None:
            await _stop_process_tree(process, job_object, force=True)
        for task in (stdout_task, stderr_task, wait_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(
            stdout_task, stderr_task, wait_task, return_exceptions=True
        )
        raise
    finally:
        if job_object is not None:
            job_object.close()
