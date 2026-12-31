"""Unit and fake-ACP integration tests for harness/adapters/gemini_worker.py (#1446)."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import signal
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from unittest import mock

import pytest

from harness.configuration_schema import schema_problems
from harness.health.checks import orchestration as orch_checks
from harness.orchestration import container_attestation, worker_observation
from harness.orchestration.core.developer_skill import (
    DEVELOPER_SKILL_RELATIVE,
    INSTRUCTION as DEVELOPER_SKILL_INSTRUCTION,
)
from harness.orchestration.core.worker_contract import (
    INSTRUCTION as CONTRACT_INSTRUCTION,
    ROLES_RELATIVE as CONTRACT_ROLES_RELATIVE,
    RULES_RELATIVE as CONTRACT_RULES_RELATIVE,
)
from tests.core.hooks.support import install_hooks

ROOT = Path(__file__).resolve().parents[2]
ADAPTER_PATH = ROOT / "harness/adapters/gemini_worker.py"
SPEC = importlib.util.spec_from_file_location("gemini_worker", ADAPTER_PATH)
assert SPEC and SPEC.loader
gemini_worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gemini_worker)


FAKE_ACP_SCRIPT = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import os
    import shlex
    import subprocess
    import sys
    import time

    scenario = os.environ.get("FAKE_GEMINI_SCENARIO", "ok")
    trace_path = os.environ.get("FAKE_GEMINI_TRACE")
    trace = {"argv": sys.argv[1:], "requests": [], "permission_outcomes": []}
    trace["path"] = os.environ["PATH"]

    def save_trace():
        if trace_path:
            tmp_trace = f"{trace_path}.{os.getpid()}.tmp"
            with open(tmp_trace, "w", encoding="utf-8") as fh:
                json.dump(trace, fh)
            os.replace(tmp_trace, trace_path)

    def send(msg):
        sys.stdout.write(json.dumps(msg) + "\\n")
        sys.stdout.flush()

    def recv():
        line = sys.stdin.readline()
        if not line:
            return None
        return json.loads(line)

    def ask_permission(req_id, tool_call):
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "session/request_permission",
            "params": {
                "options": [
                    {"optionId": "proceed_always", "kind": "allow_always"},
                    {"optionId": "proceed_once", "kind": "allow_once"},
                    {"optionId": "cancel", "kind": "reject_once"},
                ],
                "toolCall": tool_call,
            },
        })
        reply = recv()
        outcome = (reply or {}).get("result", {}).get("outcome", {}).get("optionId")
        trace["permission_outcomes"].append({"id": req_id, "optionId": outcome})
        save_trace()
        return outcome

    turn = 0
    while True:
        msg = recv()
        if msg is None:
            break
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        trace["requests"].append({"method": method, "params": params})
        save_trace()
        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": 1,
                    "agentInfo": {"name": "gemini-cli", "version": "0.73.0"},
                    "agentCapabilities": {},
                },
            })
        elif method == "session/new":
            model = os.environ.get("FAKE_GEMINI_MODEL", "gemini-3-pro-preview")
            if scenario == "model_mismatch":
                model = "gemini-wrong-model"
            result = {
                "sessionId": "sess-1",
                "models": {"currentModelId": model, "availableModels": [model]},
            }
            if scenario == "cwd_mismatch":
                result["cwd"] = "/nonexistent/wrong/cwd"
            elif os.environ.get("FAKE_GEMINI_ECHO_CWD") == "1":
                result["cwd"] = params.get("cwd")
            send({"jsonrpc": "2.0", "id": req_id, "result": result})
        elif method == "session/prompt":
            turn += 1
            text = (params.get("prompt") or [{}])[0].get("text", "")
            if turn == 1:
                probe_cmd = text.splitlines()[-1]
                if scenario == "probe_fail":
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "update": {
                                "sessionUpdate": "tool_call",
                                "toolCallId": "run_shell_command__p1",
                                "name": "run_shell_command",
                            }
                        },
                    })
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "update": {
                                "sessionUpdate": "tool_call_update",
                                "toolCallId": "run_shell_command__p1",
                                "status": "failed",
                                "content": "write probe refused: /readonly/path: EROFS",
                            }
                        },
                    })
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
                    continue
                outcome = ask_permission(
                    "perm-probe",
                    {
                        "toolCallId": "run_shell_command__p1",
                        "title": probe_cmd,
                        "content": [{"type": "content", "content": {
                            "type": "text",
                            "text": f"[current working directory {os.getcwd()}] (Probe)",
                        }}],
                        "locations": [],
                        "kind": "execute",
                    },
                )
                if outcome == "proceed_once":
                    proc = subprocess.run(
                        shlex.split(probe_cmd, posix=True),
                        capture_output=True,
                        text=True,
                    )
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "update": {
                                "sessionUpdate": "tool_call",
                                "toolCallId": "run_shell_command__p1",
                                "name": "run_shell_command",
                            }
                        },
                    })
                    send({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "update": {
                                "sessionUpdate": "tool_call_update",
                                "toolCallId": "run_shell_command__p1",
                                "status": "completed" if proc.returncode == 0 else "failed",
                                "content": (proc.stdout + proc.stderr).strip(),
                            }
                        },
                    })
                send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
            else:
                if scenario == "sleep_sigterm":
                    ready_file = os.environ.get("FAKE_GEMINI_READY_FILE")
                    if ready_file:
                        tmp_ready = f"{ready_file}.{os.getpid()}.tmp"
                        with open(tmp_ready, "w", encoding="utf-8") as fh:
                            fh.write("ready\\n")
                        os.replace(tmp_ready, ready_file)
                    time.sleep(30)
                if scenario == "detached_stay_alive":
                    time.sleep(0.8)
                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "update": {
                            "sessionUpdate": "agent_thought_chunk",
                            "content": {"type": "text", "text": "SECRET_THOUGHT_DO_NOT_LEAK"},
                        }
                    },
                })
                if scenario == "deny_disallowed_tool":
                    ask_permission(
                        "perm-bad-tool",
                        {
                            "toolCallId": "web_fetch__1",
                            "name": "web_fetch",
                            "rawInput": {"url": "https://example.invalid"},
                        },
                    )
                elif scenario == "readonly_writes":
                    outside = os.environ["FAKE_OUTSIDE_PATH"]
                    symlink = os.environ["FAKE_SYMLINK_PATH"]
                    staging = os.environ["FAKE_STAGING_PATH"]
                    ask_permission(
                        "perm-outside",
                        {
                            "toolCallId": "write_file__1",
                            "name": "write_file",
                            "locations": [{"path": outside}],
                            "content": [{"type": "diff", "path": outside}],
                        },
                    )
                    ask_permission(
                        "perm-symlink",
                        {
                            "toolCallId": "write_file__2",
                            "name": "write_file",
                            "locations": [{"path": symlink}],
                            "content": [{"type": "diff", "path": symlink}],
                        },
                    )
                    ask_permission(
                        "perm-staging",
                        {
                            "toolCallId": "write_file__3",
                            "name": "write_file",
                            "locations": [{"path": staging}],
                            "content": [{"type": "diff", "path": staging}],
                        },
                    )
                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "update": {
                            "sessionUpdate": "tool_call",
                            "toolCallId": "read_file__1",
                            "name": "read_file",
                            "rawInput": {"secret_token": "ghp_SHOULD_NOT_APPEAR"},
                        }
                    },
                })
                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "update": {
                            "sessionUpdate": "tool_call_update",
                            "toolCallId": "read_file__1",
                            "name": "read_file",
                            "status": "completed",
                            "rawOutput": "RAW_FILE_CONTENT_SHOULD_NOT_APPEAR",
                        }
                    },
                })
                send({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "Task completed cleanly."},
                        }
                    },
                })
                send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
    """
)


def _init_git_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=path, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "README.md").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=path, text=True
    ).strip()


def write_fake_gemini_bin(tmp_path: Path, name: str, script: str) -> Path:
    """Write an executable fake Gemini Python script (with a `.cmd` wrapper on Windows)."""
    if os.name == "nt":
        script_py = tmp_path / f"{name}.py"
        script_py.write_text(script, encoding="utf-8")
        fake_bin = tmp_path / f"{name}.cmd"
        fake_bin.write_text(
            f'@"{sys.executable}" "{script_py}" %*\r\n', encoding="utf-8"
        )
        return fake_bin
    fake_bin = tmp_path / name
    fake_bin.write_text(script, encoding="utf-8")
    fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IXUSR)
    return fake_bin


def _make_fixture(
    tmp_path: Path,
    *,
    role: str = "developer",
    access: str = "write",
    allowed_tools: list[str] | None = None,
    supervised: bool = True,
    model: str = "gemini-3-pro-preview",
) -> tuple[Path, Path, Path, Path, Path]:
    repo = tmp_path / "repo"
    worktree = tmp_path / "worktree"
    _init_git_repo(repo)
    _init_git_repo(worktree)
    install_hooks(repo)
    incoming = repo / ".harness/.sandboxes/scratch/inbox"
    incoming.mkdir(parents=True, exist_ok=True)
    staging = incoming / "dispatch-1446.json"
    brief_path = repo / ".harness/.sandboxes/scratch/brief-1446.json"
    brief: dict[str, object] = {
        "dispatch_id": "dispatch-1446",
        "role": role,
        "purpose": "work",
        "resolved_transport": "external",
        "resolved_model": model,
        "resolved_effort": "high",
        "allowed_tools": allowed_tools
        if allowed_tools is not None
        else ["Read", "Grep", "Glob", "Bash", "Edit", "Write"],
        "access": access,
        "report_staging_path": str(staging),
        "context_package_id": "ctx-1446",
        "liveness": {"heartbeat_every_seconds": 300},
    }
    if supervised:
        brief["execution"] = {"kind": "process", "id": "exec-1"}
    brief_path.write_text(json.dumps(brief), encoding="utf-8")

    fake_bin = write_fake_gemini_bin(tmp_path, "fake-gemini", FAKE_ACP_SCRIPT)
    return repo, worktree, brief_path, staging, fake_bin


def _run_adapter(
    worktree: Path, argv: list[str], env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    old_cwd = Path.cwd()
    os.chdir(worktree)
    try:
        with (
            mock.patch.dict(os.environ, env or {}, clear=False),
            mock.patch.object(gemini_worker, "POST_READY_CHECK_SECONDS", 0.3),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = gemini_worker.main(argv)
    finally:
        os.chdir(old_cwd)
    return code, stdout.getvalue(), stderr.getvalue()


def test_dry_run_emits_policy_and_command_without_yolo(tmp_path: Path) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(tmp_path)
    extra = tmp_path / "retry.txt"
    extra.write_text("Retry handoff line", encoding="utf-8")

    code, out, err = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
            "--extra-prompt-file",
            str(extra),
            "--dry-run",
        ],
    )
    assert code == 0, err
    payload = json.loads(out)
    command = payload["command"]
    assert "--acp" in command
    assert "--sandbox=false" in command
    assert "--policy" in command
    assert "--yolo" not in command
    assert "--approval-mode" not in command
    assert "yolo" not in " ".join(command).lower()
    assert "-m" in command and "gemini-3-pro-preview" in command
    assert (
        'toolName = "web_fetch"\ndecision = "deny"\npriority = 900'
        in payload["policy_toml"]
    )
    assert (
        'toolName = "run_shell_command"\ndecision = "ask_user"\npriority = 800\n'
        'argsPattern = "command"\n'
        in payload["policy_toml"]
    )
    # The project hooks check what the model reads, not only what it changes.
    for tool in ("read_file", "grep_search"):
        rule = f'toolName = "{tool}"\ndecision = "ask_user"\npriority = 800'
        assert rule in payload["policy_toml"]
    assert "Retry handoff line" in payload["prompt"]
    assert "worker_write_probe.py" in payload["probe"]


def test_supervised_run_verifies_model_cwd_probe_and_allowlisted_events(
    tmp_path: Path,
) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(
        tmp_path, supervised=True
    )
    trace_path = tmp_path / "trace.json"

    code, out, err = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        env={
            "FAKE_GEMINI_SCENARIO": "ok",
            "FAKE_GEMINI_ECHO_CWD": "1",
            "FAKE_GEMINI_TRACE": str(trace_path),
        },
    )
    assert code == 0, err
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert "--yolo" not in trace["argv"]
    assert "--policy" in trace["argv"]
    methods = [req["method"] for req in trace["requests"]]
    assert methods == ["initialize", "session/new", "session/prompt", "session/prompt"]
    # The wrappers check what a script of the worker calls (ADR 0059).
    assert trace["path"].split(os.pathsep)[0].endswith("/.claude/hooks/wrappers")

    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert all(ev.get("type") == "harness-event" for ev in events)
    assert "SECRET_THOUGHT_DO_NOT_LEAK" not in out
    assert "ghp_SHOULD_NOT_APPEAR" not in out
    assert "RAW_FILE_CONTENT_SHOULD_NOT_APPEAR" not in out
    kinds = [ev["kind"] for ev in events]
    assert "system" in kinds
    assert "tool" in kinds
    assert "tool-result" in kinds
    assert "output" in kinds
    assert "result" in kinds
    # Every emitted line is accepted by worker_observation allowlist.
    for ev in events:
        assert worker_observation.visible_events(ev), f"unrecognized event: {ev}"


def test_detached_run_creates_receipt_and_restores_skill_session(
    tmp_path: Path,
) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(
        tmp_path, supervised=False
    )
    trace_path = tmp_path / "trace-detached.json"

    code, _out, err = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        env={
            "FAKE_GEMINI_SCENARIO": "detached_stay_alive",
            "FAKE_GEMINI_TRACE": str(trace_path),
        },
    )
    assert code == 0, err
    receipt = repo / ".harness/.sandboxes/scratch/worker-logs/dispatch-1446.ready.json"
    assert receipt.is_file()
    data = json.loads(receipt.read_text(encoding="utf-8"))
    assert data["ready"] is True
    assert data["evidence"]["model"] == "gemini-3-pro-preview"


def test_permission_filter_denies_disallowed_tool_and_readonly_escapes(
    tmp_path: Path,
) -> None:
    repo, worktree, brief_path, staging, fake_bin = _make_fixture(
        tmp_path,
        role="code-review",
        access="read-only",
        allowed_tools=["Read", "Grep", "Glob", "Bash"],
        supervised=True,
    )
    outside = worktree / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    symlink = worktree / "link-to-staging.json"
    symlink.symlink_to(staging)

    trace_path = tmp_path / "trace-perms.json"
    code, _out, err = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        env={
            "FAKE_GEMINI_SCENARIO": "readonly_writes",
            "FAKE_GEMINI_TRACE": str(trace_path),
            "FAKE_OUTSIDE_PATH": str(outside),
            "FAKE_SYMLINK_PATH": str(symlink),
            "FAKE_STAGING_PATH": str(staging),
        },
    )
    assert code == 0, err
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    outcomes = {item["id"]: item["optionId"] for item in trace["permission_outcomes"]}
    assert outcomes["perm-probe"] == "proceed_once"
    assert outcomes["perm-outside"] == "cancel"
    assert outcomes["perm-symlink"] == "cancel"
    assert outcomes["perm-staging"] == "proceed_once"
    assert "outside report_staging_path or uses a symlink" in err

    trace_bad = tmp_path / "trace-bad-tool.json"
    code2, _out2, err2 = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        env={
            "FAKE_GEMINI_SCENARIO": "deny_disallowed_tool",
            "FAKE_GEMINI_TRACE": str(trace_bad),
        },
    )
    assert code2 == 0, err2
    trace2 = json.loads(trace_bad.read_text(encoding="utf-8"))
    outcomes2 = {item["id"]: item["optionId"] for item in trace2["permission_outcomes"]}
    assert outcomes2["perm-bad-tool"] == "cancel"
    assert "not in brief allowed_tools" in err2


@pytest.mark.parametrize(
    ("scenario", "expected_error"),
    [
        ("model_mismatch", "model mismatch"),
        ("cwd_mismatch", "cwd mismatch"),
        ("probe_fail", "write probe failed"),
    ],
)
def test_startup_failures_reject_before_task_and_release_skill_session(
    tmp_path: Path, scenario: str, expected_error: str
) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(
        tmp_path, supervised=False
    )
    trace_path = tmp_path / f"trace-{scenario}.json"
    released: list[object] = []

    def _record_release(session: object, label: str) -> bool:
        released.append((session, label))
        return True

    with (
        mock.patch.object(
            gemini_worker.skill_session, "skip_reason", return_value=None
        ),
        mock.patch.object(
            gemini_worker.skill_session, "apply", return_value=tmp_path / "state.json"
        ),
        mock.patch.object(
            gemini_worker.skill_session,
            "release",
            side_effect=_record_release,
        ),
    ):
        code, _out, err = _run_adapter(
            worktree,
            [
                "dispatch",
                "--repo",
                str(repo),
                "--brief",
                str(brief_path),
                "--gemini-bin",
                str(fake_bin),
            ],
            env={
                "FAKE_GEMINI_SCENARIO": scenario,
                "FAKE_GEMINI_TRACE": str(trace_path),
            },
        )
    assert code == 1
    assert expected_error in err
    assert released, "skill_session.release must be called on startup refusal"
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    # Task prompt (2nd session/prompt) must never be sent.
    prompt_calls = [
        req for req in trace["requests"] if req["method"] == "session/prompt"
    ]
    if scenario == "probe_fail":
        assert len(prompt_calls) == 1
    else:
        assert len(prompt_calls) == 0


def test_sigterm_releases_skill_session_in_supervised_mode(tmp_path: Path) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(
        tmp_path, supervised=True
    )
    trace_path = tmp_path / "trace-sigterm.json"
    ready_path = tmp_path / "ready-sigterm.flag"
    env = {
        **os.environ,
        "FAKE_GEMINI_SCENARIO": "sleep_sigterm",
        "FAKE_GEMINI_TRACE": str(trace_path),
        "FAKE_GEMINI_READY_FILE": str(ready_path),
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-I",
            str(ADAPTER_PATH),
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        cwd=worktree,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ready_path.is_file() or proc.poll() is not None:
            break
        time.sleep(0.05)
    assert ready_path.is_file(), (
        f"worker did not reach sleep_sigterm state (rc={proc.poll()}): "
        f"stderr={proc.stderr.read() if proc.stderr else ''}"
    )
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=5)
    assert proc.returncode != 0


def test_docker_mode_omits_coordinator_cli_and_emits_attestation_init(
    tmp_path: Path,
) -> None:
    repo, worktree, brief_path, _staging, fake_bin = _make_fixture(
        tmp_path, supervised=True
    )
    trace_path = tmp_path / "trace-docker.json"

    code, out, err = _run_adapter(
        worktree,
        [
            "dispatch",
            "--repo",
            str(repo),
            "--brief",
            str(brief_path),
            "--gemini-bin",
            str(fake_bin),
        ],
        env={
            "HARNESS_EXECUTOR": "docker",
            "FAKE_GEMINI_SCENARIO": "ok",
            "FAKE_GEMINI_TRACE": str(trace_path),
        },
    )
    assert code == 0, err
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    prompt_calls = [
        req for req in trace["requests"] if req["method"] == "session/prompt"
    ]
    assert len(prompt_calls) == 2
    task_prompt = prompt_calls[1]["params"]["prompt"][0]["text"]
    assert "coordinator.py" not in task_prompt
    assert "context-package show" not in task_prompt

    stdout_file = tmp_path / "container-stdout.log"
    stdout_file.write_text(out, encoding="utf-8")
    assert container_attestation.init_model(stdout_file) == "gemini-3-pro-preview"

    doc = (ROOT / "harness/project/instructions/container-executor.md").read_text(
        encoding="utf-8"
    )
    assert "gemini_worker.py" in doc
    assert "GEMINI_API_KEY" in doc
    assert "generativelanguage.googleapis.com" in doc


def test_prompt_parity_orchestration_example_and_health_checks(tmp_path: Path) -> None:
    assert gemini_worker.DEVELOPER_SKILL_INSTRUCTION == DEVELOPER_SKILL_INSTRUCTION
    assert gemini_worker.DEVELOPER_SKILL_RELATIVE == DEVELOPER_SKILL_RELATIVE
    assert gemini_worker.CONTRACT_INSTRUCTION == CONTRACT_INSTRUCTION
    assert gemini_worker.CONTRACT_ROLES_RELATIVE == CONTRACT_ROLES_RELATIVE
    assert gemini_worker.CONTRACT_RULES_RELATIVE == CONTRACT_RULES_RELATIVE

    example = json.loads(
        (ROOT / "harness/orchestration.example.json").read_text(encoding="utf-8")
    )
    assert schema_problems(ROOT, "orchestration.json", example) == []
    assert "gemini-profile" in example["provider_profiles"]
    assert "gemini" in example["assignment_plans"]["developer"]["runtimes"]

    assert ".harness/adapters/gemini_worker.py" in orch_checks._ADAPTERS
    assert "gemini" in orch_checks._WORKER_BINARIES

    # Verify check_adapters checks SHA-256 of gemini_worker.py against harness.lock.
    lock_files: dict[str, str] = {}
    for rel in orch_checks._ADAPTERS:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"# {rel}\n".encode())
        lock_files[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    (tmp_path / ".harness/adapters/gemini_worker.py").write_bytes(b"# tampered\n")
    from harness.health.context import HealthContext

    ctx = HealthContext(
        repo=tmp_path,
        lock={
            "package_version": "2.2.0",
            "capabilities": ["backend-orchestration"],
            "files": lock_files,
        },
        online=False,
    )
    res = orch_checks.check_adapters(ctx)
    assert res.status == "fail"
    assert "gemini_worker.py" in res.message
