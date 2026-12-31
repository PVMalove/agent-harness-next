#!/usr/bin/env python3
"""Observable Gemini CLI ACP adapter. Native permissions stay enabled; no approval bypass flags."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import threading
import uuid
from functools import partial
from pathlib import Path
from typing import BinaryIO, cast

# Reuse the coordinator's source/installed namespace bootstrap, without running its CLI.
if __package__ in {None, ""}:
    runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "coordinator.py"),
        run_name="adapter_bootstrap",
    )

from harness.adapters import gemini_worker, worker_common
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
from harness.orchestration.worker_observation import redact_visible

_SPEC = AdapterSpec(
    adapter_file=Path(__file__),
    required_help_flags=("--acp", "--policy", "--model"),
    help_error="runtime lacks required ACP/policy options",
    help_remedy="select a compatible Gemini CLI runtime; no worker was launched",
    shell_tool="run_shell_command",
)

GEMINI_TO_HARNESS_TOOL: dict[str, str] = {
    "run_shell_command": "Bash",
    "write_file": "Write",
    "replace": "Edit",
    "read_file": "Read",
    "list_directory": "Read",
    "grep_search": "Grep",
    "search_file_content": "Grep",
    "glob": "Glob",
}
# Commands that only show something. The policy sends every command here for the hooks to check; the
# operator is not asked about these, just as Gemini CLI itself does not ask about them.
SHOWS = re.compile(
    r"\s*(?:(?:cat|cd|cut|echo|grep|head|id|ls|nl|paste|pwd|rev|seq|stat|tac|tail|tr|uname|wc|which"
    r"|whoami)(?:\s[^()<>$`&]*)?|git (?:status|log|diff|show)(?: (?!--(?:output|ext-diff|textconv))"
    r"[^()<>$`&\s]+)*)\s*"
)


def _normalize_tool_name(tool_call: JsonObject) -> str:
    raw_name = tool_call.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        name = raw_name.strip()
    else:
        tc_id = tool_call.get("toolCallId")
        name = (
            tc_id.split("__", 1)[0].strip()
            if isinstance(tc_id, str) and "__" in tc_id
            else "unknown"
        )
    return GEMINI_TO_HARNESS_TOOL.get(name, name)


def _extract_tool_input(tool_call: JsonObject) -> JsonObject:
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict):
        return raw_input
    result: JsonObject = {}
    if isinstance(tool_call.get("title"), str):
        result["title"] = tool_call["title"]
    if isinstance(tool_call.get("locations"), list):
        result["locations"] = tool_call["locations"]
    return result


def _only_shows(tool_call: JsonObject, brief: JsonObject) -> bool:
    """Whether a tool of the role only reads: a file, a search or a command of ``SHOWS``."""
    tool_name = _normalize_tool_name(tool_call)
    if tool_name not in brief.get("allowed_tools", []):
        return False
    if tool_name != "Bash":
        return tool_name in ("Read", "Grep", "Glob")
    given = gemini_worker.shell_input(tool_call, Path(brief["worktree"]))
    command = given.get("command")
    return isinstance(command, str) and all(
        SHOWS.fullmatch(part) for part in re.split(r"&&|\|\||[;|\n]", command)
    )


def _extract_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return str(content["text"])
        inner = content.get("content")
        if isinstance(inner, dict) and isinstance(inner.get("text"), str):
            return str(inner["text"])
    if isinstance(content, list):
        return "\n".join(part for item in content if (part := _extract_text(item)))
    return ""


def _prompt(args: argparse.Namespace, brief: JsonObject) -> str:
    return build_worker_prompt(
        args, brief, adapter_file=Path(__file__), shell_tool=_SPEC.shell_tool
    )


def _stream_runtime(
    guard: Path,
    process: subprocess.Popen[bytes],
    root: Path,
    brief: JsonObject,
    launch_id: str,
    _session: str,
    prompt: str,
    output: BinaryIO,
) -> None:
    """ACP JSON-RPC 2.0 stream with interactive console permission staging (ADR 0050)."""
    assert process.stdin is not None and process.stdout is not None
    stdin, stdout = process.stdin, process.stdout
    done, initialized = threading.Event(), threading.Event()
    write_lock = threading.Lock()
    publish = make_event_publisher(output)
    error_reader = start_stderr_reader(process, publish)
    control = root / "control"
    # request_id (str) -> (raw ACP jsonrpc id, staged can_use_tool dict)
    pending: dict[str, tuple[object, JsonObject]] = {}
    pending_lock = threading.Lock()

    def send(value: JsonObject) -> None:
        with write_lock:
            stdin.write((json.dumps(value) + "\n").encode())
            stdin.flush()

    def reply(acp_id: object, option_id: str) -> None:
        outcome = {"outcome": "selected", "optionId": option_id}
        send({"jsonrpc": "2.0", "id": acp_id, "result": {"outcome": outcome}})

    def controls() -> None:
        while not done.wait(0.05):
            for path in (control / "responses").glob("*.json"):
                try:
                    value = json.loads(path.read_bytes())
                    request_id = value["request_id"]
                    with pending_lock:
                        entry = pending.get(request_id)
                    original = control / "pending" / path.name
                    if (
                        entry is None
                        or value.get("dispatch_id") != brief["dispatch_id"]
                        or value.get("launch_id") != launch_id
                        or hashlib.sha256(original.read_bytes()).hexdigest()
                        != value.get("request_sha256")
                    ):
                        continue
                    acp_id, request = entry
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
                    option_id = (
                        "proceed_once" if choice["behavior"] == "allow" else "cancel"
                    )
                    send(
                        {
                            "jsonrpc": "2.0",
                            "id": acp_id,
                            "result": {
                                "outcome": {
                                    "outcome": "selected",
                                    "optionId": option_id,
                                }
                            },
                        }
                    )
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

    init_id = 1
    session_req_id = 2
    prompt_req_id = 3
    send(
        {
            "jsonrpc": "2.0",
            "id": init_id,
            "method": "initialize",
            "params": {"protocolVersion": 1, "clientCapabilities": {}},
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
            method = value.get("method")
            if method == "session/update":
                params = value.get("params")
                update = params.get("update") if isinstance(params, dict) else None
                if not isinstance(update, dict):
                    continue
                update_type = update.get("sessionUpdate")
                if update_type == "agent_thought_chunk":
                    continue
                if update_type == "agent_message_chunk":
                    text = _extract_text(update.get("content"))
                    if text:
                        publish({"kind": "output", "text": redact_visible(text)})
                elif update_type == "tool_call":
                    tool_name = _normalize_tool_name(update)
                    if tool_name:
                        publish({"kind": "tool", "text": redact_visible(tool_name)})
                elif update_type == "tool_call_update":
                    status = update.get("status")
                    if isinstance(status, str) and status in ("completed", "failed"):
                        tool_name = _normalize_tool_name(update)
                        publish(
                            {
                                "kind": "tool-result",
                                "text": redact_visible(f"{tool_name}: {status}"),
                            }
                        )
                continue

            if method == "session/request_permission" and "id" in value:
                acp_id = value["id"]
                params = value.get("params")
                tool_call = params.get("toolCall") if isinstance(params, dict) else None
                if not isinstance(tool_call, dict):
                    reply(acp_id, "cancel")
                    continue
                # The hooks check every call. The operator decides about the calls that change
                # something, but not about what the hooks refuse.
                hooks = gemini_worker.ask_hooks(
                    tool_call,
                    cast(worker_common.Brief, brief),
                    Path(brief["worktree"]),
                    guard,
                    attended=True,
                )
                if hooks.decision == "deny":
                    text = redact_visible(hooks.reason)
                    publish({"kind": "permission", "text": text})
                    reply(acp_id, "cancel")
                    continue
                if hooks.decision == "allow" and _only_shows(tool_call, brief):
                    reply(acp_id, "proceed_once")
                    continue
                request_id = str(acp_id)
                staged_req: JsonObject = {
                    "request_id": request_id,
                    "request": {
                        "subtype": "can_use_tool",
                        "tool_name": _normalize_tool_name(tool_call),
                        "input": _extract_tool_input(tool_call),
                    },
                }
                if hooks.decision == "ask":
                    staged_req["request"]["decision_reason"] = hooks.reason
                stage_request(control, brief, launch_id, staged_req)
                with pending_lock:
                    pending[request_id] = (acp_id, staged_req)
                continue

            if method is not None and "id" in value:
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": value["id"],
                        "error": {
                            "code": -32601,
                            "message": "Unsupported native host request",
                        },
                    }
                )
                continue

            msg_id = value.get("id")
            if msg_id == init_id:
                if "error" in value or not isinstance(value.get("result"), dict):
                    process.terminate()
                    break
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": session_req_id,
                        "method": "session/new",
                        "params": {"cwd": str(brief["worktree"]), "mcpServers": []},
                    }
                )
            elif msg_id == session_req_id:
                result = value.get("result")
                session_id = (
                    result.get("sessionId") if isinstance(result, dict) else None
                )
                if (
                    "error" in value
                    or not isinstance(session_id, str)
                    or not session_id
                ):
                    process.terminate()
                    break
                if not initialized.is_set():
                    initialized.set()
                    publish({"kind": "system", "text": "Runtime session connected"})
                    send(
                        {
                            "jsonrpc": "2.0",
                            "id": prompt_req_id,
                            "method": "session/prompt",
                            "params": {
                                "sessionId": session_id,
                                "prompt": [{"type": "text", "text": prompt}],
                            },
                        }
                    )
            elif msg_id == prompt_req_id:
                result = value.get("result")
                stop_reason = (
                    result.get("stopReason") if isinstance(result, dict) else None
                )
                label = (
                    stop_reason
                    if isinstance(stop_reason, str) and stop_reason
                    else "completed"
                )
                ok = "error" not in value and label in ("end_turn", "completed")
                publish({"kind": "result" if ok else "error", "text": f"Turn {label}"})
                with write_lock:
                    stdin.close()
                break
    finally:
        done.set()
        responder.join(timeout=1)
        initialized.set()
        if not stdin.closed:
            stdin.close()
        process.wait(timeout=10)
        error_reader.join(timeout=1)


def supervise(args: argparse.Namespace, brief: JsonObject) -> JsonObject:
    guard = project_hooks(worker_common.project_guard, args, brief)
    root = Path(args.receipt).parent
    policy_path = root / "policy.toml"
    session = str(uuid.uuid4())
    policy = gemini_worker.policy_toml(cast(worker_common.Brief, brief))
    policy_path.write_text(policy, encoding="utf-8")
    policy_path.chmod(0o600)
    command = [
        args.runtime_executable,
        "--acp",
        "-m",
        brief["resolved_model"],
        "--policy",
        str(policy_path),
        "--include-directories",
        str(Path(brief["report_staging_path"]).parent),
    ]
    return run_supervise(
        args,
        brief,
        command=command,
        session=session,
        prompt=_prompt(args, brief),
        stream_fn=partial(_stream_runtime, guard),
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
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"
        ),
        default_executable="gemini",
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
