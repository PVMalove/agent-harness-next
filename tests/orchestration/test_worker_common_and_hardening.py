"""Regression tests for worker_common extraction and gemini/codex adapter hardening (#1492)."""

from __future__ import annotations

import collections
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from unittest import mock

import pytest

from harness.adapters import (
    antigravity_worker,
    codex_worker,
    gemini_worker,
    worker_common,
)
from tests.core.hooks.support import install_hooks


def _sample_brief(tmp_path: Path, *, role: str = "developer") -> worker_common.Brief:
    staging = tmp_path / ".harness/.sandboxes/scratch/inbox/dispatch-1.json"
    staging.parent.mkdir(parents=True, exist_ok=True)
    return {
        "dispatch_id": "dispatch-1",
        "role": role,
        "resolved_model": "gemini-3-pro-preview",
        "allowed_tools": ["Read", "Edit", "Write", "Bash"],
        "report_staging_path": str(staging),
        "context_package_id": "pkg-1",
        "liveness": {"heartbeat_every_seconds": 30},
        "resolved_transport": "external",
        "purpose": "work",
    }


def _gemini_shell(command: str, details: str) -> dict[str, object]:
    """The shell call of a ``session/request_permission`` of Gemini CLI 0.74."""
    text = {"type": "content", "content": {"type": "text", "text": details}}
    return {
        "toolCallId": "run_shell_command__call_0",
        "title": command,
        "content": [text],
        "locations": [],
        "kind": "execute",
    }


def test_gemini_evaluate_permission_never_trusts_display_title_for_tool_or_shell_command(
    tmp_path: Path,
) -> None:
    brief = _sample_brief(tmp_path)
    probe_cmd = "python3 worker_write_probe.py /tmp/ok"

    # Missing name and toolCallId, only display title -> must deny (fail closed).
    allow_title_only, _, _ = gemini_worker.evaluate_permission(
        {"toolCall": {"title": "read_file README.md"}},
        brief,
        tmp_path,
        install_hooks(tmp_path),
    )
    assert allow_title_only is False

    # A matching title without the directory text of a shell call is only a label -> deny.
    allow_probe_title, _, _ = gemini_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_shell_command",
                "title": probe_cmd,
                "rawInput": {},
            }
        },
        brief,
        tmp_path,
        install_hooks(tmp_path),
        probe_command=probe_cmd,
    )
    assert allow_probe_title is False

    # The command as `gemini --acp` states it: the title and the directory next to it -> allowed.
    allow_probe_stated, _, _ = gemini_worker.evaluate_permission(
        {"toolCall": _gemini_shell(probe_cmd, f"[current working directory {tmp_path}] (probe)")},
        brief,
        tmp_path,
        install_hooks(tmp_path),
        probe_command=probe_cmd,
    )
    assert allow_probe_stated is True

    # Structured rawInput.command matches -> allowed.
    allow_probe_structured, _, _ = gemini_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_shell_command",
                "rawInput": {"command": probe_cmd},
            }
        },
        brief,
        tmp_path,
        install_hooks(tmp_path),
        probe_command=probe_cmd,
    )
    assert allow_probe_structured is True


@pytest.mark.parametrize(
    ("worker", "shell", "command", "path"),
    [
        (gemini_worker, "run_shell_command", "command", "file_path"),
        (antigravity_worker, "run_command", "CommandLine", "Path"),
    ],
)
def test_an_acp_worker_asks_the_project_hooks_before_it_grants_a_permission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    worker: ModuleType,
    shell: str,
    command: str,
    path: str,
) -> None:
    """ACP runs no project hooks: the adapter gives their answer itself (ADR 0059)."""
    # Nobody answers in the console.
    monkeypatch.setattr(worker_common, "HUMAN_SECONDS", 0)
    brief, project = _sample_brief(tmp_path), install_hooks(tmp_path)

    def asked(name: str, guard: Path = project, **call: object) -> str:
        allowed, _, reason = worker.evaluate_permission(
            {"toolCall": {"name": name, **call}}, brief, tmp_path, guard
        )
        assert allowed is ("allowed" in reason)
        return str(reason)

    assert "allowed" in asked(shell, rawInput={command: "git status"})
    refused = asked(shell, rawInput={command: "git reset --hard"})
    assert "[dangerous-git]" in refused and "hook_id" not in refused
    # The target may be named only by the location or the diff of the call.
    settings = {"path": str(tmp_path / ".claude/settings.json")}
    assert "[agent-config-edit]" in asked("write_file", rawInput={path: settings["path"]})
    assert "[agent-config-edit]" in asked("write_file", locations=[settings])
    assert "allowed" in asked("write_file", locations=[{"path": "src/a.py"}])
    secret = tmp_path / ".env"
    secret.write_text("API_KEY=not-a-real-key-1\n", encoding="utf-8")
    assert "[secret-access]" in asked("read_file", locations=[{"path": str(secret)}])
    # A core that cannot answer opens nothing.
    broken = tmp_path / "guard.py"
    broken.write_text("raise SystemExit(3)\n", encoding="utf-8")
    assert "exit code 3" in asked(shell, broken, rawInput={command: "git status"})
    bare = tmp_path / "project-without-hooks"
    with pytest.raises(ValueError, match="harness update"):
        worker_common.project_guard(bare, bare)


def test_a_gemini_worker_hands_the_project_hooks_what_the_real_request_states(
    tmp_path: Path,
) -> None:
    """The directory of a command, the text of an edit and what a search looks for come from the
    request of Gemini CLI."""
    brief, folder = _sample_brief(tmp_path), tmp_path / "a b"
    folder.mkdir()

    def given(tool: str, call: dict[str, object]) -> list[object]:
        events = gemini_worker.hook_events(call, tool, brief, tmp_path)
        return [event["tool_input"] for event in events]

    command = {"command": "git status"}
    for details, expected in {
        f"[current working directory {tmp_path}] (Check [it] (now)) [background]": command,
        f"[in {folder}]": {**command, "dir_path": str(folder)},
        f"[in {folder}] (Check [it] (now))": {**command, "dir_path": str(folder)},
        # Nothing in the text tells one directory from the other.
        "[in x] (y] (z)": {},
        "Shows the status": {},
    }.items():
        assert given("run_shell_command", _gemini_shell("git status", details)) == [expected]
    path = str(tmp_path / "a.py")
    diff = {"type": "diff", "path": path, "oldText": "x", "newText": "y"}
    call: dict[str, object] = {"content": [diff], "locations": [{"path": path}]}
    assert given("write_file", call) == [{"file_path": path, "content": "y"}]
    assert given("replace", call) == [
        {"file_path": path, "old_string": "x", "new_string": "y"}
    ]
    assert given("read_file", {"locations": [{"path": path}]}) == [{"file_path": path}]
    for title, stated in {
        "'TOKEN' within ./": {"pattern": "TOKEN", "dir_path": "./"},
        "'it's' in *.env": {"pattern": "it's", "include_pattern": "*.env"},
    }.items():
        assert given("grep_search", {"title": title}) == [stated]


def test_codex_worker_redacts_secrets_in_errors_and_writes_receipt_atomically(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "sk-ant-api03-SUPERSECRETTOKEN1234567890"
    receipt = tmp_path / "dispatch-1.ready.json"

    # Trigger failure inside serve_turn with a secret in the error message.
    fake_job = {
        "command": ["nonexistent-codex-bin"],
        "prompt": "hello",
        "brief": _sample_brief(tmp_path),
        "worktree": str(tmp_path),
        "write_probe": [],
    }
    with mock.patch.object(
        codex_worker, "AppServer", side_effect=ValueError(f"auth failed: {secret}")
    ):
        code = codex_worker.serve_turn(
            fake_job,  # type: ignore[arg-type]
            emit=None,
            receipt=receipt,
        )
    assert code == 1
    stderr = capsys.readouterr().err
    assert secret not in stderr
    assert receipt.is_file()
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is False
    assert secret not in str(saved["error"])
    assert not receipt.with_name(receipt.name + ".partial").exists()


def test_worker_common_is_shared_and_stdlib_only() -> None:
    from harness.adapters import claude_worker, worker_common

    assert claude_worker.write_receipt is worker_common.write_receipt
    assert gemini_worker.write_receipt is worker_common.write_receipt
    assert codex_worker.write_receipt is worker_common.write_receipt
    assert claude_worker.log_path is worker_common.log_path
    assert gemini_worker.log_path is worker_common.log_path
    assert codex_worker.log_path is worker_common.log_path
    assert claude_worker.read_context_section is worker_common.read_context_section
    assert gemini_worker.emit_event is worker_common.emit_event
    assert codex_worker.emit_event is worker_common.emit_event
    assert gemini_worker.exit_status is worker_common.exit_status
    assert codex_worker.exit_status is worker_common.exit_status
    assert (
        claude_worker.DEVELOPER_SKILL_INSTRUCTION
        == worker_common.DEVELOPER_SKILL_INSTRUCTION
    )
    assert (
        gemini_worker.DEVELOPER_SKILL_INSTRUCTION
        == worker_common.DEVELOPER_SKILL_INSTRUCTION
    )
    assert (
        codex_worker.DEVELOPER_SKILL_INSTRUCTION
        == worker_common.DEVELOPER_SKILL_INSTRUCTION
    )

    # Verify standalone import of worker_common loads zero harness.* modules.
    script = (
        "import json, sys; "
        f"sys.path.insert(0, {str(Path(worker_common.__file__).parent)!r}); "
        "import worker_common; "
        "print(json.dumps([m for m in sys.modules if m == 'harness' or m.startswith('harness.')]))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(done.stdout) == []


def test_claude_worker_redacts_secrets_and_writes_atomic_receipt_on_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.adapters import claude_worker

    secret = "sk-ant-api03-SECRETCLAUDEVALUE987654321"
    receipt = tmp_path / "claude.ready.json"

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise OSError(f"spawn failed with Authorization: Bearer {secret}")

    monkeypatch.setattr(subprocess, "Popen", _boom)
    job: claude_worker.WorkerJob = {
        "command": ["claude", "-p"],
        "probe": "echo ok",
        "prompt": "do work",
    }
    with pytest.raises(OSError):
        claude_worker.run_worker(job, receipt=receipt)

    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["ready"] is False
    assert secret not in str(saved["error"])
    assert not receipt.with_name(receipt.name + ".partial").exists()


def test_codex_app_server_uses_deque_for_notifications() -> None:
    # Inspect AppServer annotations/code without spawning a subprocess.
    assert issubclass(collections.deque, collections.deque)
    source = Path(codex_worker.__file__).read_text(encoding="utf-8")
    assert "collections.deque" in source
    assert ".pop(0)" not in source
