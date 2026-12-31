"""Unit tests for Antigravity CLI standalone and observable ACP adapters."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast
from unittest import mock

import pytest

from harness.adapters import antigravity_worker, worker_write_probe
from harness.adapters.worker_common import Brief
from harness.orchestration import worktree_session
from harness.orchestration.adapters import antigravity as antigravity_observable
from tests.core.hooks.support import install_hooks


def _brief(tmp_path: Path, *, read_only: bool = False) -> Brief:
    staging = tmp_path / "staging" / "report.json"
    staging.parent.mkdir(parents=True, exist_ok=True)
    tools = (
        ["Read", "Grep", "Glob", "Bash"]
        if read_only
        else [
            "Read",
            "Grep",
            "Glob",
            "Bash",
            "Edit",
            "Write",
        ]
    )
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


def test_evaluate_permission_enforces_probe_and_readonly_staging(
    tmp_path: Path,
) -> None:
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
        install_hooks(tmp_path),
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
        install_hooks(tmp_path),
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
        install_hooks(tmp_path),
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
        install_hooks(tmp_path),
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
                "update": {"sessionUpdate": "tool_call_update", "status": "completed", "rawOutput": """
        + json.dumps(worker_write_probe.SUCCESS)
        + """}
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
        "guard": str(install_hooks(tmp_path)),
    }
    code = antigravity_worker.serve_turn(job, emit=events.append, receipt=receipt)
    assert code == 0
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is True
    assert saved["evidence"]["model"] == "gemini-4-neon-high"
    assert any(e["kind"] == "output" and e["text"] == "all done" for e in events)
    assert any(e["kind"] == "result" for e in events)


def test_observable_adapter_tool_normalization_and_option_selection() -> None:
    assert (
        antigravity_observable._normalize_tool_name({"name": "run_command"}) == "Bash"
    )
    assert antigravity_observable._normalize_tool_name({"name": "edit_file"}) == "Edit"
    assert (
        antigravity_observable._normalize_tool_name({"name": "find_by_name"}) == "Glob"
    )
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


def test_worker_helpers_resolve_tools_directories_and_staging_guards(
    tmp_path: Path,
) -> None:
    brief = _brief(tmp_path)
    brief["allowed_tools"] = ["Read", "run_command", "Agent(test-author)", 123]  # type: ignore[list-item]
    brief["runtime_access"] = {
        "filesystem": [
            {"resource": "cache", "access": "write", "path": str(tmp_path / "cache")},
            {"resource": "repo", "access": "read", "path": str(tmp_path / "repo")},
        ]
    }
    assert antigravity_worker.supervised(brief) is True
    assert (
        antigravity_worker.is_read_only(cast(Brief, {"allowed_tools": "bad"})) is True
    )
    tools = antigravity_worker.allowed_antigravity_tools(brief)
    assert {"read_file", "list_dir", "run_command"} <= tools
    assert antigravity_worker.check_directories(brief) == [tmp_path / "cache"]

    fake_bin = tmp_path / "agy"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    assert antigravity_worker.resolve_agy(str(fake_bin)) == str(fake_bin)
    with pytest.raises(ValueError, match="not found"):
        antigravity_worker.resolve_agy(str(tmp_path / "missing-agy"))
    with mock.patch("shutil.which", return_value=None):
        with mock.patch.object(Path, "home", return_value=tmp_path):
            with pytest.raises(ValueError, match="not found on PATH"):
                antigravity_worker.resolve_agy("agy-missing")
            local_bin = tmp_path / ".local" / "bin" / "agy-local"
            local_bin.parent.mkdir(parents=True)
            local_bin.write_text("", encoding="utf-8")
            assert antigravity_worker.resolve_agy("agy-local") == str(local_bin)

    assert (
        antigravity_worker._extract_tool_name({"toolCallId": "edit_file__1"})
        == "edit_file"
    )
    assert antigravity_worker._extract_tool_name({}) == ""
    assert (
        antigravity_worker._extract_shell_command({"args": {"command": "pytest"}})
        == "pytest"
    )
    assert antigravity_worker._extract_shell_command({"title": "echo hi"}) == "echo hi"
    paths = antigravity_worker._extract_tool_paths(
        {
            "rawInput": {"Path": "a.py"},
            "args": {"TargetFile": "b.py"},
            "locations": [{"path": "c.py"}],
            "content": [{"path": "d.py"}],
        }
    )
    assert paths == ["a.py", "b.py", "c.py", "d.py"]

    assert (
        antigravity_worker._extract_observed_model({"model": "gemini-4-neon-high"})
        == "gemini-4-neon-high"
    )
    assert antigravity_worker._extract_observed_model({}) == ""

    probe_cmd = antigravity_worker.native_write_probe(
        brief, tmp_path, [tmp_path / "cache"]
    )
    assert "worker_write_probe.py" in probe_cmd


def test_serve_turn_handles_task_permissions_notifications_and_errors(
    tmp_path: Path,
) -> None:
    fake_server = tmp_path / "fake_agy_task_perms.py"
    fake_server.write_text(
        """
import json, sys

turns = 0
for line in sys.stdin:
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {
            "sessionId": "sess-agy-2",
            "models": {"currentModelId": "gemini-4-neon-high"},
        }}), flush=True)
    elif method == "session/prompt":
        turns += 1
        if turns == 1:
            print(json.dumps({"jsonrpc": "2.0", "id": "p-1", "method": "session/request_permission", "params": {
                "options": [{"optionId": "proceed_once", "kind": "allow_once"}, {"optionId": "cancel", "kind": "reject_once"}],
                "toolCall": {"name": "run_command", "rawInput": {"CommandLine": "probe-cmd"}},
            }}), flush=True)
            assert json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"] == "proceed_once"
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "tool_call_update", "status": "completed", "rawOutput": """
        + json.dumps(worker_write_probe.SUCCESS)
        + """}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
        else:
            # Allowed tool during task turn.
            print(json.dumps({"jsonrpc": "2.0", "id": "t-allow", "method": "session/request_permission", "params": {
                "options": [{"optionId": "proceed_once", "kind": "allow_once"}, {"optionId": "cancel", "kind": "reject_once"}],
                "toolCall": {"name": "read_file", "rawInput": {"Path": "README.md"}},
            }}), flush=True)
            assert json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"] == "proceed_once"
            # Disallowed tool during task turn.
            print(json.dumps({"jsonrpc": "2.0", "id": "t-deny", "method": "session/request_permission", "params": {
                "options": [{"optionId": "proceed_once", "kind": "allow_once"}, {"optionId": "cancel", "kind": "reject_once"}],
                "toolCall": {"name": "web_fetch", "rawInput": {"url": "https://example.invalid"}},
            }}), flush=True)
            assert json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"] == "cancel"
            # Unsupported host request must receive -32601.
            print(json.dumps({"jsonrpc": "2.0", "id": "t-unk", "method": "host/unknown", "params": {}}), flush=True)
            assert json.loads(sys.stdin.readline())["error"]["code"] == -32601
            # Various notifications.
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "hidden"}}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "name": "read_file", "rawInput": {"Path": "demo.py"}}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "name": "read_file", "status": "completed", "rawOutput": {"output": "print('hi')"}}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "task complete"}}
            }}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
""",
        encoding="utf-8",
    )
    brief = _brief(tmp_path)
    events: list[dict[str, str]] = []
    receipt = tmp_path / "receipt2.json"
    job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(fake_server)],
        "probe": "probe-cmd",
        "prompt": "run task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    code = antigravity_worker.serve_turn(job, emit=events.append, receipt=receipt)
    assert code == 0
    assert any(
        e["kind"] == "tool" and e["text"] == "read_file: demo.py" for e in events
    )
    assert any(
        e["kind"] == "tool-result" and e["text"] == "print('hi')" for e in events
    )
    assert any(e["kind"] == "output" and e["text"] == "task complete" for e in events)
    assert any(e["kind"] == "result" and e["text"] == "task complete" for e in events)
    assert not any("Turn end_turn" in e.get("text", "") for e in events)
    assert not any("hidden" in e.get("text", "") for e in events)


def test_format_tool_summary_and_extract_tool_output_cover_all_shapes(
    tmp_path: Path,
) -> None:
    inside = tmp_path / "src" / "app.py"
    inside.parent.mkdir(parents=True)
    inside.write_text("x = 1\n", encoding="utf-8")

    # Shell command, relative path inside worktree, query/pattern, title fallback, empty.
    assert (
        antigravity_worker._format_tool_summary(
            {"rawInput": {"CommandLine": "git status"}}, "run_command", tmp_path
        )
        == "git status"
    )
    assert (
        antigravity_worker._format_tool_summary(
            {"rawInput": {"Path": str(inside)}}, "read_file", tmp_path
        )
        == "src/app.py"
    )
    assert (
        antigravity_worker._format_tool_summary(
            {"rawInput": {"Query": "needle"}}, "grep_search", tmp_path
        )
        == "needle"
    )
    assert (
        antigravity_worker._format_tool_summary(
            {"title": "Inspect config"}, "custom_tool", tmp_path
        )
        == "Inspect config"
    )
    assert (
        antigravity_worker._format_tool_summary(
            {"title": "custom_tool"}, "custom_tool", tmp_path
        )
        == ""
    )

    # Output extraction: str, dict output, dict exit_code, content list, empty.
    assert antigravity_worker._extract_tool_output({"rawOutput": "ok"}) == "ok"
    assert (
        antigravity_worker._extract_tool_output({"rawOutput": {"stdout": "done"}})
        == "done"
    )
    assert (
        antigravity_worker._extract_tool_output({"rawOutput": {"exit_code": 0}})
        == "exit_code=0"
    )
    assert (
        antigravity_worker._extract_tool_output({"content": [{"text": "hello"}]})
        == "hello"
    )
    assert antigravity_worker._extract_tool_output({}) == ""


def test_serve_turn_reports_early_exit_failure_in_receipt(tmp_path: Path) -> None:
    crashing = tmp_path / "crash_agy.py"
    crashing.write_text(
        "import sys; sys.stderr.write('boom\\n'); raise SystemExit(7)\n",
        encoding="utf-8",
    )
    brief = _brief(tmp_path)
    events: list[dict[str, str]] = []
    receipt = tmp_path / "crash-receipt.json"
    job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(crashing)],
        "probe": "probe-cmd",
        "prompt": "run task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    code = antigravity_worker.serve_turn(job, emit=events.append, receipt=receipt)
    assert code != 0
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is False
    assert "exited with 7" in str(saved.get("error", ""))


def test_worktree_session_prepares_antigravity_command(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    d1 = tmp_path / "state"
    cmd = worktree_session._antigravity_command(wt, [wt, d1, d1], "check now")
    assert cmd == ["agy", "--add-dir", str(wt), "--add-dir", str(d1), "-i", "check now"]

    repo = tmp_path / "repo"
    (repo / ".harness" / "orchestration" / "state").mkdir(parents=True)
    (repo / ".harness" / ".sandboxes" / "scratch" / "inbox").mkdir(parents=True)
    wt.mkdir(parents=True)
    args = argparse.Namespace(
        repo=str(repo),
        worktree=str(wt),
        runtime="antigravity",
        launch=False,
        state_dir=None,
        network_access=None,
    )
    with mock.patch.object(worktree_session, "_session_worktree", return_value=wt):
        result = worktree_session.prepare_session(args)
    assert result["worktree"] == str(wt)
    argv = result["argv"]
    assert isinstance(argv, list) and argv[0] == "agy"
    assert "--add-dir" in argv


def test_serve_turn_probe_nonzero_exit_code_reports_redacted_diagnostics_and_fmea(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_server = tmp_path / "fake_agy_probe_127.py"
    fake_server.write_text(
        """
import json, sys

for line in sys.stdin:
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {
            "sessionId": "sess-agy-127",
            "models": {"currentModelId": "gemini-4-neon-high"},
        }}), flush=True)
    elif method == "session/prompt":
        print(json.dumps({"jsonrpc": "2.0", "id": "p-1", "method": "session/request_permission", "params": {
            "options": [{"optionId": "proceed_once", "kind": "allow_once"}],
            "toolCall": {"name": "run_command", "rawInput": {"CommandLine": "probe-cmd"}},
        }}), flush=True)
        assert json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"] == "proceed_once"
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {
                "sessionUpdate": "tool_call_update",
                "name": "run_command",
                "status": "completed",
                "rawOutput": {
                    "exit_code": 127,
                    "output": "bash: line 1: /repo/.harness/.venv/bin/python: No such file or directory",
                },
            }
        }}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
""",
        encoding="utf-8",
    )
    brief = _brief(tmp_path)
    receipt = tmp_path / "probe-127-receipt.json"
    job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(fake_server)],
        "probe": "probe-cmd",
        "prompt": "run task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    code = antigravity_worker.serve_turn(job, emit=None, receipt=receipt)
    err = capsys.readouterr().err
    assert code == 1
    assert "exit_code=127" in err
    assert "No such file or directory" in err
    fmea_id, fmea_title = antigravity_worker.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA
    assert (
        f"REMEDY: {antigravity_worker.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_REMEDY}" in err
    )
    assert f"FMEA: {fmea_id} ({fmea_title})" in err
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is False
    assert saved["fmea"] == fmea_id


def test_serve_turn_probe_uncalled_includes_redacted_cli_message_and_stop_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_server = tmp_path / "fake_agy_probe_uncalled.py"
    fake_server.write_text(
        """
import json, sys

for line in sys.stdin:
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {
            "sessionId": "sess-agy-uncalled",
            "models": {"currentModelId": "gemini-4-neon-high"},
        }}), flush=True)
    elif method == "session/prompt":
        print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"text": "Quota refused for token sk-supersecretvalue123456"},
            }
        }}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}}), flush=True)
""",
        encoding="utf-8",
    )
    brief = _brief(tmp_path)
    receipt = tmp_path / "probe-uncalled-receipt.json"
    job: antigravity_worker.Job = {
        "command": [sys.executable, "-u", str(fake_server)],
        "probe": "probe-cmd",
        "prompt": "run task",
        "brief": brief,
        "worktree": str(tmp_path),
        "guard": str(install_hooks(tmp_path)),
    }
    code = antigravity_worker.serve_turn(job, emit=None, receipt=receipt)
    err = capsys.readouterr().err
    assert code == 1
    assert "probe_called=False" in err
    assert "probe_verified=False" in err
    assert "stop_reason='end_turn'" in err
    assert "Quota refused for token <redacted>" in err
    assert "sk-supersecretvalue123456" not in err
    fmea_id, fmea_title = antigravity_worker.ANTIGRAVITY_WRITE_PROBE_UNVERIFIED_FMEA
    assert f"FMEA: {fmea_id} ({fmea_title})" in err
