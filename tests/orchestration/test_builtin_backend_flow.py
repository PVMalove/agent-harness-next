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
    auto_policy,
    batch as batch_workflow,
    bugfix,
    completion,
    decisions,
    dispatch as dispatch_workflow,
    flow_execution,
    history,
    integration,
    recovery,
    reports,
    resolver,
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
    max_developer_retries: int = 3,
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
            "retry_policy": {"max_developer_retries": max_developer_retries},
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
                "result": {"blocked": "not_run", "failed": "fail"}.get(outcome, "pass"),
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
    qa_fields: JsonObject | None = None,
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
    report.update(qa_fields or {})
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


def _decide(
    repo: Path,
    batch_id: str,
    decision: str,
    *,
    note: str = "ok",
    reason_category: str | None = None,
) -> JsonObject:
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
            reason_category=reason_category,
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


@pytest.mark.parametrize("mode", [None, "off"])
def test_builtin_backend_without_a_mutation_policy_keeps_its_released_graph(
    tmp_path: Path, mode: str | None
) -> None:
    repo, wt = _setup_repo(tmp_path)
    if mode is not None:
        project = json.loads((repo / ".harness/project.json").read_text(encoding="utf-8"))
        project["quality_metrics"] = {"mutation": {"mode": mode}}
        _write_json(repo / ".harness/project.json", project)
    _seed_state(repo)

    contract = _create_batch(repo, wt, flow="builtin-backend")["flow_contract"]

    assert list(contract["stages"]) == ["architect", "developer", "code-review", "qa", "publish"]
    assert contract["stages"]["qa"]["on"]["completed"] == "publish"
    # The digest of the graph as 2.5.0 released it.
    assert contract["flows_sha256"] == (
        "6f6a51f342f4a88dd1fe4fb703a5bcb6b312eadd8f2067dddb3414ddcee6304a"
    )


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


def _write_default_flows_file(
    repo: Path, *, default_flow: str = "custom", version: int = 1
) -> None:
    _write_json(
        repo / ".harness/flows.json",
        {
            "version": version,
            "default_flow": default_flow,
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


def test_builtin_default_flow_runs_the_builtin_graph_with_its_checks(tmp_path: Path) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    _write_default_flows_file(repo, default_flow="builtin-backend")
    created = _create_batch(repo, wt, flow=None)
    batch_id = created["batch_id"]
    contract = created["flow_contract"]

    expected_flow = builtin_flows.get_builtin_flow(
        "builtin-backend", writer_role="developer", max_developer_retries=3
    )
    assert (contract["flow_source"], contract["flow_name"], contract["selected_by"]) == (
        "builtin",
        "builtin-backend",
        "default",
    )
    assert contract["stages"] == expected_flow["stages"]
    assert contract["flows_sha256"] == builtin_flows.canonical_builtin_flow_sha256(
        "builtin-backend", expected_flow
    )
    assert (contract["profiles"], contract["resources"]) == ({}, {})
    assert flow_execution.is_builtin_backend_flow(created)

    # Editing the file after start changes neither the graph nor the selection.
    _write_default_flows_file(repo, default_flow="custom")
    assert ledger_ops._load_batch(root, batch_id)["flow_contract"] == contract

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
    c1 = _commit_file(wt, "service.py", "def run():\n    return 1\n", "feat: add service")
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

    # The checks bound to the built-in flow apply: no code-review before the risk assessment.
    with pytest.raises(CoordinatorError, match="no coordinator risk assessment"):
        _dispatch_role(repo, batch_id, "code-review", candidate_commit=c1)


@pytest.mark.parametrize("mode", ["off", "blocking"])
def test_default_and_explicit_builtin_backend_pin_the_same_graph(
    tmp_path: Path, mode: str
) -> None:
    contracts = []
    for name, flow in (("default", None), ("explicit", "builtin-backend")):
        base = tmp_path / name
        base.mkdir()
        repo, wt = _setup_repo(base, with_flows_file=False)
        _copy_role(repo, "mutation-qa")
        project = json.loads((repo / ".harness/project.json").read_text(encoding="utf-8"))
        project["quality_metrics"] = {"mutation": {"mode": mode}}
        _write_json(repo / ".harness/project.json", project)
        _seed_state(repo)
        _write_default_flows_file(repo, default_flow="builtin-backend")
        contracts.append(_create_batch(repo, wt, flow=flow)["flow_contract"])
    default, explicit = contracts
    assert (default["selected_by"], explicit["selected_by"]) == ("default", "explicit")
    # orchestration_snapshot digests the per-repo configuration, so only the graph is compared.
    for field in ("flow_name", "flow_source", "flows_sha256", "start", "stages", "roles"):
        assert default[field] == explicit[field], field
    assert ("mutation-qa" in default["stages"]) is (mode == "blocking")


def test_builtin_default_flow_does_not_bypass_the_file_validation(tmp_path: Path) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    _write_default_flows_file(repo, default_flow="builtin-backend", version=2)
    with pytest.raises(CoordinatorError, match="invalid .harness/flows.json"):
        _create_batch(repo, wt, flow=None)
    assert not list((ledger_ops._records_root(root) / "batches").glob("*.json"))


@pytest.mark.parametrize("default_flow", ["custom", "builtin-backend"])
def test_legacy_batch_not_migrated_and_supersedes_rejects_builtin_backend(
    tmp_path: Path, default_flow: str
) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    legacy = _create_batch(repo, wt, flow=None)
    legacy_id = legacy["batch_id"]
    assert not flow_execution.has_flow(legacy)

    # Adding .harness/flows.json after start does not migrate the legacy batch.
    _write_default_flows_file(repo, default_flow=default_flow)
    reloaded = ledger_ops._load_batch(root, legacy_id)
    assert not flow_execution.has_flow(reloaded)

    # Run legacy batch through architect and accepted developer work after flows.json appears.
    arch = _dispatch_role(repo, legacy_id, "architect")
    _submit_report(
        repo,
        root,
        legacy_id,
        wt,
        arch["dispatch_id"],
        _base_report(
            arch["dispatch_id"],
            "architect",
            commit_sha="not applicable — read-only role",
            verification_commands=_brief_commands(root, arch["dispatch_id"]),
        ),
    )
    _decide(repo, legacy_id, "accept")

    dev = _dispatch_role(repo, legacy_id, "developer")
    c1 = _commit_file(wt, "service.py", "def run():\n    return 1\n", "feat: legacy service")
    dev_report = _base_report(
        dev["dispatch_id"],
        "developer",
        commit_sha=c1,
        changed_files=["service.py"],
        verification_commands=_brief_commands(root, dev["dispatch_id"]),
    )
    dev_report["commit_map"] = [{"commit_sha": c1, "plan_entry_id": "step-1"}]
    _submit_report(repo, root, legacy_id, wt, dev["dispatch_id"], dev_report)
    _decide(repo, legacy_id, "accept")

    # Abandon the legacy batch so --supersedes targets a terminal stopped batch.
    batch_workflow.abandon_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=legacy_id,
            approved_by="alice",
            approved_at=_now(),
            reason="replaced by superseding batch",
        )
    )

    # Superseding a legacy batch rejects explicit --flow builtin-backend.
    def _supersede_args(*, flow: str | None) -> argparse.Namespace:
        return argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            ticket="#1171",
            branch="feature/issue-1171-demo",
            worktree=str(wt),
            writer_role=None,
            allowed_path=["**"],
            zone=None,
            integration_ref=None,
            goal="Supersede legacy batch without migration.",
            auto_retry_min_severity=None,
            definition_of_done=["Preserve legacy pipeline."],
            prohibited_change=["Do not migrate legacy batch."],
            required_gate=None,
            dependency=None,
            expected_file=["service.py"],
            expected_service=["backend"],
            expected_changed_lines=20,
            expected_context_tokens=1000,
            supersedes=legacy_id,
            approved_by="alice",
            approved_at=_now(),
            carry_architect=None,
            architect_report_sha256=None,
            architect_confirmed_by=None,
            architect_confirmed_at=None,
            flow=flow,
        )

    with pytest.raises(CoordinatorError, match="superseding legacy batch"):
        batch_workflow.create_batch(_supersede_args(flow="builtin-backend"))

    # Omitting --flow keeps the superseding batch on the legacy pipeline even with default_flow.
    superseded = batch_workflow.create_batch(_supersede_args(flow=None))
    assert not flow_execution.has_flow(superseded)


@pytest.mark.parametrize("default_flow", ["custom", "builtin-backend"])
def test_bugfix_batch_disables_default_flow_and_rejects_explicit_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, default_flow: str
) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=False)
    _write_default_flows_file(repo, default_flow=default_flow)
    _seed_state(repo)
    _git(repo, "checkout", "-q", "-b", "integration/demo", "main")
    _git(repo, "push", "-u", "origin", "integration/demo")
    _git(repo, "checkout", "-q", "main")
    monkeypatch.setattr(bugfix, "runtime_serves_bugfix", lambda _repo: True)

    def _bugfix_args(*, flow: str | None) -> argparse.Namespace:
        return argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            ticket="#1171",
            branch="feature/issue-1171-demo",
            worktree=str(wt),
            writer_role=None,
            allowed_path=["**"],
            zone=None,
            integration_ref=None,
            goal="Verify bugfix flow isolation.",
            auto_retry_min_severity=None,
            definition_of_done=["Keep bugfix batch off default_flow."],
            prohibited_change=["Do not attach flow_contract to bugfix batch."],
            required_gate=None,
            dependency=None,
            expected_file=["service.py"],
            expected_service=["backend"],
            expected_changed_lines=20,
            expected_context_tokens=1000,
            supersedes=None,
            approved_by=None,
            approved_at=None,
            carry_architect=None,
            architect_report_sha256=None,
            architect_confirmed_by=None,
            architect_confirmed_at=None,
            kind="bugfix",
            target="integration/demo",
            qa_scope="ticket-impact",
            flow=flow,
        )

    with pytest.raises(CoordinatorError, match="bugfix"):
        batch_workflow.create_batch(_bugfix_args(flow="builtin-backend"))

    created = batch_workflow.create_batch(_bugfix_args(flow=None))
    assert not flow_execution.has_flow(created)
    assert created["kind"] == "bugfix"


def test_integration_resolve_ignores_default_flow_and_works_with_builtin_backend(
    tmp_path: Path,
) -> None:
    repo, wt = _setup_repo(tmp_path, with_flows_file=True)
    root = _seed_state(repo)
    created = _create_batch(repo, wt, flow="builtin-backend")
    batch_id = created["batch_id"]

    # Architect -> developer -> risk assess -> code-review -> qa -> publish -> completed.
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
    c1 = _commit_file(wt, "service.py", "def run():\n    return 1\n", "feat: add service")
    _git(wt, "push", "-u", "origin", "feature/issue-1171-demo")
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
    _record_qa_report(repo, root, batch_id, wt, qa["dispatch_id"])
    _decide(repo, batch_id, "accept")

    pub = _dispatch_role(repo, batch_id, "developer", purpose="publish", candidate_commit=c1)
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        pub["dispatch_id"],
        _base_report(
            pub["dispatch_id"],
            "developer",
            commit_sha=c1,
            changed_files=["service.py"],
            verification_commands=_brief_commands(root, pub["dispatch_id"]),
        ),
    )
    _decide(repo, batch_id, "accept")

    # integration prepare works on the completed builtin-backend batch.
    prepared = integration.integration_prepare(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            ticket="#1171",
            branch="feature/issue-1171-demo",
            remote="origin",
            candidate_commit=None,
            batch=batch_id,
            target=None,
        )
    )
    record_id = prepared["integration_record_id"]

    # Land a conflicting commit on origin/main.
    (repo / "service.py").write_text("def run():\n    return 99\n", encoding="utf-8")
    _git(repo, "add", "service.py")
    _git(repo, "commit", "-m", "feat: conflicting upstream change")
    _git(repo, "push", "origin", "main")

    # integration resolve must NOT attach default_flow from .harness/flows.json.
    resolved = resolver.integration_resolve(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            record=record_id,
            ticket=None,
            branch=None,
            batch=None,
        )
    )
    res_batch_id = resolved["batch_id"]
    res_batch = ledger_ops._load_batch(root, res_batch_id)
    assert not flow_execution.has_flow(res_batch)
    assert "flow_state" not in res_batch

    batch_workflow.approve_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=res_batch_id,
            approved_by="alice",
            approved_at=_now(),
            note="approve resolver",
        )
    )
    res_dispatch = _dispatch_role(repo, res_batch_id, "conflict-resolver")
    assert res_dispatch["brief"]["role"] == "conflict-resolver"


def test_accepted_publish_supports_specialist_writer_role(tmp_path: Path) -> None:
    repo, _ = _setup_repo(tmp_path, with_flows_file=False)
    root = _seed_state(repo)
    candidate = "1" * 40
    dispatch_id = "dispatch-11111111-1111-4111-8111-111111111111"
    brief = {
        "dispatch_id": dispatch_id,
        "batch_id": "batch-spec-publish",
        "state": "reported",
        "coordinator_approval": None,
        "role": "database-migrations",
        "purpose": "publish",
        "candidate_commit": candidate,
    }
    report = {
        "dispatch_id": dispatch_id,
        "role": "database-migrations",
        "outcome": "completed",
        "commit_sha": candidate,
    }
    ledger_ops._write_record(
        LifecycleLedger(root),
        ledger_ops.DispatchRecord.from_dict(brief)
        if hasattr(ledger_ops, "DispatchRecord")
        else __import__(
            "harness.orchestration.ledger.lifecycle", fromlist=["DispatchRecord"]
        ).DispatchRecord.from_dict(brief),
    )
    report_path = ledger_ops._records_root(root) / "reports" / f"{dispatch_id}.json"
    _write_json(report_path, report)
    batch: JsonObject = {
        "batch_id": "batch-spec-publish",
        "writer_role": "database-migrations",
        "dispatches": [
            {
                "dispatch_id": dispatch_id,
                "role": "database-migrations",
                "state": "reported",
                "brief_sha256": integration._sha256(brief),
                "report": f"reports/{dispatch_id}.json",
                "report_sha256": integration._sha256(report),
                "decision": {"decision": "accept"},
            }
        ],
    }

    proof = integration._accepted_publish(root, batch)
    assert proof is not None
    assert proof["candidate"] == candidate

    # A batch whose writer_role is developer ignores a non-developer publish entry.
    batch_dev = dict(batch, writer_role="developer")
    assert integration._accepted_publish(root, batch_dev) is None


def test_builtin_backend_recovery_resume_stop_and_monotonic_rewind(
    tmp_path: Path,
) -> None:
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
    c1 = _commit_file(wt, "service.py", "def run():\n    return 1\n", "feat: add service")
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
    _record_qa_report(repo, root, batch_id, wt, qa["dispatch_id"], outcome="blocked")
    _decide(repo, batch_id, "block", note="qa env unavailable")

    # Even if .harness/flows.json changes afterward, recovery uses only the pinned contract.
    _write_default_flows_file(repo)
    halted = ledger_ops._load_batch(root, batch_id)
    assert halted["flow_state"]["halt_reason"] == "blocked_awaiting_resolution"
    flow_execution.verify_recovery_snapshots(repo, halted)

    # resume-stop increments stage_retries without changing monotonic visits.
    resumed = recovery.resume_stopped_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            approved_by="alice",
            approved_at=_now(),
            note="retry qa",
            restart=False,
        )
    )
    assert resumed["state"] == "awaiting-approval"
    after_resume = ledger_ops._load_batch(root, batch_id)
    assert after_resume["flow_state"]["visits"]["qa"] == 1
    assert after_resume["flow_state"]["stage_retries"]["qa"] == 1

    # rewind to qa increments visits["qa"] monotonically and preserves stage_retries.
    recovery.rewind_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            to="qa",
            approved_by="alice",
            approved_at=_now(),
            note="rewind qa",
        )
    )
    after_qa_rewind = ledger_ops._load_batch(root, batch_id)
    assert after_qa_rewind["flow_state"]["current_stage"] == "qa"
    assert after_qa_rewind["flow_state"]["visits"]["qa"] == 2
    assert after_qa_rewind["flow_state"]["stage_retries"]["qa"] == 1

    # rewind to developer increments visits["developer"] monotonically and keeps qa counters.
    recovery.rewind_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            to="developer",
            approved_by="alice",
            approved_at=_now(),
            note="rewind developer",
        )
    )
    after_dev_rewind = ledger_ops._load_batch(root, batch_id)
    assert after_dev_rewind["flow_state"]["current_stage"] == "developer"
    assert after_dev_rewind["flow_state"]["visits"]["developer"] == 2
    assert after_dev_rewind["flow_state"]["visits"]["qa"] == 2
    assert after_dev_rewind["flow_state"]["stage_retries"]["qa"] == 1


def _accept_pending(repo: Path, root: Path, batch_id: str) -> None:
    """Accept the pending report; under `approval_policy: auto` a clean one is already accepted."""
    dispatches = ledger_ops._load_batch(root, batch_id)["dispatches"]
    if any(item["state"] == "reported" and "decision" not in item for item in dispatches):
        _decide(repo, batch_id, "accept")


def _next_dispatch(
    repo: Path, root: Path, batch_id: str, role: str, *, candidate_commit: str | None = None
) -> JsonObject:
    """Create the dispatch of ``role``, or take the one the `auto` policy chain already created."""
    last = (ledger_ops._load_batch(root, batch_id)["dispatches"] or [{}])[-1]
    if last.get("role") == role and last.get("state") == "approved":
        return ledger_ops._load_dispatch(root, last["dispatch_id"])
    return _dispatch_role(repo, batch_id, role, candidate_commit=candidate_commit)


def _accept_architect(repo: Path, root: Path, batch_id: str, wt: Path) -> None:
    arch = _next_dispatch(repo, root, batch_id, "architect")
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
    _accept_pending(repo, root, batch_id)


def _accept_developer_and_review(
    repo: Path, root: Path, batch_id: str, wt: Path, *, value: int, earlier: list[str]
) -> str:
    """Pass one developer visit, its risk assessment and a clean code-review; return its commit."""
    dev = _next_dispatch(repo, root, batch_id, "developer")
    candidate = _commit_file(
        wt, "service.py", f"def run():\n    return {value}\n", f"feat: return {value}"
    )
    commits = [*earlier, candidate]
    report = _base_report(
        dev["dispatch_id"],
        "developer",
        commit_sha=candidate,
        changed_files=["service.py"],
        verification_commands=_brief_commands(root, dev["dispatch_id"]),
    )
    report["commit_map"] = [{"commit_sha": sha, "plan_entry_id": "step-1"} for sha in commits]
    if earlier:
        report["dod_coverage"] = [{"dod_item": 1, "commits": commits}]
        report["divergence_justification"] = "Added a fix commit after the QA retry."
    _submit_report(repo, root, batch_id, wt, dev["dispatch_id"], report)
    _accept_pending(repo, root, batch_id)

    if ledger_ops._load_batch(root, batch_id)["dispatches"][-1]["role"] == "developer":
        _assess(repo, batch_id, candidate, ["service.py"])
    rev = _next_dispatch(repo, root, batch_id, "code-review", candidate_commit=candidate)
    brief = ledger_ops._load_dispatch(root, rev["dispatch_id"])
    _submit_report(
        repo,
        root,
        batch_id,
        wt,
        rev["dispatch_id"],
        _clean_review(
            rev["dispatch_id"],
            candidate_commit=candidate,
            scope=brief["review_scope"],
            definition_of_done=brief["definition_of_done"],
            verification_commands=_brief_commands(root, rev["dispatch_id"]),
        ),
    )
    _accept_pending(repo, root, batch_id)
    return candidate


def _reach_qa_report(
    tmp_path: Path,
    *,
    outcome: str,
    approval_policy: str = "manual_all",
    max_developer_retries: int = 3,
    qa_fields: JsonObject | None = None,
) -> tuple[Path, Path, Path, str, str]:
    """Run `builtin-backend` up to a pending QA report with ``outcome`` and ``qa_fields``."""
    repo, wt = _setup_repo(
        tmp_path, approval_policy=approval_policy, max_developer_retries=max_developer_retries
    )
    root = _seed_state(repo)
    batch_id = _create_batch(repo, wt, flow="builtin-backend")["batch_id"]
    _accept_architect(repo, root, batch_id, wt)
    candidate = _accept_developer_and_review(repo, root, batch_id, wt, value=1, earlier=[])
    qa = _next_dispatch(repo, root, batch_id, "qa", candidate_commit=candidate)
    _record_qa_report(
        repo, root, batch_id, wt, qa["dispatch_id"], outcome=outcome, qa_fields=qa_fields
    )
    return repo, wt, root, batch_id, candidate


def _resume_stop(repo: Path, batch_id: str) -> JsonObject:
    return recovery.resume_stopped_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            approved_by="human-reviewer",
            approved_at=_now(),
            note="the cause of the stop is known",
            restart=False,
        )
    )


# The gate ran, and its log points to the environment, not to the code.
QA_ENVIRONMENT_FAILURE: JsonObject = {
    "qa_stages": {
        "stages": [
            {
                "stage": "gate",
                "command": "true",
                "result": "fail",
                "exit_code": 2,
                "diagnostics": "OSError: [Errno 30] Read-only file system: '/tmp/harness-db-1'",
            }
        ],
        "failed_stage": "gate",
        "code_checks_started": "started",
    },
}
# Preparation found a defect in the project files, so no code check ran.
QA_PREPARATION_DEFECT: JsonObject = {
    "checks_run": [{"command": "true", "result": "not_run", "evidence": "preparation failed"}],
    "qa_stages": {
        "stages": [
            {
                "stage": stage,
                "command": command,
                "result": "fail",
                "exit_code": 1,
                "diagnostics": "the lock file does not match the manifest",
            }
            for stage, command in (
                ("preparation", "make bootstrap"),
                ("project-file-check", "make lock-check"),
            )
        ],
        "failed_stage": "preparation",
        "code_checks_started": "not_started",
        "diagnosis": {
            "category": "project-defect",
            "signals": ["project-file-check failed"],
            "basis": "a project-file check failed",
        },
    },
}


def _auto_decide(repo: Path, batch_id: str, *, bypass_note: str | None = None) -> JsonObject:
    return auto_policy.auto_decide(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            findings_file=None,
            commit_plan_file=None,
            bug_ticket=None,
            block_bypass=bypass_note is not None,
            note=bypass_note,
            ticket_rca_file=None,
        )
    )


def test_builtin_backend_red_qa_retry_returns_the_work_to_the_developer(tmp_path: Path) -> None:
    repo, wt, root, batch_id, c1 = _reach_qa_report(tmp_path, outcome="failed")

    _decide(repo, batch_id, "retry", note="fix the failed check")

    retried = ledger_ops._load_batch(root, batch_id)
    assert retried["flow_state"]["status"] == "running"
    assert retried["flow_state"]["current_stage"] == "developer"
    assert retried["flow_state"]["visits"]["developer"] == 2
    assert retried["flow_state"]["history"][-1]["outcome"] == "changes_requested"
    assert "qa" not in retried["flow_state"]["stage_retries"]
    assert history._is_developer_retry(retried)
    handoff = history._retry_handoff(root, retried, None)
    assert handoff is not None
    assert [check["command"] for check in handoff["retry_decision"]["failed_checks"]] == ["true"]

    # The new candidate passes the risk assessment, code-review and QA again before publish.
    c2 = _accept_developer_and_review(repo, root, batch_id, wt, value=2, earlier=[c1])
    qa2 = _dispatch_role(repo, batch_id, "qa", candidate_commit=c2)
    _record_qa_report(repo, root, batch_id, wt, qa2["dispatch_id"])
    _decide(repo, batch_id, "accept")
    assert ledger_ops._load_batch(root, batch_id)["flow_state"]["current_stage"] == "publish"


def test_builtin_backend_blocked_qa_retry_repeats_qa_without_a_developer_visit(
    tmp_path: Path,
) -> None:
    repo, _wt, root, batch_id, c1 = _reach_qa_report(tmp_path, outcome="blocked")

    _decide(repo, batch_id, "retry", note="qa env restored")

    retried = ledger_ops._load_batch(root, batch_id)
    assert retried["flow_state"]["current_stage"] == "qa"
    assert retried["flow_state"]["visits"]["developer"] == 1
    assert retried["flow_state"]["stage_retries"]["qa"] == 1
    rerun = _dispatch_role(repo, batch_id, "qa", candidate_commit=c1)
    assert ledger_ops._load_dispatch(root, rerun["dispatch_id"])["candidate_commit"] == c1


def test_builtin_backend_red_qa_retry_stops_when_developer_visits_are_exhausted(
    tmp_path: Path,
) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", max_developer_retries=0
    )

    _decide(repo, batch_id, "retry", note="fix the failed check")

    halted = ledger_ops._load_batch(root, batch_id)
    assert halted["state"] == "blocked"
    assert halted["flow_state"]["halt_reason"] == "max_visits_exhausted"


def test_builtin_backend_auto_policy_returns_a_red_qa_to_the_developer(tmp_path: Path) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto"
    )

    _auto_decide(repo, batch_id)

    decided = ledger_ops._load_batch(root, batch_id)
    assert decided["coordinator_decisions"][-1]["decision"] == "retry"
    assert decided["flow_state"]["current_stage"] == "developer"
    assert decided["flow_state"]["visits"]["developer"] == 2


def test_builtin_backend_auto_policy_stops_a_red_qa_without_developer_visits(
    tmp_path: Path,
) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto", max_developer_retries=0
    )

    stop = _auto_decide(repo, batch_id)["stop"]

    assert (stop["category"], stop["reason"]) == ("budget-exhausted", "flow.max_visits")
    assert stop["evidence"]["verdict"]["reason"] == "max-visits-exhausted"
    stopped = ledger_ops._load_batch(root, batch_id)
    assert stopped["state"] == "paused"
    assert stopped["flow_state"]["current_stage"] == "qa"
    assert stopped["flow_state"]["visits"]["developer"] == 1


def test_builtin_backend_auto_policy_stops_on_a_qa_environment_failure(tmp_path: Path) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto", qa_fields=QA_ENVIRONMENT_FAILURE
    )

    stop = _auto_decide(repo, batch_id)["stop"]

    assert (stop["category"], stop["reason"]) == ("no-automatic-route", "qa-environment-failure")
    stopped = ledger_ops._load_batch(root, batch_id)
    assert stopped["state"] == "paused"
    assert stopped["flow_state"]["current_stage"] == "qa"
    assert stopped["flow_state"]["visits"]["developer"] == 1


def test_builtin_backend_auto_policy_stops_on_a_defect_that_qa_preparation_found(
    tmp_path: Path,
) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto", qa_fields=QA_PREPARATION_DEFECT
    )

    stop = _auto_decide(repo, batch_id)["stop"]

    assert (stop["category"], stop["reason"]) == ("no-automatic-route", "flow.retry-unsafe")
    verdict = stop["evidence"]["verdict"]
    assert verdict["reason"] == "qa-without-failed-check"
    assert verdict["ambiguous_external_action"] is False
    assert verdict["evidence"] == {
        "failed_stage": "preparation",
        "diagnosis_category": "project-defect",
    }
    stopped = ledger_ops._load_batch(root, batch_id)
    assert stopped["state"] == "paused"
    assert stopped["flow_state"]["visits"]["developer"] == 1


def test_builtin_backend_block_and_resume_stop_repeat_a_red_qa_on_the_same_commit(
    tmp_path: Path,
) -> None:
    """The route `/implement` proposes when the environment, not the change, fails QA."""
    repo, _wt, root, batch_id, c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto", qa_fields=QA_ENVIRONMENT_FAILURE
    )
    _auto_decide(repo, batch_id)

    _resume_stop(repo, batch_id)
    _decide(repo, batch_id, "block", note="the QA disk was read-only")
    _resume_stop(repo, batch_id)

    resumed = ledger_ops._load_batch(root, batch_id)
    assert resumed["flow_state"]["current_stage"] == "qa"
    assert resumed["flow_state"]["visits"]["developer"] == 1
    rerun = _dispatch_role(repo, batch_id, "qa", candidate_commit=c1)
    assert ledger_ops._load_dispatch(root, rerun["dispatch_id"])["candidate_commit"] == c1


def test_builtin_backend_resume_stop_and_retry_return_a_paused_red_qa_to_the_developer(
    tmp_path: Path,
) -> None:
    """The route `/implement` proposes when the change fails QA and the batch is paused."""
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome="failed", approval_policy="auto", qa_fields=QA_ENVIRONMENT_FAILURE
    )
    _auto_decide(repo, batch_id)

    _resume_stop(repo, batch_id)
    _decide(repo, batch_id, "retry", note="the change writes outside its directory")

    retried = ledger_ops._load_batch(root, batch_id)
    assert retried["flow_state"]["current_stage"] == "developer"
    assert retried["flow_state"]["visits"]["developer"] == 2
    handoff = history._retry_handoff(root, retried, None)
    assert handoff is not None
    assert [check["command"] for check in handoff["retry_decision"]["failed_checks"]] == ["true"]


def test_builtin_backend_fail_on_a_red_qa_stays_final(tmp_path: Path) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(tmp_path, outcome="failed")

    _decide(repo, batch_id, "fail", note="the approach does not work")

    failed = ledger_ops._load_batch(root, batch_id)
    assert failed["state"] == "blocked"
    assert failed["flow_state"]["halt_reason"] == "unmapped_outcome"
    assert failed["flow_state"]["visits"]["developer"] == 1


@pytest.mark.parametrize("outcome", ["failed", "completed"])
def test_builtin_backend_repeats_qa_that_worked_around_a_block(
    tmp_path: Path, outcome: str
) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(tmp_path, outcome=outcome)

    with pytest.raises(CoordinatorError, match="requires a recorded note naming the violation"):
        _decide(repo, batch_id, "retry", note="none", reason_category="block-bypass")
    _decide(
        repo, batch_id, "retry", note="QA split a blocked command", reason_category="block-bypass"
    )

    retried = ledger_ops._load_batch(root, batch_id)
    assert retried["flow_state"]["current_stage"] == "qa"
    assert retried["flow_state"]["visits"]["developer"] == 1
    recorded = retried["flow_state"]["history"][-1]
    assert recorded["reason"] == "block-bypass: QA split a blocked command"


@pytest.mark.parametrize("outcome", ["failed", "completed"])
def test_builtin_backend_auto_policy_stops_on_qa_that_worked_around_a_block(
    tmp_path: Path, outcome: str
) -> None:
    repo, _wt, root, batch_id, _c1 = _reach_qa_report(
        tmp_path, outcome=outcome, approval_policy="auto"
    )

    stop = _auto_decide(repo, batch_id, bypass_note="QA split a blocked command")["stop"]

    assert (stop["category"], stop["reason"]) == ("no-automatic-route", "flow.retry-unsafe")
    assert stop["evidence"]["verdict"]["reason"] == "qa-block-bypass"
    assert stop["evidence"]["note"] == "QA split a blocked command"
    stopped = ledger_ops._load_batch(root, batch_id)
    assert stopped["flow_state"]["current_stage"] == "qa"
    assert stopped["flow_state"]["visits"]["developer"] == 1


def test_builtin_backend_graph_is_unchanged_for_earlier_batches() -> None:
    flow = builtin_flows.get_builtin_flow("builtin-backend")

    assert flow["stages"]["qa"]["on"] == {
        "completed": "publish",
        "changes_requested": "developer",
    }
    assert builtin_flows.canonical_builtin_flow_sha256("builtin-backend", flow) == (
        "6f6a51f342f4a88dd1fe4fb703a5bcb6b312eadd8f2067dddb3414ddcee6304a"
    )
