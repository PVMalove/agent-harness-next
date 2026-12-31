"""Tests for observable ACP adapter harness/orchestration/adapters/antigravity.py (#1519)."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from harness.orchestration import runtime_permissions
from harness.orchestration.adapters import antigravity as agy_adapter
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.worker_observation import PROTOCOL
from tests.core.hooks.support import install_hooks

FAKE_OBSERVABLE_AGY = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import os
    import sys

    if "--help" in sys.argv:
        print("Usage: agy acp --stdio --sandbox --add-dir <dir>")
        raise SystemExit(0)

    scenario = os.environ.get("FAKE_OBS_AGY_SCENARIO", "ok")
    trace_path = os.environ.get("FAKE_OBS_AGY_TRACE")
    trace = {"argv": sys.argv[1:], "permission_outcomes": [], "set_model": None, "unsupported_code": None}

    def save():
        if trace_path:
            tmp_trace = f"{trace_path}.{os.getpid()}.tmp"
            with open(tmp_trace, "w", encoding="utf-8") as fh:
                json.dump(trace, fh)
            os.replace(tmp_trace, trace_path)

    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\\n")
        sys.stdout.flush()

    def recv():
        line = sys.stdin.readline()
        return json.loads(line) if line else None

    def ask(req_id, tool_name, raw_input):
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "session/request_permission",
            "params": {
                "options": [
                    {"optionId": "proceed_once", "kind": "allow_once"},
                    {"optionId": "cancel", "kind": "reject_once"},
                ],
                "toolCall": {
                    "toolCallId": f"{tool_name}__{req_id}",
                    "name": tool_name,
                    "rawInput": raw_input,
                },
            },
        })
        reply = recv()
        opt = (reply or {}).get("result", {}).get("outcome", {}).get("optionId")
        trace["permission_outcomes"].append({"id": req_id, "optionId": opt})
        save()
        return opt

    while True:
        msg = recv()
        if msg is None:
            break
        method = msg.get("method")
        req_id = msg.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            initial_model = "gemini-4-hydrogen-low" if scenario == "set_model" else "gemini-4-neon-high"
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "sessionId": "sess-agy-obs-1",
                    "models": {"currentModelId": initial_model},
                },
            })
        elif method == "session/set_model":
            trace["set_model"] = msg.get("params", {}).get("modelId")
            send({"jsonrpc": "2.0", "id": req_id, "result": {"models": {"currentModelId": trace["set_model"]}}})
            save()
        elif method == "session/prompt":
            if scenario == "interactive_permissions":
                ask("req-allow", "run_command", {"CommandLine": "pytest -q"})
                ask("req-deny", "write_file", {"Path": "a.py"})
                ask("req-disallowed", "web_fetch", {"url": "https://example.invalid"})
                ask("req-guarded", "run_command", {"CommandLine": "git reset --hard"})
                ask("req-refused", "run_command", {"CommandLine": "git push origin HEAD:master"})
                # Malformed permission request should cancel immediately without staging.
                send({"jsonrpc": "2.0", "id": "req-bad", "method": "session/request_permission", "params": {}})
                bad_reply = recv()
                trace["permission_outcomes"].append({
                    "id": "req-bad",
                    "optionId": (bad_reply or {}).get("result", {}).get("outcome", {}).get("optionId"),
                })
                # Unsupported host method should return JSON-RPC -32601.
                send({"jsonrpc": "2.0", "id": "req-unknown", "method": "host/unsupported", "params": {}})
                unk_reply = recv()
                trace["unsupported_code"] = (unk_reply or {}).get("error", {}).get("code")
                save()
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "secret thought"}}},
            })
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"update": {"sessionUpdate": "tool_call", "name": "run_command"}},
            })
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"update": {"sessionUpdate": "tool_call_update", "name": "run_command", "status": "completed"}},
            })
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Antigravity observable done."},
                    }
                },
            })
            send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
            save()
    """
)


def _setup_repo_and_brief(
    tmp_path: Path,
) -> tuple[Path, Path, Path, dict[str, object], Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()

    install_hooks(repo)
    inbox = repo / ".harness/.sandboxes/scratch/inbox"
    inbox.mkdir(parents=True)
    staging = inbox / "dispatch-1519.json"
    brief: dict[str, object] = {
        "dispatch_id": "dispatch-1519",
        "role": "developer",
        "purpose": "work",
        "worktree": str(repo),
        "snapshot_commit": sha,
        "resolved_model": "gemini-4-neon-high",
        "resolved_effort": "high",
        "allowed_tools": ["Read", "Bash", "Write", "Edit"],
        "report_staging_path": str(staging),
        "liveness": {"heartbeat_every_seconds": 300},
        "runtime_access": {"mode": "sandbox", "sources": {}},
    }
    brief_path = repo / ".harness/.sandboxes/scratch/brief-1519.json"
    brief_path.write_text(json.dumps(brief), encoding="utf-8")

    if os.name == "nt":
        script_py = tmp_path / "fake-agy.py"
        script_py.write_text(FAKE_OBSERVABLE_AGY, encoding="utf-8")
        fake_bin = tmp_path / "fake-agy.cmd"
        fake_bin.write_text(
            f'@"{sys.executable}" "{script_py}" %*\r\n', encoding="utf-8"
        )
    else:
        fake_bin = tmp_path / "fake-agy"
        fake_bin.write_text(FAKE_OBSERVABLE_AGY, encoding="utf-8")
        fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IXUSR)
    return repo, brief_path, staging, brief, fake_bin


def _args(
    repo: Path, brief_path: Path, fake_bin: Path, **overrides: object
) -> argparse.Namespace:
    base: dict[str, object] = {
        "repo": str(repo),
        "brief": str(brief_path),
        "state_dir": None,
        "endpoint": "https://daily-cloudcode-pa.googleapis.com",
        "runtime_executable": str(fake_bin),
        "visibility": "background",
        "worker_sandbox": "inherit",
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_antigravity_observable_helper_normalizers() -> None:
    assert agy_adapter._normalize_tool_name({"toolCallId": "read_file__42"}) == "Read"
    assert agy_adapter._normalize_tool_name({}) == "unknown"
    assert agy_adapter._extract_tool_input({"rawInput": {"CommandLine": "ls"}}) == {
        "CommandLine": "ls"
    }
    assert agy_adapter._extract_tool_input({"args": {"Path": "a.py"}}) == {
        "Path": "a.py"
    }
    assert agy_adapter._extract_tool_input(
        {"title": "Edit", "locations": [{"path": "a.py"}]}
    ) == {
        "title": "Edit",
        "locations": [{"path": "a.py"}],
    }
    assert agy_adapter._extract_text("plain") == "plain"
    assert agy_adapter._extract_text({"text": "direct"}) == "direct"
    assert agy_adapter._extract_text({"content": {"text": "nested"}}) == "nested"
    assert agy_adapter._extract_text([{"text": "a"}, {"text": "b"}]) == "a\nb"
    assert agy_adapter._extract_text(123) == ""
    assert (
        agy_adapter._select_option_id(
            {"options": [{"optionId": "proceed_once", "kind": "allow_once"}]},
            allow=True,
        )
        == "proceed_once"
    )
    assert agy_adapter._select_option_id({"options": []}, allow=False) == "cancel"


def test_dispatch_refuses_console_without_attachment_and_probe_failure(
    tmp_path: Path,
) -> None:
    repo, brief_path, _staging, brief, fake_bin = _setup_repo_and_brief(tmp_path)

    with mock.patch.dict(os.environ, {"HARNESS_CONSOLE_ATTACHED": ""}, clear=False):
        with pytest.raises(
            CoordinatorError, match="visible Harness console is required"
        ):
            agy_adapter.dispatch(
                _args(repo, brief_path, fake_bin, visibility="console"), brief
            )

    with mock.patch.object(
        agy_adapter,
        "probe_worker_resources",
        return_value={
            "ready": False,
            "checks": [{"resource": "inbox", "state": "refused"}],
        },
    ):
        with pytest.raises(CoordinatorError, match="adapter access probe refused"):
            agy_adapter.dispatch(_args(repo, brief_path, fake_bin), brief)


def test_supervised_dispatch_sets_model_and_emits_events_and_terminal(
    tmp_path: Path,
) -> None:
    repo, brief_path, _staging, brief, fake_bin = _setup_repo_and_brief(tmp_path)
    trace_path = tmp_path / "trace.json"

    with (
        mock.patch.object(
            agy_adapter,
            "probe_worker_resources",
            return_value={"ready": True, "checks": []},
        ),
        mock.patch.object(
            agy_adapter,
            "_network",
            return_value={
                "host": "daily-cloudcode-pa.googleapis.com",
                "http_status": 200,
            },
        ),
        mock.patch.dict(
            os.environ,
            {
                "HARNESS_OPERATION_ID": "op-agy-1",
                "HARNESS_DISPATCH_ID": "dispatch-1519",
                "FAKE_OBS_AGY_SCENARIO": "set_model",
                "FAKE_OBS_AGY_TRACE": str(trace_path),
            },
            clear=False,
        ),
    ):
        receipt = agy_adapter.dispatch(_args(repo, brief_path, fake_bin), brief)

    assert receipt["protocol"] == PROTOCOL
    assert receipt["worker_started"] is True
    assert receipt["worker_exit_code"] == 0
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["set_model"] == "gemini-4-neon-high"

    events = [
        json.loads(line)
        for line in Path(str(receipt["log_path"]))
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert any(ev["kind"] == "system" for ev in events)
    assert any(ev["kind"] == "tool" and ev["text"] == "Bash" for ev in events)
    assert any(
        ev["kind"] == "tool-result" and ev["text"] == "Bash: completed" for ev in events
    )
    assert any(
        ev["kind"] == "output" and "Antigravity observable done." in ev["text"]
        for ev in events
    )
    assert not any("secret thought" in ev.get("text", "") for ev in events)
    assert any(
        ev["kind"] == "result" and "Antigravity observable done." in ev["text"]
        for ev in events
    )
    assert not any("Turn end_turn" in ev.get("text", "") for ev in events)

    terminal = json.loads(
        Path(str(receipt["terminal_path"])).read_text(encoding="utf-8")
    )
    assert terminal["exit_code"] == 0


def test_format_tool_summary_and_extract_tool_output_cover_all_shapes() -> None:
    assert (
        agy_adapter._format_tool_summary(
            {"rawInput": {"CommandLine": "ls -la"}}, "Bash"
        )
        == "ls -la"
    )
    assert (
        agy_adapter._format_tool_summary({"rawInput": {"Path": "src/main.py"}}, "Read")
        == "src/main.py"
    )
    assert (
        agy_adapter._format_tool_summary({"rawInput": {"Pattern": "*.py"}}, "Glob")
        == "*.py"
    )
    assert (
        agy_adapter._format_tool_summary({"title": "Custom step"}, "Custom")
        == "Custom step"
    )
    assert agy_adapter._format_tool_summary({"title": "Custom"}, "Custom") == ""

    assert agy_adapter._extract_tool_output({"rawOutput": "raw text"}) == "raw text"
    assert agy_adapter._extract_tool_output({"rawOutput": {"stderr": "warn"}}) == "warn"
    assert (
        agy_adapter._extract_tool_output({"rawOutput": {"exit_code": 2}})
        == "exit_code=2"
    )
    assert (
        agy_adapter._extract_tool_output({"content": [{"text": "from content"}]})
        == "from content"
    )
    assert agy_adapter._extract_tool_output({}) == ""


def test_interactive_permissions_allow_deny_and_reject_disallowed_tool(
    tmp_path: Path,
) -> None:
    repo, brief_path, _staging, brief, fake_bin = _setup_repo_and_brief(tmp_path)
    trace_path = tmp_path / "trace-perm.json"
    launch_root = repo / ".harness/.sandboxes/logs/workers/launch-test-agy-perm"
    launch_root.mkdir(parents=True)
    receipt_file = launch_root / "receipt.json"

    errors: list[Exception] = []
    disallowed_rejected = threading.Event()

    def operator() -> None:
        deadline = time.monotonic() + 30
        while not receipt_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        status = {"state": "dispatched", "adapter_receipt": receipt}
        handled: set[str] = set()
        while len(handled) < 4 and time.monotonic() < deadline:
            for req in runtime_permissions.pending_requests(repo, brief, status):
                rid = str(req["request_id"])
                if rid in handled:
                    continue
                sha = str(req["request_sha256"])
                if rid == "req-allow":
                    assert req["tool_name"] == "Bash"
                    runtime_permissions.respond(
                        repo, brief, status, rid, sha, allow=True
                    )
                elif rid == "req-guarded":
                    assert "[dangerous-git]" in str(req["input_preview"])
                    runtime_permissions.respond(
                        repo, brief, status, rid, sha, allow=True
                    )
                elif rid == "req-deny":
                    assert req["tool_name"] == "Write"
                    runtime_permissions.respond(
                        repo, brief, status, rid, sha, allow=False
                    )
                elif rid == "req-disallowed":
                    assert req["tool_name"] == "web_fetch"
                    try:
                        runtime_permissions.respond(
                            repo, brief, status, rid, sha, allow=True
                        )
                    except CoordinatorError as exc:
                        if "outside the approved tool policy" in str(exc):
                            disallowed_rejected.set()
                    runtime_permissions.respond(
                        repo, brief, status, rid, sha, allow=False
                    )
                handled.add(rid)
            time.sleep(0.02)

    thread = threading.Thread(target=operator, daemon=True)
    thread.start()
    try:
        with mock.patch.dict(
            os.environ,
            {
                "FAKE_OBS_AGY_SCENARIO": "interactive_permissions",
                "FAKE_OBS_AGY_TRACE": str(trace_path),
            },
            clear=False,
        ):
            agy_adapter.supervise(
                _args(repo, brief_path, fake_bin, receipt=str(receipt_file)), brief
            )
    except Exception as exc:  # pragma: no cover
        errors.append(exc)
    thread.join(timeout=5)
    assert not errors
    assert disallowed_rejected.is_set()

    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    outcomes = {item["id"]: item["optionId"] for item in trace["permission_outcomes"]}
    assert outcomes == {
        "req-allow": "proceed_once",
        "req-deny": "cancel",
        "req-disallowed": "cancel",
        "req-guarded": "proceed_once",
        "req-refused": "cancel",
        "req-bad": "cancel",
    }
    assert trace["unsupported_code"] == -32601
    decisions = [
        json.loads(line)
        for line in (launch_root / "control/decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [(d["request_id"], d["behavior"]) for d in decisions] == [
        ("req-allow", "allow"),
        ("req-deny", "deny"),
        ("req-disallowed", "deny"),
        ("req-guarded", "allow"),
    ]
    # Hooks refused the last call themselves: the operator only reads why.
    log = (launch_root / "events.jsonl").read_text(encoding="utf-8").splitlines()
    told = [event for event in map(json.loads, log) if event["kind"] == "permission"]
    assert len(told) == 1 and "[direct-commit]" in told[0]["text"]


def test_supervisor_exit_before_receipt_raises_worker_outcome_unknown(
    tmp_path: Path,
) -> None:
    repo, brief_path, _staging, brief, fake_bin = _setup_repo_and_brief(tmp_path)

    class DeadSupervisor:
        def poll(self) -> int:
            return 1

    with (
        mock.patch.object(
            agy_adapter,
            "probe_worker_resources",
            return_value={"ready": True, "checks": []},
        ),
        mock.patch.object(
            agy_adapter,
            "_network",
            return_value={
                "host": "daily-cloudcode-pa.googleapis.com",
                "http_status": 200,
            },
        ),
        mock.patch.dict(os.environ, {"HARNESS_OPERATION_ID": ""}, clear=False),
        mock.patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                ["fake-agy", "--help"], 0, stdout="--add-dir --sandbox", stderr=""
            ),
        ),
        mock.patch.object(subprocess, "Popen", return_value=DeadSupervisor()),
    ):
        with pytest.raises(
            agy_adapter.WorkerOutcomeUnknown, match="exited before launch receipt"
        ):
            agy_adapter.dispatch(_args(repo, brief_path, fake_bin), brief)
