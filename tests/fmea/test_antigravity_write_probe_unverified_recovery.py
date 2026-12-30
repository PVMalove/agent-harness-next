"""FMEA antigravity-write-probe-unverified: write-probe failure reports redacted diagnostics and recovers."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import cast

import pytest

from harness.adapters import antigravity_worker, worker_write_probe
from harness.adapters.worker_common import Brief
from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from tests.core.hooks.support import install_hooks


def _brief(tmp_path: Path) -> Brief:
    staging = tmp_path / "staging" / "report.json"
    staging.parent.mkdir(parents=True, exist_ok=True)
    return cast(
        Brief,
        {
            "dispatch_id": "disp-agy-fmea-1",
            "role": "developer",
            "resolved_model": "gemini-4-neon-high",
            "allowed_tools": ["Read", "Grep", "Glob", "Bash", "Edit", "Write"],
            "report_staging_path": str(staging),
            "worktree": str(tmp_path),
            "execution": {"supervised": True},
        },
    )


def _write_fake_acp(tmp_path: Path, name: str, *, sandbox_blocks: bool) -> Path:
    script = tmp_path / name
    probe_update = (
        json.dumps(
            {
                "sessionUpdate": "tool_call_update",
                "name": "run_command",
                "status": "completed",
                "rawOutput": {
                    "exit_code": 127,
                    "output": (
                        "Command exited with code 127.\n"
                        "bash: line 1: /repo/.harness/.venv/bin/python: No such file or directory"
                    ),
                },
            }
        )
        if sandbox_blocks
        else json.dumps(
            {
                "sessionUpdate": "tool_call_update",
                "name": "run_command",
                "status": "completed",
                "rawOutput": {
                    "exit_code": 0,
                    "output": worker_write_probe.SUCCESS,
                },
            }
        )
    )
    script.write_text(
        f"""
import json, sys

turns = 0
for line in sys.stdin:
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({{"jsonrpc": "2.0", "id": req_id, "result": {{"protocolVersion": 1}}}}), flush=True)
    elif method == "session/new":
        print(json.dumps({{"jsonrpc": "2.0", "id": req_id, "result": {{
            "sessionId": "sess-fmea",
            "models": {{"currentModelId": "gemini-4-neon-high"}},
        }}}}), flush=True)
    elif method == "session/prompt":
        turns += 1
        if turns == 1:
            print(json.dumps({{"jsonrpc": "2.0", "id": "p-1", "method": "session/request_permission", "params": {{
                "options": [{{"optionId": "proceed_once", "kind": "allow_once"}}],
                "toolCall": {{"name": "run_command", "rawInput": {{"CommandLine": "probe-cmd"}}}},
            }}}}), flush=True)
            assert json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"] == "proceed_once"
            print(json.dumps({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "update": {probe_update}
            }}}}), flush=True)
            print(json.dumps({{"jsonrpc": "2.0", "id": req_id, "result": {{"stopReason": "end_turn"}}}}), flush=True)
        else:
            print(json.dumps({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"text": "recovered"}}}}
            }}}}), flush=True)
            print(json.dumps({{"jsonrpc": "2.0", "id": req_id, "result": {{"stopReason": "end_turn"}}}}), flush=True)
""",
        encoding="utf-8",
    )
    return script


@pytest.mark.fmea
def test_antigravity_write_probe_unverified_reports_diagnostics_and_recovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = find_entry(FmeaId.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED)
    assert entry is not None
    assert antigravity_worker.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA == (
        str(FmeaId.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED),
        entry.title,
    )
    assert (
        antigravity_worker.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_REMEDY == entry.recovery
    )

    brief = _brief(tmp_path)

    # Failure: Antigravity sandbox hides main checkout python, returning exit_code=127 under status=completed.
    failing_server = _write_fake_acp(tmp_path, "fake_acp_fail.py", sandbox_blocks=True)
    fail_receipt = tmp_path / "fail-receipt.json"
    fail_job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(failing_server)],
        "probe": "probe-cmd",
        "prompt": "do task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    fail_code = antigravity_worker.serve_turn(fail_job, emit=None, receipt=fail_receipt)
    err_text = capsys.readouterr().err
    assert fail_code == 1
    assert "exit_code=127" in err_text
    assert "No such file or directory" in err_text
    assert f"REMEDY: {entry.recovery}" in err_text
    assert f"FMEA: {entry.id} ({entry.title})" in err_text
    saved_fail = json.loads(fail_receipt.read_text(encoding="utf-8"))
    assert saved_fail["ready"] is False
    assert saved_fail["fmea"] == entry.id

    # Recovery: profile with write access passes the write probe and completes the task turn.
    ok_server = _write_fake_acp(tmp_path, "fake_acp_ok.py", sandbox_blocks=False)
    ok_receipt = tmp_path / "ok-receipt.json"
    events: list[dict[str, str]] = []
    ok_job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(ok_server)],
        "probe": "probe-cmd",
        "prompt": "do task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    ok_code = antigravity_worker.serve_turn(
        ok_job, emit=events.append, receipt=ok_receipt
    )
    assert ok_code == 0, capsys.readouterr().err
    saved_ok = json.loads(ok_receipt.read_text(encoding="utf-8"))
    assert saved_ok["ready"] is True
    assert any(e["kind"] == "output" and e["text"] == "recovered" for e in events)
