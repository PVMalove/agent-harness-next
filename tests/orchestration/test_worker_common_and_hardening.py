"""Regression tests for worker_common extraction and gemini/codex adapter hardening (#1492)."""

from __future__ import annotations

import collections
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from harness.adapters import codex_worker, gemini_worker, worker_common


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
    )
    assert allow_title_only is False

    # Probe turn with matching title but missing rawInput.command -> must deny (fail closed).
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
        probe_command=probe_cmd,
    )
    assert allow_probe_title is False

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
        probe_command=probe_cmd,
    )
    assert allow_probe_structured is True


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
