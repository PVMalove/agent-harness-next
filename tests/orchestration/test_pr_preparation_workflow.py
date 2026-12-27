"""End-to-end tests for revision-bound PR confirmation and batch pr-handoff (#1175)."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harness.orchestration.core.utils import CoordinatorError, _canonical
from harness.orchestration.ledger.ledger_ops import _records_root, _replace_record
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger
from harness.orchestration.recovery_status import resume as resume_status
from harness.orchestration.workflow import flow_execution, pr_preparation
from tests.orchestration.legacy_state import seed_file_ledger
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
_NOW = datetime.now(UTC)
APPROVAL_TS = (_NOW - timedelta(minutes=10)).isoformat()
NEW_APPROVAL_TS = (_NOW - timedelta(minutes=5)).isoformat()
PR_DISPATCH_1 = "dispatch-11750000-0000-0000-0000-000000000001"
PR_DISPATCH_2 = "dispatch-11750000-0000-0000-0000-000000000002"
BATCH_ID = "batch-11750000-0000-0000-0000-000000000001"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo_with_worktree(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    harness_dir = repo / ".harness"
    harness_dir.mkdir(parents=True)
    (harness_dir / "project.json").write_text(
        json.dumps(
            {
                "base_branch": "master",
                "branch_pattern": r"^feature/issue-[0-9]+-.+",
                "language": "ru",
                "tracker": {
                    "type": "github",
                    "host": "github.com",
                    "project": "org/repo",
                },
            }
        ),
        encoding="utf-8",
    )
    (harness_dir / "orchestration.json").write_text(
        json.dumps({"approval_ttl_seconds": 14400}),
        encoding="utf-8",
    )
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-b", "feature/issue-1175-pr-prep", str(wt), "HEAD")
    (wt / "feature.txt").write_text("v1\n", encoding="utf-8")
    _git(wt, "add", "feature.txt")
    _git(wt, "commit", "-m", "feat: v1")
    head = _git(wt, "rev-parse", "HEAD")
    return repo, wt, head


def _flow_contract(head: str) -> dict[str, object]:
    contract: dict[str, object] = {
        "schema_version": flow_execution.FLOW_CONTRACT_SCHEMA_VERSION,
        "flow_name": "pr-flow",
        "selected_by": "explicit",
        "flows_sha256": "0" * 64,
        "start": "dev",
        "stages": {
            "dev": {
                "kind": "role",
                "role": "developer",
                "on": {"completed": "pr_prep"},
            },
            "pr_prep": {
                "kind": "role",
                "role": "pr-preparation",
                "on": {"completed": "pr_confirm"},
            },
            "pr_confirm": {
                "kind": "gate",
                "gate": "human-approval",
                "on": {"approved": "end", "rejected": "halt"},
            },
        },
        "roles": {
            "developer": {
                "manifest": {"name": "developer", "mode": "write"},
                "manifest_sha256": "1" * 64,
                "source": "builtin",
            },
            "pr-preparation": {
                "manifest": {"name": "pr-preparation", "mode": "read-only"},
                "manifest_sha256": "2" * 64,
                "source": "builtin",
            },
        },
        "profiles": {},
        "resources": {},
        "orchestration_snapshot": {
            "config": {"approval_ttl_seconds": 14400, "approval_policy": "auto"},
            "project": {
                "base_branch": "master",
                "branch_pattern": r"^feature/issue-[0-9]+-.+",
                "tracker": {"type": "github", "host": "github.com", "project": "org/repo"},
            },
            "source_sha256": "3" * 64,
        },
    }
    contract["contract_sha256"] = flow_execution.contract_sha256(contract)
    return contract


def _write_pr_report(
    root: Path,
    dispatch_id: str,
    head: str,
    *,
    title: str = "feat: pr preparation role",
    description: str = "Implements PR preparation.\n\nRelated to #1175",
    target_branch: str = "integration/orchestration",
) -> tuple[dict[str, object], str, str]:
    payload: dict[str, object] = {
        "title": title,
        "description": description,
        "branch": "feature/issue-1175-pr-prep",
        "target_branch": target_branch,
        "candidate_commit": head,
        "ticket": "#1175",
    }
    report: dict[str, object] = {
        "dispatch_id": dispatch_id,
        "ticket": "#1175",
        "role": "pr-preparation",
        "outcome": "completed",
        "output": "Подготовлены данные PR.",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": [],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "next_coordinator_action": "Дождаться подтверждения разработчика.",
        "report_language": "ru",
        "pr_preparation": payload,
    }
    reports_dir = _records_root(root) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / f"{dispatch_id}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_sha = hashlib.sha256(_canonical(report).encode("utf-8")).hexdigest()
    payload_sha = pr_preparation.pr_payload_sha256(payload)
    return payload, report_sha, payload_sha


def _seed_batch(
    repo: Path,
    wt: Path,
    head: str,
    *,
    current_stage: str = "pr_confirm",
    with_pr_evidence: bool = True,
    target_branch: str = "integration/orchestration",
    title: str = "feat: pr preparation role",
    description: str = "Implements PR preparation.\n\nRelated to #1175",
    dispatch_id: str = PR_DISPATCH_1,
) -> tuple[Path, dict[str, object], str, str]:
    root = repo / ".harness/orchestration/state"
    root.mkdir(parents=True, exist_ok=True)
    seed_file_ledger(root)
    contract = _flow_contract(head)
    payload, report_sha, payload_sha = _write_pr_report(
        root,
        dispatch_id,
        head,
        title=title,
        description=description,
        target_branch=target_branch,
    )
    delivery_evidence: list[dict[str, object]] = []
    if with_pr_evidence:
        delivery_evidence.append(
            {
                "stage_id": "pr_prep",
                "visit": 1,
                "kind": "pr-preparation",
                "role_or_gate": "pr-preparation",
                "candidate_commit": head,
                "dispatch_id": dispatch_id,
                "report_sha256": report_sha,
                "outcome": "accepted",
                "approved_by": "policy:auto",
                "approved_at": APPROVAL_TS,
                "pr_payload_sha256": payload_sha,
                "branch": "feature/issue-1175-pr-prep",
                "target_branch": target_branch,
                "title": title,
                "ticket": "#1175",
            }
        )
    batch: dict[str, object] = {
        "batch_id": BATCH_ID,
        "created_at": APPROVAL_TS,
        "ticket": "#1175",
        "branch": "feature/issue-1175-pr-prep",
        "integration_ref": target_branch,
        "worktree": str(wt),
        "base_commit": head,
        "branch_start_commit": head,
        "state": "awaiting-approval",
        "next_action": "flow-gate" if current_stage == "pr_confirm" else current_stage,
        "dispatches": [],
        "coordinator_decisions": [],
        "risk_assessments": [],
        "flow_contract": contract,
        "flow_state": {
            "schema_version": flow_execution.FLOW_STATE_SCHEMA_VERSION,
            "status": "running",
            "current_stage": current_stage,
            "visits": {"dev": 1, "pr_prep": 1, "pr_confirm": 1},
            "stage_retries": {},
            "total_transitions": 2,
            "halt_reason": None,
            "halt_details": None,
            "candidate_commit": head,
            "delivery_evidence": delivery_evidence,
            "superseded_delivery_evidence": [],
            "completed_candidate_commit": None,
            "history": [],
        },
    }
    plan = {
        "batch_id": BATCH_ID,
        "created_at": APPROVAL_TS,
        "base_commit": head,
        "integration_ref": target_branch,
        "branch_start_commit": head,
        "ticket": "#1175",
        "branch": "feature/issue-1175-pr-prep",
        "worktree": str(wt),
        "flow_contract": contract,
    }
    plans_dir = _records_root(root) / "plans"
    batches_dir = _records_root(root) / "batches"
    plans_dir.mkdir(parents=True, exist_ok=True)
    batches_dir.mkdir(parents=True, exist_ok=True)
    (plans_dir / f"{BATCH_ID}.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    (batches_dir / f"{BATCH_ID}.json").write_text(json.dumps(batch, indent=2) + "\n", encoding="utf-8")
    return root, batch, report_sha, payload_sha


def _gate_args(
    repo: Path,
    root: Path,
    *,
    outcome: str = "approved",
    approved_by: str = "alice",
    approved_at: str = APPROVAL_TS,
    candidate_commit: str | None = None,
    note: str = "looks good",
) -> argparse.Namespace:
    return argparse.Namespace(
        repo=str(repo),
        state_dir=str(root),
        batch=BATCH_ID,
        outcome=outcome,
        approved_by=approved_by,
        approved_at=approved_at,
        candidate_commit=candidate_commit,
        note=note,
    )


def _handoff_args(
    repo: Path,
    root: Path,
    *,
    candidate_commit: str | None = None,
    stage_body_file: bool = False,
) -> argparse.Namespace:
    return argparse.Namespace(
        repo=str(repo),
        state_dir=str(root),
        batch=BATCH_ID,
        candidate_commit=candidate_commit,
        stage_body_file=stage_body_file,
    )


def test_pr_confirmation_stops_auto_and_requires_human_revision_bound_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, wt, head = _init_repo_with_worktree(tmp_path)
    root, batch, _, payload_sha = _seed_batch(repo, wt, head)
    monkeypatch.setattr(
        "harness.orchestration.workflow.history._validate_batch_integrity",
        lambda _root, _batch: None,
    )

    # approval_policy: auto must stop at flow.human-approval
    stop = flow_execution.auto_stop_for_flow(batch)
    assert stop is not None
    assert stop[0] == "no-automatic-route"
    assert stop[1] == "flow.human-approval"

    # Decision packet exposes verified PR fields and --candidate-commit command
    packet = flow_execution.gate_decision_packet(batch, root=root)
    assert packet is not None
    assert packet["pr_confirmation_required"] is True
    assert packet["auto_merge"] is False
    assert packet["pr_payload_sha256"] == payload_sha
    assert "Related to #1175" in packet["pr_preparation"]["description"]
    assert f"--candidate-commit {head}" in packet["next_command"]

    # Resume hint includes --candidate-commit
    hint = resume_status._next_transition(root, SimpleNamespace(batch=batch))  # type: ignore[arg-type]
    assert hint is not None
    assert f"--candidate-commit {head}" in str(hint["command"])

    # Handoff fails before confirmation
    with pytest.raises(CoordinatorError, match="confirmation"):
        pr_preparation.pr_handoff(_handoff_args(repo, root))

    # policy:* actor rejected
    with pytest.raises(CoordinatorError, match="policy"):
        flow_execution.decide_flow_gate(
            _gate_args(repo, root, approved_by="policy:auto", candidate_commit=head)
        )

    # Missing --candidate-commit rejected
    with pytest.raises(CoordinatorError, match="candidate-commit|candidate_commit"):
        flow_execution.decide_flow_gate(_gate_args(repo, root, candidate_commit=None))

    # Stale --candidate-commit rejected
    with pytest.raises(CoordinatorError, match="candidate-commit|candidate_commit"):
        flow_execution.decide_flow_gate(_gate_args(repo, root, candidate_commit="b" * 40))

    # Approved with exact HEAD records pr-confirmation and enables batch pr-handoff
    updated = flow_execution.decide_flow_gate(
        _gate_args(repo, root, candidate_commit=head)
    )
    confirmations = [
        e for e in updated["flow_state"]["delivery_evidence"] if e.get("kind") == "pr-confirmation"
    ]
    assert len(confirmations) == 1
    assert confirmations[0]["approved_by"] == "alice"
    assert confirmations[0]["pr_payload_sha256"] == payload_sha
    assert confirmations[0]["candidate_commit"] == head

    handoff = pr_preparation.pr_handoff(
        _handoff_args(repo, root, candidate_commit=head, stage_body_file=True)
    )
    assert handoff["ready_to_open_pr"] is True
    assert handoff["auto_merge"] is False
    assert handoff["candidate_commit"] == head
    assert handoff["pr_payload_sha256"] == payload_sha
    assert "--auto" not in handoff["pr_create_command"]
    assert handoff["body_file_staged"] is True
    body_path = wt / handoff["body_file"]
    assert body_path.is_file()
    assert "Related to #1175" in body_path.read_text(encoding="utf-8")


def test_pr_confirmation_rejected_blocks_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, wt, head = _init_repo_with_worktree(tmp_path)
    root, _, _, _ = _seed_batch(repo, wt, head)
    monkeypatch.setattr(
        "harness.orchestration.workflow.history._validate_batch_integrity",
        lambda _root, _batch: None,
    )

    rejected = flow_execution.decide_flow_gate(
        _gate_args(repo, root, outcome="rejected", candidate_commit=head)
    )
    assert not any(
        e.get("kind") == "pr-confirmation"
        for e in rejected["flow_state"]["delivery_evidence"]
    )
    with pytest.raises(CoordinatorError, match="confirmation"):
        pr_preparation.pr_handoff(_handoff_args(repo, root))


def test_revision_drift_and_dirty_worktree_invalidate_pr_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, wt, head = _init_repo_with_worktree(tmp_path)
    root, _, _, _ = _seed_batch(repo, wt, head)
    monkeypatch.setattr(
        "harness.orchestration.workflow.history._validate_batch_integrity",
        lambda _root, _batch: None,
    )
    flow_execution.decide_flow_gate(_gate_args(repo, root, candidate_commit=head))

    # Dirty worktree blocks handoff
    (wt / "feature.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(CoordinatorError, match="dirty"):
        pr_preparation.pr_handoff(_handoff_args(repo, root))

    # Manual commit shifts HEAD and blocks handoff
    _git(wt, "add", "feature.txt")
    _git(wt, "commit", "-m", "feat: v2")
    new_head = _git(wt, "rev-parse", "HEAD")
    with pytest.raises(CoordinatorError, match="HEAD|candidate_commit"):
        pr_preparation.pr_handoff(_handoff_args(repo, root))

    # bind_candidate supersedes both pr-preparation and pr-confirmation
    batch_now = json.loads(
        (_records_root(root) / "batches" / f"{BATCH_ID}.json").read_text(encoding="utf-8")
    )
    flow_execution.bind_candidate(batch_now, new_head, superseded_at=NEW_APPROVAL_TS)
    assert batch_now["flow_state"]["delivery_evidence"] == []
    superseded_kinds = {
        e.get("kind") for e in batch_now["flow_state"]["superseded_delivery_evidence"]
    }
    assert {"pr-preparation", "pr-confirmation"} <= superseded_kinds


def test_updated_pr_preparation_on_same_sha_requires_new_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, wt, head = _init_repo_with_worktree(tmp_path)
    root, batch, _, _ = _seed_batch(repo, wt, head)
    monkeypatch.setattr(
        "harness.orchestration.workflow.history._validate_batch_integrity",
        lambda _root, _batch: None,
    )
    # Confirm first pr-preparation
    updated = flow_execution.decide_flow_gate(_gate_args(repo, root, candidate_commit=head))
    assert pr_preparation.pr_handoff(_handoff_args(repo, root))["ready_to_open_pr"] is True

    # Record a newer pr-preparation report on the exact same SHA with different description
    _, report_sha_2, payload_sha_2 = _write_pr_report(
        root,
        PR_DISPATCH_2,
        head,
        title="feat: updated pr title",
        description="Updated body.\n\nRelated to #1175",
    )
    updated["flow_state"]["delivery_evidence"].append(
        {
            "stage_id": "pr_prep",
            "visit": 2,
            "kind": "pr-preparation",
            "role_or_gate": "pr-preparation",
            "candidate_commit": head,
            "dispatch_id": PR_DISPATCH_2,
            "report_sha256": report_sha_2,
            "outcome": "accepted",
            "approved_by": "policy:auto",
            "approved_at": NEW_APPROVAL_TS,
            "pr_payload_sha256": payload_sha_2,
            "branch": "feature/issue-1175-pr-prep",
            "target_branch": "integration/orchestration",
            "title": "feat: updated pr title",
            "ticket": "#1175",
        }
    )
    ledger = LifecycleLedger(root)
    _replace_record(ledger, BatchRecord.from_dict(updated))

    with pytest.raises(CoordinatorError, match="confirmation"):
        pr_preparation.pr_handoff(_handoff_args(repo, root))


def test_is_pr_confirmation_gate_requires_reachability_without_write_stage(
    tmp_path: Path,
) -> None:
    repo, wt, head = _init_repo_with_worktree(tmp_path)
    _, batch, _, _ = _seed_batch(repo, wt, head, with_pr_evidence=True)
    contract = batch["flow_contract"]
    assert isinstance(contract, dict)
    stages = contract["stages"]
    assert isinstance(stages, dict)
    roles = contract["roles"]
    assert isinstance(roles, dict)

    # Add an earlier human-approval gate (before pr_prep), a read-only stage after pr_prep,
    # and a later human-approval gate separated from pr_prep by a write stage.
    stages["design_gate"] = {
        "kind": "gate",
        "gate": "human-approval",
        "on": {"approved": "pr_prep", "rejected": "halt"},
    }
    stages["pr_prep"]["on"] = {"completed": "style_review"}
    stages["style_review"] = {
        "kind": "role",
        "role": "review-standards",
        "on": {"completed": "pr_confirm"},
    }
    stages["pr_confirm"]["on"] = {"approved": "followup_dev", "rejected": "halt"}
    stages["followup_dev"] = {
        "kind": "role",
        "role": "developer",
        "on": {"completed": "deploy_gate"},
    }
    stages["deploy_gate"] = {
        "kind": "gate",
        "gate": "human-approval",
        "on": {"approved": "end", "rejected": "halt"},
    }
    # Deliberately omit manifest mode for review-standards to verify shared fallback.
    roles["review-standards"] = {
        "manifest": {"name": "review-standards"},
        "manifest_sha256": "4" * 64,
        "source": "builtin",
    }

    # Unreachable earlier gate must NOT be treated as PR confirmation even when
    # delivery_evidence already contains an accepted pr-preparation entry.
    assert pr_preparation.is_pr_confirmation_gate(batch, "design_gate") is False
    # Reachable via read-only review-standards stage (without manifest mode) IS PR confirmation.
    assert pr_preparation.is_pr_confirmation_gate(batch, "pr_confirm") is True
    # Gate separated by a write stage (followup_dev) must NOT be PR confirmation.
    assert pr_preparation.is_pr_confirmation_gate(batch, "deploy_gate") is False
    assert pr_preparation._is_write_role_stage(batch, stages["style_review"]) is False
    assert pr_preparation._is_write_role_stage(batch, stages["followup_dev"]) is True
