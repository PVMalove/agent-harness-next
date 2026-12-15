"""Tests for #1481: failed QA handoff evidence, code-review preservation, and `qa log`."""

from __future__ import annotations

import json
import sys
from typing import cast

from harness.orchestration import dispatch_preflight
from harness.orchestration.core.utils import JsonObject
from tests.orchestration import test_recovery as recovery_support


def test_qa_retry_handoff_carries_failed_checks_blockers_artifact_and_qa_log() -> None:
    fixture = recovery_support.RecoveryTests()
    fixture.setUp()
    try:
        fail_cmd = (
            f"{sys.executable} -c \""
            "import sys; "
            "print('running 5 tests'); "
            "print('test stop_restart_long_tmpdir ... FAILED'); "
            "print(\\\"thread 'stop_restart_long_tmpdir' panicked at tests/stop_restart.rs:74:33: no readiness line\\\"); "
            "sys.exit(101)\""
        )
        (fixture.repo / ".harness/orchestration.json").write_text(
            json.dumps(
                {
                    "provider_profiles": {},
                    "assignment_plans": {},
                    "concurrency_budget": 1,
                    "verification_commands": [fail_cmd],
                    "worker_attestation_required": True,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        batch = fixture._create_batch()
        batch_id = batch["batch_id"]
        fixture._accepted_architect(batch_id)
        candidate = fixture._accepted_candidate(batch_id)
        fixture._reported_review(batch_id, candidate)
        fixture._decide(batch_id, "accept")
        qa_dispatch = fixture._dispatch(batch_id, "qa", candidate=candidate)
        qa_dispatch_id = qa_dispatch["dispatch_id"]

        run_res = fixture._cli("qa", "run", "--dispatch", qa_dispatch_id)
        assert run_res.returncode == 0, run_res.stderr
        run_payload = json.loads(run_res.stdout)
        assert run_payload["state"] == "reported"
        checksum = run_payload["sha256"]

        fixture._decide(batch_id, "retry", note="retry after qa failure")

        preflight_res = fixture._cli(
            "dispatch",
            "preflight",
            "--batch",
            batch_id,
            "--role",
            "developer",
            "--worktree",
            str(fixture.worktree),
        )
        assert preflight_res.returncode == 0, preflight_res.stderr
        preflight = json.loads(preflight_res.stdout)
        retry_start = cast(JsonObject, preflight["retry_start"])
        handoff = cast(JsonObject, retry_start["handoff"])
        decision = cast(JsonObject, handoff["retry_decision"])

        assert decision["role"] == "qa"
        failed_checks = cast(list[JsonObject], decision["failed_checks"])
        assert len(failed_checks) == 1
        assert failed_checks[0]["command"] == fail_cmd
        assert failed_checks[0]["result"] == "fail"
        evidence = str(failed_checks[0]["evidence"])
        assert "stop_restart_long_tmpdir" in evidence
        assert "panicked at tests/stop_restart.rs:74:33" in evidence
        assert decision["blockers_details"] == "new approved developer retry required"
        assert decision["artifact"] == f"qa-artifacts/{checksum}.log"

        # Compaction preserves QA failure evidence too.
        compacted = dispatch_preflight._structured_handoff(handoff)
        compacted_decision = cast(JsonObject, compacted["retry_decision"])
        assert compacted_decision["failed_checks"] == decision["failed_checks"]
        assert compacted_decision["blockers_details"] == decision["blockers_details"]
        assert compacted_decision["artifact"] == decision["artifact"]

        # `coordinator.py qa log --dispatch <qa_id>` works across file-ledger and runtime-store epochs.
        full_res = fixture._cli("qa", "log", "--dispatch", qa_dispatch_id)
        assert full_res.returncode == 0, full_res.stderr
        full_payload = json.loads(full_res.stdout)
        assert full_payload["outcome"] == "failed"
        assert full_payload["artifact"] == f"qa-artifacts/{checksum}.log"
        assert full_payload["sha256"] == checksum
        assert full_payload["truncated"] is False
        assert "stop_restart_long_tmpdir" in full_payload["log"]
        assert "panicked at tests/stop_restart.rs:74:33" in full_payload["log"]

        tail_res = fixture._cli(
            "qa", "log", "--dispatch", qa_dispatch_id, "--tail", "2"
        )
        assert tail_res.returncode == 0, tail_res.stderr
        tail_payload = json.loads(tail_res.stdout)
        assert tail_payload["truncated"] is True
        assert len(tail_payload["log"].splitlines()) == 2
    finally:
        fixture.tearDown()


def test_code_review_retry_handoff_shape_stays_unchanged() -> None:
    fixture = recovery_support.RecoveryTests()
    fixture.setUp()
    try:
        (fixture.repo / ".harness/orchestration.json").write_text(
            json.dumps(
                {
                    "provider_profiles": {},
                    "assignment_plans": {},
                    "concurrency_budget": 1,
                    "verification_commands": ["true"],
                    "worker_attestation_required": True,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        batch = fixture._create_batch()
        batch_id = batch["batch_id"]
        fixture._accepted_architect(batch_id)
        candidate = fixture._accepted_candidate(batch_id)
        finding: JsonObject = {
            "severity": "blocker",
            "summary": "missing test",
            "evidence": "tests/test_x.py does not cover the new branch",
        }
        fixture._reported_review(
            batch_id,
            candidate,
            spec=("blocker", [finding]),
        )
        fixture._decide(batch_id, "retry", note="fix spec finding")

        preflight_res = fixture._cli(
            "dispatch",
            "preflight",
            "--batch",
            batch_id,
            "--role",
            "developer",
            "--worktree",
            str(fixture.worktree),
        )
        assert preflight_res.returncode == 0, preflight_res.stderr
        preflight = json.loads(preflight_res.stdout)
        handoff = cast(JsonObject, preflight["retry_start"]["handoff"])
        decision = cast(JsonObject, handoff["retry_decision"])

        assert decision["role"] == "code-review"
        assert decision["findings"] == [{"axis": "spec", **finding}]
        assert "failed_checks" not in decision
        assert "blockers_details" not in decision
        assert "artifact" not in decision
    finally:
        fixture.tearDown()
