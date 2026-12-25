"""Tests for flow stage gates, blocked resolution waits, and safe retries (#1169)."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.recovery_status import batch_state
from harness.orchestration.workflow import (
    batch as batch_workflow,
    decisions,
    dispatch as dispatch_workflow,
    flow_execution,
    recovery,
    reports,
)
from tests.orchestration.legacy_state import seed_file_ledger


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr}"
    return result.stdout.strip()


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _copy_role(repo: Path, name: str) -> None:
    src = Path(__file__).resolve().parents[2] / "harness/orchestration/roles" / f"{name}.md"
    dst = repo / ".harness/orchestration/roles" / f"{name}.md"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _skill_text(name: str, body: str = "Do work.") -> str:
    return f"---\nname: {name}\ndescription: {name} skill.\n---\n\n{body}\n"


@pytest.fixture
def gate_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / ".gitignore").write_text(
        "/.harness/\n/.agents/\n/.claude/*\n", encoding="utf-8"
    )
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: initial commit")
    origin = (tmp_path / "origin.git").resolve()
    _git(tmp_path, "init", "--bare", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-u", "origin", "main")

    wt = (tmp_path / "wt").resolve()
    _git(repo, "worktree", "add", "-b", "feature/issue-1169-demo", str(wt), "main")

    _write_json(
        repo / ".harness/project.json",
        {
            "base_branch": "main",
            "branch_pattern": "^feature/issue-[0-9]+-.+",
            "language": "ru",
        },
    )
    _write_json(
        repo / ".harness/orchestration.json",
        {
            "concurrency_budget": 2,
            "verification_commands": ["true"],
            "provider_profiles": {
                "local": {
                    "capabilities": [
                        "architecture-analysis",
                        "backend-development",
                        "code-review",
                    ],
                    "fallback": [],
                    "known_limitations": [],
                }
            },
            "assignment_plans": {
                role: {
                    "default_runtime": "codex",
                    "transport": "in-process",
                    "write_paths": ["**"],
                    "runtimes": {
                        "codex": {
                            "model": "test-model",
                            "effort": "low",
                            "profiles": ["local"],
                        }
                    },
                }
                for role in ("architect", "developer", "code-review")
            },
        },
    )
    for role_name in ("architect", "developer", "code-review"):
        _copy_role(repo, role_name)

    alpha = repo / ".harness/skills/alpha/SKILL.md"
    alpha.parent.mkdir(parents=True, exist_ok=True)
    alpha.write_text(_skill_text("alpha", "v1"), encoding="utf-8")

    _write_json(
        repo / ".harness/flows.json",
        {
            "version": 1,
            "default_flow": "implicit_block",
            "resources": {
                "alpha": {
                    "kind": "skill",
                    "source": {"type": "local", "path": ".harness/skills/alpha"},
                }
            },
            "profiles": {"dev": {"resources": ["alpha"]}},
            "flows": {
                "implicit_block": {
                    "start": "implement",
                    "stages": {
                        "implement": {
                            "kind": "role",
                            "role": "developer",
                            "profile": "dev",
                            "on": {"completed": "review"},
                        },
                        "review": {
                            "kind": "role",
                            "role": "code-review",
                            "on": {"completed": "end", "blocked": "halt"},
                        },
                    },
                }
            },
        },
    )
    return repo, wt


def _seed_state(repo: Path) -> Path:
    root = ledger_ops._state_root(argparse.Namespace(state_dir=None), repo)
    seed_file_ledger(root)
    return root


def _create_flow_batch(repo: Path, wt: Path, flow: str = "implicit_block") -> dict[str, object]:
    created = batch_workflow.create_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            ticket="#1169",
            branch="feature/issue-1169-demo",
            worktree=str(wt),
            writer_role=None,
            allowed_path=["**"],
            zone=None,
            integration_ref=None,
            goal="Flow gates and safe retries.",
            auto_retry_min_severity=None,
            definition_of_done=["Blocked stage waits for resolution and retries."],
            prohibited_change=["Do not bypass human approval."],
            required_gate=None,
            dependency=None,
            expected_file=["harness/orchestration/workflow/flow_execution.py"],
            expected_service=["orchestration"],
            expected_changed_lines=100,
            expected_context_tokens=1000,
            supersedes=None,
            approved_by=None,
            approved_at=None,
            carry_architect=None,
            architect_report_sha256=None,
            architect_confirmed_by=None,
            architect_confirmed_at=None,
            flow=flow,
        )
    )
    batch_workflow.approve_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=created["batch_id"],
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="approved",
        )
    )
    return created


def _dispatch_role(repo: Path, batch_id: str, role: str) -> dict[str, object]:
    proposal = dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime="codex",
            purpose="work",
            candidate_commit=None,
            delta_review_of=None,
            model="test-model",
            effort="low",
            propose=True,
            transition_digest=None,
            approved_by=None,
            approved_at=None,
            no_memory=True,
        )
    )
    created = dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime="codex",
            purpose="work",
            candidate_commit=None,
            delta_review_of=None,
            model="test-model",
            effort="low",
            propose=False,
            transition_digest=proposal["transition_digest"],
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            no_memory=True,
        )
    )
    return created


def _submit_blocked_report(
    repo: Path,
    root: Path,
    batch_id: str,
    wt: Path,
    dispatch_id: str,
    *,
    reason: str = "registry unreachable",
) -> None:
    batch_now = ledger_ops._load_batch(root, batch_id)
    batch_now["state"] = "active"
    batch_now["dispatches"][-1]["state"] = "dispatched"
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch_now))
    status_path = ledger_ops._records_root(root) / "dispatch-status" / f"{dispatch_id}.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    status["state"] = "working"
    status["model_self_report"] = {
        "reported_model": "test-model",
        "expected_model": "test-model",
        "match": True,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    status["worktree_attestation"] = {
        "reported_worktree": str(wt),
        "expected_worktree": str(wt),
        "match": True,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    ledger_ops._replace_record(LifecycleLedger(root), DispatchStatusRecord.from_dict(status))
    report_path = repo / ".harness/.sandboxes/scratch/inbox" / f"{dispatch_id}.json"
    _write_json(
        report_path,
        {
            "dispatch_id": dispatch_id,
            "ticket": "#1169",
            "role": "developer",
            "outcome": "blocked",
            "output": "stopped due to blocker",
            "commit_sha": _git(wt, "rev-parse", "HEAD"),
            "changed_files": [],
            "checks_run": [{"command": "true", "result": "not_run", "evidence": "blocked"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "present", "details": reason},
            "next_coordinator_action": "resolve blocker and retry",
            "report_language": "ru",
        },
    )
    reports.submit_report(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            file=str(report_path),
            compact=True,
        )
    )


def test_blocked_outcome_without_transition_preserves_reason_and_waits(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch = ledger_ops._load_batch(root, created["batch_id"])

    res = flow_execution.advance(
        batch,
        outcome="blocked",
        dispatch_id="dispatch-1",
        moment="2026-12-25T12:00:00+00:00",
        approver="alice",
        reason="external API returned 503",
        report_sha256="a" * 64,
        failure_domain="infrastructure",
    )
    assert res["status"] == "halted"
    assert res["current_stage"] == "implement"
    assert res["halt_reason"] == "blocked_awaiting_resolution"
    assert batch["state"] == "blocked"
    assert "next_action" not in batch

    details = batch["flow_state"]["halt_details"]
    assert details["stage_id"] == "implement"
    assert details["visit"] == 1
    assert details["role"] == "developer"
    assert details["outcome"] == "blocked"
    assert details["reason"] == "external API returned 503"
    assert details["dispatch_id"] == "dispatch-1"
    assert details["report_sha256"] == "a" * 64
    assert details["failure_domain"] == "infrastructure"
    assert details["recorded_at"] == "2026-12-25T12:00:00+00:00"

    stop = flow_execution.auto_stop_for_flow(batch)
    assert stop is not None and stop[:2] == ("no-automatic-route", "flow.blocked")
    assert stop[2]["reason"] == "external API returned 503"
    assert batch_state.stopped_route(batch) == "resume-stop"

    view = batch_state.lifecycle_view(batch)
    assert view["flow"]["blocked_reason"] == "external API returned 503"
    assert view["flow"]["stage_retries"] == {}

    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch))
    packet = decisions.decision_packet(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=created["batch_id"],
            dispatch=None,
            findings_file=None,
            commit_plan_file=None,
        )
    )
    assert packet["stage_id"] == "implement"
    assert packet["blocked_reason"] == "external API returned 503"
    assert packet["halt_reason"] == "blocked_awaiting_resolution"
    assert "batch resume-stop" in packet["next_command"]


def test_explicit_blocked_halt_and_other_unmapped_outcomes_keep_semantics(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch = ledger_ops._load_batch(root, created["batch_id"])

    # Unmapped 'failed' stays unmapped_outcome and cannot resume-stop.
    failed = copy.deepcopy(batch)
    res_fail = flow_execution.advance(
        failed,
        outcome="failed",
        dispatch_id="dispatch-1",
        moment="2026-12-25T12:00:00+00:00",
    )
    assert res_fail["halt_reason"] == "unmapped_outcome"
    assert batch_state.stopped_route(failed) != "resume-stop"
    with pytest.raises(CoordinatorError, match="halted flow batch"):
        flow_execution.check_resume_allowed(failed)

    # Explicit 'blocked': 'halt' on review stays terminal_halt and cannot resume-stop.
    halted = copy.deepcopy(batch)
    flow_execution.advance(
        halted, outcome="completed", dispatch_id="d1", moment="2026-12-25T12:00:00+00:00"
    )
    res_blk = flow_execution.advance(
        halted, outcome="blocked", dispatch_id="d2", moment="2026-12-25T12:01:00+00:00"
    )
    assert res_blk["halt_reason"] == "terminal_halt"
    assert batch_state.stopped_route(halted) != "resume-stop"
    with pytest.raises(CoordinatorError, match="halted flow batch"):
        flow_execution.check_resume_allowed(halted)


def test_resume_stop_retries_blocked_stage_with_monotonic_stage_retries(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch_id = str(created["batch_id"])

    # First visit omits 'attempt' in flow_stage.
    first_dispatch = _dispatch_role(repo, batch_id, "developer")
    assert "attempt" not in first_dispatch["brief"]["flow_stage"]
    first_stage_sha = first_dispatch["brief"]["transition"]["flow_stage_sha256"]

    # Block the first dispatch via decide_batch --decision block -> blocked_awaiting_resolution.
    _submit_blocked_report(repo, root, batch_id, wt, first_dispatch["dispatch_id"], reason="missing token")
    blocked_batch = decisions.decide_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            decision="block",
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="waiting for token",
            reason=None,
            reason_category=None,
            retry_role=None,
            narrowed=False,
            carry_incomplete=False,
            findings_file=None,
            commit_plan_file=None,
        )
    )
    assert blocked_batch["flow_state"]["halt_reason"] == "blocked_awaiting_resolution"
    assert blocked_batch["flow_state"]["halt_details"]["reason"] == "missing token"

    # Policy actor cannot resume-stop.
    with pytest.raises(CoordinatorError, match="human approval"):
        recovery.resume_stopped_batch(
            argparse.Namespace(
                repo=str(repo),
                state_dir=None,
                batch=batch_id,
                approved_by="policy:auto",
                approved_at=datetime.now(UTC).isoformat(),
                note="no",
            )
        )

    # Human resolves blocker with batch resume-stop -> same stage runs again with stage_retries=1.
    resumed = recovery.resume_stopped_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="token restored",
        )
    )
    assert resumed["state"] == "awaiting-approval"
    assert resumed["next_action"] == "developer"
    event = resumed["event"]
    assert event["evidence"]["flow_decision"]["decision"] == "resume-stop"
    assert event["evidence"]["flow_decision"]["outcome"] == "stage_retry"
    assert event["evidence"]["flow_decision"]["run_context"]["stage_retry"] == 1

    reloaded = ledger_ops._load_batch(root, batch_id)
    assert reloaded["flow_state"]["status"] == "running"
    assert reloaded["flow_state"]["current_stage"] == "implement"
    assert reloaded["flow_state"]["stage_retries"]["implement"] == 1
    assert reloaded["flow_state"]["halt_reason"] is None
    assert reloaded["flow_state"]["halt_details"] is None

    # Next dispatch carries attempt=2 and a distinct flow_stage_sha256.
    retry_dispatch = _dispatch_role(repo, batch_id, "developer")
    assert retry_dispatch["brief"]["flow_stage"]["attempt"] == 2
    assert retry_dispatch["brief"]["transition"]["flow_stage_sha256"] != first_stage_sha

    # Invalid attempt values are rejected by validate_flow_stage.
    bad = copy.deepcopy(retry_dispatch["brief"])
    bad["flow_stage"]["attempt"] = 1
    with pytest.raises(CoordinatorError, match="attempt"):
        flow_execution.validate_flow_stage(reloaded, bad)


def test_decide_batch_retry_on_blocked_report_retries_same_stage(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch_id = str(created["batch_id"])

    first_dispatch = _dispatch_role(repo, batch_id, "developer")
    _submit_blocked_report(repo, root, batch_id, wt, first_dispatch["dispatch_id"], reason="transient outage")

    decided = decisions.decide_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            decision="retry",
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="outage resolved, retry stage",
            reason=None,
            reason_category=None,
            retry_role=None,
            narrowed=False,
            carry_incomplete=False,
            findings_file=None,
            commit_plan_file=None,
        )
    )
    assert decided["flow_state"]["status"] == "running"
    assert decided["flow_state"]["current_stage"] == "implement"
    assert decided["flow_state"]["stage_retries"]["implement"] == 1
    assert decided["state"] == "awaiting-approval"
    assert decided["next_action"] == "developer"
    assert decided["flow_state"]["history"][-1]["outcome"] == "stage_retry"
    assert decided["coordinator_decisions"][-1]["run_context"]["stage_retry"] == 1
