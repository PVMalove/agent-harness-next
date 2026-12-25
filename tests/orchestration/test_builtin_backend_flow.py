"""Tests for built-in backend flow execution parity (#1171)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from types import SimpleNamespace

import pytest

from harness import builtin_flows
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.recovery_status import resume as resume_status
from harness.orchestration.workflow import (
    batch as batch_workflow,
    completion,
    decisions,
    dispatch as dispatch_workflow,
    dispatch_validation,
    flow_execution,
    history,
    reports,
    risk as risk_workflow,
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


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _setup_repo(
    tmp_path: Path,
    *,
    with_flows_file: bool = False,
    approval_policy: str = "manual_all",
) -> tuple[Path, Path]:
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
    _git(repo, "worktree", "add", "-b", "feature/issue-1171-demo", str(wt), "main")

    _write_json(
        repo / ".harness/project.json",
        {
            "base_branch": "main",
            "branch_pattern": "^feature/issue-[0-9]+-.+",
            "language": "ru",
        },
    )
    roles = ("architect", "developer", "code-review", "qa", "conflict-resolver")
    _write_json(
        repo / ".harness/orchestration.json",
        {
            "concurrency_budget": 2,
            "approval_policy": approval_policy,
            "worker_attestation_required": True,
            "retry_policy": {"max_developer_retries": 3},
            "verification_commands": ["true"],
            "provider_profiles": {
                "local": {
                    "capabilities": [
                        "architecture-analysis",
                        "backend-development",
                        "code-review",
                        "independent-verification",
                        "conflict-resolution",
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
                for role in roles
            },
        },
    )
    for role_name in roles:
        _copy_role(repo, role_name)
    if with_flows_file:
        _write_json(
            repo / ".harness/flows.json",
            {
                "version": 1,
                "default_flow": "custom",
                "flows": {
                    "custom": {
                        "start": "implement",
                        "stages": {
                            "implement": {
                                "kind": "role",
                                "role": "developer",
                                "on": {"completed": "end"},
                            }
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


def _create_batch(
    repo: Path,
    wt: Path,
    *,
    flow: str | None = None,
    ticket: str = "#1171",
    branch: str = "feature/issue-1171-demo",
) -> JsonObject:
    created = batch_workflow.create_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            ticket=ticket,
            branch=branch,
            worktree=str(wt),
            writer_role=None,
            allowed_path=["**"],
            zone=None,
            integration_ref=None,
            goal="Verify builtin-backend flow parity.",
            auto_retry_min_severity=None,
            definition_of_done=["Run backend stages with mandatory checks."],
            prohibited_change=["Do not bypass review, QA, or publish gates."],
            required_gate=None,
            dependency=None,
            expected_file=["service.py"],
            expected_service=["backend"],
            expected_changed_lines=40,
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
            approved_at=_now(),
            note="approved",
        )
    )
    return created


def _dispatch_role(
    repo: Path,
    batch_id: str,
    role: str,
    *,
    purpose: str = "work",
    candidate_commit: str | None = None,
) -> JsonObject:
    proposal = dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime="codex",
            purpose=purpose,
            candidate_commit=candidate_commit,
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
    return dispatch_workflow.create_dispatch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            role=role,
            runtime="codex",
            purpose=purpose,
            candidate_commit=candidate_commit,
            delta_review_of=None,
            model="test-model",
            effort="low",
            propose=False,
            transition_digest=proposal["transition_digest"],
            approved_by="alice",
            approved_at=_now(),
            no_memory=True,
        )
    )


def _mark_working(root: Path, batch_id: str, wt: Path, dispatch_id: str) -> None:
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
        "recorded_at": _now(),
    }
    status["worktree_attestation"] = {
        "reported_worktree": str(wt),
        "expected_worktree": str(wt),
        "match": True,
        "recorded_at": _now(),
    }
    ledger_ops._replace_record(LifecycleLedger(root), DispatchStatusRecord.from_dict(status))


def _submit_report(
    repo: Path,
    root: Path,
    batch_id: str,
    wt: Path,
    dispatch_id: str,
    payload: JsonObject,
) -> JsonObject:
    _mark_working(root, batch_id, wt, dispatch_id)
    report_path = repo / ".harness/.sandboxes/scratch/inbox" / f"{dispatch_id}.json"
    _write_json(report_path, payload)
    return reports.submit_report(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            file=str(report_path),
            compact=True,
        )
    )


def _brief_commands(root: Path, dispatch_id: str) -> list[str]:
    brief = ledger_ops._load_dispatch(root, dispatch_id)
    cmds = brief.get("verification_commands")
    return list(cmds) if isinstance(cmds, list) else []


def _base_report(
    dispatch_id: str,
    role: str,
    *,
    commit_sha: str,
    outcome: str = "completed",
    changed_files: list[str] | None = None,
    blockers: JsonObject | None = None,
    verification_commands: list[str] | None = None,
) -> JsonObject:
    commands = verification_commands if verification_commands is not None else []
    return {
        "dispatch_id": dispatch_id,
        "ticket": "#1171",
        "role": role,
        "outcome": outcome,
        "output": f"{role} report",
        "commit_sha": commit_sha,
        "changed_files": changed_files or [],
        "checks_run": [
            {
                "command": cmd,
                "result": "not_run" if outcome == "blocked" else "pass",
                "evidence": "ok",
            }
            for cmd in commands
        ],
        "risks": {"status": "none", "details": ""},
        "blockers": blockers or {"status": "none", "details": ""},
        "next_coordinator_action": "continue",
        "report_language": "ru",
    }


def _record_qa_report(
    repo: Path,
    root: Path,
    batch_id: str,
    wt: Path,
    dispatch_id: str,
    *,
    outcome: str = "completed",
    auto_accept_policy: str | None = None,
) -> JsonObject:
    _mark_working(root, batch_id, wt, dispatch_id)
    batch = ledger_ops._load_batch(root, batch_id)
    dispatch = ledger_ops._load_dispatch(root, dispatch_id)
    report = _base_report(
        dispatch_id,
        "qa",
        commit_sha="not applicable — read-only role",
        outcome=outcome,
        verification_commands=_brief_commands(root, dispatch_id),
    )
    reports._persist_report(
        LifecycleLedger(root),
        root,
        batch,
        dispatch,
        report,
        auto_accept_policy=auto_accept_policy,
        report_relay=None,
    )
    return report


def _clean_review(
    dispatch_id: str,
    *,
    candidate_commit: str,
    scope: list[str],
    definition_of_done: list[str],
    severity: str = "clean",
    findings: list[JsonObject] | None = None,
    verification_commands: list[str] | None = None,
) -> JsonObject:
    report = _base_report(
        dispatch_id,
        "code-review",
        commit_sha="not applicable — read-only role",
        verification_commands=verification_commands,
    )
    report["review"] = {
        "candidate_commit": candidate_commit,
        "scope": scope,
        "standards": {
            "severity": severity,
            "findings": findings or [],
            "blockers": {"status": "none", "details": ""},
            "risks": {"status": "none", "details": ""},
        },
        "spec": {
            "severity": "clean",
            "findings": [],
            "blockers": {"status": "none", "details": ""},
            "risks": {"status": "none", "details": ""},
            "criteria": [
                {"criterion": item, "status": "met", "evidence": "verified"}
                for item in definition_of_done
            ],
        },
    }
    return report


def _decide(repo: Path, batch_id: str, decision: str, *, note: str = "ok") -> JsonObject:
    return decisions.decide_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            decision=decision,
            approved_by="alice",
            approved_at=_now(),
            note=note,
            reason=None,
            reason_category=None,
            retry_role=None,
        )
    )


def _assess(repo: Path, batch_id: str, candidate: str, changed_files: list[str]) -> JsonObject:
    return risk_workflow.assess_risk(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            candidate_commit=candidate,
            base_commit=None,
            changed_file=changed_files,
            developer_trigger=[],
        )
    )


def _commit_file(wt: Path, name: str, content: str, message: str) -> str:
    (wt / name).write_text(content, encoding="utf-8")
    _git(wt, "add", name)
    _git(wt, "commit", "-m", message)
    return _git(wt, "rev-parse", "HEAD")


def test_builtin_backend_full_lifecycle_enforces_mandatory_gates(tmp_path: Path) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    created = _create_batch(repo, wt, flow="builtin-backend")
    batch_id = created["batch_id"]
    contract = created["flow_contract"]

    assert contract["flow_source"] == "builtin"
    assert contract["flow_name"] == "builtin-backend"
    assert contract["selected_by"] == "explicit"
    assert contract["profiles"] == {}
    assert contract["resources"] == {}
    expected_flow = builtin_flows.get_builtin_flow("builtin-backend", writer_role="developer", max_developer_retries=3)
    assert contract["flows_sha256"] == builtin_flows.canonical_builtin_flow_sha256(
        "builtin-backend", expected_flow
    )
    assert flow_execution.is_builtin_backend_flow(created)

    progress = flow_execution.flow_progress(created)
    assert [seg["role"] for seg in progress["segments"]] == [
        "architect",
        "developer",
        "code-review",
        "qa",
        "publish",
    ]

    # Developer cannot start before architect is accepted.
    with pytest.raises(CoordinatorError, match="does not match current flow stage"):
        _dispatch_role(repo, batch_id, "developer")

    # Stage 1: architect
    arch = _dispatch_role(repo, batch_id, "architect")
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        arch["dispatch_id"],
        _base_report(
            arch["dispatch_id"],
            "architect",
            commit_sha="not applicable — read-only role",
            verification_commands=_brief_commands(root, arch["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    # Stage 2: developer (visit 1) -> c1
    dev1 = _dispatch_role(repo, batch_id, "developer")
    c1 = _commit_file(wt, "service.py", "def run():\n    return 1\n", "feat: add service")
    dev1_report = _base_report(
        dev1["dispatch_id"],
        "developer",
        commit_sha=c1,
        changed_files=["service.py"],
        verification_commands=_brief_commands(root, dev1["dispatch_id"]),
    )
    dev1_report["commit_map"] = [{"commit_sha": c1, "plan_entry_id": "step-1"}]
    _submit_report(repo, root, batch_id, wt, dev1["dispatch_id"], dev1_report)
    _decide(repo, batch_id, "accept")

    # On builtin-backend, resume prompts risk assess before code-review when unassessed.
    batch_now = ledger_ops._load_batch(root, batch_id)
    hint = resume_status._next_transition(root, SimpleNamespace(batch=batch_now))  # type: ignore[arg-type]
    assert hint is not None and "risk assess" in hint["command"]

    # code-review without risk assessment is refused on builtin-backend.
    with pytest.raises(CoordinatorError, match="no coordinator risk assessment"):
        _dispatch_role(repo, batch_id, "code-review", candidate_commit=c1)

    # risk assess succeeds and does NOT overwrite batch["next_action"].
    assessed = _assess(repo, batch_id, c1, ["service.py"])
    batch_after_risk = ledger_ops._load_batch(root, batch_id)
    assert batch_after_risk["next_action"] == "code-review"
    assert assessed["next_action"] == "code-review"

    # Stage 3: code-review finds blocker -> accept is refused, retry returns to developer with retry_handoff.
    rev1 = _dispatch_role(repo, batch_id, "code-review", candidate_commit=c1)
    rev1_brief = ledger_ops._load_dispatch(root, rev1["dispatch_id"])
    finding = {
        "severity": "blocker",
        "file": "service.py",
        "line": 2,
        "summary": "Return value must be 2.",
        "evidence": "service.py:2 returns 1 instead of 2",
    }
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        rev1["dispatch_id"],
        _clean_review(
            rev1["dispatch_id"],
            candidate_commit=c1,
            scope=rev1_brief["review_scope"],
            definition_of_done=rev1_brief["definition_of_done"],
            severity="blocker",
            findings=[finding],
            verification_commands=_brief_commands(root, rev1["dispatch_id"]),
        ),
    )
    with pytest.raises(CoordinatorError, match="blocker"):
        _decide(repo, batch_id, "accept")
    _decide(repo, batch_id, "retry", note="fix finding F1")

    batch_retry = ledger_ops._load_batch(root, batch_id)
    assert batch_retry["flow_state"]["current_stage"] == "developer"
    assert batch_retry["flow_state"]["visits"]["developer"] == 2
    assert history._is_developer_retry(batch_retry)
    handoff = history._retry_handoff(root, batch_retry, None)
    assert handoff is not None
    assert handoff["retry_decision"]["findings"][0]["summary"] == "Return value must be 2."

    # Developer (visit 2) -> c2 supersedes c1.
    dev2 = _dispatch_role(repo, batch_id, "developer")
    c2 = _commit_file(wt, "service.py", "def run():\n    return 2\n", "fix: return 2")
    dev2_report = _base_report(
        dev2["dispatch_id"],
        "developer",
        commit_sha=c2,
        changed_files=["service.py"],
        verification_commands=_brief_commands(root, dev2["dispatch_id"]),
    )
    dev2_report["commit_map"] = [
        {"commit_sha": c1, "plan_entry_id": "step-1"},
        {"commit_sha": c2, "plan_entry_id": "step-1"},
    ]
    dev2_report["dod_coverage"] = [{"dod_item": 1, "commits": [c1, c2]}]
    dev2_report["divergence_justification"] = "Added fix commit c2 after code-review retry."
    _submit_report(repo, root, batch_id, wt, dev2["dispatch_id"], dev2_report)
    _decide(repo, batch_id, "accept")

    # c2 needs its own risk assess and accepted two-axis code-review.
    with pytest.raises(CoordinatorError, match="no coordinator risk assessment"):
        _dispatch_role(repo, batch_id, "code-review", candidate_commit=c2)
    _assess(repo, batch_id, c2, ["service.py"])

    rev2 = _dispatch_role(repo, batch_id, "code-review", candidate_commit=c2)
    rev2_brief = ledger_ops._load_dispatch(root, rev2["dispatch_id"])
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        rev2["dispatch_id"],
        _clean_review(
            rev2["dispatch_id"],
            candidate_commit=c2,
            scope=rev2_brief["review_scope"],
            definition_of_done=rev2_brief["definition_of_done"],
            verification_commands=_brief_commands(root, rev2["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    # Stage 4: QA requires accepted two-axis review for c2 (passes now).
    qa1 = _dispatch_role(repo, batch_id, "qa", candidate_commit=c2)
    _record_qa_report(repo, root, batch_id, wt, qa1["dispatch_id"])
    _decide(repo, batch_id, "accept")

    # Stage 5: publish requires --purpose publish and resume includes it.
    batch_pub = ledger_ops._load_batch(root, batch_id)
    assert batch_pub["flow_state"]["current_stage"] == "publish"
    hint_pub = resume_status._next_transition(root, SimpleNamespace(batch=batch_pub))  # type: ignore[arg-type]
    assert hint_pub is not None and "--purpose publish" in hint_pub["command"]
    with pytest.raises(CoordinatorError, match="purpose='publish'"):
        _dispatch_role(repo, batch_id, "developer", purpose="work")

    pub = _dispatch_role(repo, batch_id, "developer", purpose="publish", candidate_commit=c2)
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        pub["dispatch_id"],
        _base_report(
            pub["dispatch_id"],
            "developer",
            commit_sha=c2,
            changed_files=["service.py"],
            verification_commands=_brief_commands(root, pub["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    done = ledger_ops._load_batch(root, batch_id)
    assert done["state"] == "completed"
    assert done["flow_state"]["status"] == "completed"
    assert done["flow_state"]["completed_candidate_commit"] == c2


def test_builtin_backend_completion_never_auto_creates_publish_dispatch(tmp_path: Path) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False, approval_policy="manual_all")
    root = _seed_state(repo)
    created = _create_batch(repo, wt, flow="builtin-backend")
    batch_id = created["batch_id"]

    # Walk architect -> developer -> review -> qa via manual accepts.
    arch = _dispatch_role(repo, batch_id, "architect")
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        arch["dispatch_id"],
        _base_report(
            arch["dispatch_id"],
            "architect",
            commit_sha="not applicable — read-only role",
            verification_commands=_brief_commands(root, arch["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    dev = _dispatch_role(repo, batch_id, "developer")
    c1 = _commit_file(wt, "service.py", "x = 1\n", "feat: add x")
    dev_report = _base_report(
        dev["dispatch_id"],
        "developer",
        commit_sha=c1,
        changed_files=["service.py"],
        verification_commands=_brief_commands(root, dev["dispatch_id"]),
    )
    dev_report["commit_map"] = [{"commit_sha": c1, "plan_entry_id": "step-1"}]
    _submit_report(repo, root, batch_id, wt, dev["dispatch_id"], dev_report)
    _decide(repo, batch_id, "accept")
    _assess(repo, batch_id, c1, ["service.py"])

    rev = _dispatch_role(repo, batch_id, "code-review", candidate_commit=c1)
    rev_brief = ledger_ops._load_dispatch(root, rev["dispatch_id"])
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        rev["dispatch_id"],
        _clean_review(
            rev["dispatch_id"],
            candidate_commit=c1,
            scope=rev_brief["review_scope"],
            definition_of_done=rev_brief["definition_of_done"],
            verification_commands=_brief_commands(root, rev["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    qa = _dispatch_role(repo, batch_id, "qa", candidate_commit=c1)
    _record_qa_report(
        repo,
        root,
        batch_id,
        wt,
        qa["dispatch_id"],
        auto_accept_policy="auto",
    )

    # Record an accepted policy:auto QA decision so completion._run_policy_chain exercises next-dispatch.
    _decide(repo, batch_id, "accept")
    batch_now = ledger_ops._load_batch(root, batch_id)
    batch_now["dispatches"][-1]["decision"]["approved_by"] = "policy:auto"
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch_now))

    chain = completion._run_policy_chain(repo, None, qa["dispatch_id"])
    assert chain["failed_step"] is None
    assert chain["steps"]["next-dispatch"] == completion.ChainStepStatus.NOT_APPLICABLE
    assert chain["next_dispatch_id"] is None

    batch_now = ledger_ops._load_batch(root, batch_id)
    assert batch_now["flow_state"]["current_stage"] == "publish"
    assert not any(
        entry.get("role") == "developer" and entry.get("purpose") == "publish"
        for entry in batch_now["dispatches"]
    )


def test_builtin_backend_blocked_developer_halts_and_preserves_reason(tmp_path: Path) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    created = _create_batch(repo, wt, flow="builtin-backend")
    batch_id = created["batch_id"]

    arch = _dispatch_role(repo, batch_id, "architect")
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        arch["dispatch_id"],
        _base_report(
            arch["dispatch_id"],
            "architect",
            commit_sha="not applicable — read-only role",
            verification_commands=_brief_commands(root, arch["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    dev = _dispatch_role(repo, batch_id, "developer")
    head = _git(wt, "rev-parse", "HEAD")
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        dev["dispatch_id"],
        _base_report(
            dev["dispatch_id"],
            "developer",
            commit_sha=head,
            outcome="blocked",
            blockers={"status": "present", "details": "database fixture unavailable"},
            verification_commands=_brief_commands(root, dev["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "block", note="waiting for fixture")

    halted = ledger_ops._load_batch(root, batch_id)
    assert halted["state"] == "blocked"
    assert halted["flow_state"]["status"] == "halted"
    assert halted["flow_state"]["halt_reason"] == "blocked_awaiting_resolution"
    assert halted["flow_state"]["halt_details"]["reason"] == "database fixture unavailable"
