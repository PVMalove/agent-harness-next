"""Shared lifecycle, preflight, prompt, and supervision plumbing for observable adapters."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from harness.adapters import modern_web_guidance, worker_common
from harness.orchestration.core.constants import RUNNER_OWNED_ROLES
from harness.orchestration.core.developer_skill import (
    DEVELOPER_SKILL_RELATIVE,
    INSTRUCTION as DEVELOPER_SKILL_INSTRUCTION,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _read_object,
    _sanitise,
)
from harness.orchestration.core.worker_contract import (
    INSTRUCTION as CONTRACT_INSTRUCTION,
    ROLES_RELATIVE,
    RULES_RELATIVE,
)
from harness.orchestration.operation_access import probe_worker_resources
from harness.orchestration.worker_observation import (
    PROTOCOL,
    process_identity,
    redact_visible,
)
from harness.storage import storage_path


class WorkerOutcomeUnknown(CoordinatorError):
    """A supervisor was launched; a missing receipt cannot prove that no worker exists."""


class AdapterCallable(Protocol):
    def __call__(
        self, args: argparse.Namespace, brief: JsonObject, /
    ) -> JsonObject: ...


class ResourceProbe(Protocol):
    def __call__(
        self, repo: Path, brief: JsonObject, *, state_dir: Path | None = None
    ) -> JsonObject: ...


class StreamRunner(Protocol):
    def __call__(
        self,
        process: subprocess.Popen[bytes],
        root: Path,
        brief: JsonObject,
        launch_id: str,
        session: str,
        prompt: str,
        output: BinaryIO,
        /,
    ) -> None: ...


@dataclass(frozen=True)
class AdapterSpec:
    """Declarative differences between observable runtime adapters."""

    adapter_file: Path
    required_help_flags: tuple[str, ...]
    help_error: str
    help_remedy: str
    shell_tool: str


def probe_network(args: argparse.Namespace, brief: JsonObject) -> JsonObject:
    """Verify credential-free HTTP(S) reachability of the configured runtime endpoint."""
    endpoint = args.endpoint
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
    ):
        raise CoordinatorError(
            "invalid runtime probe endpoint",
            remedy="use a credential-free HTTP(S) endpoint; no authentication is sent",
        )
    plan = brief.get("runtime_access", {})
    if any(
        source != "legacy" for source in plan.get("sources", {}).values()
    ) and parsed.hostname not in plan.get("network", {}).get("hosts", []):
        raise CoordinatorError(
            "runtime endpoint host is outside the approved network plan",
            remedy="propose and approve the required network host before launch",
        )

    class NoRedirect(HTTPRedirectHandler):
        # Reachability never grants a redirect outside the approved host.
        max_redirections = 0
        max_repeats = 0

    try:
        with build_opener(NoRedirect()).open(
            Request(endpoint, method="HEAD"), timeout=5
        ) as response:
            status = response.status
    except HTTPError as exc:
        status = (
            exc.code
        )  # An HTTP refusal still proves reachability, never model readiness.
    except (URLError, OSError) as exc:
        raise CoordinatorError(
            "runtime endpoint is unreachable",
            remedy="prepare network access in this context before launch",
        ) from exc
    return {
        "host": parsed.hostname,
        "http_status": status,
        "authentication": "not_checked",
        "model_readiness": "unverified",
    }


def write_json_atomic(path: Path, data: JsonObject) -> None:
    """Atomically write a private 0600 JSON file via a sibling `.tmp` file."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)


def build_worker_prompt(
    args: argparse.Namespace,
    brief: JsonObject,
    *,
    adapter_file: Path,
    shell_tool: str,
    mwg_cli: modern_web_guidance.InstalledCli | None = None,
) -> str:
    """Render the standard worker startup prompt pinned to the dispatch brief."""
    coordinator = [
        sys.executable,
        str(adapter_file.resolve().parents[1] / "coordinator.py"),
        "--repo",
        str(Path(args.repo).resolve()),
    ]
    if args.state_dir:
        coordinator += ["--state-dir", args.state_dir]
    cli = shlex.join(coordinator)
    probe = shlex.join(
        [
            sys.executable,
            str(adapter_file.resolve()),
            "probe",
            "--repo",
            args.repo,
            "--brief",
            args.brief,
            "--endpoint",
            args.endpoint,
        ]
        + (["--state-dir", args.state_dir] if args.state_dir else [])
    )
    reason = brief.get("retry_reason")
    skill = (
        DEVELOPER_SKILL_INSTRUCTION.format(
            path=(Path(args.repo).resolve() / DEVELOPER_SKILL_RELATIVE).resolve()
        )
        + "\n"
        if brief["role"] == "developer"
        else ""
    )
    mwg_line = modern_web_guidance.prompt_instruction(
        Path(args.repo).resolve(), brief, mwg_cli
    )
    if mwg_line:
        skill += mwg_line + "\n"
    contracts = CONTRACT_INSTRUCTION.format(
        roles=(Path(args.repo).resolve() / ROLES_RELATIVE).resolve(),
        rules=(Path(args.repo).resolve() / RULES_RELATIVE).resolve(),
        role=brief["role"],
    )
    return f"""You are the {brief['role']} worker for dispatch {brief['dispatch_id']}.
{contracts}
Immutable brief: {Path(args.brief).resolve()}
Report staging path: {brief['report_staging_path']}
Expected worktree: {brief['worktree']}
Expected startup SHA: {brief.get('snapshot_commit')}
Before task work, run git rev-parse --show-toplevel, git branch --show-current, and git rev-parse HEAD.
Stop on a mismatch. Do not reset or modify the brief.
Run this access probe through your actual native {shell_tool} tool before task work:
{probe}
If ready is false, stop before implementation. Preserve its exact resource, errno/refusal and remedy.
A successful adapter-side probe does not prove your native sandbox access.
Confirm your actual model and probed Git worktree:
{cli} dispatch self-report --dispatch {brief['dispatch_id']} --model "<actual active model>" --worktree "<actual Git top-level>"
If self-report fails, stop before task work. Do not copy an expected model as evidence.
After successful self-report, run {cli} dispatch heartbeat --dispatch {brief['dispatch_id']}
Repeat heartbeat at least every {brief.get('liveness', {}).get('heartbeat_every_seconds')} seconds while working.
Use the pinned Context Package and work only inside the brief's scope and commit plan.
For more of the package, run {cli} context-package show --dispatch {brief['dispatch_id']} --section <section>
(for example related_tests, precedent_cards, memory or goal).
Architect retry reason, when present: {json.dumps(reason, ensure_ascii=False)}
Write one honest completion report to the exact staging path. Use report_language: ru,
outcome completed|blocked|failed, checks_run result pass|fail|not_run, and status/details objects for risks/blockers.
Then run {cli} report submit --compact --file {shlex.quote(brief['report_staging_path'])}.
If submission fails, preserve the original file and return the exact command and error.
If the result includes completion, relay it for report complete; never submit again.
The monitor reads the runtime events of this session; write text only for a blocker and the final result.
{skill}"""


def make_event_publisher(output: BinaryIO) -> Callable[[JsonObject], None]:
    """Build a thread-safe bounded JSONL event publisher (10 MiB rollover)."""
    output_lock = threading.Lock()

    def publish(event: JsonObject) -> None:
        with output_lock:
            if output.tell() >= 10 * 1024 * 1024:
                output.seek(0)
                output.truncate()
            output.write(
                (json.dumps({"type": "harness-event", **event}) + "\n").encode()
            )
            output.flush()

    return publish


def start_stderr_reader(
    process: subprocess.Popen[bytes], publish: Callable[[JsonObject], None]
) -> threading.Thread:
    """Spawn a daemon thread forwarding redacted process stderr lines into the event log."""

    def errors() -> None:
        assert process.stderr is not None
        while raw := process.stderr.readline(65536):
            publish(
                {
                    "kind": "stderr",
                    "text": redact_visible(raw.decode("utf-8", errors="replace")),
                }
            )

    reader = threading.Thread(target=errors, daemon=True)
    reader.start()
    return reader


def project_hooks[T](
    read: Callable[[Path, Path], T], args: argparse.Namespace, brief: JsonObject
) -> T:
    """What `read` takes from the project hooks of this worker; without them none may start."""
    try:
        return read(Path(args.repo).resolve(), Path(brief["worktree"]))
    except ValueError as exc:
        raise CoordinatorError(
            str(exc),
            remedy="run the repair command that `harness health <repo>` names, then repeat the launch",
        ) from exc


def run_supervise(
    args: argparse.Namespace,
    brief: JsonObject,
    *,
    command: list[str],
    session: str,
    prompt: str,
    stream_fn: StreamRunner,
) -> JsonObject:
    """Launch the runtime process, emit receipt/events/terminal files, and stream protocol I/O."""
    root = Path(args.receipt).parent
    log = root / "events.jsonl"
    terminal = root / "terminal.json"
    launch_id = root.name
    for directory in (root / "control/pending", root / "control/responses"):
        directory.mkdir(parents=True, mode=0o700)
    with log.open("xb") as output:
        log.chmod(0o600)
        with project_hooks(worker_common.checked_programs, args, brief):
            process = subprocess.Popen(
                command,
                cwd=brief["worktree"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        receipt: JsonObject = {
            "protocol": PROTOCOL,
            "dispatch_id": brief["dispatch_id"],
            "launch_id": launch_id,
            "runtime_session_id": session,
            "worker_started": True,
            "visibility": args.visibility,
            "process": process_identity(process.pid),
            "log_path": str(log),
            "terminal_path": str(terminal),
            "preflight": {"worker_context": "pending-native-probe"},
        }
        write_json_atomic(Path(args.receipt), receipt)
        stream_fn(process, root, brief, launch_id, session, prompt, output)
    write_json_atomic(
        terminal,
        {
            "dispatch_id": brief["dispatch_id"],
            "launch_id": launch_id,
            "exit_code": process.returncode,
            "source": "runtime-supervisor",
        },
    )
    return receipt


def is_runtime_supervised(brief: JsonObject) -> bool:
    """Whether the runtime supervisor started this adapter for the brief's own dispatch.

    The runtime labels a launch with ``HARNESS_OPERATION_ID`` and ``HARNESS_DISPATCH_ID``, and
    every child process inherits both. A process that inherited them from a supervised worker,
    such as a test the worker runs, names another dispatch, so it keeps the background launch
    (issue #1291).
    """
    return bool(os.environ.get("HARNESS_OPERATION_ID")) and (
        os.environ.get("HARNESS_DISPATCH_ID") == brief["dispatch_id"]
    )


def run_dispatch(
    args: argparse.Namespace,
    brief: JsonObject,
    *,
    spec: AdapterSpec,
    supervise_fn: AdapterCallable,
    network_fn: AdapterCallable = probe_network,
    probe_fn: ResourceProbe = probe_worker_resources,
) -> JsonObject:
    """Validate preflight invariants and start the adapter supervisor (foreground or detached)."""
    if brief["role"] in RUNNER_OWNED_ROLES or brief.get("purpose") == "publish":
        raise CoordinatorError(
            "QA and publish use their coordinator-owned boundaries",
            remedy="use qa run or dispatch publish, not the worker adapter",
        )
    if (
        args.visibility == "console"
        and os.environ.get("HARNESS_CONSOLE_ATTACHED") != "1"
    ):
        raise CoordinatorError(
            "a visible Harness console is required before worker launch",
            remedy="send from the Harness console, or explicitly choose --visibility=background",
        )
    if (
        args.worker_sandbox == "disabled"
        and brief.get("runtime_access", {}).get("mode") != "unsandboxed"
    ):
        raise CoordinatorError(
            "disabling the worker sandbox requires an approved unsandboxed plan",
            remedy="select the task's runtime access mode before propose/approval; global settings stay unchanged",
        )
    evidence = probe_fn(
        Path(args.repo).resolve(),
        brief,
        state_dir=Path(args.state_dir) if args.state_dir else None,
    )
    if not evidence["ready"]:
        refused = [
            check for check in evidence["checks"] if check["state"] != "verified"
        ]
        raise CoordinatorError(
            "adapter access probe refused: " + json.dumps(refused),
            remedy="prepare the named resource in this execution context; do not repeat identical EROFS/EPERM launches",
        )
    project_hooks(worker_common.project_guard, args, brief)
    executable = shutil.which(args.runtime_executable)
    if executable is None:
        raise CoordinatorError(
            "runtime executable is unavailable",
            remedy="install or select --runtime-executable; it is not the adapter executable",
        )
    help_result = subprocess.run(
        [executable, "--help"], capture_output=True, text=True, timeout=10
    )
    if help_result.returncode or any(
        flag not in help_result.stdout for flag in spec.required_help_flags
    ):
        raise CoordinatorError(spec.help_error, remedy=spec.help_remedy)
    network = network_fn(args, brief)
    root = storage_path(Path(args.repo), "logs", "workers") / (
        "launch-" + uuid.uuid4().hex
    )
    root.mkdir(parents=True, mode=0o700)
    receipt_file = root / "receipt.json"
    if is_runtime_supervised(brief):
        # The runtime supervisor started this adapter (ADR 0022): the worker runs in the
        # foreground and the adapter exits with it, so the runtime watches the worker itself.
        foreground = argparse.Namespace(**{**vars(args), "receipt": str(receipt_file)})
        receipt = supervise_fn(foreground, brief)
        receipt["preflight"]["adapter_network"] = network
        terminal = _read_object(Path(receipt["terminal_path"]), "terminal record")
        receipt["worker_exit_code"] = terminal.get("exit_code")
        return receipt
    command = [
        sys.executable,
        str(spec.adapter_file.resolve()),
        "supervise",
        "--repo",
        args.repo,
        "--brief",
        args.brief,
        "--runtime-executable",
        executable,
        "--visibility",
        args.visibility,
        "--worker-sandbox",
        args.worker_sandbox,
        "--endpoint",
        args.endpoint,
        "--receipt",
        str(receipt_file),
    ]
    if args.state_dir:
        command += ["--state-dir", args.state_dir]
    with (root / "supervisor.log").open("xb") as errors:
        supervisor = subprocess.Popen(
            command,
            cwd=brief["worktree"],
            stdin=subprocess.DEVNULL,
            stdout=errors,
            stderr=subprocess.PIPE,
            start_new_session=os.name != "nt",
        )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if receipt_file.is_file():
            receipt = _read_object(receipt_file, "launch receipt")
            receipt["preflight"]["adapter_network"] = network
            return receipt
        if supervisor.poll() is not None:
            raise WorkerOutcomeUnknown(
                "runtime supervisor exited before launch receipt",
                remedy="inspect the local supervisor log; do not infer worker termination from a missing receipt",
            )
        time.sleep(0.03)
    raise WorkerOutcomeUnknown(
        "runtime launch receipt timed out",
        remedy="inspect the same supervisor; do not start another worker",
    )


def run_adapter_main(
    *,
    description: str | None,
    default_endpoint: str,
    default_executable: str,
    supervise_fn: AdapterCallable,
    dispatch_fn: AdapterCallable,
    network_fn: AdapterCallable = probe_network,
    probe_fn: ResourceProbe = probe_worker_resources,
) -> int:
    """CLI entrypoint shared by observable worker adapters (`dispatch`, `probe`, `supervise`)."""
    parser = argparse.ArgumentParser(description=description)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("dispatch", "probe", "supervise"):
        command = commands.add_parser(name)
        command.add_argument("--repo", required=True)
        command.add_argument("--brief", required=True)
        command.add_argument("--state-dir")
        command.add_argument("--endpoint", default=default_endpoint)
        command.add_argument("--runtime-executable", default=default_executable)
        command.add_argument(
            "--visibility", choices=("console", "background"), default="console"
        )
        command.add_argument(
            "--worker-sandbox", choices=("inherit", "disabled"), default="inherit"
        )
        if name == "supervise":
            command.add_argument("--receipt", required=True)
    args = parser.parse_args()
    try:
        brief = _read_object(Path(args.brief), "immutable brief")
        if args.command == "probe":
            evidence = probe_fn(
                Path(args.repo).resolve(),
                brief,
                state_dir=Path(args.state_dir) if args.state_dir else None,
            )
            evidence["network"] = (
                network_fn(args, brief)
                if evidence["ready"]
                else {"state": "not_checked"}
            )
            print(json.dumps(evidence))
            return 0 if evidence["ready"] else 2
        if args.command == "supervise":
            supervise_fn(args, brief)
            return 0
        result = dispatch_fn(args, brief)
        print(json.dumps(result))
        # In the foreground of the runtime supervisor the adapter exits with its worker.
        code = result.get("worker_exit_code")
        return (
            code if isinstance(code, int) and 0 <= code < 256 else int(code is not None)
        )
    except (CoordinatorError, OSError, subprocess.TimeoutExpired) as exc:
        print(
            json.dumps(
                {
                    "protocol": PROTOCOL,
                    "worker_started": False
                    if args.command != "supervise"
                    and not isinstance(exc, WorkerOutcomeUnknown)
                    else None,
                    "error": _sanitise(str(exc)),
                    "remedy": getattr(
                        exc, "remedy", "inspect runtime access and native permissions"
                    ),
                }
            )
        )
        return 2
