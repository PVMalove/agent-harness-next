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

from harness.orchestration.core.utils import CoordinatorError, JsonObject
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
                        "independent-verification",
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
                for role in ("architect", "developer", "code-review", "qa")
            },
        },
    )
    for role_name in ("architect", "developer", "code-review", "qa"):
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


def _create_flow_batch(repo: Path, wt: Path, flow: str = "implicit_block") -> JsonObject:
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


def _dispatch_role(repo: Path, batch_id: str, role: str) -> JsonObject:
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


@pytest.mark.parametrize(
    ("case_name", "dispatch_extra", "status_extra", "report_extra", "dirty"),
    [
        (
            "runtime-unavailable-none",
            {},
            {"runtime_failure": {"kind": "runtime-unavailable", "worker_started": None}},
            None,
            False,
        ),
        (
            "runtime-unavailable-started",
            {},
            {"runtime_failure": {"kind": "runtime-unavailable", "worker_started": True}},
            None,
            False,
        ),
        (
            "timeout",
            {},
            {"runtime_failure": {"kind": "timeout", "worker_started": True}},
            None,
            False,
        ),
        (
            "worker-exited-without-report",
            {},
            {"runtime_failure": {"kind": "worker-exited-without-report", "worker_started": True}},
            None,
            False,
        ),
        (
            "execution-lost",
            {},
            {"execution_state": "lost"},
            None,
            False,
        ),
        (
            "execution-running",
            {},
            {"execution_state": "running"},
            None,
            False,
        ),
        (
            "worker-unknown",
            {},
            {"worker_state": "unknown"},
            None,
            False,
        ),
        (
            "publish-dispatch",
            {"purpose": "publish"},
            {"runtime_failure": {"kind": "runtime-unavailable", "worker_started": True}},
            None,
            False,
        ),
        (
            "qa-checks-unknown",
            {"role": "code-review"},
            {},
            {
                "outcome": "blocked",
                "qa_stages": {
                    "failed_stage": "preparation",
                    "code_checks_started": "unknown",
                    "diagnosis": {"category": "infrastructure"},
                },
            },
            False,
        ),
        (
            "write-blocked-unproven",
            {"role": "developer"},
            {},
            {"outcome": "blocked", "blockers": {"status": "present", "details": "unknown"}},
            False,
        ),
        (
            "write-tooling-network-push",
            {"role": "developer"},
            {},
            {
                "outcome": "blocked",
                "tooling_blocker": {
                    "tool": "git",
                    "command": "git push origin main",
                    "message": "network denied",
                },
            },
            False,
        ),
        (
            "dirty-worktree",
            {"role": "developer"},
            {"runtime_failure": {"kind": "runtime-unavailable", "worker_started": False}},
            None,
            True,
        ),
    ],
)
def test_assess_retry_safety_denies_ambiguous_or_unsafe_cases(
    gate_repo: tuple[Path, Path],
    case_name: str,
    dispatch_extra: dict[str, object],
    status_extra: dict[str, object],
    report_extra: dict[str, object] | None,
    dirty: bool,
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch = ledger_ops._load_batch(root, created["batch_id"])
    head = _git(wt, "rev-parse", "HEAD")
    if dirty:
        (wt / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    dispatch = {
        "dispatch_id": "dispatch-1",
        "role": "developer",
        "purpose": "work",
        "snapshot_commit": head,
        "candidate_commit": head,
        **dispatch_extra,
    }
    status = {"dispatch_id": "dispatch-1", "state": "blocked", **status_extra}
    verdict = flow_execution.assess_retry_safety(
        repo, root, batch, dispatch, status=status, report=report_extra
    )
    assert not verdict.safe, case_name
    assert verdict.ambiguous_external_action, case_name


def test_assess_retry_safety_allows_confirmed_safe_cases(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    # Use a flow with changes_requested edge on review for case 2.
    flows_path = repo / ".harness/flows.json"
    cfg = json.loads(flows_path.read_text(encoding="utf-8"))
    cfg["flows"]["cyclic"] = {
        "start": "implement",
        "stages": {
            "implement": {
                "kind": "role",
                "role": "developer",
                "max_visits": 2,
                "on": {"completed": "review"},
            },
            "review": {
                "kind": "role",
                "role": "code-review",
                "max_visits": 2,
                "on": {"completed": "end", "changes_requested": "implement"},
            },
        },
    }
    _write_json(flows_path, cfg)
    created = _create_flow_batch(repo, wt, flow="cyclic")
    batch = ledger_ops._load_batch(root, created["batch_id"])
    head = _git(wt, "rev-parse", "HEAD")
    dispatch = {
        "dispatch_id": "dispatch-1",
        "role": "developer",
        "purpose": "work",
        "snapshot_commit": head,
        "candidate_commit": head,
    }

    # Case 1: proven worker_started=False on clean worktree at snapshot_commit.
    v1 = flow_execution.assess_retry_safety(
        repo,
        root,
        batch,
        dispatch,
        status={
            "dispatch_id": "dispatch-1",
            "state": "blocked",
            "runtime_failure": {"kind": "runtime-unavailable", "worker_started": False},
        },
    )
    assert v1.safe and not v1.ambiguous_external_action

    # Case 2: explicit changes_requested edge on completed report within visit budget.
    review_batch = copy.deepcopy(batch)
    flow_execution.advance(
        review_batch, outcome="completed", dispatch_id="d1", moment="2026-12-25T12:00:00+00:00"
    )
    review_dispatch = {**dispatch, "role": "code-review"}
    v2 = flow_execution.assess_retry_safety(
        repo,
        root,
        review_batch,
        review_dispatch,
        status={"dispatch_id": "dispatch-1", "state": "reported"},
        report={"outcome": "completed"},
    )
    assert v2.safe and not v2.ambiguous_external_action

    # Case 3: read-only role with confirmed infrastructure preparation failure.
    v3 = flow_execution.assess_retry_safety(
        repo,
        root,
        review_batch,
        review_dispatch,
        status={"dispatch_id": "dispatch-1", "state": "reported"},
        report={
            "outcome": "blocked",
            "qa_stages": {
                "failed_stage": "preparation",
                "code_checks_started": "not_started",
                "diagnosis": {"category": "infrastructure"},
            },
        },
    )
    assert v3.safe and not v3.ambiguous_external_action

    # Case 4: read-only role with recorded critical context_pressure.
    pressure_batch = copy.deepcopy(review_batch)
    pressure_batch["context_pressure"] = [
        {"dispatch_id": "dispatch-1", "level": "critical"}
    ]
    v4 = flow_execution.assess_retry_safety(
        repo,
        root,
        pressure_batch,
        review_dispatch,
        status={"dispatch_id": "dispatch-1", "state": "reported"},
        report={"outcome": "blocked"},
    )
    assert v4.safe and not v4.ambiguous_external_action

    # Case 5: write role with structured local non-network tooling_blocker on clean commit.
    v5 = flow_execution.assess_retry_safety(
        repo,
        root,
        batch,
        dispatch,
        status={"dispatch_id": "dispatch-1", "state": "reported"},
        report={
            "outcome": "blocked",
            "commit_sha": head,
            "tooling_blocker": {
                "tool": "pytest-hook",
                "command": "pytest tests/orchestration/test_flow_gates_retries.py",
                "message": "blocked by local guard",
            },
        },
    )
    assert v5.safe and not v5.ambiguous_external_action


def _qa_stage_batch(
    repo: Path, wt: Path, *, qa_edges: dict[str, str]
) -> tuple[Path, JsonObject, JsonObject]:
    """A batch at a `qa` stage with ``qa_edges``, and the dispatch that reports it."""
    root = _seed_state(repo)
    flows_path = repo / ".harness/flows.json"
    cfg = json.loads(flows_path.read_text(encoding="utf-8"))
    cfg["flows"]["with_qa"] = {
        "start": "implement",
        "stages": {
            "implement": {
                "kind": "role",
                "role": "developer",
                "max_visits": 2,
                "on": {"completed": "qa"},
            },
            "qa": {
                "kind": "role",
                "role": "qa",
                "max_visits": 2,
                "on": {"completed": "end", **qa_edges},
            },
        },
    }
    _write_json(flows_path, cfg)
    created = _create_flow_batch(repo, wt, flow="with_qa")
    batch = ledger_ops._load_batch(root, created["batch_id"])
    flow_execution.advance(
        batch, outcome="completed", dispatch_id="d1", moment="2026-12-25T12:00:00+00:00"
    )
    head = _git(wt, "rev-parse", "HEAD")
    dispatch: JsonObject = {
        "dispatch_id": "dispatch-1",
        "role": "qa",
        "purpose": "work",
        "snapshot_commit": head,
        "candidate_commit": head,
    }
    return root, batch, dispatch


RED_QA_REPORT: JsonObject = {
    "outcome": "failed",
    "checks_run": [{"command": "make test", "result": "fail", "evidence": "1 failed"}],
}


@pytest.mark.parametrize(
    ("qa_edges", "role", "outcome", "reason_category", "expected"),
    [
        ({"changes_requested": "implement"}, "qa", "failed", None, "changes_requested"),
        ({"changes_requested": "implement"}, "qa", "failed", "code", "changes_requested"),
        ({"changes_requested": "implement"}, "qa", "failed", "block-bypass", "stage_retry"),
        ({"changes_requested": "implement"}, "qa", "completed", "block-bypass", "stage_retry"),
        ({"changes_requested": "implement"}, "qa", "completed", None, "changes_requested"),
        ({"changes_requested": "implement"}, "qa", "blocked", None, "stage_retry"),
        ({"changes_requested": "implement"}, "developer", "failed", None, "stage_retry"),
        ({}, "qa", "failed", None, "stage_retry"),
        ({"failed": "implement"}, "qa", "failed", None, "stage_retry"),
    ],
)
def test_retry_follows_changes_requested_only_for_a_red_qa_with_that_edge(
    gate_repo: tuple[Path, Path],
    qa_edges: dict[str, str],
    role: str,
    outcome: str,
    reason_category: str | None,
    expected: str,
) -> None:
    _root, batch, dispatch = _qa_stage_batch(*gate_repo, qa_edges=qa_edges)

    assert (
        flow_execution.resolve_role_report_outcome(
            batch,
            {**dispatch, "role": role},
            {"outcome": outcome},
            "retry",
            reason_category=reason_category,
        )
        == expected
    )


def test_assess_retry_safety_allows_a_red_qa_with_a_changes_requested_edge(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, _wt = gate_repo
    root, batch, dispatch = _qa_stage_batch(*gate_repo, qa_edges={"changes_requested": "implement"})
    # Earlier infrastructure reruns of QA do not take the developer visit away.
    batch["flow_state"]["stage_retries"] = {"qa": 2}

    verdict = flow_execution.assess_retry_safety(
        repo, root, batch, dispatch, status={"state": "reported"}, report=RED_QA_REPORT
    )

    assert verdict.safe
    assert verdict.reason == "explicit-changes-requested"
    assert verdict.evidence["to_stage"] == "implement"


@pytest.mark.parametrize(
    ("qa_edges", "reason_category", "report", "reason"),
    [
        pytest.param(
            {}, None, RED_QA_REPORT, "unproven-retry-safety", id="no-changes-requested-edge"
        ),
        pytest.param(
            {"changes_requested": "implement"},
            "block-bypass",
            RED_QA_REPORT,
            "qa-block-bypass",
            id="report-is-no-evidence",
        ),
        pytest.param(
            {"changes_requested": "implement"},
            None,
            {
                "outcome": "failed",
                "checks_run": [{"command": "make test", "result": "not_run", "evidence": "-"}],
                "qa_stages": {
                    "failed_stage": "preparation",
                    "code_checks_started": "not_started",
                    "diagnosis": {"category": "project-defect"},
                },
            },
            "qa-without-failed-check",
            id="no-code-check-ran",
        ),
    ],
)
def test_assess_retry_safety_leaves_other_failed_qa_reports_to_a_human(
    gate_repo: tuple[Path, Path],
    qa_edges: dict[str, str],
    reason_category: str | None,
    report: JsonObject,
    reason: str,
) -> None:
    repo, _wt = gate_repo
    root, batch, dispatch = _qa_stage_batch(*gate_repo, qa_edges=qa_edges)

    verdict = flow_execution.assess_retry_safety(
        repo,
        root,
        batch,
        dispatch,
        status={"state": "reported"},
        report=report,
        reason_category=reason_category,
    )

    assert not verdict.safe
    assert verdict.reason == reason


def test_assess_retry_safety_keeps_the_rerun_limit_of_a_qa_stage_without_the_edge(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, _wt = gate_repo
    root, batch, dispatch = _qa_stage_batch(*gate_repo, qa_edges={})
    batch["flow_state"]["stage_retries"] = {"qa": 2}
    batch["context_pressure"] = [{"dispatch_id": "dispatch-1", "level": "critical"}]

    verdict = flow_execution.assess_retry_safety(
        repo, root, batch, dispatch, status={"state": "reported"}, report=RED_QA_REPORT
    )

    assert not verdict.safe
    assert verdict.reason == "max-infrastructure-retries"


def test_auto_policy_stops_with_flow_retry_unsafe_on_ambiguous_blocked_report(
    gate_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.core import config as core_config
    from harness.orchestration.workflow import auto_policy

    repo, wt = gate_repo
    orch_path = repo / ".harness/orchestration.json"
    orch = json.loads(orch_path.read_text(encoding="utf-8"))
    orch["approval_policy"] = "auto"
    orch["worker_attestation_required"] = True
    _write_json(orch_path, orch)
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch_id = str(created["batch_id"])
    first_dispatch = _dispatch_role(repo, batch_id, "developer")
    _submit_blocked_report(repo, root, batch_id, wt, first_dispatch["dispatch_id"], reason="side effect unclear")

    batch = ledger_ops._load_batch(root, batch_id)
    dispatch = ledger_ops._load_dispatch(root, first_dispatch["dispatch_id"])
    report = json.loads(
        (ledger_ops._records_root(root) / batch["dispatches"][-1]["report"]).read_text(
            encoding="utf-8"
        )
    )
    res = auto_policy.resolve(
        repo, root, core_config._config(repo), batch, dispatch, report, auto_policy.Inputs()
    )
    assert res.stop is not None
    assert res.stop.category == "no-automatic-route"
    assert res.stop.reason == "flow.retry-unsafe"


def test_batch_resume_refuses_policy_recovery_on_ambiguous_flow_failure(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch_id = str(created["batch_id"])
    first_dispatch = _dispatch_role(repo, batch_id, "developer")
    did = first_dispatch["dispatch_id"]

    batch = ledger_ops._load_batch(root, batch_id)
    batch["state"] = "blocked"
    batch["dispatches"][-1]["state"] = "blocked"
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch))

    status_path = ledger_ops._records_root(root) / "dispatch-status" / f"{did}.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    status["state"] = "blocked"
    status["runtime_failure"] = {"kind": "runtime-unavailable", "worker_started": None}
    ledger_ops._replace_record(LifecycleLedger(root), DispatchStatusRecord.from_dict(status))

    with pytest.raises(CoordinatorError, match="automatic operational recovery refused"):
        batch_workflow.resume_batch(
            argparse.Namespace(
                repo=str(repo),
                state_dir=None,
                batch=batch_id,
                reason="retry after outage",
                runtime_stopped=False,
                approved_by=None,
                approved_at=None,
            )
        )

    # Once worker_started is proven False on a clean worktree, recovery succeeds.
    status["runtime_failure"] = {"kind": "runtime-unavailable", "worker_started": False}
    ledger_ops._replace_record(LifecycleLedger(root), DispatchStatusRecord.from_dict(status))
    resumed = batch_workflow.resume_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            reason="runtime confirmed not started",
            runtime_stopped=False,
            approved_by=None,
            approved_at=None,
        )
    )
    assert resumed["state"] == "awaiting-approval"
    assert resumed["next_action"] == "developer"


def test_delivery_evidence_binding_invalidation_and_clean_worktree(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch_id = str(created["batch_id"])
    batch = ledger_ops._load_batch(root, batch_id)
    base = _git(wt, "rev-parse", "HEAD")

    # Initial flow_state carries delivery evidence fields.
    assert batch["flow_state"]["candidate_commit"] is None
    assert batch["flow_state"]["delivery_evidence"] == []
    assert batch["flow_state"]["superseded_delivery_evidence"] == []
    assert batch["flow_state"]["completed_candidate_commit"] is None

    # Commit c1 and bind candidate + record review evidence.
    (wt / "a.txt").write_text("c1\n", encoding="utf-8")
    _git(wt, "add", "a.txt")
    _git(wt, "commit", "-m", "feat: c1")
    c1 = _git(wt, "rev-parse", "HEAD")

    assert flow_execution.verify_clean_worktree(repo, wt, expected_commit=c1) == c1
    flow_execution.bind_candidate(batch, c1, superseded_at="2026-12-25T12:00:00+00:00")
    flow_execution.record_delivery_evidence(
        batch,
        stage_id="review",
        visit=1,
        kind="role",
        role_or_gate="code-review",
        candidate_commit=c1,
        dispatch_id="dispatch-review-1",
        report_sha256="b" * 64,
        outcome="accepted",
        approved_by="alice",
        approved_at="2026-12-25T12:01:00+00:00",
    )
    assert len(batch["flow_state"]["delivery_evidence"]) == 1

    # Dirty worktree blocks resolve_clean_candidate and require_clean_delivery_state.
    (wt / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(CoordinatorError, match="dirty"):
        flow_execution.resolve_clean_candidate(repo, root, batch)
    with pytest.raises(CoordinatorError, match="dirty"):
        flow_execution.require_clean_delivery_state(repo, batch)
    (wt / "dirty.txt").unlink()

    # Stale requested candidate is rejected.
    with pytest.raises(CoordinatorError, match="candidate_commit"):
        flow_execution.resolve_clean_candidate(repo, root, batch, requested_candidate=base)

    # New commit c2 causes HEAD drift refusal until bind_candidate supersedes old evidence.
    (wt / "b.txt").write_text("c2\n", encoding="utf-8")
    _git(wt, "add", "b.txt")
    _git(wt, "commit", "-m", "feat: c2")
    c2 = _git(wt, "rev-parse", "HEAD")
    with pytest.raises(CoordinatorError, match="does not match"):
        flow_execution.require_clean_delivery_state(repo, batch)

    superseded = flow_execution.bind_candidate(
        batch, c2, superseded_at="2026-12-25T12:02:00+00:00"
    )
    assert superseded == ["dispatch-review-1"]
    assert batch["flow_state"]["delivery_evidence"] == []
    assert len(batch["flow_state"]["superseded_delivery_evidence"]) == 1
    assert batch["flow_state"]["superseded_delivery_evidence"][0]["candidate_commit"] == c1
    assert batch["flow_state"]["candidate_commit"] == c2

    # Completing flow on clean c2 sets completed_candidate_commit.
    flow_execution.advance(
        batch, outcome="completed", dispatch_id="d-dev", moment="2026-12-25T12:03:00+00:00"
    )
    flow_execution.advance(
        batch,
        outcome="completed",
        dispatch_id="d-rev",
        moment="2026-12-25T12:04:00+00:00",
        repo=repo,
    )
    assert batch["flow_state"]["status"] == "completed"
    assert batch["flow_state"]["completed_candidate_commit"] == c2


def test_flow_gate_and_delivery_enforce_clean_candidate_and_rewind_supersedes(
    gate_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import delivery

    repo, wt = gate_repo
    flows_path = repo / ".harness/flows.json"
    cfg = json.loads(flows_path.read_text(encoding="utf-8"))
    cfg["flows"]["with_gate"] = {
        "start": "implement",
        "stages": {
            "implement": {
                "kind": "role",
                "role": "developer",
                "max_visits": 2,
                "on": {"completed": "approve"},
            },
            "approve": {
                "kind": "gate",
                "gate": "human-approval",
                "on": {"approved": "end", "rejected": "halt"},
            },
        },
    }
    _write_json(flows_path, cfg)

    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt, flow="with_gate")
    batch_id = str(created["batch_id"])
    head = _git(wt, "rev-parse", "HEAD")

    # delivery._select_checkout rejects dirty worktree for qa flow dispatch too.
    (wt / "temp.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(CoordinatorError, match="dirty"):
        delivery._select_checkout(
            argparse.Namespace(worktree=None, checkout=None),
            repo,
            {
                "role": "qa",
                "branch": "feature/issue-1169-demo",
                "worktree": str(wt),
                "snapshot_commit": head,
                "candidate_commit": head,
                "flow_stage": {
                    "flow_name": "with_gate",
                    "stage_id": "review",
                    "visit": 1,
                    "role": "qa",
                    "profile": None,
                    "snapshot": None,
                    "links": {},
                },
            },
        )
    (wt / "temp.txt").unlink()

    # Bind candidate, advance to gate, verify dirty worktree refuses batch gate approve.
    batch = ledger_ops._load_batch(root, batch_id)
    flow_execution.bind_candidate(batch, head, superseded_at="2026-12-25T12:00:00+00:00")
    flow_execution.record_delivery_evidence(
        batch,
        stage_id="implement",
        visit=1,
        kind="role",
        role_or_gate="developer",
        candidate_commit=head,
        dispatch_id="dispatch-dev-1",
        report_sha256="c" * 64,
        outcome="accepted",
        approved_by="alice",
        approved_at="2026-12-25T12:00:30+00:00",
    )
    flow_execution.advance(
        batch, outcome="completed", dispatch_id="dispatch-dev-1", moment="2026-12-25T12:01:00+00:00"
    )
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch))

    (wt / "dirty_gate.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(CoordinatorError, match="dirty"):
        flow_execution.decide_flow_gate(
            argparse.Namespace(
                repo=str(repo),
                state_dir=None,
                batch=batch_id,
                outcome="approved",
                approved_by="alice",
                approved_at=datetime.now(UTC).isoformat(),
                note="approve",
            )
        )
    (wt / "dirty_gate.txt").unlink()

    # Rewind supersedes delivery evidence and fills recovery_events[].evidence.superseded_dispatches.
    rewound = recovery.rewind_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            to="implement",
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="rework candidate",
        )
    )
    assert rewound["event"]["evidence"]["superseded_dispatches"] == ["dispatch-dev-1"]
    reloaded = ledger_ops._load_batch(root, batch_id)
    assert reloaded["flow_state"]["delivery_evidence"] == []
    assert len(reloaded["flow_state"]["superseded_delivery_evidence"]) == 1


def test_validate_flow_state_rejects_mixed_candidate_evidence(
    gate_repo: tuple[Path, Path],
) -> None:
    repo, wt = gate_repo
    root = _seed_state(repo)
    created = _create_flow_batch(repo, wt)
    batch = ledger_ops._load_batch(root, created["batch_id"])
    batch["flow_state"]["candidate_commit"] = "a" * 40
    batch["flow_state"]["delivery_evidence"] = [
        {"stage_id": "review", "candidate_commit": "b" * 40, "dispatch_id": "d1"}
    ]
    with pytest.raises(CoordinatorError, match="candidate_commit"):
        flow_execution._validate_flow_state(batch["flow_state"], batch["flow_contract"])
