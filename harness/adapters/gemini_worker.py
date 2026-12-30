#!/usr/bin/env python3
"""Standalone external ACP adapter for a Google Gemini CLI worker.

Install through harness init/adopt/update with backend-orchestration. The coordinator invokes
``gemini_worker.py dispatch [--extra-prompt-file F] [--dry-run] --repo <main repo> --brief <brief>``
in the worker checkout. Only stdlib is required.

The adapter runs ``gemini --acp`` over NDJSON JSON-RPC 2.0 on stdio without a TTY, passes a
generated TOML ``--policy`` as defense in depth (never ``--yolo`` or ``--approval-mode yolo``),
verifies the observed model and cwd from ``session/new``, proves native write access with
``worker_write_probe.py`` in the same session before sending the task prompt, and filters every
``session/request_permission`` callback deterministically against ``brief["allowed_tools"]`` and
the exact canonical ``report_staging_path`` for read-only roles.

Under runtime supervision (a brief with an ``execution`` section) the adapter serves the turn in
its own process, keeps ``gemini --acp`` in its process group, never reads its own stdin, writes
allowlisted ``harness-event`` JSON lines to stdout, and returns the worker's exit status. Without
``execution`` it starts a detached worker and returns after native readiness. In a container
(``HARNESS_EXECUTOR=docker``, ADR 0025) no coordinator command runs: the adapter emits a
stream-json ``{"type": "system", "subtype": "init", "model": "<observed_model>"}`` line for host
attestation and asks the worker only to write its staged report and stop.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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

STARTUP_CHECK_SECONDS = 15
WRITE_PROBE_TIMEOUT_SECONDS = 45
POST_READY_CHECK_SECONDS = 3
STDERR_TAIL_LINES = 40
GEMINI_ACP_STARTUP_TIMEOUT_FMEA = (
    "c58581ef-2d7e-40de-a7d8-496df7d3d444",
    "gemini-acp-startup-timeout",
)
GEMINI_ACP_STARTUP_TIMEOUT_REMEDY = (
    "pass --sandbox=false (or set tools.sandbox=false in ~/.gemini/settings.json / "
    "pull the Gemini sandbox image), verify Gemini CLI authentication (GEMINI_API_KEY "
    "or gemini OAuth login), and retry the dispatch"
)

# Tools that already let a role write files; a role with none of them is read-only.
HARNESS_WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
GEMINI_WRITE_TOOLS = frozenset({"write_file", "replace"})
GEMINI_SHELL_TOOLS = frozenset({"run_shell_command"})
GEMINI_READ_TOOLS = frozenset(
    {"read_file", "list_directory", "grep_search", "search_file_content", "glob"}
)
GEMINI_SEARCH_TOOLS = frozenset({"grep_search", "search_file_content"})
# The project hooks check these calls, so Gemini CLI has to ask before each of them.
GEMINI_CHECKED_TOOLS = (
    GEMINI_WRITE_TOOLS | GEMINI_SHELL_TOOLS | GEMINI_SEARCH_TOOLS | {"read_file"}
)

HARNESS_TO_GEMINI_TOOLS: dict[str, tuple[str, ...]] = {
    "Read": ("read_file", "list_directory"),
    "Grep": ("grep_search", "search_file_content"),
    "Glob": ("glob",),
    "Bash": ("run_shell_command",),
    "Edit": ("replace",),
    "MultiEdit": ("replace",),
    "Write": ("write_file",),
    "NotebookEdit": ("replace", "write_file"),
}

# What follows the directory in the text of a shell call: the description, the background mark.
SHELL_DETAILS = re.compile(r"(?: \(.*\))?(?: \[background\])?", re.DOTALL)
# The title of a search is all that the request says about it.
SEARCH_TITLE = re.compile(
    r"'(?P<pattern>.*)'(?: in (?P<include_pattern>.+?))?(?: within (?P<dir_path>.+))?",
    re.DOTALL,
)

ALL_KNOWN_GEMINI_TOOLS: tuple[str, ...] = (
    "read_file",
    "list_directory",
    "grep_search",
    "search_file_content",
    "glob",
    "run_shell_command",
    "replace",
    "write_file",
    "web_fetch",
    "google_web_search",
    "save_memory",
    "activate_skill",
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
    include_directories: NotRequired[list[str]]
    command: NotRequired[list[str]]
    policy_toml: str
    probe: str
    prompt: str
    brief: Brief
    worktree: str
    # The hook core of the project that checks every permission request.
    guard: str
    # The `state.json` of the role's skill session, restored when the worker exits.
    skill_session: NotRequired[str]


def in_container() -> bool:
    """The container executor sets ``HARNESS_EXECUTOR=docker`` (ADR 0025)."""
    return (
        os.environ.get(skill_session.EXECUTOR_ENV) == skill_session.CONTAINER_EXECUTOR
    )


def supervised(brief: Brief) -> bool:
    """The runtime launches only briefs with an `execution` section."""
    return bool(brief.get("execution"))


def is_read_only(brief: Brief) -> bool:
    """True when the role cannot write project files (only its report staging file)."""
    access = brief.get("access")
    if access == "read-only":
        return True
    if access == "write":
        return False
    if brief["role"] == "developer":
        return False
    return not any(
        tool.split("(", 1)[0] in (HARNESS_WRITE_TOOLS | GEMINI_WRITE_TOOLS)
        for tool in brief["allowed_tools"]
    )


def allowed_gemini_tools(brief: Brief) -> frozenset[str]:
    """Map the brief's harness tool names to Gemini CLI tool names."""
    allowed: set[str] = set()
    for raw in brief["allowed_tools"]:
        base = raw.split("(", 1)[0].strip()
        if base in HARNESS_TO_GEMINI_TOOLS:
            allowed.update(HARNESS_TO_GEMINI_TOOLS[base])
        elif base in ALL_KNOWN_GEMINI_TOOLS:
            allowed.add(base)
    return frozenset(allowed)


def policy_toml(brief: Brief, asks: frozenset[str] = frozenset()) -> str:
    """Generate a TOML policy file for ``gemini --policy`` as defense in depth (ADR 0050).

    Tools outside ``brief["allowed_tools"]`` get ``decision = "deny"`` at priority 900 so Gemini
    CLI excludes them from the tool registry. The permitted tools that the project hooks check, and
    the tools in ``asks``, get ``decision = "ask_user"`` at priority 800 so
    ``session/request_permission`` intercepts them. Gemini CLI runs the commands it calls safe
    (``cat``, ``git status``) without a request unless the rule has an ``argsPattern``, so the shell
    rule has one that matches every command.
    """
    allowed = allowed_gemini_tools(brief)
    lines: list[str] = [
        "# Generated by harness/adapters/gemini_worker.py (ADR 0050)",
    ]
    for tool_name in ALL_KNOWN_GEMINI_TOOLS:
        if tool_name in asks | (allowed & GEMINI_CHECKED_TOOLS):
            decision = "ask_user"
            priority = 800
        elif tool_name in allowed:
            decision = "allow"
            priority = 500
        else:
            decision = "deny"
            priority = 900
        lines.extend(
            [
                "",
                "[[rule]]",
                f"toolName = {json.dumps(tool_name)}",
                f"decision = {json.dumps(decision)}",
                f"priority = {priority}",
            ]
        )
        if tool_name in GEMINI_SHELL_TOOLS and decision == "ask_user":
            lines.append('argsPattern = "command"')
    return "\n".join(lines) + "\n"


def build_policy_toml(brief: Brief) -> str:
    """The policy of a worker. A read-only role asks for ``write_file`` and ``replace`` too, so the
    adapter's permission filter can allow writes strictly to ``report_staging_path``."""
    return policy_toml(
        brief, GEMINI_WRITE_TOOLS if is_read_only(brief) else frozenset()
    )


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


def resolve_gemini(binary: str) -> str:
    """Resolve a bare `--gemini-bin` name on PATH."""
    if os.sep in binary or (os.altsep and os.altsep in binary):
        return binary
    return shutil.which(binary) or binary


def worker_command(
    brief: Brief,
    policy_path: Path,
    binary: str = "gemini",
    *,
    include_directories: list[Path] | None = None,
    sandbox: bool = False,
) -> list[str]:
    """Build the ``gemini --acp`` command; never passes ``--yolo`` or ``--approval-mode yolo``."""
    command = [
        binary,
        "--acp",
        f"--sandbox={'true' if sandbox else 'false'}",
        "-m",
        brief["resolved_model"],
        "--policy",
        str(policy_path),
        "--include-directories",
        str(Path(brief["report_staging_path"]).parent),
    ]
    for directory in include_directories or []:
        command += ["--include-directories", str(directory)]
    return command


log_path = worker_common.log_path
write_receipt = worker_common.write_receipt
emit_event = worker_common.emit_event
exit_status = worker_common.exit_status


def _extract_tool_name(tool_call: dict[str, object]) -> str:
    """Extract tool identity strictly from structured fields (never display title)."""
    name = tool_call.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    tool_call_id = tool_call.get("toolCallId")
    if isinstance(tool_call_id, str) and "__" in tool_call_id:
        prefix = tool_call_id.split("__", 1)[0].strip()
        if prefix:
            return prefix
    return ""


def _extract_tool_paths(tool_call: dict[str, object]) -> list[str]:
    paths: list[str] = []
    locations = tool_call.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict) and isinstance(path := loc.get("path"), str):
                paths.append(path)
    content = tool_call.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(path := item.get("path"), str):
                paths.append(path)
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict):
        for key in ("file_path", "path", "target_file"):
            value = raw_input.get(key)
            if isinstance(value, str):
                paths.append(value)
    return paths


def shell_input(tool_call: dict[str, object], worktree: Path) -> dict[str, object]:
    """The arguments of a shell call; empty when the request does not state them.

    ``gemini --acp`` sends no ``rawInput``: the title is the command itself, and the text next to it
    starts with the directory, ``[in <dir_path>]`` or ``[current working directory <cwd>]``. A title
    without that text is only a label and is never trusted. When a description with brackets leaves
    several readings of the directory, the one that exists is meant."""
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict) and isinstance(raw_input.get("command"), str):
        return dict(raw_input)
    title = tool_call.get("title")
    details = _extract_update_text(tool_call.get("content"))
    if not isinstance(title, str):
        return {}
    if details.startswith("[current working directory "):
        return {"command": title}
    opening = "[in "
    folders = [
        details[len(opening) : end]
        for end, char in enumerate(details)
        if char == "]" and SHELL_DETAILS.fullmatch(details, end + 1)
    ]
    if len(folders) > 1:
        folders = [folder for folder in folders if (worktree / folder).is_dir()]
    if not details.startswith(opening) or len(folders) != 1:
        return {}
    return {"command": title, "dir_path": folders[0]}


def _search_input(tool_call: dict[str, object]) -> dict[str, object]:
    """What a search looks for and where; a path that is not stated is the worktree."""
    found = SEARCH_TITLE.fullmatch(str(tool_call.get("title") or ""))
    stated = found.groupdict() if found else {}
    return {name: value for name, value in stated.items() if value}


def _file_inputs(tool_call: dict[str, object], tool_name: str) -> list[dict[str, object]]:
    """The arguments of a file tool, one per file; the text of a write is in the diff."""
    content = tool_call.get("content")
    items = content if isinstance(content, list) else []
    diffs = {item.get("path"): item for item in items if isinstance(item, dict)}
    texts = {"old_string": "oldText", "new_string": "newText"}
    if tool_name == "write_file":
        texts = {"content": "newText"}
    inputs: list[dict[str, object]] = []
    for path in dict.fromkeys(_extract_tool_paths(tool_call)):
        diff = diffs.get(path, {})
        given = {name: diff.get(key) for name, key in texts.items()}
        known = {name: text for name, text in given.items() if isinstance(text, str)}
        inputs.append({"file_path": path, **known})
    return inputs


def _is_exact_staging_path(candidate: str, staging: Path, worktree: Path) -> bool:
    """Return True iff ``candidate`` names the exact canonical ``staging`` file without symlinks."""
    if not candidate or not candidate.strip():
        return False
    path = Path(candidate)
    if not path.is_absolute():
        path = worktree / path
    if staging.is_symlink() or path.is_symlink():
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
    if resolved_path != resolved_staging:
        return False
    return path.name == staging.name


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
    """The tool call as the ``BeforeTool`` events of Gemini CLI, one per target file."""
    raw = tool_call.get("rawInput")
    fields: dict[str, object] = dict(raw) if isinstance(raw, dict) else {}
    inputs = [fields]
    if tool_name in GEMINI_SHELL_TOOLS:
        inputs = [shell_input(tool_call, worktree)]
    elif tool_name in GEMINI_SEARCH_TOOLS:
        inputs = [fields or _search_input(tool_call)]
    elif "file_path" not in fields:
        inputs = _file_inputs(tool_call, tool_name) or inputs
    return [
        {
            "session_id": brief["dispatch_id"],
            "cwd": str(worktree),
            "hook_event_name": "BeforeTool",
            "tool_name": tool_name,
            "tool_input": item,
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
    if tool_name in GEMINI_WRITE_TOOLS and _writes_only_report(tool_call, brief, worktree):
        return worker_common.HookAnswer(reason="report staging write allowed")
    return worker_common.ask_hooks(
        guard,
        "gemini",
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
    tools the role has, the project hooks decide what they may do.

    Returns ``(allow, tool_name, sanitized_reason)``.
    """
    tool_call = params.get("toolCall")
    if not isinstance(tool_call, dict):
        return False, "unknown", "permission request missing toolCall object"
    tool_name = _extract_tool_name(tool_call)
    if not tool_name:
        return False, "unknown", "permission request missing tool name"
    allowed = allowed_gemini_tools(brief)
    if probe_command is not None:
        if tool_name not in GEMINI_SHELL_TOOLS:
            return (
                False,
                tool_name,
                f"probe turn denied non-shell tool {tool_name!r}",
            )
        if shell_input(tool_call, worktree).get("command") != probe_command:
            return (
                False,
                tool_name,
                "probe turn denied shell command that does not match write probe",
            )
        return True, tool_name, "probe command allowed"

    read_only = is_read_only(brief)
    if read_only and tool_name in GEMINI_WRITE_TOOLS:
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
        return (
            False,
            tool_name,
            f"tool {tool_name!r} is not in brief allowed_tools",
        )
    allow, reason = ask_hooks(tool_call, brief, worktree, guard)
    return (
        allow == "allow",
        tool_name,
        reason or "allowed by the brief and the project hooks",
    )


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
    """ACP JSON-RPC call exceeded its timeout, preserving method name and child stderr tail."""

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
    """Stdlib NDJSON JSON-RPC 2.0 client for ``gemini --acp``."""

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
                startup=label in {"initialize", "session/new"},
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
        if update_type == "tool_call":
            tool_name = _extract_tool_name(update)
            if tool_name in GEMINI_SHELL_TOOLS:
                probe_called = True
        elif update_type == "tool_call_update":
            text = _extract_update_text(update.get("content"))
            raw_output = update.get("rawOutput")
            if isinstance(raw_output, str):
                text = f"{text}\n{raw_output}" if text else raw_output
            elif isinstance(raw_output, dict):
                for key in ("stdout", "stderr", "output", "text"):
                    val = raw_output.get(key)
                    if isinstance(val, str):
                        text = f"{text}\n{val}" if text else val
            lines = text.splitlines()
            if worker_write_probe.SUCCESS in lines and update.get("status") != "failed":
                probe_verified = True
            for line in lines:
                if line.startswith("write probe refused: "):
                    probe_refusal.append(line)
            if update.get("status") == "failed" and not probe_refusal:
                detail = (
                    worker_write_probe.safe_detail(text) or "tool_call_update failed"
                )
                probe_refusal.append(detail)

    probe_prompt = (
        "Run exactly this command once using your native run_shell_command tool. "
        "Then end this turn.\n" + probe_command
    )
    client.request(
        "session/prompt",
        {"sessionId": session_id, "prompt": [{"type": "text", "text": probe_prompt}]},
        timeout=WRITE_PROBE_TIMEOUT_SECONDS,
        on_notification=handle_notification,
        on_request=handle_request,
    )
    if probe_refusal:
        detail = worker_write_probe.safe_detail("; ".join(probe_refusal))
        raise ValueError(f"native write probe failed: {detail[:1200]}")
    if not probe_called or not probe_verified:
        raise ValueError(
            "Gemini CLI did not prove native write access via worker_write_probe.py"
        )


def serve_turn(
    job: Job,
    *,
    emit: Callable[[dict[str, str]], None] | None,
    receipt: Path | None,
) -> int:
    """Serve one ACP worker session: handshake, model/cwd check, write probe, and task turn."""
    client: AcpClient | None = None
    policy_path: Path | None = None
    try:
        brief = job["brief"]
        worktree = Path(job["worktree"])
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f"gemini-policy-{brief['dispatch_id']}-",
            suffix=".toml",
            delete=False,
        ) as handle:
            handle.write(job["policy_toml"])
            policy_path = Path(handle.name)

        if "binary" in job:
            include_dirs = [Path(item) for item in job.get("include_directories", [])]
            command = worker_command(
                brief,
                policy_path,
                job["binary"],
                include_directories=include_dirs,
            )
        else:
            command = list(job.get("command", []))
            for index, token in enumerate(command):
                if token == "--policy" and index + 1 < len(command):
                    command[index + 1] = str(policy_path)
                    break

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
        if observed_model != brief["resolved_model"]:
            raise ValueError(
                f"native session/new model mismatch: expected {brief['resolved_model']!r}, "
                f"got {observed_model!r}"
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

        def handle_task_request(message: dict[str, object]) -> dict[str, object] | None:
            if message.get("method") != "session/request_permission":
                return None
            params = message.get("params")
            if not isinstance(params, dict):
                reason = "permission request missing params"
                if emit is not None:
                    emit({"kind": "permission", "text": reason})
                return {"outcome": {"outcome": "selected", "optionId": "cancel"}}
            allow, tool_name, reason = evaluate_permission(
                params, brief, worktree, guard
            )
            if not allow:
                safe_reason = worker_write_probe.safe_detail(reason)
                if emit is not None:
                    emit({"kind": "permission", "text": safe_reason})
                print(
                    f"gemini worker permission denied ({tool_name}): {safe_reason}",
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
                if emit is None:
                    print(text, end="", flush=True)
                else:
                    emit({"kind": "output", "text": text})
            elif emit is not None and update_type == "tool_call":
                tool_name = _extract_tool_name(update)
                if tool_name:
                    emit({"kind": "tool", "text": tool_name})
            elif emit is not None and update_type == "tool_call_update":
                status = update.get("status")
                tool_name = _extract_tool_name(update) or "tool"
                if isinstance(status, str) and status in ("completed", "failed"):
                    emit({"kind": "tool-result", "text": f"{tool_name}: {status}"})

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
            emit(
                {
                    "kind": "result" if ok else "error",
                    "text": f"Turn {stop_label}",
                }
            )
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
        safe_error = worker_write_probe.safe_detail(str(exc)) or "worker failed"
        is_startup_timeout = isinstance(exc, AcpTimeoutError) and exc.startup
        if receipt is not None and not receipt.exists():
            receipt_payload: dict[str, object] = {"ready": False, "error": safe_error}
            if is_startup_timeout:
                receipt_payload["fmea"] = GEMINI_ACP_STARTUP_TIMEOUT_FMEA[0]
            write_receipt(receipt, receipt_payload)
        print(f"gemini worker failed: {safe_error}", file=sys.stderr, flush=True)
        if is_startup_timeout:
            print(
                f"REMEDY: {GEMINI_ACP_STARTUP_TIMEOUT_REMEDY}",
                file=sys.stderr,
                flush=True,
            )
            print(
                f"FMEA: {GEMINI_ACP_STARTUP_TIMEOUT_FMEA[0]} "
                f"({GEMINI_ACP_STARTUP_TIMEOUT_FMEA[1]})",
                file=sys.stderr,
                flush=True,
            )
        return exit_status(exc.code) if isinstance(exc, WorkerExited) else 1
    finally:
        if client is not None:
            client.close()
        if policy_path is not None:
            try:
                policy_path.unlink(missing_ok=True)
            except OSError:
                pass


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
        print(f"gemini worker could not start: {safe_error}", file=sys.stderr)
    finally:
        session = job.get("skill_session") if isinstance(job, dict) else None
        restored = skill_session.release(cast("str | None", session), "gemini worker")
    return code if code or restored else 1


def start_detached(brief: Brief, log: Path, worktree: Path, job: Job) -> int:
    """Start the detached worker and return after its native readiness and write probe."""
    return worker_common.start_detached_worker(
        adapter_script=Path(__file__),
        label="gemini worker",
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
    gemini_tools = allowed_gemini_tools(brief)
    if "run_shell_command" not in gemini_tools:
        raise ValueError(
            "allowed_tools must include Bash (or run_shell_command): the native write probe "
            "runs through run_shell_command inside the ACP session"
        )
    worktree = Path.cwd().resolve()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    skip = skill_session.skip_reason(brief, os.environ)
    if skip is not None:
        print(
            f"gemini worker: skill profile not applied: {skip}",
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
    binary = resolve_gemini(args.gemini_bin)
    directories = check_directories(brief)
    policy_toml = build_policy_toml(brief)
    probe = native_write_probe(brief, worktree, directories)
    if args.dry_run:
        if skip is None:
            skill_session.verify_brief(repo, brief)
        placeholder_policy = (
            repo
            / ".harness/.sandboxes/scratch"
            / f"gemini-policy-{brief['dispatch_id']}.toml"
        )
        preview_command = worker_command(
            brief,
            placeholder_policy,
            binary,
            include_directories=directories,
        )
        print(
            json.dumps(
                {
                    "cwd": str(worktree),
                    "command": preview_command,
                    "policy_toml": policy_toml,
                    "probe": probe,
                    "prompt": prompt,
                }
            )
        )
        return 0
    job: Job = {
        "binary": binary,
        "include_directories": [str(directory) for directory in directories],
        "policy_toml": policy_toml,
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
                restored = skill_session.release(session, "gemini worker")
            return code if code or restored else 1
        if session is not None:
            job["skill_session"] = str(session)
        code = 1
        try:
            code = start_detached(brief, log_path(brief), worktree, job)
        finally:
            if code:
                skill_session.release(session, "gemini worker")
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
        "--gemini-bin",
        default="gemini",
        help="Gemini CLI executable; a bare name is looked up on PATH",
    )
    dispatch.add_argument(
        "--extra-prompt-file",
        help="text appended to the prompt (retry handoff lines)",
    )
    dispatch.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command, policy and prompt; start nothing",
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
        print(f"gemini worker could not {action}: {safe_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
