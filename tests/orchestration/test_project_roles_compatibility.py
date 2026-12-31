"""Compatibility tests for project roles, resource dependencies, and actual adapters (#1170)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import cast

import pytest

from harness import resource_snapshots
from harness.adapters import (
    antigravity_worker,
    claude_worker,
    codex_worker,
    gemini_worker,
    skill_session,
    worker_common,
    worktree_profile_lock as profile_lock,
)
from harness.orchestration import operational_guards
from harness.orchestration.core import config as core_config
from harness.orchestration.core import role_compatibility
from harness.orchestration.core.constants import (
    AUTO_REPORT_FIELDS,
    LEGACY_AUTO_REPORT_FIELDS,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.recovery_status.batch_state import lifecycle_view
from harness.orchestration.runtime_attestation import requires_attestation
from harness.orchestration.workflow import auto_report, flow_execution, history, reports
from tests.core.hooks.support import install_hooks


def _brief(
    *,
    role: str = "auditor",
    mode: str = "read-only",
    allowed_tools: list[str],
    staging: Path,
    model: str = "test-model",
) -> worker_common.Brief:
    return {
        "dispatch_id": "dispatch-1170-test",
        "role": role,
        "resolved_model": model,
        "resolved_effort": "high",
        "allowed_tools": allowed_tools,
        "report_staging_path": str(staging),
        "context_package_id": "context-package-1",
        "liveness": {"heartbeat_every_seconds": 300},
        "resolved_transport": "external",
        "purpose": "work",
        "access": mode,
    }


def _codes(result: role_compatibility.CompatibilityResult) -> set[str]:
    return {item["code"] for item in result.unenforced_restrictions}


def test_claude_adapter_matches_compatibility_model(tmp_path: Path) -> None:
    staging = tmp_path / "inbox/dispatch-1170-test.json"
    staging.parent.mkdir(parents=True)
    brief = _brief(allowed_tools=["Read", "Bash"], staging=staging)

    cmd = claude_worker.worker_command(brief)
    assert "dontAsk" in cmd
    assert "--allowedTools" in cmd

    compat = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash"]},
        role_source="project",
        runtime="claude",
        transport="external",
        allowed_tools=["Read", "Bash"],
    )
    assert not compat.hard_errors
    assert "read-only-bash-not-sandboxed" in _codes(compat)
    assert "tool-scope-not-enforced" not in _codes(compat)
    assert "tools-not-enforced" not in _codes(compat)

    # Scoped Bash without plain Bash stops launch on Claude external (write probe requirement)
    scoped_compat = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash(git diff:*)"]},
        role_source="project",
        runtime="claude",
        transport="external",
        allowed_tools=["Read", "Bash(git diff:*)"],
    )
    assert any("plain Bash" in err for err in scoped_compat.hard_errors)

    # Sandbox container removes read-only shell warning
    sandboxed = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash"]},
        role_source="project",
        runtime="claude",
        transport="external",
        allowed_tools=["Read", "Bash"],
        access_mode="sandbox",
    )
    assert "read-only-bash-not-sandboxed" not in _codes(sandboxed)


def test_codex_adapter_matches_compatibility_model(tmp_path: Path) -> None:
    staging = tmp_path / "inbox/dispatch-1170-test.json"
    staging.parent.mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    brief = _brief(allowed_tools=["Read", "Bash"], staging=staging)

    cmd = codex_worker.worker_command(
        brief, tmp_path, wt, shared_artifacts=(), hooks={}
    )
    joined = " ".join(cmd)
    assert f'{json.dumps(str(wt))} = "read"' in joined
    assert "--allowedTools" not in cmd

    compat = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash"]},
        role_source="project",
        runtime="codex",
        transport="external",
        allowed_tools=["Read", "Bash"],
        profile_resources=[("skill", "s1"), ("rule", "r1"), ("agent", "a1")],
    )
    assert not compat.hard_errors
    codes = _codes(compat)
    assert "tools-not-enforced" in codes
    assert "read-only-bash-not-sandboxed" not in codes
    assert "rule-not-autoloaded" in codes
    assert "resource-kind-not-discovered" in codes

    # Required agent resource stops launch on Codex
    req_agent = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={
            "name": "auditor",
            "mode": "read-only",
            "tools": ["Read"],
            "required_resources": ["agent:a1"],
        },
        role_source="project",
        runtime="codex",
        transport="external",
        allowed_tools=["Read"],
        profile_resources=[("agent", "a1")],
    )
    assert any("does not discover .claude/agents" in err for err in req_agent.hard_errors)


def test_gemini_adapter_drops_tool_scopes_and_matches_model(tmp_path: Path) -> None:
    staging = tmp_path / "inbox/dispatch-1170-test.json"
    staging.parent.mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    scoped_tools = ["Read", "Bash(git diff:*)", "CustomTool"]
    brief = _brief(allowed_tools=scoped_tools, staging=staging)

    policy = gemini_worker.build_policy_toml(brief)
    assert 'toolName = "run_shell_command"' in policy
    assert 'decision = "ask_user"' in policy
    allow, tool_name, _ = gemini_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_shell_command",
                "rawInput": {"command": "echo not-git-diff"},
            }
        },
        brief,
        wt,
        install_hooks(tmp_path),
    )
    assert allow is True and tool_name == "run_shell_command"

    compat = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": scoped_tools},
        role_source="project",
        runtime="gemini",
        transport="external",
        allowed_tools=scoped_tools,
        profile_resources=[("rule", "r1")],
    )
    codes = _codes(compat)
    assert "tool-scope-not-enforced" in codes
    assert "unmapped-tool" in codes
    assert "read-only-bash-not-sandboxed" in codes
    assert "rule-not-autoloaded" in codes
    assert any("write probe" in err for err in compat.hard_errors)


def test_antigravity_adapter_drops_tool_scopes_and_matches_model(tmp_path: Path) -> None:
    staging = tmp_path / "inbox/dispatch-1170-test.json"
    staging.parent.mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    scoped_tools = ["Read", "Bash(git status:*)", "UnknownTool"]
    brief = _brief(allowed_tools=scoped_tools, staging=staging)

    allow, tool_name, _ = antigravity_worker.evaluate_permission(
        {
            "toolCall": {
                "name": "run_command",
                "rawInput": {"CommandLine": "rm -rf /tmp/nonexistent"},
            }
        },
        brief,
        wt,
        install_hooks(tmp_path),
    )
    assert allow is True and tool_name == "run_command"

    compat = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "read-only", "tools": scoped_tools},
        role_source="project",
        runtime="antigravity",
        transport="external",
        allowed_tools=scoped_tools,
        profile_resources=[("agent", "opt-agent")],
    )
    codes = _codes(compat)
    assert "tool-scope-not-enforced" in codes
    assert "unmapped-tool" in codes
    assert "read-only-bash-not-sandboxed" in codes
    assert "resource-kind-not-discovered" in codes
    assert any("write probe" in err for err in compat.hard_errors)


def test_in_process_and_builtin_role_semantics() -> None:
    project = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={"name": "auditor", "mode": "write", "tools": ["Read", "Write"]},
        role_source="project",
        runtime="session",
        transport="in-process",
        allowed_tools=["Read", "Write"],
        write_paths=["src/**"],
    )
    assert _codes(project) == {"in-process-restrictions-not-enforced"}

    builtin = role_compatibility.evaluate(
        role_name="developer",
        role_manifest={
            "name": "developer",
            "mode": "write",
            "required_capabilities": ["backend-development"],
        },
        role_source="builtin",
        runtime="codex",
        transport="external",
        allowed_tools=["Read", "Edit", "Write", "Bash"],
        write_paths=["src/**"],
    )
    assert builtin.unenforced_restrictions == ()
    assert builtin.hard_errors == ()


def test_write_project_role_requires_worktree_attestation() -> None:
    assert requires_attestation({"role": "custom-writer", "access": "write"}) is True
    assert requires_attestation({"role": "custom-reader", "access": "read-only"}) is False


def test_project_role_contract_instruction_and_collision_protection(tmp_path: Path) -> None:
    builtin = tmp_path / ".harness/orchestration/roles"
    project = tmp_path / ".harness/roles"
    rules = tmp_path / ".claude/rules"
    builtin.mkdir(parents=True)
    project.mkdir(parents=True)
    rules.mkdir(parents=True)
    (builtin / "common.md").write_text("# Common\n", encoding="utf-8")
    (builtin / "developer.md").write_text(
        "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
        encoding="utf-8",
    )
    (project / "auditor.md").write_text(
        "---\nname: auditor\nmode: read-only\ntools:\n  - Read\n---\n",
        encoding="utf-8",
    )

    line_builtin = worker_common.contract_instruction(tmp_path, "developer")
    assert ".harness/orchestration/roles/developer.md" in line_builtin.replace("\\", "/")
    line_project = worker_common.contract_instruction(tmp_path, "auditor")
    normalized_project = line_project.replace("\\", "/")
    assert ".harness/orchestration/roles/common.md" in normalized_project
    assert ".harness/roles/auditor.md" in normalized_project

    # Collision with built-in role is refused
    (project / "developer.md").write_text(
        "---\nname: developer\nmode: read-only\ntools:\n  - Read\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(CoordinatorError, match="collides with built-in"):
        core_config._role_location(tmp_path, "developer")


def test_skill_session_checks_flow_stage_required_resources(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature/issue-1-x", str(wt)], check=True)

    skill_dir = repo / ".harness/skills/sec-scan"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: sec-scan\ndescription: Security scan\n---\n", encoding="utf-8")

    cfg = {
        "version": 1,
        "default_flow": "f",
        "resources": {"sec-scan": {"kind": "skill", "source": {"type": "installed", "name": "sec-scan"}}},
        "profiles": {"p": {"resources": ["sec-scan"]}},
        "flows": {"f": {"start": "s", "stages": {"s": {"kind": "role", "role": "auditor", "profile": "p", "on": {"completed": "end"}}}}},
    }
    (repo / ".harness/flows.json").write_text(json.dumps(cfg), encoding="utf-8")
    with resource_snapshots.store_lock(repo):
        prepared = resource_snapshots._prepare_from_config(repo, "p", cfg, "0" * 64)

    for wt_rel, snap_rel in prepared.relative_links.items():
        link = wt / wt_rel
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(Path(prepared.links[wt_rel]))
    git_dir = profile_lock.git_dir(wt)
    assert git_dir is not None
    profile_lock.write(
        git_dir / profile_lock.MANIFEST_NAME,
        {"profile": "p", "snapshot": prepared.snapshot, "links": prepared.links, "flows_sha256": "0" * 64},
    )

    # Matching dependency passes
    skill_session.require_profile_settled(
        repo,
        wt,
        role_profile=False,
        expected_flow_stage={
            "profile": "p",
            "snapshot": prepared.snapshot,
            "required_resources": ["skill:sec-scan"],
        },
    )
    # Missing resource fails closed
    with pytest.raises(
        skill_session.SkillSessionError,
        match=f"missing from profile 'p' \\(snapshot {re.escape(prepared.snapshot)}\\)",
    ):
        skill_session.require_profile_settled(
            repo,
            wt,
            role_profile=False,
            expected_flow_stage={
                "profile": "p",
                "snapshot": prepared.snapshot,
                "required_resources": ["skill:absent"],
            },
        )
    # Kind mismatch fails closed
    with pytest.raises(skill_session.SkillSessionError, match="expects kind 'rule'"):
        skill_session.require_profile_settled(
            repo,
            wt,
            role_profile=False,
            expected_flow_stage={
                "profile": "p",
                "snapshot": prepared.snapshot,
                "required_resources": ["rule:sec-scan"],
            },
        )


def test_unenforced_restrictions_binding_report_history_and_legacy_auto_report() -> None:
    base_transition = operational_guards.build_transition(
        batch_id="batch-1",
        previous_dispatch_id=None,
        previous_role=None,
        reason_category=None,
        next_role="auditor",
        next_action="auditor",
        purpose="work",
        candidate_sha=None,
        base_sha="a" * 40,
        review_scope=[],
        verification_commands=["make lint"],
        context_package_id="context-package-1",
        required_gates=["review"],
    )
    # Without unenforced_restrictions, digest is unchanged
    assert "unenforced_restrictions_sha256" not in operational_guards.bind_transition(
        base_transition, {}
    )
    warnings = [
        {
            "code": "tools-not-enforced",
            "restriction": "allowed_tools",
            "runtime": "codex",
            "transport": "external",
            "reason": "prompt only",
        }
    ]
    bound = operational_guards.bind_transition(
        base_transition, {"unenforced_restrictions": warnings}
    )
    assert "unenforced_restrictions_sha256" in bound

    # Report markdown renders unenforced restrictions section
    md = reports._report_markdown(
        {
            "dispatch_id": "dispatch-1",
            "outcome": "completed",
            "ticket": "#1170",
            "role": "auditor",
            "output": "ok",
            "commit_sha": "not applicable — read-only role",
            "changed_files": [],
            "checks_run": [{"command": "make lint", "result": "pass", "evidence": "ok"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "accept",
        },
        unenforced_restrictions=warnings,
    )
    assert "- Unenforced role restrictions:" in md
    assert "[tools-not-enforced]" in md

    # Auto report has 20 fields including unenforced_restrictions
    batch: JsonObject = {
        "batch_id": "batch-1",
        "ticket": "#1170",
        "branch": "feature/issue-1170-x",
        "state": "completed",
        "definition_of_done": ["d1"],
        "allowed_paths": ["**"],
        "auto_decisions": [],
        "coordinator_decisions": [],
        "dispatches": [
            {"dispatch_id": "dispatch-1", "role": "auditor", "unenforced_restrictions": warnings}
        ],
    }
    rows: list[auto_report.Row] = [
        (batch["dispatches"][0], {"dispatch_id": "dispatch-1", "unenforced_restrictions": warnings}, None)
    ]
    built = auto_report.build(
        batch,
        rows,
        {},
        stop=None,
        candidate=None,
        settled=set(),
        coverage={},
        recorded_at="2026-12-25T00:00:00+00:00",
    )
    assert set(built) | {"record_sha256"} == AUTO_REPORT_FIELDS
    assert built["unenforced_restrictions"] == [{"dispatch_id": "dispatch-1", **warnings[0]}]

    # Both 20-field and legacy 19-field auto_report validate cleanly
    sealed_20 = {**built, "record_sha256": hashlib.sha256(_canonical(built).encode("utf-8")).hexdigest()}
    assert history._check_sealed("auto_report", sealed_20, AUTO_REPORT_FIELDS) == sealed_20

    legacy_body = {k: v for k, v in built.items() if k != "unenforced_restrictions"}
    sealed_19 = {
        **legacy_body,
        "record_sha256": hashlib.sha256(_canonical(legacy_body).encode("utf-8")).hexdigest(),
    }
    expected_legacy = (
        LEGACY_AUTO_REPORT_FIELDS
        if set(sealed_19) == LEGACY_AUTO_REPORT_FIELDS
        else AUTO_REPORT_FIELDS
    )
    assert history._check_sealed("auto_report", sealed_19, expected_legacy) == sealed_19

    # recovery_status lifecycle_view includes unenforced_restrictions
    view = lifecycle_view(batch)
    assert view["unenforced_restrictions"] == [{"dispatch_id": "dispatch-1", **warnings[0]}]

    # flow_execution.advance records unenforced_restrictions in history
    flow_batch: JsonObject = {
        "batch_id": "batch-1",
        "ticket": "#1170",
        "branch": "feature/issue-1170-x",
        "flow_contract": {
            "flow_name": "f",
            "contract_sha256": "0" * 64,
            "stages": {
                "audit": {
                    "kind": "role",
                    "role": "auditor",
                    "on": {"completed": "end"},
                }
            },
        },
        "flow_state": {
            "schema_version": 1,
            "status": "running",
            "current_stage": "audit",
            "visits": {"audit": 1},
            "stage_retries": {},
            "total_transitions": 0,
            "halt_reason": None,
            "halt_details": None,
            "candidate_commit": None,
            "history": [],
        },
    }
    flow_execution.advance(
        flow_batch,
        outcome="completed",
        dispatch_id="dispatch-1",
        moment="2026-12-25T00:00:00+00:00",
        unenforced_restrictions=cast(list[JsonObject], warnings),
    )
    history_entries = cast(list[JsonObject], flow_batch["flow_state"]["history"])
    assert history_entries[-1]["unenforced_restrictions"] == warnings


@pytest.mark.parametrize("runtime", ["codex", "gemini", "antigravity"])
def test_unqualified_agent_dependency_stops_non_discovering_runtimes(runtime: str) -> None:
    tools = ["Read", "Bash"]
    result = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={
            "name": "auditor",
            "mode": "read-only",
            "tools": tools,
            "required_resources": ["a1"],
        },
        role_source="project",
        runtime=runtime,
        transport="external",
        allowed_tools=tools,
        profile_resources=[("agent", "a1"), ("agent", "opt")],
    )
    assert any("does not discover .claude/agents" in err for err in result.hard_errors)
    agent_warnings = [
        item["restriction"]
        for item in result.unenforced_restrictions
        if item["code"] == "resource-kind-not-discovered"
    ]
    assert agent_warnings == ["agents:opt"]


def test_unqualified_agent_dependency_allowed_on_claude_and_kind_mismatch_still_fails() -> None:
    tools = ["Read", "Bash"]
    claude_result = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={
            "name": "auditor",
            "mode": "read-only",
            "tools": tools,
            "required_resources": ["a1"],
        },
        role_source="project",
        runtime="claude",
        transport="external",
        allowed_tools=tools,
        profile_resources=[("agent", "a1")],
    )
    assert claude_result.hard_errors == ()
    assert "resource-kind-not-discovered" not in _codes(claude_result)

    mismatch = role_compatibility.evaluate(
        role_name="auditor",
        role_manifest={
            "name": "auditor",
            "mode": "read-only",
            "tools": tools,
            "required_resources": ["skill:a1"],
        },
        role_source="project",
        runtime="codex",
        transport="external",
        allowed_tools=tools,
        profile_resources=[("agent", "a1")],
    )
    assert any("has kind 'agent'" in err for err in mismatch.hard_errors)


def test_preflight_dispatch_converts_contract_error_from_resolve_allowed_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse
    from contextlib import nullcontext

    from harness.orchestration.workflow import dispatch

    manifest: JsonObject = {"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash"]}
    config: JsonObject = {
        "provider_profiles": {
            "p": {"capabilities": ["backend-development"], "fallback": [], "known_limitations": []}
        },
        "assignment_plans": {
            "auditor": {"runtimes": {"claude": {"profiles": ["p"], "model": "m", "effort": "high"}}}
        },
        "tool_policy": {"roles": {"auditor": ["Read", "Bash", "Edit"]}},
        "concurrency_budget": 1,
        "verification_commands": ["make lint"],
    }
    batch: JsonObject = {
        "batch_id": "batch-1",
        "ticket": "#1170",
        "branch": "feature/issue-1170-x",
        "worktree": str(tmp_path),
        "base_commit": "a" * 40,
        "state": "awaiting-approval",
        "dispatches": [],
    }

    class _Prepared:
        def to_dict(self) -> JsonObject:
            return {"ok": True}

    monkeypatch.setattr(dispatch, "_repo", lambda _args: tmp_path)
    monkeypatch.setattr(dispatch, "_state_root", lambda _args, _repo: tmp_path)
    monkeypatch.setattr(core_config, "_config", lambda _repo: config)
    monkeypatch.setattr(dispatch, "_configured", lambda _repo: True)
    monkeypatch.setattr(dispatch, "_ledger_lock", lambda _ledger: nullcontext())
    monkeypatch.setattr(dispatch, "_load_batch", lambda _root, _batch: batch)
    monkeypatch.setattr(dispatch, "_validate_batch_integrity", lambda _root, _batch: None)
    monkeypatch.setattr(dispatch, "_current_developer_candidate", lambda _r, _rt, _b: None)
    monkeypatch.setattr(dispatch, "_integration_ref", lambda _r, _b: "main")
    monkeypatch.setattr(dispatch, "_latest_context_package", lambda _root, _batch: None)
    monkeypatch.setattr(
        dispatch, "_dispatch_verification_commands", lambda *_a, **_kw: ["make lint"]
    )
    monkeypatch.setattr(dispatch, "require_accepted_verification_commands", lambda *_a, **_kw: None)
    monkeypatch.setattr(dispatch, "prepare_dispatch", lambda *_a, **_kw: _Prepared())
    monkeypatch.setattr(core_config, "_role_with_source", lambda _r, _n: (manifest, "project"))
    monkeypatch.setattr(
        dispatch,
        "_resolve_assignment",
        lambda *_a, **_kw: (None, None, None, None, None, "external", "claude"),
    )

    args = argparse.Namespace(
        repo=str(tmp_path),
        batch="batch-1",
        role="auditor",
        purpose="work",
        runtime="claude",
        model=None,
        effort=None,
        candidate_commit=None,
        worktree=None,
    )
    with pytest.raises(CoordinatorError, match="exceeds manifest tools") as exc_info:
        dispatch.preflight_dispatch(args)
    assert exc_info.value.remedy
