"""Python bridge to the Rust ``harness-runtime`` process (ADR 0019, ADR 0021).

The coordinator asks the runtime over a Unix domain socket, or on Windows over a named pipe, and
never writes state itself when the runtime is unavailable: an unreachable runtime is the typed
error ``runtime_unavailable``, not a fallback. Both transports carry the same frames, ``hello``
handshake, request envelope, error catalog, token check and retry. A request that loses its
transport is repeated with the same ``operation_id`` until its ``request_deadline``, so a lost
answer never becomes a second intent.

The closed vocabularies of the protocol live here next to the client. The ``systemFields.v1``
registry holds the same values, and ``native/harness-runtime/crates/contracts`` holds them on the
Rust side; a drift check in each language fails CI on any difference. Nothing here uses a
platform-only API at import time: ``_winapi`` is imported only where the named pipe is opened.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shlex
import socket
import stat
import struct
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from types import TracebackType
from typing import Protocol, cast

from ..errors import HarnessError
from .core.constants import FailureDomain
from .core.utils import JsonObject, _repo

# ADR 0021, section 3: the error codes the runtime answers with, then the client-side code for a
# runtime that does not answer.
RUNTIME_ERROR_CODES = (
    "protocol_unsupported",
    "unauthorized_peer",
    "malformed_request",
    "unknown_operation",
    "approval_mismatch",
    "revision_conflict",
    "store_busy",
    "lease_held",
    "fencing_mismatch",
    "idempotency_conflict",
    "not_found",
    "invariant_violation",
    "deadline_exceeded",
    "engine_unavailable",
    "policy_denied",
    "internal",
    "runtime_unavailable",
)
# The failure-domain taxonomy of ADR 0019.
FAILURE_DOMAINS = tuple(FailureDomain)
# The state of a row of the store's ``operations`` table (ADR 0021, section 4) and the state of the
# execution of a dispatch (ADR 0021, section 6): closed vocabularies of the registry.
OPERATION_STATES = ("intent", "committed", "failed")
EXECUTION_STATES = ("launching", "running", "stopping", "exited", "lost", "unknown")

# The protocol version this client speaks; the runtime accepts a common major (ADR 0021). Minor 1
# adds ``state.write``, ``state.validate`` and the registry vocabularies of the operations table;
# minor 2 adds ``execution.launch`` and ``execution.observe`` of the process supervisor (ADR 0022);
# minor 3 adds ``container.observe``, ``container.objects`` and ``container.remove`` of the
# container executor in the runtime (ADR 0022, section 4); minor 5 adds the writable recovery records
# of a batch, the feature ``state.recovery`` (ADR 0026); minor 6 adds the read-only
# ``qa.evidence.verify`` (``qa_evidence_verify`` of ADR 0021, section 7), the verdict on the stored QA
# evidence of a Release Gate pair; minor 7 adds the ``filter`` field of ``state.read``, the
# store-side selection of one batch or dispatch (ADR 0020, section 3); minor 8 adds
# ``worktree.create`` and ``worktree.remove``, the managed issue worktrees a sandboxed coordinator
# cannot create or remove itself (ADR 0038); minor 9 adds ``worktree.commit``, a commit in such a
# worktree whose git metadata the sandbox mounts read-only (ADR 0038, #1246); minor 10 adds the
# ``page`` field of ``state.read`` and the ``next`` field of its answer, the read of a collection
# larger than one frame a page at a time (ADR 0049).
PROTOCOL_VERSION = (1, 11)
# The protocol minor a filtered ``state.read`` needs (ADR 0020, section 3). A fixed floor, not
# ``PROTOCOL_VERSION[1]``: a later minor keeps it. The floor of the recovery records, minor 5, is
# ``RECOVERY_PROTOCOL`` in ``recovery_status/runtime.py``.
FILTER_PROTOCOL_MINOR = 7
# The protocol minor a paged ``state.read`` needs (ADR 0049), a fixed floor as the filter's.
PAGE_PROTOCOL_MINOR = 10
# The protocol minor for live autopilot control and read-only saga inspection (ADR 0054).
AUTOPILOT_PROTOCOL_MINOR = 11
# A paged read whose store moved between two of its pages starts again, at most this many times.
PAGE_READ_ATTEMPTS = 3
# The runtime operation that judges the stored QA evidence of a Release Gate pair.
QA_EVIDENCE_VERIFY = "qa.evidence.verify"
MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_SOCKET_PATH_BYTES = 100
_FRAME_HEADER = struct.Struct(">I")
# ADR 0021, section 4: the delay between two attempts of one request.
BACKOFF_START_SECONDS = 0.1
BACKOFF_CAP_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 30.0
# A Windows path with a drive (``C:\\``) or a UNC server (``\\\\server``), read as text so that
# every platform applies the same rule as the runtime.
_WINDOWS_ABSOLUTE = re.compile(r"[A-Za-z]:[\\/]|[\\/]{2}[^\\/]")
_NO_DIRECTORY_REMEDY = "set XDG_RUNTIME_DIR or LOCALAPPDATA to an absolute directory"
_UNSAFE_DIRECTORY_REMEDY = (
    "remove the runtime directory, or set XDG_RUNTIME_DIR to a private directory of this user, "
    "then restart harness-runtime"
)
_SAME_RELEASE_REMEDY = "update harness and harness-runtime to the same release"
_NO_RUNTIME_REMEDY = (
    "start the runtime with `harness-runtime serve --repo <repo>` outside the agent sandbox; the "
    "coordinator never writes state without it. In Claude Code the runtime-autostart hook starts "
    "it: read its warning and the journal it names"
)


def serve_command(repo_root: Path) -> str:
    """The shell command that starts the runtime of ``repo_root``, ready to copy."""
    return f"harness-runtime serve --repo {shlex.quote(str(repo_root.resolve()))}"


def init_command(repo_root: Path) -> str:
    """The shell command that gives ``repo_root``, a repository without orchestration state, its
    runtime store (ADR 0036); a human fills in the approval."""
    return (
        f"harness-runtime init --repo {shlex.quote(str(repo_root.resolve()))} "
        "--approved-by <human> --approved-at <RFC 3339> --reason <text>"
    )


class RuntimeClientError(HarnessError):
    """The runtime refused a request, or did not answer it.

    ``code`` is a member of ``RUNTIME_ERROR_CODES``, or ``invalid_response`` of ``read_state`` for
    an answer of the wrong shape. The first line of the remedy starts with
    ``[<code>]``, so a script can recognise the code without a change of the CLI error format.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        remedy: str,
        domain: str,
        retryable: bool = False,
        facts: JsonObject | None = None,
    ) -> None:
        """Keep the protocol error fields beside the message and the remedy."""
        super().__init__(message, remedy=f"[{code}] {remedy}")
        self.code = code
        self.domain = domain
        self.retryable = retryable
        self.facts: JsonObject = facts or {}


class _TransportFailure(Exception):
    """A connection that could not carry the request; the request is repeated."""


@dataclass(frozen=True)
class RuntimePaths:
    """Where one repository's runtime keeps its socket and its token; its runtime directory."""

    repo_id: str
    directory: Path
    socket: Path
    token: Path


@dataclass(frozen=True)
class RuntimeReply:
    """The answer to one request: what ``hello`` reported, and the result of the operation."""

    hello: JsonObject
    result: JsonObject
    revision: int | None


def _not_a_repository(repo_root: Path) -> RuntimeClientError:
    return RuntimeClientError(
        "runtime_unavailable",
        f"{repo_root} is not the root of a git working tree, so no runtime address exists for it",
        remedy="pass the root of the repository with --repo",
        domain=FailureDomain.ENVIRONMENT_PREPARATION,
    )


def git_common_dir(repo_root: Path) -> Path:
    """The absolute common git directory of a working tree root.

    ``.git`` itself, or, for a linked worktree, the directory its ``commondir`` file names.
    """
    dot_git = repo_root / ".git"
    if dot_git.is_dir():
        return dot_git.resolve()
    if dot_git.is_file():
        pointer = dot_git.read_text(encoding="utf-8").strip()
        if pointer.startswith("gitdir:"):
            git_dir = (repo_root / pointer.removeprefix("gitdir:").strip()).resolve()
            commondir = git_dir / "commondir"
            if commondir.is_file():
                return (
                    git_dir / commondir.read_text(encoding="utf-8").strip()
                ).resolve()
            return git_dir
    raise _not_a_repository(repo_root)


def repo_id(common_git_dir: PurePath) -> str:
    """The first 16 hex digits of the SHA-256 of the path of the common git directory."""
    return hashlib.sha256(os.fsencode(common_git_dir)).hexdigest()[:16]


def pipe_name(identity: str) -> str:
    """The Windows named pipe of a repository: ``\\\\.\\pipe\\harness-runtime-<repo-id>``."""
    return rf"\\.\pipe\harness-runtime-{identity}"


def runtime_directory(
    platform: str, xdg_runtime_dir: str | None, local_app_data: str | None, uid: int
) -> str | None:
    """The runtime directory of ADR 0021, section 2, the same pure rule as the runtime's.

    ``$XDG_RUNTIME_DIR/harness`` when the variable is absolute; otherwise ``/tmp/harness-<uid>``
    on Unix (the literal ``/tmp``, never ``TMPDIR``) and ``%LOCALAPPDATA%\\harness`` on Windows.
    ``None`` on Windows when neither variable is absolute.
    """
    return _transport_of(platform).runtime_directory(
        xdg_runtime_dir, local_app_data, uid
    )


def runtime_paths(
    repo_root: Path,
    environ: Mapping[str, str] | None = None,
    *,
    platform: str = sys.platform,
) -> RuntimePaths:
    """The socket (on Windows, the pipe) and the token of a repository's runtime (ADR 0021).

    The runtime directory is the one ``runtime_directory`` chooses: outside every repository, so
    a linked worktree and its main checkout reach one runtime. ``platform`` is a seam that lets
    a test read the Windows address on another system.
    """
    root = repo_root.resolve()
    identity = repo_id(git_common_dir(root))
    variables = os.environ if environ is None else environ
    chosen = runtime_directory(
        platform,
        variables.get("XDG_RUNTIME_DIR"),
        variables.get("LOCALAPPDATA"),
        os.getuid() if hasattr(os, "getuid") else 0,
    )
    if chosen is None:
        raise RuntimeClientError(
            "runtime_unavailable",
            "neither XDG_RUNTIME_DIR nor LOCALAPPDATA names an absolute runtime directory",
            remedy=_NO_DIRECTORY_REMEDY,
            domain=FailureDomain.ENVIRONMENT_PREPARATION,
        )
    directory = Path(chosen)
    return RuntimePaths(
        repo_id=identity,
        directory=directory,
        socket=_transport_of(platform).address(directory, identity),
        token=directory / f"{identity}.token",
    )


class _Transport(Protocol):
    """What ``_exchange`` needs of a connection: a Unix socket or a named pipe."""

    def sendall(self, data: bytes, /) -> None:
        """Write all of ``data``."""

    def recv(self, count: int, /) -> bytes:
        """Read up to ``count`` bytes; no bytes mean that the peer closed the connection."""

    def close(self) -> None:
        """Close the connection."""


def _read_exactly(connection: _Transport, count: int) -> bytes:
    chunks: list[bytes] = []
    while count:
        chunk = connection.recv(count)
        if not chunk:
            raise _TransportFailure("the runtime closed the connection")
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


def _exchange(connection: _Transport, request: JsonObject) -> JsonObject:
    """Write one frame and read one frame."""
    body = json.dumps(request, ensure_ascii=False).encode("utf-8")
    connection.sendall(_FRAME_HEADER.pack(len(body)) + body)
    (length,) = _FRAME_HEADER.unpack(_read_exactly(connection, _FRAME_HEADER.size))
    if length > MAX_FRAME_BYTES:
        raise RuntimeClientError(
            "internal",
            f"the runtime announced a frame of {length} bytes",
            remedy=_SAME_RELEASE_REMEDY,
            domain=FailureDomain.UNKNOWN,
        )
    try:
        answer = json.loads(_read_exactly(connection, length).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeClientError(
            "internal",
            "the runtime sent a response that is not JSON",
            remedy=_SAME_RELEASE_REMEDY,
            domain=FailureDomain.UNKNOWN,
        ) from exc
    if not isinstance(answer, dict):
        raise RuntimeClientError(
            "internal",
            "the runtime sent a response that is not a JSON object",
            remedy=_SAME_RELEASE_REMEDY,
            domain=FailureDomain.UNKNOWN,
        )
    return cast(JsonObject, answer)


_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_BUSY = 231
_ERROR_IO_PENDING = 997
_ERROR_OPERATION_ABORTED = 995
_WAIT_OBJECT_0 = 0
_ERROR_SEM_TIMEOUT = 121
# ``CreateFile`` flags that let the server identify this client but not impersonate it, so a
# process that took the pipe name cannot act as the user: SECURITY_SQOS_PRESENT and
# SECURITY_IDENTIFICATION (``_winapi`` does not export them).
_SQOS_IDENTIFICATION = 0x00100000 | 0x00010000


class _Overlapped(Protocol):
    """The part of ``_winapi.Overlapped`` that the named pipe uses."""

    event: int

    def GetOverlappedResult(self, wait: bool, /) -> tuple[int, int]:
        """The bytes moved and the error code of the operation; with ``wait``, wait for its end."""

    def cancel(self) -> None:
        """Cancel the operation."""

    def getbuffer(self) -> bytes | None:
        """The bytes of a finished read."""


class _PipeApi(Protocol):
    """The ``_winapi`` constants and functions that the named pipe uses.

    The module ``_winapi`` itself fits, so only the Windows-only ``_windows_pipe_api`` names it
    and a test can hand the pipe a fake.
    """

    GENERIC_READ: int
    GENERIC_WRITE: int
    NULL: int
    OPEN_EXISTING: int
    FILE_FLAG_OVERLAPPED: int
    INFINITE: int

    def CreateFile(
        self,
        file_name: str,
        desired_access: int,
        share_mode: int,
        security_attributes: int,
        creation_disposition: int,
        flags_and_attributes: int,
        template_file: int,
        /,
    ) -> int:
        """Open the pipe; a busy pipe raises ``OSError`` with ``winerror`` 231."""

    def WaitNamedPipe(self, name: str, timeout: int, /) -> None:
        """Wait up to ``timeout`` milliseconds until an instance of the pipe is free."""

    def WriteFile(
        self, handle: int, buffer: bytes | memoryview, /, overlapped: bool = False
    ) -> tuple[_Overlapped, int]:
        """Start a write; the error code is 997 while the write is pending."""

    def ReadFile(
        self, handle: int, size: int, /, overlapped: bool = False
    ) -> tuple[_Overlapped, int]:
        """Start a read; the error code is 997 while the read is pending."""

    def WaitForMultipleObjects(
        self, handles: list[int], wait_all: bool, milliseconds: int, /
    ) -> int:
        """Wait for an event; 0 means the first handle was signalled."""

    def CloseHandle(self, handle: int, /) -> None:
        """Close a handle."""


def _windows_pipe_api() -> _PipeApi:
    """The real Win32 API; the only place that names ``_winapi``, which exists on Windows only."""
    import _winapi

    return cast(_PipeApi, _winapi)


class _PipeConnection:
    """One end of a named pipe with overlapped I/O, bounded by a time limit for each operation.

    It has the three methods of a socket that the protocol code uses. ``remaining`` returns the
    seconds an operation may still take (zero or less once the limit has passed), or ``None``
    for no limit. Pattern of ``multiprocessing.connection.PipeConnection``. The Win32 API is a
    parameter, so the class works, and is tested, on every platform; without ``api`` it is the
    real one.
    """

    def __init__(
        self,
        handle: int,
        remaining: Callable[[], float | None],
        api: _PipeApi | None = None,
    ) -> None:
        """Wrap an open overlapped pipe handle; closing the wrapper closes the handle."""
        self._handle: int | None = handle
        self._remaining = remaining
        self._api = _windows_pipe_api() if api is None else api

    @classmethod
    def open(
        cls,
        name: str,
        remaining: Callable[[], float | None],
        api: _PipeApi | None = None,
    ) -> _PipeConnection:
        """Connect to the pipe ``name``, waiting while every instance is busy."""
        api = _windows_pipe_api() if api is None else api
        while True:
            try:
                handle = api.CreateFile(
                    name,
                    api.GENERIC_READ | api.GENERIC_WRITE,
                    0,
                    api.NULL,
                    api.OPEN_EXISTING,
                    api.FILE_FLAG_OVERLAPPED | _SQOS_IDENTIFICATION,
                    api.NULL,
                )
                return cls(handle, remaining, api)
            except OSError as exc:
                if getattr(exc, "winerror", None) != _ERROR_PIPE_BUSY:
                    raise
            limit = remaining()
            if limit is not None and limit <= 0:
                raise TimeoutError(f"the pipe {name} stayed busy")
            # An instance that is free is taken at once; the wait is cut short to look again.
            wait_ms = 500 if limit is None else max(1, min(int(limit * 1000), 500))
            try:
                api.WaitNamedPipe(name, wait_ms)
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (
                    _ERROR_PIPE_BUSY,
                    _ERROR_SEM_TIMEOUT,
                ):
                    raise

    def _wait(self, event: int) -> bool:
        """Whether the operation behind ``event`` ended before the time limit."""
        limit = self._remaining()
        if limit is None:
            milliseconds = self._api.INFINITE
        elif limit <= 0:
            return False
        else:
            milliseconds = max(1, int(limit * 1000))
        return (
            self._api.WaitForMultipleObjects([event], False, milliseconds)
            == _WAIT_OBJECT_0
        )

    def sendall(self, data: bytes, /) -> None:
        """Write all of ``data`` or raise ``OSError``; a write past the limit is a timeout."""
        view = memoryview(data)
        while view:
            overlapped, error = self._api.WriteFile(
                self._open_handle(), view, overlapped=True
            )
            self._finish(overlapped, error)
            written, error = overlapped.GetOverlappedResult(True)
            if error == _ERROR_OPERATION_ABORTED:
                raise TimeoutError("the runtime did not take the request in time")
            view = view[written:]

    def recv(self, count: int, /) -> bytes:
        """Read at most ``count`` bytes; ``b""`` means the runtime closed the pipe."""
        try:
            overlapped, error = self._api.ReadFile(
                self._open_handle(), count, overlapped=True
            )
            self._finish(overlapped, error)
            _, error = overlapped.GetOverlappedResult(True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == _ERROR_BROKEN_PIPE:
                return b""
            raise
        if error == _ERROR_OPERATION_ABORTED:
            raise TimeoutError("the runtime did not answer in time")
        return bytes(overlapped.getbuffer() or b"")

    def _finish(self, overlapped: _Overlapped, error: int) -> None:
        """Wait for a started operation; past the limit, cancel it.

        The caller then collects the result with ``GetOverlappedResult(True)``, which returns
        as soon as the cancelled operation has ended, so no buffer is freed under the kernel.
        """
        try:
            if error == _ERROR_IO_PENDING and not self._wait(overlapped.event):
                overlapped.cancel()
        except BaseException:
            overlapped.cancel()
            raise

    def _open_handle(self) -> int:
        if self._handle is None:
            raise OSError("the pipe is closed")
        return self._handle

    def close(self) -> None:
        """Close the pipe handle; closing twice is harmless."""
        handle, self._handle = self._handle, None
        if handle is not None:
            self._api.CloseHandle(handle)

    def __enter__(self) -> _PipeConnection:
        """Use the connection as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection."""
        self.close()


def _typed_error(response: Mapping[str, object]) -> RuntimeClientError:
    """The runtime's ``error`` object as a typed error; unknown fields are ignored."""
    raw = response.get("error")
    error = cast(JsonObject, raw) if isinstance(raw, dict) else {}
    code = error.get("code")
    domain = error.get("domain")
    facts = error.get("facts")
    message = str(error.get("message") or "the runtime refused the request")
    remedy = str(error.get("remedy") or "see the runtime log")
    if code not in RUNTIME_ERROR_CODES:
        message = f"{message} (the runtime sent the unknown error code {code!r})"
        code = "internal"
    return RuntimeClientError(
        str(code),
        message,
        remedy=remedy,
        domain=str(domain) if domain in FAILURE_DOMAINS else FailureDomain.UNKNOWN,
        retryable=error.get("retryable") is True,
        facts=cast(JsonObject, facts) if isinstance(facts, dict) else None,
    )


def _require_minor(greeting: JsonObject, requires_minor: int) -> None:
    """Refuse a request that needs a protocol minor the runtime did not negotiate.

    A runtime older than the request would answer ``malformed_request`` for the field it never
    learned; the negotiated minor turns that into ``protocol_unsupported`` with the remedy to
    update the runtime (ADR 0020, section 3)."""
    if requires_minor <= 0:
        return
    hello = greeting.get("result")
    protocol = hello.get("protocol") if isinstance(hello, dict) else None
    minor = protocol.get("minor") if isinstance(protocol, dict) else None
    if isinstance(minor, int) and minor < requires_minor:
        raise RuntimeClientError(
            "protocol_unsupported",
            f"the runtime negotiated protocol 1.{minor}, but this request needs 1.{requires_minor}",
            remedy="update harness-runtime to the release that serves this request, then run it again",
            domain=FailureDomain.TOOLING,
            facts={"negotiated_minor": minor, "required_minor": requires_minor},
        )


class _TransportKind(Protocol):
    """The transport of one platform: where its runtime listens, and how a client gets there."""

    def runtime_directory(
        self, xdg_runtime_dir: str | None, local_app_data: str | None, uid: int
    ) -> str | None:
        """The runtime directory of ADR 0021, section 2, or ``None`` when none is absolute."""

    def address(self, directory: Path, identity: str) -> Path:
        """The address the runtime of the repository ``identity`` listens on."""

    def check_directory(self, directory: Path) -> None:
        """Trust the runtime directory before its token, or refuse it."""

    def prepare(self, directory: Path) -> None:
        """Refuse a connection this platform cannot make, before the token is read."""

    def connect(self, address: Path, remaining: Callable[[], float]) -> _Transport:
        """Open a connection; ``remaining`` returns the seconds the operation may still take."""


class _UnixSocket:
    """A Unix domain socket in a runtime directory that belongs to this user only."""

    def runtime_directory(
        self, xdg_runtime_dir: str | None, local_app_data: str | None, uid: int
    ) -> str | None:
        """``$XDG_RUNTIME_DIR/harness`` when the variable is absolute, else ``/tmp/harness-<uid>``."""
        if xdg_runtime_dir and xdg_runtime_dir.startswith("/"):
            return str(PurePosixPath(xdg_runtime_dir) / "harness")
        return f"/tmp/harness-{uid}"

    def address(self, directory: Path, identity: str) -> Path:
        """``<directory>/<repo-id>.sock``, within the socket path limit."""
        sock = directory / f"{identity}.sock"
        if len(os.fsencode(sock)) > MAX_SOCKET_PATH_BYTES:
            raise RuntimeClientError(
                "runtime_unavailable",
                f"the socket path {sock} is longer than {MAX_SOCKET_PATH_BYTES} bytes",
                remedy="set XDG_RUNTIME_DIR to a shorter absolute directory and restart the runtime",
                domain=FailureDomain.ENVIRONMENT_PREPARATION,
            )
        return sock

    def check_directory(self, directory: Path) -> None:
        """A directory of this user that no one else may open. Another user could create
        ``/tmp/harness-<uid>`` first and pose as the runtime (ADR 0021, section 2). A missing
        directory is a runtime that does not run yet."""
        try:
            info = os.lstat(directory)
        except FileNotFoundError as exc:
            raise _TransportFailure(
                f"the runtime directory {directory} does not exist"
            ) from exc
        except OSError as exc:
            raise _TransportFailure(
                f"cannot read the runtime directory: {exc}"
            ) from exc
        problem = (
            "is a symbolic link"
            if stat.S_ISLNK(info.st_mode)
            else "is not a directory"
            if not stat.S_ISDIR(info.st_mode)
            else "ownership cannot be verified on this platform"
            if not hasattr(os, "getuid")
            else "belongs to another user"
            if info.st_uid != os.getuid()
            else "is open to the group or to others"
            if info.st_mode & 0o077
            else None
        )
        if problem:
            raise RuntimeClientError(
                "unauthorized_peer",
                f"the runtime directory {directory} {problem}; its token is not trusted",
                remedy=_UNSAFE_DIRECTORY_REMEDY,
                domain=FailureDomain.POLICY,
            )

    @staticmethod
    def _address_family() -> socket.AddressFamily:
        if not hasattr(socket, "AF_UNIX"):
            raise RuntimeClientError(
                "runtime_unavailable",
                "this platform has no Unix domain sockets",
                remedy="run the coordinator on Linux or macOS",
                domain=FailureDomain.ENVIRONMENT_PREPARATION,
            )
        family: socket.AddressFamily = socket.AF_UNIX
        return family

    def prepare(self, directory: Path) -> None:
        """A platform without Unix domain sockets, or an untrusted directory, is refused."""
        self._address_family()
        self.check_directory(directory)

    def connect(self, address: Path, remaining: Callable[[], float]) -> _Transport:
        """A socket whose connect and later operations time out with the time left."""
        connection = socket.socket(self._address_family(), socket.SOCK_STREAM)
        try:
            connection.settimeout(max(remaining(), 0.001))
            connection.connect(str(address))
        except BaseException:
            connection.close()
            raise
        return connection


class _NamedPipe:
    """A Windows named pipe; its DACL, not the runtime directory, protects it."""

    def runtime_directory(
        self, xdg_runtime_dir: str | None, local_app_data: str | None, uid: int
    ) -> str | None:
        """The first absolute of ``XDG_RUNTIME_DIR`` and ``LOCALAPPDATA``, plus ``\\harness``."""
        for base in (xdg_runtime_dir, local_app_data):
            if base and _WINDOWS_ABSOLUTE.match(base):
                return base.rstrip("\\/") + "\\harness"
        return None

    def address(self, directory: Path, identity: str) -> Path:
        """The pipe of ``pipe_name``; a pipe name is no file path, so no path limit applies."""
        return Path(pipe_name(identity))

    def check_directory(self, directory: Path) -> None:
        """Nothing to check: no POSIX owner or mode bits here; the DACL of the pipe protects it."""

    def prepare(self, directory: Path) -> None:
        """Nothing to refuse: every Windows has named pipes."""

    def connect(self, address: Path, remaining: Callable[[], float]) -> _Transport:
        """The pipe, waiting while every instance is busy."""
        return _PipeConnection.open(str(address), remaining)


_UNIX_SOCKET = _UnixSocket()
_NAMED_PIPE = _NamedPipe()


def _transport_of(platform: str) -> _TransportKind:
    """The transport of ``platform``, a value of ``sys.platform``: the one platform switch.

    It is looked up at each use, not at import, so a test can switch ``sys.platform``."""
    return _NAMED_PIPE if platform == "win32" else _UNIX_SOCKET


def _check_directory(directory: Path) -> None:
    """Trust the runtime directory before its token: a directory of this user that no one else
    may open (ADR 0021, section 2). Windows has no such check; the DACL of the pipe protects it."""
    _transport_of(sys.platform).check_directory(directory)


class RuntimeClient:
    """Asks ``harness-runtime`` for one operation, repeating it while the transport fails.

    Each request opens its own connection, unless the client is used as a context manager: then
    the requests until the exit share one connection after one ``hello``. A lost transport closes
    that connection, and the repeat of the request opens a new one."""

    def __init__(
        self,
        repo_root: Path,
        *,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Resolve the runtime address of ``repo_root``; the clock and sleep are replaceable."""
        self.repo_root = repo_root.resolve()
        self.paths = runtime_paths(self.repo_root, environ)
        self._clock = clock
        self._sleep = sleep
        # The deadline of the request in flight; the transport reads it for every operation.
        self._deadline = 0.0
        self._keeps = False
        self._kept: tuple[_Transport, JsonObject] | None = None

    def __enter__(self) -> RuntimeClient:
        """Keep one connection, and its ``hello``, for the requests until the exit."""
        self._keeps = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._keeps = False
        if self._kept is not None:
            connection, _ = self._kept
            self._kept = None
            connection.close()

    def call(
        self,
        operation: str,
        *,
        operation_id: str,
        payload: JsonObject | None = None,
        expected_revision: int | None = None,
        batch_id: str | None = None,
        fencing_token: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        requires_minor: int = 0,
    ) -> RuntimeReply:
        """Send one request until it is answered or its ``request_deadline`` passes.

        Every attempt carries the same ``operation_id`` and the same ``request_deadline``. Only a
        lost transport is repeated, with a delay from 100 ms to 5 s; an error the runtime answered
        with is raised as it is. ``batch_id`` names the batch of a mutation, ``fencing_token`` the
        QA lane lease a QA run holds. ``requires_minor`` is the protocol minor the request needs: a
        runtime that negotiated an older minor is refused with ``protocol_unsupported`` before the
        request is sent, instead of answering ``malformed_request`` for a field it never learned.
        """
        deadline = self._clock() + timeout_seconds
        request: JsonObject = {
            "protocol_version": {
                "major": PROTOCOL_VERSION[0],
                "minor": PROTOCOL_VERSION[1],
            },
            "operation_id": operation_id,
            "operation": operation,
            "request_deadline": int(deadline * 1000),
        }
        if payload is not None:
            request["payload"] = payload
        if expected_revision is not None:
            request["expected_revision"] = expected_revision
        if batch_id is not None:
            request["batch_id"] = batch_id
        if fencing_token is not None:
            request["fencing_token"] = fencing_token
        delay = BACKOFF_START_SECONDS
        while True:
            try:
                return self._attempt(request, deadline, requires_minor)
            except _TransportFailure as failure:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    raise self._unavailable(str(failure)) from failure
                self._sleep(min(delay, remaining))
                delay = min(delay * 2, BACKOFF_CAP_SECONDS)

    def _unavailable(self, reason: str) -> RuntimeClientError:
        return RuntimeClientError(
            "runtime_unavailable",
            f"harness-runtime does not answer on {self.paths.socket}: {reason}",
            remedy=_NO_RUNTIME_REMEDY,
            domain=FailureDomain.INFRASTRUCTURE,
            retryable=True,
        )

    def _attempt(
        self, request: JsonObject, deadline: float, requires_minor: int = 0
    ) -> RuntimeReply:
        """The request over the kept connection, or over a new one after ``hello``."""
        self._deadline = deadline
        connection, greeting = self._kept or self._open(request, deadline)
        self._kept = None
        keep = False
        try:
            _require_minor(greeting, requires_minor)
            if isinstance(connection, socket.socket):
                connection.settimeout(max(deadline - self._clock(), 0.001))
            answer = _exchange(connection, request)
            keep = self._keeps
        except OSError as exc:
            raise _TransportFailure(str(exc)) from exc
        finally:
            if keep:
                self._kept = (connection, greeting)
            else:
                connection.close()
        if answer.get("status") != "ok":
            raise _typed_error(answer)
        hello = greeting.get("result")
        result = answer.get("result")
        revision = answer.get("revision")
        return RuntimeReply(
            hello=cast(JsonObject, hello) if isinstance(hello, dict) else {},
            result=cast(JsonObject, result) if isinstance(result, dict) else {},
            revision=revision if isinstance(revision, int) else None,
        )

    def _open(
        self, request: JsonObject, deadline: float
    ) -> tuple[_Transport, JsonObject]:
        """A new connection after ``hello`` with the token, and the answer to ``hello``."""
        _transport_of(sys.platform).prepare(self.paths.directory)
        try:
            token = self.paths.token.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise _TransportFailure(f"cannot read the token file: {exc}") from exc
        if not token:
            raise _TransportFailure("the token file is empty")
        try:
            connection = self._connect(deadline)
        except OSError as exc:
            raise _TransportFailure(str(exc)) from exc
        try:
            greeting = _exchange(connection, self._hello(request, token))
            if greeting.get("status") != "ok":
                raise _typed_error(greeting)
        except OSError as exc:
            connection.close()
            raise _TransportFailure(str(exc)) from exc
        except BaseException:
            connection.close()
            raise
        return connection, greeting

    def _connect(self, deadline: float) -> _Transport:
        """Open the transport of this platform; every operation obeys ``deadline``."""
        self._deadline = deadline
        # A kept pipe obeys the deadline of the request in flight, not of the first one.
        return _transport_of(sys.platform).connect(
            self.paths.socket, lambda: self._deadline - self._clock()
        )

    def _hello(self, request: JsonObject, token: str) -> JsonObject:
        major, minor = PROTOCOL_VERSION
        version = {"major": major, "minor": minor}
        return {
            "protocol_version": version,
            "operation_id": f"{request['operation_id']}.hello",
            "operation": "hello",
            "request_deadline": request["request_deadline"],
            "payload": {
                "protocol": {"min": version, "max": version},
                "client_version": "harness-coordinator",
                "repo_root": str(self.repo_root),
                "token": token,
            },
        }


class _StateCaller(Protocol):
    """What ``read_state`` needs of a client: ``RuntimeClient`` or a wrapper of it."""

    def call(
        self,
        operation: str,
        *,
        operation_id: str,
        payload: JsonObject | None = None,
        timeout_seconds: float,
        requires_minor: int = 0,
    ) -> RuntimeReply: ...


@dataclass(frozen=True)
class StateRead:
    """A checked answer to ``state.read``: the records and their revisions by path."""

    records: dict[str, object]
    revisions: dict[str, object]
    snapshot: str | None
    generation_revision: int | None
    revision: int | None


def read_state(
    client: _StateCaller,
    payload: JsonObject,
    *,
    operation_id: str,
    timeout_seconds: float,
    requires_minor: int = 0,
) -> StateRead:
    """``state.read`` through ``client``; an answer of another shape is never an empty store.

    ``records`` must be an object; ``revisions`` and ``snapshot``, when present, an object and a
    string. Any other answer raises ``RuntimeClientError`` with the client-side code
    ``invalid_response``. An answer with an empty ``records`` object is an empty store.
    """
    return _state_read(
        client.call(
            "state.read",
            operation_id=operation_id,
            payload=payload,
            timeout_seconds=timeout_seconds,
            requires_minor=requires_minor,
        )
    )


def _state_read(reply: RuntimeReply) -> StateRead:
    """The checked answer of one ``state.read`` reply; see ``read_state``."""
    records = reply.result.get("records")
    revisions = reply.result.get("revisions", {})
    snapshot = reply.result.get("snapshot")
    if (
        not isinstance(records, dict)
        or not isinstance(revisions, dict)
        or (snapshot is not None and not isinstance(snapshot, str))
    ):
        raise RuntimeClientError(
            "invalid_response",
            "the runtime answered state.read with a malformed result",
            remedy="update harness and harness-runtime to one release, then read again",
            domain=FailureDomain.TOOLING,
        )
    generation = reply.result.get("generation_revision")
    return StateRead(
        records=records,
        revisions=revisions,
        snapshot=snapshot,
        generation_revision=generation if isinstance(generation, int) else None,
        revision=reply.revision,
    )


def runtime_status(args: argparse.Namespace) -> JsonObject:
    """``runtime status``: the state of the repository's runtime, read-only."""
    client = RuntimeClient(_repo(args))
    reply = client.call(
        "status",
        operation_id=f"status-{client.paths.repo_id}",
        timeout_seconds=float(args.timeout),
    )
    protocol = reply.hello.get("protocol")
    return {
        "socket": str(client.paths.socket),
        "protocol": protocol,
        "server_version": reply.hello.get("server_version"),
        "store_id": reply.hello.get("store_id"),
        "features": reply.hello.get("features"),
        "runtime": reply.result,
    }


def _default_base_branch(repo: Path) -> str:
    """Resolve ``base_branch`` from ``.harness/project.json`` (fallback ``"master"``)."""
    project_json = repo / ".harness" / "project.json"
    try:
        data = json.loads(project_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "master"
    if isinstance(data, dict):
        branch = data.get("base_branch")
        if isinstance(branch, str) and branch.strip():
            return branch.strip()
    return "master"


def autopilot_start(args: argparse.Namespace) -> JsonObject:
    """``pilot start``: start an ``epic_autopilot`` run on the repository's runtime."""
    repo = _repo(args)
    client = RuntimeClient(repo)
    tickets: list[object] = []
    tickets_file = getattr(args, "tickets_file", None)
    if tickets_file:
        try:
            raw = json.loads(Path(str(tickets_file)).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HarnessError(
                f"cannot read tickets file {tickets_file!r}: {exc}",
                remedy="pass a readable path to a valid JSON file containing an array of tickets",
            ) from exc
        if not isinstance(raw, list):
            raise HarnessError(
                "tickets file must contain a JSON array",
                remedy="pass a JSON file containing an array of ticket descriptors",
            )
        tickets = raw
    base_branch_arg = getattr(args, "base_branch", None)
    base_branch = (
        str(base_branch_arg)
        if isinstance(base_branch_arg, str) and base_branch_arg.strip()
        else _default_base_branch(repo)
    )
    payload: JsonObject = {
        "epic_id": str(args.epic),
        "integration_branch": str(args.integration_branch),
        "base_branch": base_branch,
        "tickets": tickets,
    }
    worker_cmd = getattr(args, "worker_command", None)
    if worker_cmd:
        parsed_cmd = shlex.split(str(worker_cmd), posix=(os.name != "nt"))
        if parsed_cmd:
            payload["worker_command"] = parsed_cmd
    reply = client.call(
        "autopilot.start",
        operation_id=f"pilot-start-{args.epic}-{uuid.uuid4().hex[:8]}",
        payload=payload,
        timeout_seconds=float(args.timeout),
        requires_minor=AUTOPILOT_PROTOCOL_MINOR,
    )
    return reply.result


def autopilot_status(args: argparse.Namespace) -> JsonObject:
    """``pilot status``: read current/last ``auto_pilot`` run status from the runtime."""
    client = RuntimeClient(_repo(args))
    reply = client.call(
        "autopilot.status",
        operation_id=f"pilot-status-{client.paths.repo_id}-{uuid.uuid4().hex[:8]}",
        timeout_seconds=float(args.timeout),
        requires_minor=AUTOPILOT_PROTOCOL_MINOR,
    )
    return reply.result


def autopilot_stop(args: argparse.Namespace) -> JsonObject:
    """``pilot stop``: request graceful stop of the active ``auto_pilot`` epic run."""
    client = RuntimeClient(_repo(args))
    reply = client.call(
        "autopilot.stop",
        operation_id=f"pilot-stop-{client.paths.repo_id}-{uuid.uuid4().hex[:8]}",
        timeout_seconds=float(args.timeout),
        requires_minor=AUTOPILOT_PROTOCOL_MINOR,
    )
    return reply.result


pilot_start = autopilot_start
pilot_status = autopilot_status
pilot_stop = autopilot_stop


def saga_status(args: argparse.Namespace) -> JsonObject:
    """``saga status``: read-only inspection of ``saga_steps`` across all seven contours."""
    client = RuntimeClient(_repo(args))
    payload: JsonObject = {}
    if getattr(args, "saga_id", None):
        payload["saga_id"] = str(args.saga_id)
    if getattr(args, "contour", None):
        payload["contour"] = str(args.contour)
    reply = client.call(
        "saga.status",
        operation_id=f"saga-status-{client.paths.repo_id}-{uuid.uuid4().hex[:8]}",
        payload=payload,
        timeout_seconds=float(args.timeout),
        requires_minor=AUTOPILOT_PROTOCOL_MINOR,
    )
    return reply.result


def read_state_pages(
    client: _StateCaller,
    payload: JsonObject,
    *,
    operation_id: str,
    timeout_seconds: float,
    page_limit: int | None = None,
) -> StateRead:
    """``state.read`` of the collections of ``payload`` a page at a time (ADR 0049).

    Each page is one request with ``page``; the answer's ``next`` names the path the next page
    reads on from, so a collection larger than one frame is read whole. A ``"snapshot": "open"``
    of ``payload`` is opened by the first page, and the later pages name that snapshot. Each page
    outside a snapshot is a read transaction of its own: when the revision of a later page differs
    from the first, the store moved between them and the read starts again, at most
    ``PAGE_READ_ATTEMPTS`` times, then raises a retryable ``revision_conflict``. A runtime that
    negotiated a minor older than ``PAGE_PROTOCOL_MINOR`` is read in one request, as before."""
    for _ in range(PAGE_READ_ATTEMPTS):
        try:
            pages = _read_pages(
                client,
                payload,
                operation_id,
                timeout_seconds,
                page_limit=page_limit,
            )
        except RuntimeClientError as exc:
            if (
                exc.code == "protocol_unsupported"
                and exc.facts.get("required_minor") == PAGE_PROTOCOL_MINOR
            ):
                return read_state(
                    client,
                    payload,
                    operation_id=operation_id,
                    timeout_seconds=timeout_seconds,
                )
            raise
        if pages is not None:
            return pages
    raise RuntimeClientError(
        "revision_conflict",
        f"the store changed between the pages of {PAGE_READ_ATTEMPTS} paged reads",
        remedy="read again",
        domain=FailureDomain.INFRASTRUCTURE,
        retryable=True,
    )


def _read_pages(
    client: _StateCaller,
    payload: JsonObject,
    operation_id: str,
    timeout_seconds: float,
    *,
    page_limit: int | None = None,
) -> StateRead | None:
    """Every page of one paged read, or ``None`` when the store moved between two pages."""
    records: dict[str, object] = {}
    revisions: dict[str, object] = {}
    first: StateRead | None = None
    after: str | None = None
    for number in itertools.count(1):
        page: JsonObject = {}
        if after is not None:
            page["after"] = after
        if page_limit is not None:
            page["limit"] = page_limit
        request: JsonObject = {**payload, "page": page}
        if first is not None and first.snapshot is not None:
            request["snapshot"] = first.snapshot
        reply = client.call(
            "state.read",
            operation_id=f"{operation_id}.page-{number}",
            payload=request,
            timeout_seconds=timeout_seconds,
            requires_minor=PAGE_PROTOCOL_MINOR,
        )
        read = _state_read(reply)
        if first is None:
            first = read
        elif read.revision != first.revision:
            return None
        records.update(read.records)
        revisions.update(read.revisions)
        following = reply.result.get("next")
        if not isinstance(following, str):
            break
        after = following
    assert first is not None
    return StateRead(
        records=records,
        revisions=revisions,
        snapshot=first.snapshot,
        generation_revision=first.generation_revision,
        revision=first.revision,
    )
