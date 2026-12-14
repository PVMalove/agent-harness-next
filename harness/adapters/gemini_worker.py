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
import hashlib
import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NotRequired, TypedDict, cast

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    # `python -I` leaves the script directory out of sys.path; the sibling modules live there.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import skill_session  # type: ignore[import-not-found]
    import worker_write_probe  # type: ignore[import-not-found]
else:
    from harness.adapters import skill_session, worker_write_probe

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

# The developer skill line of a developer prompt (#1161). The adapter is stdlib-only and installed
# outside the hashed orchestration package, so it repeats the literal of
# harness/orchestration/core/developer_skill.py; a parity test keeps both equal.
DEVELOPER_SKILL_RELATIVE = ".harness/skills/developer/SKILL.md"
DEVELOPER_SKILL_INSTRUCTION = (
    "Developer skill: read the installed developer skill {path} before implementation and apply "
    "its scope, test-first and evidence discipline. The immutable brief and the developer role "
    "contract stay authoritative for assignment, scope, commits and the completion report; the "
    "skill grants no path, tool or approval. If the file is missing or unreadable, stop before "
    "any edit with outcome blocked and name the path in blockers."
)

# The contract reads of every worker prompt (#1249). The adapter is stdlib-only and installed outside
# the hashed orchestration package, so it repeats the literal of
# harness/orchestration/core/worker_contract.py; a parity test keeps both equal.
CONTRACT_ROLES_RELATIVE = ".harness/orchestration/roles"
CONTRACT_RULES_RELATIVE = ".claude/rules"
CONTRACT_INSTRUCTION = (
    "Contracts: before task work, read the common role contract {roles}/common.md and your role "
    "contract {roles}/{role}.md. Write English coordination text by {rules}/technical-english.md "
    "and Russian report text by {rules}/technical-russian.md."
)


class Liveness(TypedDict):
    heartbeat_every_seconds: int


class Brief(TypedDict):
    """The brief fields the adapter reads; the coordinator owns the full contract."""

    dispatch_id: str
    role: str
    resolved_model: str
    resolved_effort: NotRequired[str | None]
    allowed_tools: list[str]
    report_staging_path: str
    context_package_id: str
    liveness: Liveness
    resolved_transport: str
    purpose: str
    access: NotRequired[str]
    runtime_access: NotRequired[dict[str, object]]
    execution: NotRequired[dict[str, object]]
    context_package_summary: NotRequired[dict[str, object] | None]


class Job(TypedDict):
    command: list[str]
    policy_toml: str
    probe: str
    prompt: str
    brief: Brief
    worktree: str
    # The `state.json` of the role's skill session, restored when the worker exits.
    skill_session: NotRequired[str]


class WorkerExited(ValueError):
    """The ACP child process ended before the turn completed; `code` is its exit code."""

    def __init__(self, code: int, detail: str = "") -> None:
        clean = worker_write_probe.safe_detail(detail) if detail else ""
        super().__init__(
            f"native runtime exited with {code}" + (f": {clean}" if clean else "")
        )
        self.code = code


HOST_START = """\
You are the {role} worker for dispatch {dispatch_id}.
Brief: {brief}
Report staging path: {staging}
Coordinator CLI: {cli}
Expected worker checkout: {worktree}
Expected startup SHA: {sha}
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your runtime's current directory. Compare the top-level path and HEAD with the expected values
above, and the branch with the brief. Stop on any mismatch; do not reset Git history or claim
another checkout as your actual directory. Confirm your active model and the probed Git top-level:
{cli} dispatch self-report --dispatch {dispatch_id} --model "<actual active model>" --worktree "<probed Git top-level>"
Proceed only after a successful self-report; escalate a mismatch or unavailable model identity.
Immediately after self-report and at least every {heartbeat} seconds while working, run:
{cli} dispatch heartbeat --dispatch {dispatch_id}
"""

CONTAINER_START = """\
You are the {role} worker for dispatch {dispatch_id}, running in a container.
Brief: {brief}
Report staging path: {staging}
Expected worker checkout: {worktree}
Expected startup SHA: {sha}
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your current directory. Compare them with the expected values above and the branch with the
brief. Stop on any mismatch; do not reset Git history.
The coordinator on the host records your model and your heartbeat from your output stream. No
coordinator command runs in this container: never run dispatch self-report, dispatch heartbeat or
report submit.
"""

WORK = """\
Allowed tools: {allowed_tools}. Follow the brief tool allowlist throughout the task.
Context Package {package}: start from its summary in the brief. Read only the indicated
start_line-end_line ranges needed for the task.
Run every command, checks and tests included, in the foreground and wait for its result; this
session cannot run background tasks, and your final reply ends it.
{context_hint}Work within the brief; escalate a blocker for anything the brief and the package leave out.
Before your final reply, write the completion report JSON to the exact report staging path using
the common and role-specific report contract, with report_language: ru.
Use exact English enums: outcome = completed | blocked | failed; checks_run[].result = pass | fail | not_run.
Set blockers and risks (also in every review axis) to {{"status": "none", "details": ""}} when absent,
or {{"status": "present", "details": "<Russian description>"}} when present. A none status requires empty
details; present requires a non-empty description. Put other explanations in output. Strings, translated
statuses, passed and not-run are invalid; no aliases or old report formats are accepted.
"""

HOST_END = """\
Then run:
{cli} report submit --compact --file "{staging}"
Confirm the ledger receipt in one line. Relay any blocked transition or required next action.
If submission returns ledger_busy, retry after its interval. If submission otherwise fails before
recording, return the command and error as a blocker; keep the report file.
If the result includes completion, relay it to the coordinator for report complete; the report is
already recorded, so submit it only once. Chat text alone does not complete the dispatch.
"""

HOST_CONTEXT = """\
For more, read one section of the pinned package:
{cli} context-package show --dispatch {dispatch_id} --section <section>
(for example related_tests, precedent_cards, memory or goal).
"""

CONTAINER_END = """\
Then stop. The coordinator submits the staged report on the host; your final reply names the
report staging path.
"""

PROMPT = HOST_START + WORK + HOST_END
CONTAINER_PROMPT = CONTAINER_START + WORK + CONTAINER_END


def in_container() -> bool:
    """The container executor sets ``HARNESS_EXECUTOR=docker`` (ADR 0025)."""
    return os.environ.get("HARNESS_EXECUTOR") == "docker"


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


def build_policy_toml(brief: Brief) -> str:
    """Generate a TOML policy file for ``gemini --policy`` as defense in depth (ADR 0050).

    Tools outside ``brief["allowed_tools"]`` get ``decision = "deny"`` at priority 900 so Gemini
    CLI excludes them from the tool registry. Permitted write and shell tools get
    ``decision = "ask_user"`` at priority 800 so ``session/request_permission`` intercepts them.
    For read-only roles, ``write_file`` and ``replace`` get ``ask_user`` so the adapter's
    permission filter can allow writes strictly to ``report_staging_path`` and deny all others.
    """
    allowed = allowed_gemini_tools(brief)
    read_only = is_read_only(brief)
    lines: list[str] = [
        "# Generated by harness/adapters/gemini_worker.py (ADR 0050)",
    ]
    for tool_name in ALL_KNOWN_GEMINI_TOOLS:
        if tool_name in allowed:
            if tool_name in (GEMINI_WRITE_TOOLS | GEMINI_SHELL_TOOLS):
                decision = "ask_user"
                priority = 800
            else:
                decision = "allow"
                priority = 500
        elif read_only and tool_name in GEMINI_WRITE_TOOLS:
            decision = "ask_user"
            priority = 800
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
    return "\n".join(lines) + "\n"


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


def native_write_probe(
    brief: Brief, worktree: Path, directories: list[Path]
) -> str:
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
    brief: Brief, brief_path: Path, repo: Path, worktree: Path, sha: str
) -> str:
    cli = " ".join(
        shlex.quote(part)
        for part in (
            sys.executable,
            str(repo / ".harness" / "orchestration" / "coordinator.py"),
            "--repo",
            str(repo),
        )
    )
    container = in_container()
    template = CONTAINER_PROMPT if container else PROMPT
    prompt = template.format(
        role=brief["role"],
        dispatch_id=brief["dispatch_id"],
        brief=brief_path,
        staging=brief["report_staging_path"],
        cli=cli,
        worktree=worktree,
        sha=sha,
        heartbeat=brief["liveness"]["heartbeat_every_seconds"],
        package=brief["context_package_id"],
        allowed_tools=", ".join(brief["allowed_tools"]),
        context_hint=""
        if container
        else HOST_CONTEXT.format(cli=cli, dispatch_id=brief["dispatch_id"]),
    )
    prompt += (
        CONTRACT_INSTRUCTION.format(
            roles=(repo / CONTRACT_ROLES_RELATIVE).resolve(),
            rules=(repo / CONTRACT_RULES_RELATIVE).resolve(),
            role=brief["role"],
        )
        + "\n"
    )
    if brief["role"] == "developer":
        prompt += (
            DEVELOPER_SKILL_INSTRUCTION.format(
                path=(repo / DEVELOPER_SKILL_RELATIVE).resolve()
            )
            + "\n"
        )
    if container and (brief.get("context_package_summary") or {}).get("review_focus"):
        read_context = shlex.join(
            [
                "python3",
                str(Path(__file__).resolve()),
                "context",
                "--repo",
                str(repo),
                "--brief",
                str(brief_path),
                "--section",
            ]
        )
        prompt += (
            "\nFor more of the pinned review Context Package, run "
            f"{read_context} <section>. Request only the section you need "
            "(for example related_tests, starting_files, symbol_graph or precedent_cards).\n"
        )
    return prompt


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


def log_path(brief: Brief) -> Path:
    """The worker's stdout+stderr log; console observation reads it by the same rule."""
    return (
        Path(brief["report_staging_path"]).parent.parent
        / "worker-logs"
        / f"{brief['dispatch_id']}.log"
    )


def write_receipt(receipt: Path | None, result: dict[str, object]) -> None:
    """Tell a detached launcher the readiness verdict; atomic replace avoids partial JSON."""
    if receipt is None:
        return
    partial = receipt.with_name(receipt.name + ".partial")
    partial.write_text(json.dumps(result), encoding="utf-8")
    partial.replace(receipt)


def emit_event(event: dict[str, str]) -> None:
    """One allowlisted event line for the runtime's run log; never raw ACP JSON."""
    print(json.dumps({"type": "harness-event", **event}), flush=True)


def exit_status(code: int) -> int:
    """A failed worker's status: its code, 128 + signal, or 1 for a clean early exit."""
    if code < 0:
        return 128 - code
    return code or 1


def _extract_tool_name(tool_call: dict[str, object]) -> str:
    name = tool_call.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    tool_call_id = tool_call.get("toolCallId")
    if isinstance(tool_call_id, str) and "__" in tool_call_id:
        prefix = tool_call_id.split("__", 1)[0].strip()
        if prefix:
            return prefix
    title = tool_call.get("title")
    if isinstance(title, str) and title.strip():
        first = title.strip().split()[0]
        if first in ALL_KNOWN_GEMINI_TOOLS:
            return first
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


def _extract_shell_command(tool_call: dict[str, object]) -> str | None:
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict) and isinstance(cmd := raw_input.get("command"), str):
        return cmd
    title = tool_call.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return None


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


def _select_permission_option(
    params: dict[str, object], *, allow: bool
) -> dict[str, object]:
    options = params.get("options")
    preferred = "proceed_once" if allow else "cancel"
    fallback_kinds = ("allow_once",) if allow else ("reject_once", "reject_always", "cancel")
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


def evaluate_permission(
    params: dict[str, object],
    brief: Brief,
    worktree: Path,
    *,
    probe_command: str | None = None,
) -> tuple[bool, str, str]:
    """Deterministically decide a ``session/request_permission`` callback.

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
        cmd = _extract_shell_command(tool_call)
        if cmd != probe_command:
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
    return True, tool_name, "tool allowed by brief"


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
    assert process.stderr is not None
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
            shown_timeout = original_timeout if original_timeout is not None else timeout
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
        on_request: Callable[[dict[str, object]], dict[str, object] | None] | None = None,
    ) -> dict[str, object]:
        self.sequence += 1
        request_id = self.sequence
        self.send(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            message = self.receive(remaining, method=method, original_timeout=timeout)
            if "method" in message and "id" in message:
                response_result = on_request(message) if on_request is not None else None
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
            params, brief, worktree, probe_command=probe_command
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
                detail = worker_write_probe.safe_detail(text) or "tool_call_update failed"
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

        command = list(job["command"])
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

        _run_probe_turn(client, session_id, brief, worktree, job["probe"])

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

        permission_denials: list[str] = []

        def handle_task_request(message: dict[str, object]) -> dict[str, object] | None:
            if message.get("method") != "session/request_permission":
                return None
            params = message.get("params")
            if not isinstance(params, dict):
                reason = "permission request missing params"
                permission_denials.append(reason)
                if emit is not None:
                    emit({"kind": "permission", "text": reason})
                return {"outcome": {"outcome": "selected", "optionId": "cancel"}}
            allow, tool_name, reason = evaluate_permission(params, brief, worktree)
            if not allow:
                safe_reason = worker_write_probe.safe_detail(reason)
                permission_denials.append(safe_reason)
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
        stop_label = stop_reason if isinstance(stop_reason, str) and stop_reason else "completed"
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
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        safe_error = worker_write_probe.safe_detail(str(exc)) or "worker startup failed"
        print(f"gemini worker could not start: {safe_error}", file=sys.stderr)
    finally:
        session = job.get("skill_session") if isinstance(job, dict) else None
        restored = skill_session.release(cast("str | None", session), "gemini worker")
    return code if code or restored else 1


def start_detached(brief: Brief, log: Path, worktree: Path, job: Job) -> int:
    """Start the detached worker and return after its native readiness and write probe."""
    log.parent.mkdir(parents=True, exist_ok=True)
    receipt = log.with_name(f"{brief['dispatch_id']}.ready.json")
    receipt.unlink(missing_ok=True)
    with log.open("ab") as sink:
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "_run"],
            cwd=worktree,
            stdin=subprocess.PIPE,
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    assert process.stdin is not None
    try:
        process.stdin.write(
            json.dumps({**job, "receipt": str(receipt)}).encode("utf-8")
        )
        process.stdin.close()
    except BrokenPipeError:
        process.wait(timeout=STARTUP_CHECK_SECONDS)
    deadline = (
        time.monotonic() + WRITE_PROBE_TIMEOUT_SECONDS + 2 * STARTUP_CHECK_SECONDS + 2
    )
    while time.monotonic() < deadline:
        if receipt.exists():
            try:
                result = json.loads(receipt.read_text(encoding="utf-8"))
            except ValueError:
                time.sleep(0.02)
                continue
            if isinstance(result, dict) and result.get("ready") is True:
                try:
                    process.wait(timeout=POST_READY_CHECK_SECONDS)
                except subprocess.TimeoutExpired:
                    return 0
                break
            process.wait(timeout=3)
            error = result.get("error") if isinstance(result, dict) else None
            safe_error = (
                worker_write_probe.safe_detail(str(error))
                if error
                else "worker startup failed"
            )
            print(f"gemini worker could not start: {safe_error}", file=sys.stderr)
            return 1
        if process.poll() is not None:
            break
        time.sleep(0.02)
    if process.poll() is None:
        if sys.platform != "win32":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=3)
    tail = worker_write_probe.safe_detail(
        log.read_text(encoding="utf-8", errors="replace")[-500:]
    )
    print(f"gemini worker failed before native readiness: {tail}", file=sys.stderr)
    return 1


def start(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    brief_path = Path(args.brief).resolve()
    brief = cast(Brief, json.loads(brief_path.read_text(encoding="utf-8")))
    if brief.get("role") == "qa":
        raise ValueError("role qa requires the coordinator QA runner")
    if brief.get("purpose") == "publish":
        raise ValueError("purpose publish requires the coordinator publish boundary")
    if brief.get("resolved_transport") != "external":
        raise ValueError("resolved_transport must be external")
    allowed = brief.get("allowed_tools")
    if (
        not isinstance(allowed, list)
        or not allowed
        or any(not isinstance(tool, str) or not tool.strip() for tool in allowed)
    ):
        raise ValueError("allowed_tools must be a non-empty list of tool names")
    gemini_tools = allowed_gemini_tools(brief)
    if "run_shell_command" not in gemini_tools:
        raise ValueError(
            "allowed_tools must include Bash (or run_shell_command): the native write probe "
            "runs through run_shell_command inside the ACP session"
        )
    if (
        not isinstance(brief.get("resolved_model"), str)
        or not brief["resolved_model"].strip()
    ):
        raise ValueError("resolved_model must be a non-empty string")
    staging = Path(brief["report_staging_path"])
    incoming = repo / ".harness/.sandboxes/scratch/inbox"
    if not staging.is_absolute() or staging.parent.resolve() != incoming.resolve():
        raise ValueError(
            "report_staging_path must be in the incoming reports directory"
        )
    worktree = Path.cwd().resolve()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    prompt = build_prompt(brief, brief_path, repo, worktree, sha)
    if args.extra_prompt_file:
        prompt += "\n" + Path(args.extra_prompt_file).read_text(encoding="utf-8")
    binary = resolve_gemini(args.gemini_bin)
    directories = check_directories(brief)
    policy_toml = build_policy_toml(brief)
    placeholder_policy = (
        repo
        / ".harness/.sandboxes/scratch"
        / f"gemini-policy-{brief['dispatch_id']}.toml"
    )
    command = worker_command(
        brief,
        placeholder_policy,
        binary,
        include_directories=directories,
    )
    job: Job = {
        "command": command,
        "policy_toml": policy_toml,
        "probe": native_write_probe(brief, worktree, directories),
        "prompt": prompt,
        "brief": brief,
        "worktree": str(worktree),
    }
    skip = skill_session.skip_reason(brief, os.environ)
    if skip is not None:
        print(
            f"gemini worker: skill profile not applied: {skip}",
            file=sys.stderr,
            flush=True,
        )
    if args.dry_run:
        if skip is None:
            skill_session.verify_brief(repo, brief)
        print(
            json.dumps(
                {
                    "cwd": str(worktree),
                    "command": command,
                    "policy_toml": policy_toml,
                    "probe": job["probe"],
                    "prompt": prompt,
                }
            )
        )
        return 0
    worker_write_probe.prepare_directories(directories)
    with skill_session.exit_on_sigterm():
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


def read_context_section(args: argparse.Namespace) -> int:
    brief = json.loads(Path(args.brief).read_bytes())
    dispatch_id = brief["dispatch_id"]
    if (
        brief.get("role") != "code-review"
        or not (brief.get("context_package_summary") or {}).get("review_focus")
        or not re.fullmatch(r"dispatch-[a-zA-Z0-9-]+", dispatch_id)
    ):
        raise ValueError("expected a compact review brief")
    runs = Path(args.repo).resolve() / ".harness/.sandboxes/runs"
    path = runs / f"review-context-{dispatch_id}.json"
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != brief["context_package_sha256"]:
        raise ValueError("review Context Package hash differs from the approved brief")
    package = json.loads(content)
    if package.get("context_package_id") != brief["context_package_id"]:
        raise ValueError("review Context Package does not match the approved brief")
    if args.section not in package:
        raise ValueError(
            "requested section is absent from the pinned review Context Package"
        )
    print(json.dumps({args.section: package[args.section]}, ensure_ascii=False))
    return 0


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
