"""Unit tests for Antigravity CLI standalone and observable ACP adapters."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import cast

from harness.adapters import antigravity_worker, worker_write_probe
from harness.adapters.worker_common import Brief
from harness.orchestration.adapters import antigravity as antigravity_observable


def _brief(tmp_path: Path, *, read_only: bool = False) -> Brief:
    staging = tmp_path / "staging" / "report.json"
    staging.parent.mkdir(parents=True, exist_ok=True)
    tools = ["Read", "Grep", "Glob", "Bash"] if read_only else [
        "Read",
        "Grep",
        "Glob",
        "Bash",
        "Edit",
        "Write",
    ]
    return cast(
        Brief,
        {
            "dispatch_id": "disp-agy-1",
            "role": "code-review" if read_only else "developer",
            "resolved_model": "gemini-4-neon-high",
            "allowed_tools": tools,
            "report_staging_path": str(staging),
            "worktree": str(tmp_path),
            "execution": {"supervised": True},
        },
    )


def test_worker_command_never_uses_dangerously_skip_permissions(tmp_path: Path) -> None:
    brief = _brief(tmp_path)
    cmd = antigravity_worker.worker_command(
        brief,
        "/usr/local/bin/agy",
        add_directories=[tmp_path / "extra", tmp_path / "extra"],
        sandbox=True,
    )
    assert cmd == [
        "/usr/local/bin/agy",
        "acp",
        "--stdio",
        "--sandbox",
        "--add-dir",
        str(tmp_path / "extra"),
    ]
    assert "--dangerously-skip-permissions" not in cmd


def test_evaluate_permission_enforces_probe_and_readonly_staging(tmp_path: Path) -> None:
    ro_brief = _brief(tmp_path, read_only=True)
    staging = Path(ro_brief["report_staging_path"])

    allow_probe, tool, _ = antigravity_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_command",
                "rawInput": {"CommandLine": "python probe.py"},
            }
        },
        ro_brief,
        tmp_path,
        probe_command="python probe.py",
    )
    assert allow_probe is True
    assert tool == "run_command"

    deny_probe, _, _ = antigravity_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_command",
                "rawInput": {"CommandLine": "rm -rf /"},
            }
        },
        ro_brief,
        tmp_path,
        probe_command="python probe.py",
    )
    assert deny_probe is False

    allow_staging, _, _ = antigravity_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "write_file",
                "rawInput": {"Path": str(staging)},
            }
        },
        ro_brief,
        tmp_path,
    )
    assert allow_staging is True

    deny_outside, _, _ = antigravity_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "write_file",
                "rawInput": {"Path": str(tmp_path / "src.py")},
            }
        },
        ro_brief,
        tmp_path,
    )
    assert deny_outside is False


def test_serve_turn_sets_model_probes_and_emits_events(tmp_path: Path) -> None:
    fake_server = tmp_path / "fake_agy_acp.py"
    fake_server.write_text(
        """
import json, sys

state = {"model": "gemini-4-hydrogen-low", "turns": 0}
for line in sys.stdin:
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {
            "sessionId": "sess-agy-1",
            "models": {"currentModelId": state["model"]},
        }}), flush=True)
    elif method == "session/set_model":
        state["model"] = msg["params"]["modelId"]
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {
            "models": {"currentModelId": state["model"]},
        }}), flush=True)
    elif method == "session/prompt":
        state["turns"] += 1
        if state["turns"] == 1:
            print(json.dumps({"jsonrpc": "2.0", "id": "perm-1", "method": "session/request_permission", "params": {
                "options": [{"optionId": "allow_once", "kind": "allow_once"}, {"optionId": "reject_once", "kind": "reject_once"}],
                "toolCall": {"name": "run_command", "rawInput": {"CommandLine": "fake-probe-cmd"}},
            }}), flush=True)
            perm_reply = json.loads(sys.stdin.readline())
            assert perm_reply["result"]["outcome"]["optionId"] == "allow_once"
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "tool_call_update", "status": "completed", "rawOutput": """ + json.dumps(worker_write_probe.SUCCESS) + """}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
        else:
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "all done"}}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
""",
        encoding="utf-8",
    )
    brief = _brief(tmp_path)
    events: list[dict[str, str]] = []
    receipt = tmp_path / "receipt.json"
    job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(fake_server)],
        "probe": "fake-probe-cmd",
        "prompt": "do task",
        "brief": brief,
        "worktree": str(tmp_path),
    }
    code = antigravity_worker.serve_turn(job, emit=events.append, receipt=receipt)
    assert code == 0
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is True
    assert saved["evidence"]["model"] == "gemini-4-neon-high"
    assert any(e["kind"] == "output" and e["text"] == "all done" for e in events)
    assert any(e["kind"] == "result" for e in events)


def test_observable_adapter_tool_normalization_and_option_selection() -> None:
    assert antigravity_observable._normalize_tool_name({"name": "run_command"}) == "Bash"
    assert antigravity_observable._normalize_tool_name({"name": "edit_file"}) == "Edit"
    assert antigravity_observable._normalize_tool_name({"name": "find_by_name"}) == "Glob"
    assert (
        antigravity_observable._select_option_id(
            {"options": [{"optionId": "allow_once", "kind": "allow_once"}]},
            allow=True,
        )
        == "allow_once"
    )
    assert (
        antigravity_observable._select_option_id(
            {"options": [{"optionId": "reject_once", "kind": "reject_once"}]},
            allow=False,
        )
        == "reject_once"
    )
