#!/usr/bin/env python3
"""Standalone external ACP adapter for a Google Antigravity CLI (``agy``) worker.

Install through harness init/adopt/update with backend-orchestration. The coordinator invokes
``antigravity_worker.py dispatch [--extra-prompt-file F] [--dry-run] --repo <main repo> --brief <brief>``
in the worker checkout. Only stdlib is required.

The adapter runs ``agy acp --stdio`` over NDJSON JSON-RPC 2.0 on stdio without a TTY (never
``--dangerously-skip-permissions``), verifies or sets the resolved model via ``session/set_model``,
proves native write access with ``worker_write_probe.py`` in the same session before sending the
task prompt, and filters every ``session/request_permission`` callback deterministically against
``brief["allowed_tools"]`` and the exact canonical ``report_staging_path`` for read-only roles.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe
    from harness.adapters.worker_common import Brief, Liveness as Liveness, WorkerExited
elif __name__ == "__main__":
    sys.dont_write_bytecode = True
    # `python -I` leaves the script directory out of sys.path; the sibling modules live there.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import modern_web_guidance  # type: ignore[import-not-found]
    import skill_session  # type: ignore[import-not-found]
    import worker_common  # type: ignore[import-not-found]
    import worker_write_probe  # type: ignore[import-not-found]
    from worker_common import Brief, Liveness as Liveness, WorkerExited
else:
    from harness.adapters import modern_web_guidance, skill_session, worker_common, worker_write_probe
    from harness.adapters.worker_common import Brief, Liveness as Liveness, WorkerExited

STARTUP_CHECK_SECONDS = 20
WRITE_PROBE_TIMEOUT_SECONDS = 45
POST_READY_CHECK_SECONDS = 3
STDERR_TAIL_LINES = 40
ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA = (
    "b859759a-4b6c-4b96-a11e-b1c9715f6a28",
    "antigravity-write-probe-unverified",
)
ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_REMEDY = (
    "inspect the redacted probe diagnostics (exit_code, tool_output, cli_message), "
    "disable Antigravity terminal sandbox or grant write access to the reported "
    "worktree, inbox, and .git directories for the selected --agy-bin profile, "
    "and retry the dispatch"
)


class WriteProbeError(ValueError):
    """Raised when the Antigravity ACP write-probe turn fails or stays unverified."""


HARNESS_WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
ANTIGRAVITY_WRITE_TOOLS = frozenset({"write_file", "edit_file"})
ANTIGRAVITY_SHELL_TOOLS = frozenset({"run_command"})
ANTIGRAVITY_READ_TOOLS = frozenset(
    {"read_file", "list_dir", "grep_search", "find_by_name"}
)

HARNESS_TO_ANTIGRAVITY_TOOLS: dict[str, tuple[str, ...]] = {
    "Read": ("read_file", "list_dir"),
    "Grep": ("grep_search",),
    "Glob": ("find_by_name",),
    "Bash": ("run_command",),
    "Edit": ("edit_file",),
    "MultiEdit": ("edit_file",),
    "Write": ("write_file",),
    "NotebookEdit": ("edit_file", "write_file"),
}

ALL_KNOWN_ANTIGRAVITY_TOOLS: tuple[str, ...] = (
    "read_file",
    "list_dir",
    "grep_search",
    "find_by_name",
    "run_command",
    "edit_file",
    "write_file",
    "search_web",
)

DEVELOPER_SKILL_RELATIVE = worker_common.DEVELOPER_SKILL_RELATIVE
DEVELOPER_SKILL_INSTRUCTION = worker_common.DEVELOPER_SKILL_INSTRUCTION
CONTRACT_ROLES_RELATIVE = worker_common.CONTRACT_ROLES_RELATIVE
CONTRACT_RULES_RELATIVE = worker_common.CONTRACT_RULES_RELATIVE
CONTRACT_INSTRUCTION = worker_common.CONTRACT_INSTRUCTION

HOST_START = worker_common.HOST_START
CONTAINER_START = worker_common.CONTAINER_START
WORK = worker_common.WORK
HOST_END = worker_common.HOST_END
HOST_CONTEXT = worker_common.HOST_CONTEXT
CONTAINER_END = worker_common.CONTAINER_END
PROMPT = HOST_START + WORK + HOST_END
CONTAINER_PROMPT = CONTAINER_START + WORK + CONTAINER_END


class Job(TypedDict):
    binary: NotRequired[str]
    add_directories: NotRequired[list[str]]
    command: NotRequired[list[str]]
    sandbox: NotRequired[bool]
    probe: str
    prompt: str
    brief: Brief
    worktree: str
    # The hook core of the project that checks every permission request.
    guard: str
    skill_session: NotRequired[str]


def in_container() -> bool:
    """The container executor sets ``HARNESS_EXECUTOR=docker`` (ADR 0025)."""
    return (
        os.environ.get(skill_session.EXECUTOR_ENV) == skill_session.CONTAINER_EXECUTOR
    )


def supervised(brief: Brief) -> bool:
    """The runtime launches only briefs with an ``execution`` section."""
    return isinstance(brief.get("execution"), dict)


def is_read_only(brief: Brief) -> bool:
    """True when the brief grants no file-writing harness tools."""
    allowed = brief.get("allowed_tools", [])
    if not isinstance(allowed, list):
        return True
    return not any(
        isinstance(tool, str) and tool.split("(", 1)[0].strip() in HARNESS_WRITE_TOOLS
        for tool in allowed
    )


def allowed_antigravity_tools(brief: Brief) -> frozenset[str]:
    """Map ``brief["allowed_tools"]`` to native Antigravity tool names."""
    allowed_raw = brief.get("allowed_tools", [])
    mapped: set[str] = set()
    if isinstance(allowed_raw, list):
        for raw in allowed_raw:
            if not isinstance(raw, str):
                continue
            base = raw.split("(", 1)[0].strip()
            if base in HARNESS_TO_ANTIGRAVITY_TOOLS:
                mapped.update(HARNESS_TO_ANTIGRAVITY_TOOLS[base])
            elif base in ALL_KNOWN_ANTIGRAVITY_TOOLS:
                mapped.add(base)
    return frozenset(mapped)


def resolve_agy(requested: str) -> str:
    """Locate ``agy`` on PATH or verify an explicit path."""
    if "/" in requested or "\\" in requested:
        candidate = Path(requested)
        if not candidate.is_file():
            raise ValueError(f"Antigravity CLI executable not found: {requested}")
        return str(candidate)
    found = shutil.which(requested)
    if found is None:
        local = Path.home() / ".local" / "bin" / requested
        if local.is_file():
            return str(local)
        raise ValueError(f"Antigravity CLI executable {requested!r} not found on PATH")
    return found


def check_directories(brief: Brief) -> list[Path]:
    """Extra writable directories requested by the brief's runtime-access plan."""
    directories: list[Path] = []
    plan = brief.get("runtime_access") or {}
    requirements = plan.get("filesystem")
    if isinstance(requirements, list):
        for entry in requirements:
            if (
                isinstance(entry, dict)
                and entry.get("resource") == "cache"
                and entry.get("access") == "write"
                and isinstance(path := entry.get("path"), str)
            ):
                directories.append(Path(path))
    return directories


def log_path(brief: Brief) -> Path:
    return worker_common.log_path(brief)


def write_receipt(path: Path | None, payload: dict[str, object]) -> None:
    worker_common.write_receipt(path, payload)


def exit_status(code: int) -> int:
    return worker_common.exit_status(code)


def emit_event(event: dict[str, str]) -> None:
    worker_common.emit_event(event)


def build_prompt(
    brief: Brief,
    brief_path: Path,
    repo: Path,
    worktree: Path,
    sha: str,
    *,
    mwg_cli: modern_web_guidance.InstalledCli | None = None,
) -> str:
    return worker_common.build_worker_prompt(
        brief,
        brief_path,
        repo,
        worktree,
        sha,
        container=in_container(),
        include_foreground_rule=True,
        adapter_file=Path(__file__),
        mwg_cli=mwg_cli,
    )


def native_write_probe(brief: Brief, worktree: Path, directories: list[Path]) -> str:
    """Build the native shell write probe command verified inside the ACP session."""
    writer = not is_read_only(brief)
    targets = worker_write_probe.write_targets(
        worktree, Path(brief["report_staging_path"]).parent, directories, writer=writer
    )
    return shlex.join(
        [
            sys.executable,
            str(Path(__file__).with_name("worker_write_probe.py").resolve()),
            *targets,
        ]
    )


def worker_command(
    brief: Brief,
    binary: str,
    *,
    add_directories: list[Path] | None = None,
    sandbox: bool = False,
) -> list[str]:
    """Build the ``agy acp --stdio`` argv. Never passes ``--dangerously-skip-permissions``."""
    del brief
    command = [binary, "acp", "--stdio"]
    if sandbox:
        command.append("--sandbox")
    seen: set[str] = set()
    for directory in add_directories or ():
        item = str(directory)
        if item not in seen:
            seen.add(item)
            command.extend(["--add-dir", item])
    return command


def _extract_tool_name(tool_call: dict[str, object]) -> str:
    raw = tool_call.get("name")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    tool_call_id = tool_call.get("toolCallId")
    if isinstance(tool_call_id, str) and "__" in tool_call_id:
        return tool_call_id.split("__", 1)[0].strip()
    return ""


def _extract_shell_command(tool_call: dict[str, object]) -> str:
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict):
        for key in ("CommandLine", "command", "cmd"):
            val = raw_input.get(key)
            if isinstance(val, str):
                return val
    args = tool_call.get("args")
    if isinstance(args, dict):
        for key in ("CommandLine", "command", "cmd"):
            val = args.get(key)
            if isinstance(val, str):
                return val
    title = tool_call.get("title")
    return title.strip() if isinstance(title, str) else ""


def _extract_tool_paths(tool_call: dict[str, object]) -> list[str]:
    found: list[str] = []
    for container_key in ("rawInput", "args"):
        container = tool_call.get(container_key)
        if isinstance(container, dict):
            for key in ("Path", "file_path", "path", "TargetFile"):
                val = container.get(key)
                if isinstance(val, str) and val.strip():
                    found.append(val.strip())
    locations = tool_call.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if (
                isinstance(loc, dict)
                and isinstance(p := loc.get("path"), str)
                and p.strip()
            ):
                found.append(p.strip())
    content = tool_call.get("content")
    if isinstance(content, list):
        for item in content:
            if (
                isinstance(item, dict)
                and isinstance(p := item.get("path"), str)
                and p.strip()
            ):
                found.append(p.strip())
    return found


def _is_exact_staging_path(candidate: str, staging: Path, worktree: Path) -> bool:
    raw = Path(candidate)
    path = raw if raw.is_absolute() else worktree / raw
    if path.is_symlink():
        return False
    staging_parents = set(staging.parents)
    for ancestor in path.parents:
        if ancestor not in staging_parents and ancestor.is_symlink():
            return False
    try:
        resolved_path = path.resolve()
        resolved_staging = staging.resolve()
    except OSError:
        return False
    return resolved_path == resolved_staging and path.name == staging.name


def _writes_only_report(
    tool_call: dict[str, object], brief: Brief, worktree: Path
) -> bool:
    """Whether the brief itself names the only file the call writes: the staged report."""
    staging = Path(brief["report_staging_path"])
    paths = _extract_tool_paths(tool_call)
    return bool(paths) and all(
        _is_exact_staging_path(path, staging, worktree) for path in paths
    )


def _select_permission_option(
    params: dict[str, object], *, allow: bool
) -> dict[str, object]:
    options = params.get("options")
    preferred = "proceed_once" if allow else "cancel"
    fallback_kinds = (
        ("allow_once",) if allow else ("reject_once", "reject_always", "cancel")
    )
    chosen = preferred
    if isinstance(options, list):
        ids = [
            opt.get("optionId")
            for opt in options
            if isinstance(opt, dict) and isinstance(opt.get("optionId"), str)
        ]
        if preferred not in ids:
            for opt in options:
                if (
                    isinstance(opt, dict)
                    and opt.get("kind") in fallback_kinds
                    and isinstance(opt_id := opt.get("optionId"), str)
                ):
                    chosen = opt_id
                    break
    return {"outcome": {"outcome": "selected", "optionId": chosen}}


def hook_events(
    tool_call: dict[str, object], tool_name: str, brief: Brief, worktree: Path
) -> list[dict[str, object]]:
    """The tool call as the ``PreToolUse`` events of Antigravity, one per target file."""
    raw = tool_call.get("rawInput") or tool_call.get("args")
    fields: dict[str, object] = dict(raw) if isinstance(raw, dict) else {}
    inputs = [fields]
    if tool_name in ANTIGRAVITY_WRITE_TOOLS | {"read_file"} and "Path" not in fields:
        paths = dict.fromkeys(_extract_tool_paths(tool_call))
        inputs = [{**fields, "Path": path} for path in paths] or inputs
    return [
        {
            "hookEventName": "PreToolUse",
            "conversationId": brief["dispatch_id"],
            "workspacePaths": [str(worktree)],
            "cwd": str(worktree),
            "toolCall": {"name": tool_name, "args": item},
        }
        for item in inputs
    ]


def ask_hooks(
    tool_call: dict[str, object],
    brief: Brief,
    worktree: Path,
    guard: Path,
    *,
    attended: bool = False,
) -> worker_common.HookAnswer:
    """What the project hooks decide about the tool call. The staged report lies outside the
    worktree they protect."""
    tool_name = _extract_tool_name(tool_call)
    if tool_name in ANTIGRAVITY_WRITE_TOOLS and _writes_only_report(
        tool_call, brief, worktree
    ):
        return worker_common.HookAnswer(reason="report staging write allowed")
    return worker_common.ask_hooks(
        guard,
        "antigravity",
        hook_events(tool_call, tool_name, brief, worktree),
        worktree,
        brief["dispatch_id"],
        attended=attended,
    )


def evaluate_permission(
    params: dict[str, object],
    brief: Brief,
    worktree: Path,
    guard: Path,
    *,
    probe_command: str | None = None,
) -> tuple[bool, str, str]:
    """Deterministically decide a ``session/request_permission`` callback: the brief decides which
    tools the role has, the project hooks decide what they may do."""
    tool_call = params.get("toolCall")
    if not isinstance(tool_call, dict):
        return False, "unknown", "permission request missing toolCall object"
    tool_name = _extract_tool_name(tool_call)
    if not tool_name:
        return False, "unknown", "permission request missing tool name"
    allowed = allowed_antigravity_tools(brief)
    if probe_command is not None:
        if tool_name not in ANTIGRAVITY_SHELL_TOOLS:
            return False, tool_name, f"probe turn denied non-shell tool {tool_name!r}"
        cmd = _extract_shell_command(tool_call)
        if cmd != probe_command:
            return (
                False,
                tool_name,
                "probe turn denied shell command that does not match write probe",
            )
        return True, tool_name, "probe command allowed"

    if is_read_only(brief) and tool_name in ANTIGRAVITY_WRITE_TOOLS:
        paths = _extract_tool_paths(tool_call)
        staging = Path(brief["report_staging_path"])
        if not paths:
            return (
                False,
                tool_name,
                f"read-only role denied {tool_name}: no target path supplied",
            )
        for candidate in paths:
            if not _is_exact_staging_path(candidate, staging, worktree):
                return (
                    False,
                    tool_name,
                    f"read-only role denied {tool_name}: target path is outside report_staging_path or uses a symlink",
                )
        return True, tool_name, "read-only report staging write allowed"

    if tool_name not in allowed:
        return False, tool_name, f"tool {tool_name!r} is not in brief allowed_tools"
    allow, reason = ask_hooks(tool_call, brief, worktree, guard)
    return (
        allow == "allow",
        tool_name,
        reason or "allowed by the brief and the project hooks",
    )


def _format_tool_summary(
    tool_call: dict[str, object], tool_name: str, worktree: Path
) -> str:
    """Return a compact, redacted argument summary for an ACP tool call."""
    if tool_name in ANTIGRAVITY_SHELL_TOOLS:
        cmd = _extract_shell_command(tool_call)
        return (
            worker_write_probe.safe_detail(cmd, limit=240, keep_head=True)
            if cmd
            else ""
        )
    paths = _extract_tool_paths(tool_call)
    if paths:
        raw = paths[0]
        try:
            candidate = Path(raw)
            if candidate.is_absolute():
                resolved_wt = worktree.resolve()
                resolved_p = candidate.resolve()
                raw = (
                    resolved_p.relative_to(resolved_wt).as_posix()
                    if resolved_p.is_relative_to(resolved_wt)
                    else raw
                )
        except (OSError, ValueError):
            pass
        return worker_write_probe.safe_detail(raw, limit=240, keep_head=True)
    for container_key in ("rawInput", "args"):
        container = tool_call.get(container_key)
        if isinstance(container, dict):
            for key in ("Query", "Pattern", "query", "pattern", "SearchPath", "Path"):
                val = container.get(key)
                if isinstance(val, str) and val.strip():
                    return worker_write_probe.safe_detail(
                        val.strip(), limit=240, keep_head=True
                    )
    title = tool_call.get("title")
    if isinstance(title, str) and title.strip() and title.strip() != tool_name:
        return worker_write_probe.safe_detail(title.strip(), limit=240, keep_head=True)
    return ""


def _extract_tool_output(update: dict[str, object]) -> str:
    """Extract a bounded, redacted text output from an ACP tool_call_update."""
    raw_output = update.get("rawOutput")
    text = ""
    if isinstance(raw_output, str):
        text = raw_output
    elif isinstance(raw_output, dict):
        for key in ("output", "stdout", "stderr", "content", "text", "error"):
            val = raw_output.get(key)
            if isinstance(val, str) and val.strip():
                text = val
                break
        if not text:
            code = raw_output.get("exit_code")
            if isinstance(code, int):
                text = f"exit_code={code}"
    if not text:
        text = _extract_update_text(update.get("content"))
    text = text.strip()
    if not text:
        return ""
    return worker_write_probe.safe_detail(text, limit=1200, keep_head=True)


def _extract_update_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
        inner = content.get("content")
        if isinstance(inner, dict) and isinstance(inner_text := inner.get("text"), str):
            return inner_text
        if isinstance(inner, str):
            return inner
    if isinstance(content, list):
        parts = [_extract_update_text(item) for item in content]
        return "\n".join(part for part in parts if part)
    return ""


def _forward_stderr(
    process: subprocess.Popen[str], tail: collections.deque[str]
) -> None:
    if process.stderr is None:
        return
    for line in process.stderr:
        tail.append(line)
        sys.stderr.write(line)
        sys.stderr.flush()


class AcpTimeoutError(ValueError):
    """ACP JSON-RPC call exceeded its timeout, preserving method name and stderr tail."""

    def __init__(
        self,
        message: str,
        *,
        method: str,
        timeout: float | None,
        stderr_tail: str = "",
        startup: bool = False,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.timeout = timeout
        self.stderr_tail = stderr_tail
        self.startup = startup


class AcpClient:
    """Stdlib NDJSON JSON-RPC 2.0 client for ``agy acp --stdio``."""

    def __init__(self, command: list[str], cwd: Path) -> None:
        self.process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.messages: queue.Queue[str | None] = queue.Queue()
        self.stderr_tail: collections.deque[str] = collections.deque(
            maxlen=STDERR_TAIL_LINES
        )
        self.sequence = 0
        threading.Thread(target=self._read_stdout, daemon=True).start()
        self._stderr_thread = threading.Thread(
            target=_forward_stderr, args=(self.process, self.stderr_tail), daemon=True
        )
        self._stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.process.stdout is not None
        try:
            for line in self.process.stdout:
                self.messages.put(line)
        finally:
            self.messages.put(None)

    def send(self, message: dict[str, object]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def receive(
        self,
        timeout: float | None = None,
        *,
        method: str | None = None,
        original_timeout: float | None = None,
    ) -> dict[str, object]:
        try:
            line = self.messages.get(timeout=timeout)
        except queue.Empty as exc:
            detail = worker_write_probe.safe_detail("".join(list(self.stderr_tail)))
            shown_timeout = (
                original_timeout if original_timeout is not None else timeout
            )
            label = method or "rpc"
            elapsed = f" after {shown_timeout:g}s" if shown_timeout is not None else ""
            message = f"native ACP runtime timed out waiting for {label}{elapsed}"
            if detail:
                message = f"{message}; stderr: {detail}"
            raise AcpTimeoutError(
                message,
                method=label,
                timeout=shown_timeout,
                stderr_tail=detail,
                startup=label in {"initialize", "session/new", "session/set_model"},
            ) from exc
        if line is None:
            code = self.process.wait(timeout=2)
            self._stderr_thread.join(timeout=1)
            detail = "".join(self.stderr_tail)
            raise WorkerExited(code, detail)
        try:
            message = json.loads(line)
        except ValueError as exc:
            try:
                code = self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                raise ValueError(
                    "native ACP runtime returned invalid JSON: "
                    + worker_write_probe.safe_detail(line[:500])
                ) from exc
            raise WorkerExited(code, line[:500]) from exc
        if not isinstance(message, dict):
            raise ValueError("native ACP runtime message must be a JSON object")
        return cast(dict[str, object], message)

    def request(
        self,
        method: str,
        params: dict[str, object],
        *,
        timeout: float | None = STARTUP_CHECK_SECONDS,
        on_notification: Callable[[dict[str, object]], None] | None = None,
        on_request: Callable[[dict[str, object]], dict[str, object] | None]
        | None = None,
    ) -> dict[str, object]:
        self.sequence += 1
        request_id = self.sequence
        self.send(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            remaining = (
                None if deadline is None else max(0.0, deadline - time.monotonic())
            )
            message = self.receive(remaining, method=method, original_timeout=timeout)
            if "method" in message and "id" in message:
                response_result = (
                    on_request(message) if on_request is not None else None
                )
                if response_result is not None:
                    self.send(
                        {
                            "jsonrpc": "2.0",
                            "id": message["id"],
                            "result": response_result,
                        }
                    )
                else:
                    self.send(
                        {
                            "jsonrpc": "2.0",
                            "id": message["id"],
                            "error": {
                                "code": -32601,
                                "message": "Unattended worker grants no unsupported request",
                            },
                        }
                    )
                continue
            if "method" in message:
                if on_notification is not None:
                    on_notification(message)
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                detail = worker_write_probe.safe_detail(str(message["error"]))
                raise ValueError(f"{method} refused: {detail}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise ValueError(f"{method} returned no result object")
            return cast(dict[str, object], result)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)


def _extract_observed_model(session_result: dict[str, object]) -> str:
    models = session_result.get("models")
    if isinstance(models, dict) and isinstance(
        current := models.get("currentModelId"), str
    ):
        return current.strip()
    model = session_result.get("model")
    if isinstance(model, str):
        return model.strip()
    return ""


def _run_probe_turn(
    client: AcpClient,
    session_id: str,
    brief: Brief,
    worktree: Path,
    guard: Path,
    probe_command: str,
) -> None:
    """Run ``worker_write_probe.py`` inside the live ACP session before the task prompt."""
    probe_called = False
    probe_verified = False
    probe_refusal: list[str] = []
    observed_tools: list[str] = []
    probe_outputs: list[str] = []
    probe_messages: list[str] = []

    def handle_request(message: dict[str, object]) -> dict[str, object] | None:
        if message.get("method") != "session/request_permission":
            return None
        params = message.get("params")
        if not isinstance(params, dict):
            probe_refusal.append("invalid permission request during probe")
            return {"outcome": {"outcome": "selected", "optionId": "cancel"}}
        allow, _tool_name, reason = evaluate_permission(
            params, brief, worktree, guard, probe_command=probe_command
        )
        if not allow:
            probe_refusal.append(reason)
            return _select_permission_option(params, allow=False)
        nonlocal probe_called
        probe_called = True
        return _select_permission_option(params, allow=True)

    def handle_notification(message: dict[str, object]) -> None:
        nonlocal probe_called, probe_verified
        if message.get("method") != "session/update":
            return
        params = message.get("params")
        if not isinstance(params, dict):
            return
        update = params.get("update")
        if not isinstance(update, dict):
            return
        update_type = update.get("sessionUpdate")
        if update_type == "agent_message_chunk":
            chunk = _extract_update_text(update.get("content"))
            if chunk and len(probe_messages) < 32:
                probe_messages.append(chunk)
        elif update_type == "tool_call":
            tool_name = _extract_tool_name(update)
            if (
                tool_name
                and tool_name not in observed_tools
                and len(observed_tools) < 8
            ):
                observed_tools.append(tool_name)
            if tool_name in ANTIGRAVITY_SHELL_TOOLS:
                probe_called = True
        elif update_type == "tool_call_update":
            text = _extract_update_text(update.get("content"))
            raw_output = update.get("rawOutput")
            exit_code: int | None = None
            if isinstance(raw_output, str):
                text = f"{text}\n{raw_output}" if text else raw_output
            elif isinstance(raw_output, dict):
                raw_code = raw_output.get("exit_code")
                if isinstance(raw_code, int) and not isinstance(raw_code, bool):
                    exit_code = raw_code
                for key in ("stdout", "stderr", "output", "text"):
                    val = raw_output.get(key)
                    if isinstance(val, str):
                        text = f"{text}\n{val}" if text else val
            lines = text.splitlines()
            if (
                worker_write_probe.SUCCESS in lines
                and update.get("status") != "failed"
                and (exit_code is None or exit_code == 0)
            ):
                probe_verified = True
            for line in lines:
                if line.startswith("write probe refused: "):
                    probe_refusal.append(line)
            if text.strip():
                probe_outputs.append(worker_write_probe.safe_detail(text, limit=300))
            failed_exit = exit_code is not None and exit_code != 0
            if (update.get("status") == "failed" or failed_exit) and not probe_refusal:
                detail = (
                    worker_write_probe.safe_detail(text, limit=300)
                    or "tool_call_update failed"
                )
                if failed_exit:
                    probe_refusal.append(f"exit_code={exit_code}: {detail}")
                else:
                    probe_refusal.append(detail)

    probe_prompt = (
        "Run exactly this command once using your native run_command tool. "
        "Then end this turn.\n" + probe_command
    )
    turn_result = client.request(
        "session/prompt",
        {"sessionId": session_id, "prompt": [{"type": "text", "text": probe_prompt}]},
        timeout=WRITE_PROBE_TIMEOUT_SECONDS,
        on_notification=handle_notification,
        on_request=handle_request,
    )
    if probe_refusal:
        detail = worker_write_probe.safe_detail(
            "; ".join(probe_refusal), limit=1000, keep_head=True
        )
        raise WriteProbeError(f"native write probe failed: {detail}")
    if not probe_called or not probe_verified:
        diag: list[str] = [
            f"probe_called={probe_called}",
            f"probe_verified={probe_verified}",
        ]
        stop_reason = turn_result.get("stopReason")
        if isinstance(stop_reason, str) and stop_reason:
            diag.append(f"stop_reason={stop_reason!r}")
        if observed_tools:
            diag.append(f"tools={','.join(observed_tools)}")
        if probe_outputs:
            diag.append(f"tool_output={probe_outputs[-1]!r}")
        if probe_messages:
            joined = worker_write_probe.safe_detail(
                "".join(probe_messages), limit=300, keep_head=True
            )
            if joined:
                diag.append(f"cli_message={joined!r}")
        raise WriteProbeError(
            "Antigravity CLI did not prove native write access via worker_write_probe.py "
            f"({'; '.join(diag)})"
        )


def serve_turn(
    job: Job,
    *,
    emit: Callable[[dict[str, str]], None] | None,
    receipt: Path | None,
) -> int:
    """Serve one ACP worker session: handshake, model selection, write probe, and task turn."""
    client: AcpClient | None = None
    try:
        brief = job["brief"]
        worktree = Path(job["worktree"])
        if "binary" in job:
            add_dirs = [Path(item) for item in job.get("add_directories", [])]
            command = worker_command(
                brief,
                job["binary"],
                add_directories=add_dirs,
                sandbox=bool(job.get("sandbox", False)),
            )
        else:
            command = list(job.get("command", []))

        client = AcpClient(command, worktree)
        client.request(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": {}},
            timeout=STARTUP_CHECK_SECONDS,
        )
        session = client.request(
            "session/new",
            {"cwd": str(worktree), "mcpServers": []},
            timeout=STARTUP_CHECK_SECONDS,
        )
        session_id = session.get("sessionId")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("native session/new returned no sessionId")
        observed_model = _extract_observed_model(session)
        expected_model = brief["resolved_model"]
        if observed_model != expected_model:
            set_res = client.request(
                "session/set_model",
                {"sessionId": session_id, "modelId": expected_model},
                timeout=STARTUP_CHECK_SECONDS,
            )
            observed_after = _extract_observed_model(set_res) or expected_model
            observed_model = observed_after
        if observed_model != expected_model:
            raise ValueError(
                f"native session model mismatch: expected {expected_model!r}, got {observed_model!r}"
            )
        returned_cwd = session.get("cwd")
        if returned_cwd is not None:
            if (
                not isinstance(returned_cwd, str)
                or Path(returned_cwd).resolve() != worktree.resolve()
            ):
                raise ValueError(f"native session/new cwd mismatch: {returned_cwd!r}")

        guard = Path(job["guard"])
        _run_probe_turn(client, session_id, brief, worktree, guard, job["probe"])

        evidence = {
            "source": "session/new",
            "session_id": session_id,
            "model": observed_model,
            "cwd": str(worktree),
        }
        if in_container():
            print(
                json.dumps(
                    {"type": "system", "subtype": "init", "model": observed_model}
                ),
                flush=True,
            )
        write_receipt(receipt, {"ready": True, "evidence": evidence})
        if emit is not None:
            emit({"kind": "system", "text": "Runtime session connected"})

        task_prompt = job["prompt"]
        if not in_container():
            task_prompt += (
                "\nNative runtime evidence for THIS worker session (not a separate probe):\n"
                + json.dumps(evidence)
                + "\nUse this observed model identity for your own mandatory "
                "self-report. Still probe Git in your actual CWD and stop on any mismatch.\n"
            )

        pending_tools: dict[str, str] = {}
        last_output_chunks: list[str] = []

        def handle_task_request(message: dict[str, object]) -> dict[str, object] | None:
            if message.get("method") != "session/request_permission":
                return None
            params = message.get("params")
            if not isinstance(params, dict):
                reason = "permission request missing params"
                if emit is not None:
                    last_output_chunks.clear()
                    emit({"kind": "permission", "text": reason})
                return {"outcome": {"outcome": "selected", "optionId": "cancel"}}
            allow, tool_name, reason = evaluate_permission(
                params, brief, worktree, guard
            )
            if not allow:
                safe_reason = worker_write_probe.safe_detail(reason)
                if emit is not None:
                    last_output_chunks.clear()
                    emit({"kind": "permission", "text": safe_reason})
                print(
                    f"antigravity worker permission denied ({tool_name}): {safe_reason}",
                    file=sys.stderr,
                    flush=True,
                )
                return _select_permission_option(params, allow=False)
            return _select_permission_option(params, allow=True)

        def handle_task_notification(message: dict[str, object]) -> None:
            if message.get("method") != "session/update":
                return
            params = message.get("params")
            if not isinstance(params, dict):
                return
            update = params.get("update")
            if not isinstance(update, dict):
                return
            update_type = update.get("sessionUpdate")
            if update_type == "agent_thought_chunk":
                return
            if update_type == "agent_message_chunk":
                text = _extract_update_text(update.get("content"))
                if not text:
                    return
                last_output_chunks.append(text)
                if emit is None:
                    print(text, end="", flush=True)
                else:
                    emit({"kind": "output", "text": text})
            elif emit is not None and update_type == "tool_call":
                last_output_chunks.clear()
                tool_name = _extract_tool_name(update)
                if tool_name:
                    call_id = update.get("toolCallId")
                    if isinstance(call_id, str) and call_id:
                        pending_tools[call_id] = tool_name
                    summary = _format_tool_summary(update, tool_name, worktree)
                    emit(
                        {
                            "kind": "tool",
                            "text": f"{tool_name}: {summary}" if summary else tool_name,
                        }
                    )
            elif emit is not None and update_type == "tool_call_update":
                status = update.get("status")
                if isinstance(status, str) and status in ("completed", "failed"):
                    last_output_chunks.clear()
                    call_id = update.get("toolCallId")
                    remembered = (
                        pending_tools.pop(call_id, "")
                        if isinstance(call_id, str) and call_id
                        else ""
                    )
                    tool_name = _extract_tool_name(update) or remembered or "tool"
                    out = _extract_tool_output(update)
                    emit(
                        {
                            "kind": "tool-result",
                            "text": out if out else f"{tool_name}: {status}",
                        }
                    )

        turn_result = client.request(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": task_prompt}],
            },
            timeout=None,
            on_notification=handle_task_notification,
            on_request=handle_task_request,
        )
        stop_reason = turn_result.get("stopReason")
        stop_label = (
            stop_reason if isinstance(stop_reason, str) and stop_reason else "completed"
        )
        ok = stop_label in ("end_turn", "completed")
        if emit is not None:
            final_text = "".join(last_output_chunks).strip()
            result_text = (final_text or "Completed") if ok else f"Turn {stop_label}"
            emit({"kind": "result" if ok else "error", "text": result_text})
        if not ok:
            raise ValueError(f"native worker turn did not complete: {stop_label}")
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        is_write_probe_failure = isinstance(exc, WriteProbeError)
        safe_error = (
            worker_write_probe.safe_detail(
                str(exc),
                limit=1200
                if is_write_probe_failure
                else worker_write_probe.DETAIL_CHARACTERS,
                keep_head=is_write_probe_failure,
            )
            or "worker failed"
        )
        if receipt is not None and not receipt.exists():
            receipt_payload: dict[str, object] = {"ready": False, "error": safe_error}
            if is_write_probe_failure:
                receipt_payload["fmea"] = ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA[0]
            write_receipt(receipt, receipt_payload)
        print(f"antigravity worker failed: {safe_error}", file=sys.stderr, flush=True)
        if is_write_probe_failure:
            print(
                f"REMEDY: {ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_REMEDY}",
                file=sys.stderr,
                flush=True,
            )
            print(
                f"FMEA: {ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA[0]} "
                f"({ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA[1]})",
                file=sys.stderr,
                flush=True,
            )
        return exit_status(exc.code) if isinstance(exc, WorkerExited) else 1
    finally:
        if client is not None:
            client.close()


def run_worker(args: argparse.Namespace) -> int:
    """The detached child of an unsupervised launch: the job on stdin, readiness by receipt."""
    del args
    job: object = {}
    code = 1
    try:
        with skill_session.exit_on_sigterm():
            job = json.load(sys.stdin)
            if not isinstance(job, dict):
                raise ValueError("the detached job is not a JSON object")
            code = serve_turn(
                cast(Job, job),
                emit=None,
                receipt=Path(str(job["receipt"])),
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        safe_error = worker_write_probe.safe_detail(str(exc)) or "worker startup failed"
        print(f"antigravity worker could not start: {safe_error}", file=sys.stderr)
    finally:
        session = job.get("skill_session") if isinstance(job, dict) else None
        restored = skill_session.release(
            cast("str | None", session), "antigravity worker"
        )
    return code if code or restored else 1


def start_detached(brief: Brief, log: Path, worktree: Path, job: Job) -> int:
    """Start the detached worker and return after its native readiness and write probe."""
    return worker_common.start_detached_worker(
        adapter_script=Path(__file__),
        label="antigravity worker",
        brief=brief,
        log=log,
        worktree=worktree,
        job=job,
        startup_timeout=STARTUP_CHECK_SECONDS,
        readiness_timeout=WRITE_PROBE_TIMEOUT_SECONDS + 2 * STARTUP_CHECK_SECONDS + 2,
        post_ready_timeout=POST_READY_CHECK_SECONDS,
        popen=subprocess.Popen,
    )


def start(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    brief_path = Path(args.brief).resolve()
    brief = cast(Brief, json.loads(brief_path.read_text(encoding="utf-8")))
    worker_common.validate_external_brief(brief, repo)
    agy_tools = allowed_antigravity_tools(brief)
    if "run_command" not in agy_tools:
        raise ValueError(
            "allowed_tools must include Bash (or run_command): the native write probe "
            "runs through run_command inside the ACP session"
        )
    worktree = Path.cwd().resolve()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    skip = skill_session.skip_reason(brief, os.environ)
    if skip is not None:
        print(
            f"antigravity worker: skill profile not applied: {skip}",
            file=sys.stderr,
            flush=True,
        )
    flow_stage = brief.get("flow_stage")
    skill_session.require_profile_settled(
        repo,
        worktree,
        role_profile=skip is None and "skill_profile" in brief,
        expected_flow_stage=flow_stage if isinstance(flow_stage, dict) else None,
    )
    mwg_cli = modern_web_guidance.require_worker_ready(repo, worktree, brief)
    prompt = build_prompt(brief, brief_path, repo, worktree, sha, mwg_cli=mwg_cli)
    if args.extra_prompt_file:
        prompt += "\n" + Path(args.extra_prompt_file).read_text(encoding="utf-8")
    binary = resolve_agy(args.agy_bin)
    directories = check_directories(brief)
    probe = native_write_probe(brief, worktree, directories)
    if args.dry_run:
        if skip is None:
            skill_session.verify_brief(repo, brief)
        preview_command = worker_command(
            brief,
            binary,
            add_directories=directories,
            sandbox=bool(args.sandbox),
        )
        print(
            json.dumps(
                {
                    "cwd": str(worktree),
                    "command": preview_command,
                    "probe": probe,
                    "prompt": prompt,
                }
            )
        )
        return 0
    job: Job = {
        "binary": binary,
        "add_directories": [str(directory) for directory in directories],
        "sandbox": bool(args.sandbox),
        "probe": probe,
        "prompt": prompt,
        "brief": brief,
        "worktree": str(worktree),
        "guard": str(worker_common.project_guard(repo, worktree)),
    }
    worker_write_probe.prepare_directories(directories)
    with (
        skill_session.exit_on_sigterm(),
        modern_web_guidance.cli_environment(mwg_cli),
        worker_common.checked_programs(repo, worktree),
    ):
        session = (
            None if skip is not None else skill_session.apply(repo, worktree, brief)
        )
        if supervised(brief):
            try:
                code = serve_turn(job, emit=emit_event, receipt=None)
            finally:
                restored = skill_session.release(session, "antigravity worker")
            return code if code or restored else 1
        if session is not None:
            job["skill_session"] = str(session)
        code = 1
        try:
            code = start_detached(brief, log_path(brief), worktree, job)
        finally:
            if code:
                skill_session.release(session, "antigravity worker")
        return code


read_context_section = worker_common.read_context_section


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    dispatch = sub.add_parser(
        "dispatch", help="start a worker for one approved dispatch"
    )
    dispatch.add_argument("--repo", required=True, help="main project root")
    dispatch.add_argument("--brief", required=True, help="immutable dispatch brief")
    dispatch.add_argument(
        "--agy-bin",
        default="agy",
        help="Antigravity CLI executable; a bare name is looked up on PATH",
    )
    dispatch.add_argument(
        "--sandbox",
        action="store_true",
        help="pass --sandbox to agy acp",
    )
    dispatch.add_argument(
        "--extra-prompt-file",
        help="text appended to the prompt (retry handoff lines)",
    )
    dispatch.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command and prompt; start nothing",
    )
    dispatch.set_defaults(handler=start)
    worker = sub.add_parser("_run", help=argparse.SUPPRESS)
    worker.set_defaults(handler=run_worker)
    context = sub.add_parser(
        "context", help="read one section of a container review's pinned context"
    )
    context.add_argument("--repo", required=True)
    context.add_argument("--brief", required=True)
    context.add_argument("--section", required=True)
    context.set_defaults(handler=read_context_section)
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        action = "read context" if args.command == "context" else "start"
        safe_error = worker_write_probe.safe_detail(str(exc)) or "unknown error"
        print(f"antigravity worker could not {action}: {safe_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
