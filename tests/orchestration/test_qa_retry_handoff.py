"""Tests for #1481: failed QA handoff evidence, code-review preservation, and `qa log`."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import cast

from harness.orchestration import dispatch_preflight
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger.lifecycle import LifecycleLedger
from harness.orchestration.workflow import history
from tests.orchestration import test_recovery as recovery_support
from tests.orchestration.test_coordinator import ORCHESTRATION_ROOT


def _write_json(path: Path, payload: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def test_qa_retry_handoff_carries_failed_checks_blockers_artifact_and_qa_log() -> None:
    fixture = recovery_support.RecoveryTests()
    fixture.setUp()
    try:
        batch = fixture._create_batch()
        batch_id = batch["batch_id"]
        root = fixture.repo / ".harness/orchestration/state"
        ledger = LifecycleLedger(root)
        records = ledger.records_root()

        # Simulate a recorded developer dispatch and a failed QA dispatch + artifact log.
        dev_dispatch_id = "dispatch-dev-1481"
        qa_dispatch_id = "dispatch-qa-1481"
        log_text = (
            "$ cargo test --test stop_restart\n"
            "exit_code=101\n"
            "running 5 tests\n"
            "test stop_restart_long_tmpdir ... FAILED\n"
            "thread 'stop_restart_long_tmpdir' panicked at tests/stop_restart.rs:74:33: no readiness line\n"
        )
        checksum = hashlib.sha256(log_text.encode("utf-8")).hexdigest()
        artifact_path = records / "qa-artifacts" / f"{checksum}.log"
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(log_text, encoding="utf-8")

        dev_report_path = records / "reports" / f"{dev_dispatch_id}.json"
        qa_report_path = records / "reports" / f"{qa_dispatch_id}.json"
        dev_brief_path = records / "dispatches" / f"{dev_dispatch_id}.json"
        qa_brief_path = records / "dispatches" / f"{qa_dispatch_id}.json"

        commit_plan = [{"id": "step-1", "summary": "Fix socket", "expected_paths": ["pkg/a.py"], "covers": [1]}]
        _write_json(
            dev_brief_path,
            {
                "dispatch_id": dev_dispatch_id,
                "batch_id": batch_id,
                "role": "developer",
                "purpose": "work",
                "commit_plan": commit_plan,
            },
        )
        _write_json(
            qa_brief_path,
            {
                "dispatch_id": qa_dispatch_id,
                "batch_id": batch_id,
                "role": "qa",
                "purpose": "work",
            },
        )
        _write_json(
            dev_report_path,
            {
                "dispatch_id": dev_dispatch_id,
                "role": "developer",
                "outcome": "completed",
                "commit_sha": batch["base_commit"],
                "changed_files": ["pkg/a.py"],
                "commit_map": [{"commit_sha": batch["base_commit"], "plan_entry_id": "step-1"}],
            },
        )
        failed_evidence = (
            "exit 101; failed: stop_restart_long_tmpdir; "
            "thread 'stop_restart_long_tmpdir' panicked at tests/stop_restart.rs:74:33: no readiness line"
        )
        _write_json(
            qa_report_path,
            {
                "dispatch_id": qa_dispatch_id,
                "role": "qa",
                "outcome": "failed",
                "output": f"QA gate failed; full sanitised output: {artifact_path.as_posix()} (sha256:{checksum})",
                "checks_run": [
                    {"command": "make lint", "result": "pass", "evidence": "exit 0; ok"},
                    {
                        "command": "cargo test --test stop_restart",
                        "result": "fail",
                        "evidence": failed_evidence,
                    },
                ],
                "blockers": {
                    "status": "present",
                    "details": "new approved developer retry required",
                },
            },
        )

        batch_record = fixture._batch_record(batch_id)
        batch_record["next_action"] = "developer-retry"
        batch_record["dispatches"] = [
            {
                "dispatch_id": dev_dispatch_id,
                "role": "developer",
                "report": str(dev_report_path),
                "decision": {"decision": "accept"},
            },
            {
                "dispatch_id": qa_dispatch_id,
                "role": "qa",
                "report": str(qa_report_path),
                "decision": {
                    "decision": "retry",
                    "note": "policy:auto retry on failed qa check",
                    "routing": {
                        "route": "developer-retry",
                        "reason_category": "code",
                        "rationale": "qa reported outcome=failed",
                    },
                },
            },
        ]
        _write_json(records / "batches" / f"{batch_id}.json", batch_record)

        handoff = history._retry_handoff(root, batch_record, None)
        assert handoff is not None
        decision = cast(JsonObject, handoff["retry_decision"])
        assert decision["role"] == "qa"
        assert decision["failed_checks"] == [
            {
                "command": "cargo test --test stop_restart",
                "result": "fail",
                "evidence": failed_evidence,
            }
        ]
        assert decision["blockers_details"] == "new approved developer retry required"
        assert decision["artifact"] == f"qa-artifacts/{checksum}.log"

        # Compaction preserves QA failure evidence too.
        compacted = dispatch_preflight._structured_handoff(handoff)
        compacted_decision = cast(JsonObject, compacted["retry_decision"])
        assert compacted_decision["failed_checks"] == decision["failed_checks"]
        assert compacted_decision["blockers_details"] == decision["blockers_details"]
        assert compacted_decision["artifact"] == decision["artifact"]

        # `coordinator.py qa log --dispatch <qa_id>` returns full and tailed sanitised logs.
        full_res = subprocess.run(
            [
                sys.executable,
                str(ORCHESTRATION_ROOT / "coordinator.py"),
                "--repo",
                str(fixture.repo),
                "qa",
                "log",
                "--dispatch",
                qa_dispatch_id,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert full_res.returncode == 0, full_res.stderr
        full_payload = json.loads(full_res.stdout)
        assert full_payload["outcome"] == "failed"
        assert full_payload["artifact"] == f"qa-artifacts/{checksum}.log"
        assert full_payload["truncated"] is False
        assert "stop_restart_long_tmpdir" in full_payload["log"]
        assert "panicked at tests/stop_restart.rs:74:33" in full_payload["log"]

        tail_res = subprocess.run(
            [
                sys.executable,
                str(ORCHESTRATION_ROOT / "coordinator.py"),
                "--repo",
                str(fixture.repo),
                "qa",
                "log",
                "--dispatch",
                qa_dispatch_id,
                "--tail",
                "2",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert tail_res.returncode == 0, tail_res.stderr
        tail_payload = json.loads(tail_res.stdout)
        assert tail_payload["truncated"] is True
        assert len(tail_payload["log"].splitlines()) == 2
        assert "panicked at tests/stop_restart.rs:74:33" in tail_payload["log"]
    finally:
        fixture.tearDown()


def test_code_review_retry_handoff_shape_stays_unchanged() -> None:
    fixture = recovery_support.RecoveryTests()
    fixture.setUp()
    try:
        batch = fixture._create_batch()
        batch_id = batch["batch_id"]
        root = fixture.repo / ".harness/orchestration/state"
        records = LifecycleLedger(root).records_root()
        review_id = "dispatch-review-1481"
        review_report_path = records / "reports" / f"{review_id}.json"
        _write_json(
            review_report_path,
            {
                "dispatch_id": review_id,
                "role": "code-review",
                "outcome": "completed",
                "review": {
                    "standards": {"findings": []},
                    "spec": {
                        "findings": [
                            {"severity": "error", "summary": "missing test", "files": ["a.py"]}
                        ]
                    },
                },
            },
        )
        batch_record = fixture._batch_record(batch_id)
        batch_record["next_action"] = "developer-retry"
        batch_record["dispatches"] = [
            {
                "dispatch_id": review_id,
                "role": "code-review",
                "report": str(review_report_path),
                "decision": {
                    "decision": "retry",
                    "note": "fix spec finding",
                    "routing": {
                        "route": "fix-forward",
                        "reason_category": "code",
                        "rationale": "review found spec issue",
                    },
                },
            }
        ]

        handoff = history._retry_handoff(root, batch_record, None)
        assert handoff is not None
        decision = cast(JsonObject, handoff["retry_decision"])
        assert decision["findings"] == [
            {"axis": "spec", "severity": "error", "summary": "missing test", "files": ["a.py"]}
        ]
        assert "failed_checks" not in decision
        assert "blockers_details" not in decision
        assert "artifact" not in decision
    finally:
        fixture.tearDown()
