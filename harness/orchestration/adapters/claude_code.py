#!/usr/bin/env python3
"""Observable Claude Code adapter. Native permissions stay enabled; no approval bypass flags."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import threading
from typing import BinaryIO
import uuid

# Reuse the coordinator's source/installed namespace bootstrap, without running its CLI.
if __package__ in {None, ""}:
    runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "coordinator.py"),
        run_name="adapter_bootstrap",
    )

from harness.adapters import claude_worker
from harness.orchestration.adapters.base import (
    AdapterSpec,
    WorkerOutcomeUnknown,
    build_worker_prompt,
    is_runtime_supervised as _runtime_supervised,
    make_event_publisher,
    probe_network as _network,
    project_hooks,
    run_adapter_main,
    run_dispatch,
    run_supervise,
    start_stderr_reader,
    write_json_atomic as _write,
)
from harness.orchestration.core.utils import JsonObject, _canonical
from harness.orchestration.operation_access import probe_worker_resources
from harness.orchestration.runtime_permissions import stage_request
from harness.orchestration.worker_observation import visible_events

_SPEC = AdapterSpec(
    adapter_file=Path(__file__),
    required_help_flags=(
        "--verbose",
        "--output-format",
        "--model",
        "--effort",
        "--permission-mode",
        "--session-id",
        "--tools",
        "manual",
        "--input-format",
        "--permission-prompts",
    ),
    help_error="runtime lacks required streaming/session options",
    help_remedy="select a compatible runtime; no worker was launched",
    shell_tool="Bash",
)


def _prompt(args: argparse.Namespace, brief: JsonObject) -> str:
    return build_worker_prompt(
        args, brief, adapter_file=Path(__file__), shell_tool=_SPEC.shell_tool
    )


def _stream_runtime(
    process: subprocess.Popen[bytes],
    root: Path,
    brief: JsonObject,
    launch_id: str,
    session: str,
    prompt: str,
    output: BinaryIO,
) -> None:
    """SDK-style control frames keep native permission answers outside model messages.

    Protocol reference: anthropics/claude-agent-sdk-python, _internal/query.py.
    No hook callbacks, SDK MCP servers or persistent permission changes are registered.
    """
    assert process.stdin is not None and process.stdout is not None
    stdin, stdout = process.stdin, process.stdout
    done, initialized = threading.Event(), threading.Event()
    write_lock = threading.Lock()
    publish = make_event_publisher(output)
    error_reader = start_stderr_reader(process, publish)
    control = root / "control"
    pending: dict[str, JsonObject] = {}
    pending_lock = threading.Lock()
    init_id = launch_id + "-initialize"

    def send(value: JsonObject) -> None:
        with write_lock:
            stdin.write((json.dumps(value) + "\n").encode())
            stdin.flush()

    def controls() -> None:
        while not done.wait(0.05):
            for path in (control / "responses").glob("*.json"):
                try:
                    value = json.loads(path.read_bytes())
                    request_id = value["request_id"]
                    with pending_lock:
                        request = pending.get(request_id)
                    original = control / "pending" / path.name
                    if (
                        request is None
                        or value.get("dispatch_id") != brief["dispatch_id"]
                        or value.get("launch_id") != launch_id
                        or hashlib.sha256(original.read_bytes()).hexdigest()
                        != value.get("request_sha256")
                    ):
                        continue
                    staged = json.loads(original.read_bytes())
                    if (
                        staged["request"].get("input_sha256")
                        != hashlib.sha256(
                            _canonical(request["request"].get("input", {})).encode()
                        ).hexdigest()
                    ):
                        continue
                    answer = value["response"]["response"]
                    choice = answer["response"]
                    if (
                        value["response"].get("type") != "control_response"
                        or answer.get("subtype") != "success"
                        or set(answer) != {"subtype", "request_id", "response"}
                        or set(choice)
                        != (
                            {"behavior"}
                            if choice.get("behavior") == "allow"
                            else {"behavior", "message"}
                        )
                        or answer.get("request_id") != request_id
                        or choice.get("behavior") not in {"allow", "deny"}
                        or (
                            choice["behavior"] == "allow"
                            and request["request"].get("tool_name")
                            not in brief.get("allowed_tools", [])
                        )
                    ):
                        continue
                    if choice["behavior"] == "allow":
                        choice["updatedInput"] = request["request"].get("input", {})
                    send(value["response"])
                    with (control / "decisions.jsonl").open(
                        "a", encoding="utf-8"
                    ) as audit:
                        audit.write(
                            json.dumps(
                                {
                                    "dispatch_id": brief["dispatch_id"],
                                    "launch_id": launch_id,
                                    "request_id": request_id,
                                    "request_sha256": value["request_sha256"],
                                    "behavior": choice["behavior"],
                                    "source": "console-operator",
                                }
                            )
                            + "\n"
                        )
                    with pending_lock:
                        pending.pop(request_id, None)
                    path.unlink(missing_ok=True)
                    original.unlink(missing_ok=True)
                except (OSError, ValueError, KeyError, TypeError):
                    continue

    responder = threading.Thread(target=controls, daemon=True)
    responder.start()
    send(
        {
            "type": "control_request",
            "request_id": init_id,
            "request": {"subtype": "initialize"},
        }
    )

    def initialization_watchdog() -> None:
        if not initialized.wait(30) and not done.is_set() and process.poll() is None:
            process.terminate()

    threading.Thread(target=initialization_watchdog, daemon=True).start()
    try:
        while raw := stdout.readline(1048576):
            try:
                value = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(value, dict):
                continue
            for event in visible_events(value):
                publish(event)
            if (
                value.get("type") == "control_response"
                and value.get("response", {}).get("request_id") == init_id
            ):
                if value["response"].get("subtype") != "success":
                    process.terminate()
                    break
                if not initialized.is_set():
                    initialized.set()
                    send(
                        {
                            "type": "user",
                            "session_id": session,
                            "message": {"role": "user", "content": prompt},
                        }
                    )
            elif value.get("type") == "control_request":
                if value.get("request", {}).get("subtype") == "can_use_tool":
                    stage_request(control, brief, launch_id, value)
                    with pending_lock:
                        pending[value["request_id"]] = value
                else:
                    send(
                        {
                            "type": "control_response",
                            "response": {
                                "subtype": "error",
                                "request_id": value.get("request_id"),
                                "error": "Unsupported native host request",
                            },
                        }
                    )
            elif value.get("type") == "control_cancel_request":
                request_id = str(value.get("request_id", ""))
                with pending_lock:
                    pending.pop(request_id, None)
                (
                    control
                    / "pending"
                    / (hashlib.sha256(request_id.encode()).hexdigest() + ".json")
                ).unlink(missing_ok=True)
            elif value.get("type") == "result":
                # This adapter runs one role, with no SDK background tasks. A final result ends
                # its input stream; an open stream would otherwise keep print-mode alive.
                with write_lock:
                    stdin.close()
    finally:
        done.set()
        responder.join(timeout=1)
        initialized.set()
        if not stdin.closed:
            stdin.close()
        process.wait(timeout=10)
        error_reader.join(timeout=1)


def supervise(args: argparse.Namespace, brief: JsonObject) -> JsonObject:
    session = str(uuid.uuid4())
    settings = project_hooks(claude_worker.session_settings, args, brief)
    if args.worker_sandbox == "disabled":
        settings["sandbox"] = {"enabled": False}
    command = [
        args.runtime_executable,
        "-p",
        "--verbose",
        "--output-format",
        "stream-json",
        "--model",
        brief["resolved_model"],
        "--effort",
        brief["resolved_effort"],
        "--permission-mode",
        "manual",
        "--permission-prompts",
        "host",
        "--permission-prompt-tool",
        "stdio",
        "--input-format",
        "stream-json",
        "--session-id",
        session,
        "--tools",
        ",".join(brief.get("allowed_tools", [])),
    ]
    if settings:
        command += ["--settings", json.dumps(settings)]
    return run_supervise(
        args,
        brief,
        command=command,
        session=session,
        prompt=_prompt(args, brief),
        stream_fn=_stream_runtime,
    )


def dispatch(args: argparse.Namespace, brief: JsonObject) -> JsonObject:
    return run_dispatch(
        args,
        brief,
        spec=_SPEC,
        supervise_fn=supervise,
        network_fn=_network,
        probe_fn=probe_worker_resources,
    )


def main() -> int:
    return run_adapter_main(
        description=__doc__,
        default_endpoint=os.environ.get(
            "ANTHROPIC_BASE_URL", "https://api.anthropic.com"
        ),
        default_executable="claude",
        supervise_fn=supervise,
        dispatch_fn=dispatch,
        network_fn=_network,
        probe_fn=probe_worker_resources,
    )


__all__ = [
    "WorkerOutcomeUnknown",
    "_network",
    "_prompt",
    "_runtime_supervised",
    "_write",
    "dispatch",
    "main",
    "supervise",
]


if __name__ == "__main__":
    raise SystemExit(main())
