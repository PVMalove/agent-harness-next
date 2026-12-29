"""Tests for flow graph execution in the orchestrator (#1168)."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from pathlib import Path
from typing import cast
from unittest import mock

import pytest

from harness.orchestration import mutation_phase
from harness.orchestration.core import config as core_config
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.workflow import batch as batch_workflow
from harness.orchestration.workflow import flow_execution, history
from tests.orchestration.legacy_state import seed_file_ledger


def _git(repo: Path, *args: str) -> str:
    import subprocess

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
def flow_repo(tmp_path: Path) -> tuple[Path, Path]:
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
    _git(repo, "worktree", "add", "-b", "feature/issue-1168-demo", str(wt), "main")

    # Minimal .harness setup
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
                "architect": {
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
                },
                "developer": {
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
                },
                "code-review": {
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
                },
            },
        },
    )
    for role_name in ("architect", "developer", "code-review"):
        _copy_role(repo, role_name)

    # Skills
    alpha = repo / ".harness/skills/alpha/SKILL.md"
    alpha.parent.mkdir(parents=True, exist_ok=True)
    alpha.write_text(_skill_text("alpha", "Version 1."), encoding="utf-8")
    beta = repo / ".harness/skills/beta/SKILL.md"
    beta.parent.mkdir(parents=True, exist_ok=True)
    beta.write_text(_skill_text("beta", "Review v1."), encoding="utf-8")

    # flows.json
    _write_json(
        repo / ".harness/flows.json",
        {
            "version": 1,
            "default_flow": "dev_review",
            "resources": {
                "alpha": {
                    "kind": "skill",
                    "source": {"type": "local", "path": ".harness/skills/alpha"},
                },
                "beta": {
                    "kind": "skill",
                    "source": {"type": "local", "path": ".harness/skills/beta"},
                },
            },
            "profiles": {
                "dev": {"resources": ["alpha"]},
                "review": {"resources": ["beta"]},
            },
            "flows": {
                "dev_review": {
                    "start": "implement",
                    "stages": {
                        "implement": {
                            "kind": "role",
                            "role": "developer",
                            "profile": "dev",
                            "max_visits": 2,
                            "on": {
                                "completed": "review",
                                "blocked": "halt",
                                "failed": "halt",
                            },
                        },
                        "review": {
                            "kind": "role",
                            "role": "code-review",
                            "profile": "review",
                            "max_visits": 2,
                            "on": {
                                "completed": "end",
                                "changes_requested": "implement",
                                "blocked": "halt",
                                "failed": "halt",
                            },
                        },
                    },
                },
                "with_gate": {
                    "start": "plan",
                    "stages": {
                        "plan": {
                            "kind": "role",
                            "role": "architect",
                            "on": {"completed": "approve", "blocked": "halt"},
                        },
                        "approve": {
                            "kind": "gate",
                            "gate": "human-approval",
                            "on": {"approved": "implement", "rejected": "halt"},
                        },
                        "implement": {
                            "kind": "role",
                            "role": "developer",
                            "profile": "dev",
                            "max_visits": 2,
                            "on": {"completed": "review", "blocked": "halt"},
                        },
                        "review": {
                            "kind": "role",
                            "role": "code-review",
                            "profile": "review",
                            "max_visits": 2,
                            "on": {
                                "completed": "end",
                                "changes_requested": "implement",
                                "blocked": "halt",
                            },
                        },
                    },
                },
            },
        },
    )
    return repo, wt


def _create_batch_args(
    repo: Path,
    wt: Path,
    *,
    flow: str | None = None,
    ticket: str = "#1168",
    branch: str = "feature/issue-1168-demo",
) -> argparse.Namespace:
    return argparse.Namespace(
        repo=str(repo),
        state_dir=None,
        ticket=ticket,
        branch=branch,
        worktree=str(wt),
        writer_role=None,
        allowed_path=["**"],
        zone=None,
        integration_ref=None,
        goal="Execute custom flow graph in orchestrator.",
        auto_retry_min_severity=None,
        definition_of_done=["Flow graph executes with pinned snapshots."],
        prohibited_change=["Do not auto-migrate existing batches."],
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


def _seed_state(repo: Path) -> Path:
    root = ledger_ops._state_root(argparse.Namespace(state_dir=None), repo)
    seed_file_ledger(root)
    return root


def test_batch_create_pins_flow_contract_and_survives_config_edits(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    assert "flow_contract" in created
    assert "flow_state" in created
    contract = created["flow_contract"]
    assert contract["flow_name"] == "with_gate"
    assert contract["selected_by"] == "explicit"
    assert set(contract["roles"]) == {"architect", "developer", "code-review"}
    assert set(contract["profiles"]) == {"dev", "review"}
    # Links must be snapshot-relative, never absolute host paths.
    for prof in contract["profiles"].values():
        assert isinstance(prof["snapshot"], str) and len(prof["snapshot"]) == 64
        for target in prof["links"].values():
            assert not Path(target).is_absolute()
    # Pin file must exist in snapshot store refs/<batch_id>.json
    pin_file = repo / ".harness/.sandboxes/resource-snapshots/refs" / f"{created['batch_id']}.json"
    assert pin_file.is_file()
    pin_data = json.loads(pin_file.read_text(encoding="utf-8"))
    expected_snaps = sorted({p["snapshot"] for p in contract["profiles"].values()})
    assert pin_data["snapshots"] == expected_snaps

    # Plan record carries identical flow_contract
    plan = json.loads(
        (ledger_ops._records_root(root) / "plans" / f"{created['batch_id']}.json").read_text(
            encoding="utf-8"
        )
    )
    assert plan["flow_contract"] == contract

    # Editing flows.json, role manifest, and skill after create does not break integrity
    # or change the pinned contract.
    (repo / ".harness/flows.json").write_text("{}", encoding="utf-8")
    (repo / ".harness/orchestration/roles/developer.md").write_text(
        (repo / ".harness/orchestration/roles/developer.md")
        .read_text(encoding="utf-8")
        .replace("mode: write", "mode: read-only"),
        encoding="utf-8",
    )
    (repo / ".harness/skills/alpha/SKILL.md").write_text(
        _skill_text("alpha", "MUTATED"), encoding="utf-8"
    )
    reloaded = ledger_ops._load_batch(root, created["batch_id"])
    history._validate_batch_integrity(root, reloaded)
    assert reloaded["flow_contract"] == contract
    assert reloaded["flow_contract"]["roles"]["developer"]["manifest"]["mode"] == "write"
    assert reloaded["next_action"] == "architect"


def test_validate_flow_batch_rejects_tampered_contract_or_mismatch(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    plan = json.loads(
        (ledger_ops._records_root(root) / "plans" / f"{created['batch_id']}.json").read_text(
            encoding="utf-8"
        )
    )
    # Valid passes
    flow_execution.validate_flow_batch(created, plan)
    # Missing from plan fails
    plan_no_flow = copy.deepcopy(plan)
    plan_no_flow.pop("flow_contract")
    with pytest.raises(CoordinatorError, match="flow_contract"):
        flow_execution.validate_flow_batch(created, plan_no_flow)
    # Tampered digest fails
    tampered = copy.deepcopy(created)
    tampered["flow_contract"]["flow_name"] = "other"
    tampered_plan = copy.deepcopy(plan)
    tampered_plan["flow_contract"]["flow_name"] = "other"
    with pytest.raises(CoordinatorError, match="contract_sha256"):
        flow_execution.validate_flow_batch(tampered, tampered_plan)


def test_batch_create_releases_pin_on_ledger_failure(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    _seed_state(repo)
    with mock.patch.object(
        batch_workflow, "_write_record", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(RuntimeError, match="boom"):
            batch_workflow.create_batch(_create_batch_args(repo, wt))
    refs_dir = repo / ".harness/.sandboxes/resource-snapshots/refs"
    assert not refs_dir.exists() or list(refs_dir.glob("batch-*.json")) == []


def test_batch_create_without_flows_json_stays_legacy(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    _seed_state(repo)
    (repo / ".harness/flows.json").unlink()
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    assert "flow_contract" not in created
    assert "flow_state" not in created


def _approve_batch(repo: Path, batch_id: str) -> None:
    from datetime import UTC, datetime

    batch_workflow.approve_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=batch_id,
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="approved",
        )
    )


def _dispatch_args(
    repo: Path,
    batch_id: str,
    role: str,
    *,
    propose: bool = False,
    transition_digest: str | None = None,
    candidate_commit: str | None = None,
) -> argparse.Namespace:
    from datetime import UTC, datetime

    return argparse.Namespace(
        repo=str(repo),
        state_dir=None,
        batch=batch_id,
        role=role,
        runtime="codex",
        purpose="work",
        candidate_commit=candidate_commit,
        delta_review_of=None,
        model="test-model",
        effort="low",
        propose=propose,
        transition_digest=transition_digest,
        approved_by="alice" if not propose else None,
        approved_at=datetime.now(UTC).isoformat() if not propose else None,
        no_memory=True,
    )


def test_flow_developer_starts_without_architect_and_skips_skill_profiles(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import dispatch as dispatch_workflow

    repo, wt = flow_repo
    _seed_state(repo)
    # Write a live skill-profiles.json that must NOT leak into flow dispatches.
    _write_json(
        repo / ".harness/skill-profiles.json",
        {"version": 1, "profiles": {"developer": ["alpha"]}},
    )
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    _approve_batch(repo, created["batch_id"])

    proposal = dispatch_workflow.create_dispatch(
        _dispatch_args(repo, created["batch_id"], "developer", propose=True)
    )
    assert "skill_profile" not in proposal
    assert proposal["flow_stage"]["stage_id"] == "implement"
    assert proposal["flow_stage"]["profile"] == "dev"
    assert "flow_stage_sha256" in proposal["transition"]

    # Mutate flows.json before creating the dispatch: contract stays pinned.
    (repo / ".harness/flows.json").unlink()
    created_dispatch = dispatch_workflow.create_dispatch(
        _dispatch_args(
            repo,
            created["batch_id"],
            "developer",
            transition_digest=proposal["transition_digest"],
        )
    )
    brief = created_dispatch["brief"]
    assert "skill_profile" not in brief
    assert brief["flow_stage"]["stage_id"] == "implement"
    assert brief["accepted_design"] is None

    # A second open dispatch in the same flow batch is rejected (both via create_dispatch and guard).
    with pytest.raises(CoordinatorError, match="awaiting explicit approval"):
        dispatch_workflow.create_dispatch(
            _dispatch_args(repo, created["batch_id"], "developer", propose=True)
        )
    root = ledger_ops._state_root(argparse.Namespace(state_dir=None), repo)
    active_batch = ledger_ops._load_batch(root, created["batch_id"])
    with pytest.raises(CoordinatorError, match="open stage dispatch"):
        flow_execution.require_dispatch_allowed(active_batch, "developer", "work")


def test_apply_stage_profile_applies_pinned_and_resets_when_none(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.adapters import skill_session

    repo, wt = flow_repo
    _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    # Remove flows.json and mutate skill source after pinning.
    (repo / ".harness/flows.json").unlink()
    (repo / ".harness/skills/alpha/SKILL.md").write_text(
        _skill_text("alpha", "MUTATED"), encoding="utf-8"
    )
    # Apply dev profile from contract
    dev_stage = {
        "flow_name": "with_gate",
        "stage_id": "implement",
        "visit": 1,
        "role": "developer",
        "profile": "dev",
        "snapshot": created["flow_contract"]["profiles"]["dev"]["snapshot"],
        "links": created["flow_contract"]["profiles"]["dev"]["links"],
    }
    res = flow_execution.apply_stage_profile(repo, wt, {"flow_stage": dev_stage}, created)
    assert res is not None and res["status"] == "applied"
    skill_md = (wt / ".claude/skills/alpha/SKILL.md").read_text(encoding="utf-8")
    assert "Version 1." in skill_md
    # skill_session verifies matching flow stage
    skill_session.require_profile_settled(
        repo, wt, role_profile=False, expected_flow_stage=dev_stage
    )
    # Transitioning to a stage with profile=None resets the applied profile.
    none_stage = {
        "flow_name": "with_gate",
        "stage_id": "plan",
        "visit": 1,
        "role": "architect",
        "profile": None,
        "snapshot": None,
        "links": {},
    }
    with pytest.raises(skill_session.SkillSessionError, match="no profile"):
        skill_session.require_profile_settled(
            repo, wt, role_profile=False, expected_flow_stage=none_stage
        )
    reset_res = flow_execution.apply_stage_profile(
        repo, wt, {"flow_stage": none_stage}, created
    )
    assert reset_res is not None and reset_res["status"] == "reset"
    skill_session.require_profile_settled(
        repo, wt, role_profile=False, expected_flow_stage=none_stage
    )


def test_batches_with_different_flows_keep_separate_worktree_profiles(
    flow_repo: tuple[Path, Path], tmp_path: Path
) -> None:
    repo, backend_wt = flow_repo
    root = _seed_state(repo)
    _copy_role(repo, "qa")
    ui_wt = (tmp_path / "wt-ui").resolve()
    _git(repo, "worktree", "add", "-b", "feature/issue-1688-ui", str(ui_wt), "main")

    backend = batch_workflow.create_batch(
        _create_batch_args(repo, backend_wt, flow="builtin-backend")
    )
    ui = batch_workflow.create_batch(
        _create_batch_args(
            repo, ui_wt, flow="with_gate", ticket="#1688", branch="feature/issue-1688-ui"
        )
    )
    assert backend["flow_contract"]["profiles"] == {}
    assert set(ui["flow_contract"]["profiles"]) == {"dev", "review"}

    # The profile of the project flow stays inside its own worktree.
    dev = ui["flow_contract"]["profiles"]["dev"]
    ui_stage = {
        "flow_name": "with_gate",
        "stage_id": "implement",
        "visit": 1,
        "role": "developer",
        "profile": "dev",
        "snapshot": dev["snapshot"],
        "links": dev["links"],
    }
    applied = flow_execution.apply_stage_profile(repo, ui_wt, {"flow_stage": ui_stage}, ui)
    assert applied is not None and applied["status"] == "applied"
    skill = Path(".claude/skills/alpha/SKILL.md")
    assert (ui_wt / skill).is_file()
    assert not (backend_wt / skill).exists()

    # A stage without a profile in the built-in batch does not reset the other worktree.
    backend_stage = {
        "flow_name": "builtin-backend",
        "stage_id": "architect",
        "visit": 1,
        "role": "architect",
        "profile": None,
        "snapshot": None,
        "links": {},
    }
    flow_execution.apply_stage_profile(repo, backend_wt, {"flow_stage": backend_stage}, backend)
    assert (ui_wt / skill).is_file()

    # Closing the built-in batch keeps the snapshots the other batch holds.
    flow_execution.release_flow_pins(repo, backend)
    refs = repo / ".harness/.sandboxes/resource-snapshots/refs"
    assert (refs / f"{ui['batch_id']}.json").is_file()
    for created in (backend, ui):
        history._validate_batch_integrity(
            root, ledger_ops._load_batch(root, created["batch_id"])
        )


def test_batches_with_different_flows_hold_open_dispatches_at_the_same_time(
    flow_repo: tuple[Path, Path], tmp_path: Path
) -> None:
    from harness.orchestration.workflow import dispatch as dispatch_workflow

    repo, backend_wt = flow_repo
    root = _seed_state(repo)
    _copy_role(repo, "qa")
    ui_wt = (tmp_path / "wt-ui").resolve()
    _git(repo, "worktree", "add", "-b", "feature/issue-1688-ui", str(ui_wt), "main")
    batches = {
        "builtin-backend": _create_batch_args(repo, backend_wt, flow="builtin-backend"),
        "with_gate": _create_batch_args(
            repo, ui_wt, flow="with_gate", ticket="#1688", branch="feature/issue-1688-ui"
        ),
    }
    opened: dict[str, str] = {}
    for flow_name, args in batches.items():
        batch_id = batch_workflow.create_batch(args)["batch_id"]
        _approve_batch(repo, batch_id)
        proposal = dispatch_workflow.create_dispatch(
            _dispatch_args(repo, batch_id, role="architect", propose=True)
        )
        dispatch_workflow.create_dispatch(
            _dispatch_args(
                repo,
                batch_id,
                role="architect",
                propose=False,
                transition_digest=proposal["transition_digest"],
            )
        )
        opened[flow_name] = batch_id
    for flow_name, batch_id in opened.items():
        batch = ledger_ops._load_batch(root, batch_id)
        assert batch["flow_contract"]["flow_name"] == flow_name
        assert [entry["state"] for entry in batch["dispatches"]] == ["approved"]


def test_delivery_select_checkout_rejects_other_worktree_for_flow_stage(
    flow_repo: tuple[Path, Path], tmp_path: Path
) -> None:
    from harness.orchestration.workflow import delivery

    repo, wt = flow_repo
    other_wt = (tmp_path / "other-wt").resolve()
    other_wt.mkdir()
    head = _git(wt, "rev-parse", "HEAD")
    dispatch = {
        "role": "code-review",
        "branch": "feature/issue-1168-demo",
        "worktree": str(wt),
        "snapshot_commit": head,
        "candidate_commit": head,
        "review_base": head,
        "review_scope": [],
        "flow_stage": {
            "flow_name": "dev_review",
            "stage_id": "review",
            "visit": 1,
            "role": "code-review",
            "profile": "review",
            "snapshot": "0" * 64,
            "links": {},
        },
    }
    # Reject different --worktree
    with pytest.raises(CoordinatorError, match="batch worktree"):
        delivery._select_checkout(
            argparse.Namespace(worktree=str(other_wt), checkout=None), repo, dispatch
        )
    # Reject different --checkout
    with pytest.raises(CoordinatorError, match="batch worktree"):
        delivery._select_checkout(
            argparse.Namespace(worktree=None, checkout=str(other_wt)), repo, dispatch
        )
    # Default uses batch worktree without requiring --checkout
    launch = delivery._select_checkout(
        argparse.Namespace(worktree=None, checkout=None), repo, dispatch
    )
    assert Path(launch["worktree"]).resolve() == wt


def _gate_args(
    repo: Path,
    batch_id: str,
    outcome: str,
    *,
    approved_by: str = "alice",
) -> argparse.Namespace:
    from datetime import UTC, datetime

    return argparse.Namespace(
        repo=str(repo),
        state_dir=None,
        batch=batch_id,
        outcome=outcome,
        approved_by=approved_by,
        approved_at=datetime.now(UTC).isoformat(),
        note="gate decision",
    )


def test_flow_advance_transitions_gate_and_max_visits(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import auto_policy, batch_progress

    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    _approve_batch(repo, created["batch_id"])
    batch = ledger_ops._load_batch(root, created["batch_id"])

    # plan -> approve (gate)
    step1 = flow_execution.advance(batch, outcome="completed", dispatch_id="d1", moment="2026-12-23T12:00:00+00:00")
    assert step1["current_stage"] == "approve"
    assert batch["next_action"] == "flow-gate"
    # Policy actor cannot approve human gate
    with pytest.raises(CoordinatorError, match="policy"):
        flow_execution.decide_flow_gate(
            _gate_args(repo, created["batch_id"], "approved", approved_by="policy:auto")
        )
    # Persist gate state to test batch gate CLI handler & auto stop
    ledger = LifecycleLedger(root)
    ledger_ops._replace_record(ledger, BatchRecord.from_dict(batch))
    flow_stop = flow_execution.auto_stop_for_flow(batch)
    assert flow_stop is not None and flow_stop[:2] == (
        "no-automatic-route",
        "flow.human-approval",
    )
    derived = auto_policy.derive_stop(repo, root, core_config._config(repo), batch)
    assert derived is not None and derived.reason == "flow.human-approval"

    # Dispatch during gate is refused
    with pytest.raises(CoordinatorError, match="human-approval gate"):
        flow_execution.require_dispatch_allowed(batch, "developer", "work")

    # Human approves gate -> implement
    after_gate = flow_execution.decide_flow_gate(
        _gate_args(repo, created["batch_id"], "approved")
    )
    assert after_gate["flow_state"]["current_stage"] == "implement"
    assert after_gate["next_action"] == "developer"

    # implement -> review -> changes_requested -> implement -> review -> end
    flow_execution.advance(after_gate, outcome="completed", dispatch_id="d2", moment="2026-12-23T12:01:00+00:00")
    assert after_gate["flow_state"]["current_stage"] == "review"
    flow_execution.advance(after_gate, outcome="changes_requested", dispatch_id="d3", moment="2026-12-23T12:02:00+00:00")
    assert after_gate["flow_state"]["current_stage"] == "implement"
    assert after_gate["flow_state"]["visits"]["implement"] == 2
    flow_execution.advance(after_gate, outcome="completed", dispatch_id="d4", moment="2026-12-23T12:03:00+00:00")
    assert after_gate["flow_state"]["current_stage"] == "review"
    assert after_gate["flow_state"]["visits"]["review"] == 2
    end_res = flow_execution.advance(after_gate, outcome="completed", dispatch_id="d5", moment="2026-12-23T12:04:00+00:00")
    assert end_res["status"] == "completed"
    assert after_gate["state"] == "completed"
    assert "next_action" not in after_gate

    prog = batch_progress.batch_progress(after_gate)
    assert [s["status"] for s in prog["segments"]] == ["done", "done", "done", "done"]

    # Completing releases pin
    flow_execution.release_flow_pins(repo, after_gate)
    pin_file = repo / ".harness/.sandboxes/resource-snapshots/refs" / f"{created['batch_id']}.json"
    assert not pin_file.exists()


def test_flow_max_visits_exhausted_halts_and_stops_auto(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    batch = ledger_ops._load_batch(root, created["batch_id"])
    # dev_review starts at implement (visit 1, max 2)
    flow_execution.advance(batch, outcome="completed", dispatch_id="d1", moment="2026-12-23T12:00:00+00:00")
    flow_execution.advance(batch, outcome="changes_requested", dispatch_id="d2", moment="2026-12-23T12:01:00+00:00")
    flow_execution.advance(batch, outcome="completed", dispatch_id="d3", moment="2026-12-23T12:02:00+00:00")
    # Another changes_requested tries visit 3 on implement (max 2) -> halt!
    res = flow_execution.advance(batch, outcome="changes_requested", dispatch_id="d4", moment="2026-12-23T12:03:00+00:00")
    assert res["status"] == "halted"
    assert res["halt_reason"] == "max_visits_exhausted"
    assert batch["state"] == "blocked"
    assert "next_action" not in batch
    flow_stop = flow_execution.auto_stop_for_flow(batch)
    assert flow_stop is not None and flow_stop[:2] == (
        "budget-exhausted",
        "flow.max_visits",
    )
    with pytest.raises(CoordinatorError, match="not running"):
        flow_execution.require_dispatch_allowed(batch, "developer", "work")


def test_flow_gate_rejected_halts_run(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    _approve_batch(repo, created["batch_id"])
    batch = ledger_ops._load_batch(root, created["batch_id"])
    flow_execution.advance(batch, outcome="completed", dispatch_id="d1", moment="2026-12-23T12:00:00+00:00")
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch))

    halted = flow_execution.decide_flow_gate(
        _gate_args(repo, created["batch_id"], "rejected")
    )
    assert halted["flow_state"]["status"] == "halted"
    assert halted["flow_state"]["halt_reason"] == "terminal_halt"
    assert halted["state"] == "blocked"
    flow_stop = flow_execution.auto_stop_for_flow(halted)
    assert flow_stop is not None and flow_stop[:2] == (
        "no-automatic-route",
        "flow.halted",
    )


def test_flow_recovery_snapshots_and_monotonic_rewind(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.recovery_status import batch_state, resume
    from harness.orchestration.recovery_status.survey import Survey

    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    batch = ledger_ops._load_batch(root, created["batch_id"])

    # Deleting flows.json does not break recovery snapshot verification.
    (repo / ".harness/flows.json").unlink()
    flow_execution.verify_recovery_snapshots(repo, batch)

    # lifecycle_view carries flow summary; _next_transition names role stage.
    view = batch_state.lifecycle_view(batch)
    assert view["flow"]["flow_name"] == "with_gate"
    assert view["flow"]["status"] == "running"
    survey = Survey(repo, root, created["batch_id"])
    survey.batch = batch
    nxt = resume._next_transition(root, survey)
    assert nxt is not None and "dispatch propose" in nxt["command"]

    # Move to gate -> _next_transition returns batch gate command.
    flow_execution.advance(batch, outcome="completed", dispatch_id="d1", moment="2026-12-23T12:00:00+00:00")
    nxt_gate = resume._next_transition(root, survey)
    assert nxt_gate is not None and "batch gate" in nxt_gate["command"]

    # Advance to implement (visit 1 of 2), then rewind cannot skip to unreached 'review'.
    flow_execution.advance(batch, outcome="approved", dispatch_id=None, moment="2026-12-23T12:01:00+00:00")
    with pytest.raises(CoordinatorError, match="unreached"):
        flow_execution.prepare_rewind(batch, "review", moment="2026-12-23T12:02:00+00:00")

    # Rewind to implement consumes visit 2 monotonically.
    next_act = flow_execution.prepare_rewind(batch, "implement", moment="2026-12-23T12:02:00+00:00")
    assert next_act == "developer"
    assert batch["flow_state"]["visits"]["implement"] == 2
    # A second rewind to implement is refused because max_visits=2 is exhausted.
    with pytest.raises(CoordinatorError, match="visit budget exhausted"):
        flow_execution.prepare_rewind(batch, "implement", moment="2026-12-23T12:03:00+00:00")

    # Halted batch cannot resume-stop.
    flow_execution.advance(batch, outcome="blocked", dispatch_id="d2", moment="2026-12-23T12:04:00+00:00")
    with pytest.raises(CoordinatorError, match="halted flow batch"):
        flow_execution.check_resume_allowed(batch)

    # Corrupt snapshot -> fail-closed recovery.
    dev_snap = batch["flow_contract"]["profiles"]["dev"]["snapshot"]
    snap_dir = repo / ".harness/.sandboxes/resource-snapshots" / dev_snap
    (snap_dir / "skills/alpha").chmod(0o755)
    (snap_dir / "skills/alpha/SKILL.md").chmod(0o644)
    (snap_dir / "skills/alpha/SKILL.md").unlink()
    with pytest.raises(CoordinatorError, match="not intact"):
        flow_execution.verify_recovery_snapshots(repo, batch)


def test_legacy_batch_not_migrated_and_supersedes_rejects_flow(
    flow_repo: tuple[Path, Path],
) -> None:
    from datetime import UTC, datetime
    from harness.orchestration.coordinator_cli import build_parser

    repo, wt = flow_repo
    root = _seed_state(repo)
    saved_flows = (repo / ".harness/flows.json").read_text(encoding="utf-8")
    (repo / ".harness/flows.json").unlink()

    # Create legacy batch without flows.json.
    legacy = batch_workflow.create_batch(_create_batch_args(repo, wt))
    assert "flow_contract" not in legacy

    # Restore flows.json afterwards: legacy batch stays valid and non-migrated.
    (repo / ".harness/flows.json").write_text(saved_flows, encoding="utf-8")
    reloaded = ledger_ops._load_batch(root, legacy["batch_id"])
    history._validate_batch_integrity(root, reloaded)
    assert "flow_contract" not in reloaded

    # Abandon legacy batch, then verify --supersedes rules.
    batch_workflow.abandon_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=legacy["batch_id"],
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            reason="dead end",
        )
    )
    # Explicit --flow on legacy supersede is rejected.
    sup_args = _create_batch_args(repo, wt, flow="dev_review")
    sup_args.supersedes = legacy["batch_id"]
    sup_args.approved_by = "alice"
    sup_args.approved_at = datetime.now(UTC).isoformat()
    with pytest.raises(CoordinatorError, match="legacy batch"):
        batch_workflow.create_batch(sup_args)

    # CLI rewind parser accepts custom flow stage names (no rigid choices).
    from harness.orchestration import coordinator
    from harness.orchestration.core import constants

    parser = build_parser(coordinator, constants)
    parsed = parser.parse_args(
        [
            "batch",
            "rewind",
            "--batch",
            legacy["batch_id"],
            "--to",
            "custom_stage",
            "--approved-by",
            "alice",
            "--approved-at",
            datetime.now(UTC).isoformat(),
            "--note",
            "rewind",
        ]
    )
    assert parsed.to == "custom_stage"


def test_crlf_skill_frontmatter_is_accepted_on_pin() -> None:
    from harness.health.project_files import frontmatter_text_metadata

    name, description = frontmatter_text_metadata(
        "---\r\nname: alpha\r\ndescription: Windows CRLF skill.\r\n---\r\n# alpha\r\n",
        "skills/alpha/SKILL.md",
    )
    assert (name, description) == ("alpha", "Windows CRLF skill.")


def _latest_audit_decision(root: Path, batch_id: str, decision_name: str) -> JsonObject:
    audit_dir = ledger_ops._records_root(root) / "audit"
    matches: list[JsonObject] = []
    for path in sorted(audit_dir.glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        details = rec.get("details")
        if (
            isinstance(details, dict)
            and details.get("path") == f"batches/{batch_id}.json"
            and isinstance(details.get("decision"), dict)
            and details["decision"].get("decision") == decision_name
        ):
            matches.append(details["decision"])
    assert matches, f"no audit decision {decision_name!r} recorded for {batch_id}"
    return matches[-1]


def test_resolve_role_report_outcome_and_decision_context(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    batch = ledger_ops._load_batch(root, created["batch_id"])
    dispatch = {"dispatch_id": "dispatch-1", "role": "developer", "candidate_commit": "a" * 40}

    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "completed"}, "accept"
        )
        == "completed"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "completed"}, "override-warning"
        )
        == "completed"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "blocked"}, "accept-conditional"
        )
        == "completed"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "blocked"}, "block"
        )
        == "blocked"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "failed"}, "fail"
        )
        == "failed"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "completed"}, "retry"
        )
        == "changes_requested"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "blocked"}, "retry"
        )
        == "stage_retry"
    )
    assert (
        flow_execution.resolve_role_report_outcome(
            batch, dispatch, {"outcome": "failed"}, "retry"
        )
        == "stage_retry"
    )

    ctx = flow_execution.build_decision_context(
        batch,
        decision="flow-gate",
        gate_kind="human-approval",
        gate_name="human-approval",
        stage_id="plan",
        visit=1,
        outcome="approved",
        timestamp="2026-12-25T12:00:00+00:00",
        identity_kind="human",
        identity_name="alice",
        dispatch_id=None,
        to_stage="approve",
        candidate_commit="a" * 40,
        note="ok",
    )
    assert ctx["decision"] == "flow-gate"
    assert ctx["gate"] == {
        "kind": "human-approval",
        "name": "human-approval",
        "stage_id": "plan",
        "visit": 1,
    }
    assert ctx["outcome"] == "approved"
    assert ctx["timestamp"] == "2026-12-25T12:00:00+00:00"
    assert ctx["identity"] == {"kind": "human", "name": "alice", "dispatch_id": None}
    assert ctx["run_context"]["batch_id"] == batch["batch_id"]
    assert ctx["run_context"]["flow_name"] == "with_gate"
    assert ctx["run_context"]["contract_sha256"] == batch["flow_contract"]["contract_sha256"]
    assert ctx["run_context"]["from_stage"] == "plan"
    assert ctx["run_context"]["to_stage"] == "approve"
    assert ctx["run_context"]["visit"] == 1
    assert ctx["run_context"]["stage_retry"] == 0
    assert ctx["run_context"]["candidate_commit"] == "a" * 40


def test_flow_gate_records_structured_decision_context_and_packet(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import decisions

    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    _approve_batch(repo, created["batch_id"])
    batch = ledger_ops._load_batch(root, created["batch_id"])
    flow_execution.advance(
        batch, outcome="completed", dispatch_id="d1", moment="2026-12-25T12:00:00+00:00"
    )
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
    assert packet["stage_id"] == "approve"
    assert packet["gate"]["kind"] == "human-approval"
    assert packet["gate"]["name"] == "human-approval"
    assert "batch gate" in packet["next_command"]
    assert packet["run_context"]["flow_name"] == "with_gate"

    after = flow_execution.decide_flow_gate(
        _gate_args(repo, created["batch_id"], "approved")
    )
    hist = after["flow_state"]["history"][-1]
    coord = after["coordinator_decisions"][-1]
    audit = _latest_audit_decision(root, created["batch_id"], "flow-gate")

    for rec in (hist, coord, audit):
        assert rec["decision"] == "flow-gate"
        assert rec["gate"] == {
            "kind": "human-approval",
            "name": "human-approval",
            "stage_id": "approve",
            "visit": 1,
        }
        assert rec["timestamp"] == coord["approved_at"]
        assert rec["identity"] == {"kind": "human", "name": "alice", "dispatch_id": None}
        assert rec["run_context"]["batch_id"] == created["batch_id"]
        assert rec["run_context"]["flow_name"] == "with_gate"
        assert rec["run_context"]["from_stage"] == "approve"
        assert rec["run_context"]["to_stage"] == "implement"


def test_flow_rewind_records_decision_context_in_recovery_evidence(
    flow_repo: tuple[Path, Path],
) -> None:
    from datetime import UTC, datetime
    from harness.orchestration.workflow import recovery

    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt, flow="with_gate"))
    _approve_batch(repo, created["batch_id"])
    batch = ledger_ops._load_batch(root, created["batch_id"])
    flow_execution.advance(
        batch, outcome="completed", dispatch_id="d1", moment="2026-12-25T12:00:00+00:00"
    )
    flow_execution.advance(
        batch, outcome="approved", dispatch_id=None, moment="2026-12-25T12:01:00+00:00"
    )
    ledger_ops._replace_record(LifecycleLedger(root), BatchRecord.from_dict(batch))

    rewound = recovery.rewind_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=created["batch_id"],
            to="implement",
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="retry implementation after plan review",
        )
    )
    event = rewound["event"]
    flow_decision = event["evidence"]["flow_decision"]
    assert flow_decision["decision"] == "rewind"
    assert flow_decision["gate"]["kind"] == "recovery"
    assert flow_decision["gate"]["name"] == "rewind"
    assert flow_decision["identity"]["kind"] == "human"
    assert flow_decision["identity"]["name"] == "alice"
    assert flow_decision["run_context"]["to_stage"] == "implement"
    assert flow_decision["run_context"]["visit"] == 2
    reloaded = ledger_ops._load_batch(root, created["batch_id"])
    assert reloaded["coordinator_decisions"][-1]["run_context"] == flow_decision["run_context"]
    assert reloaded["flow_state"]["history"][-1]["gate"] == flow_decision["gate"]


def test_decide_batch_flow_records_structured_audit_context(
    flow_repo: tuple[Path, Path],
) -> None:
    from datetime import UTC, datetime
    from harness.orchestration.workflow import decisions, dispatch as dispatch_workflow, reports

    repo, wt = flow_repo
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    _approve_batch(repo, created["batch_id"])
    proposal = dispatch_workflow.create_dispatch(
        _dispatch_args(repo, created["batch_id"], "developer", propose=True)
    )
    created_dispatch = dispatch_workflow.create_dispatch(
        _dispatch_args(
            repo,
            created["batch_id"],
            "developer",
            transition_digest=proposal["transition_digest"],
        )
    )
    dispatch_id = created_dispatch["dispatch_id"]
    plan_entry_id = created_dispatch["brief"]["commit_plan"][0]["id"]
    (wt / "feature.txt").write_text("demo\n", encoding="utf-8")
    _git(wt, "add", "feature.txt")
    _git(wt, "commit", "-m", "feat: demo change")
    head = _git(wt, "rev-parse", "HEAD")
    # Transition dispatch + batch entry to dispatched/working as delivery does.
    batch_now = ledger_ops._load_batch(root, created["batch_id"])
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
    ledger_ops._replace_record(
        LifecycleLedger(root),
        __import__(
            "harness.orchestration.ledger.lifecycle", fromlist=["DispatchStatusRecord"]
        ).DispatchStatusRecord.from_dict(status),
    )
    report_path = repo / ".harness/.sandboxes/scratch/inbox" / f"{dispatch_id}.json"
    _write_json(
        report_path,
        {
            "dispatch_id": dispatch_id,
            "ticket": "#1168",
            "role": "developer",
            "outcome": "completed",
            "output": "implemented",
            "commit_sha": head,
            "changed_files": ["feature.txt"],
            "commit_map": [{"commit_sha": head, "plan_entry_id": plan_entry_id}],
            "checks_run": [{"command": "true", "result": "pass", "evidence": "ok"}],
            "risks": {"status": "none", "details": ""},
            "blockers": {"status": "none", "details": ""},
            "next_coordinator_action": "review",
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

    decided = decisions.decide_batch(
        argparse.Namespace(
            repo=str(repo),
            state_dir=None,
            batch=created["batch_id"],
            decision="accept",
            approved_by="alice",
            approved_at=datetime.now(UTC).isoformat(),
            note="looks good",
            reason=None,
            reason_category=None,
            retry_role=None,
            narrowed=False,
            carry_incomplete=False,
            findings_file=None,
            commit_plan_file=None,
        )
    )
    hist = decided["flow_state"]["history"][-1]
    coord = decided["coordinator_decisions"][-1]
    audit = _latest_audit_decision(root, created["batch_id"], "accept")

    for rec in (hist, coord, audit):
        assert rec["decision"] == "accept"
        assert rec["gate"] == {
            "kind": "role-report",
            "name": "developer",
            "stage_id": "implement",
            "visit": 1,
        }
        assert rec["timestamp"] == coord["approved_at"]
        assert rec["identity"] == {
            "kind": "human",
            "name": "alice",
            "dispatch_id": dispatch_id,
        }
        assert rec["run_context"]["from_stage"] == "implement"
        assert rec["run_context"]["to_stage"] == "review"
        assert rec["run_context"]["batch_id"] == created["batch_id"]


def _mutation_flow(repo: Path, mode: str | None) -> None:
    """Point the default flow at one ``mutation-qa`` stage and set the project mutation mode."""
    _copy_role(repo, "mutation-qa")
    config = json.loads((repo / ".harness/orchestration.json").read_text(encoding="utf-8"))
    config["assignment_plans"]["mutation-qa"] = copy.deepcopy(
        config["assignment_plans"]["code-review"]
    )
    config["provider_profiles"]["local"]["capabilities"].append("independent-verification")
    _write_json(repo / ".harness/orchestration.json", config)
    flows = json.loads((repo / ".harness/flows.json").read_text(encoding="utf-8"))
    flows["flows"]["dev_review"] = {
        "start": "mutate",
        "stages": {
            "mutate": {
                "kind": "role",
                "role": "mutation-qa",
                "on": {"completed": "end", "blocked": "halt", "failed": "halt"},
            }
        },
    }
    _write_json(repo / ".harness/flows.json", flows)
    if mode is not None:
        project = json.loads((repo / ".harness/project.json").read_text(encoding="utf-8"))
        project["quality_metrics"] = {"mutation": {"mode": mode}}
        _write_json(repo / ".harness/project.json", project)


def test_a_mutation_stage_of_a_flow_needs_the_frozen_policy(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import dispatch as dispatch_workflow

    repo, wt = flow_repo
    _mutation_flow(repo, None)
    _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    _approve_batch(repo, created["batch_id"])

    with pytest.raises(CoordinatorError, match="froze no mutation policy"):
        dispatch_workflow.create_dispatch(
            _dispatch_args(repo, created["batch_id"], "mutation-qa", propose=True)
        )


def test_a_flow_batch_freezes_the_mutation_policy_beside_its_contract(
    flow_repo: tuple[Path, Path],
) -> None:
    from harness.orchestration.workflow import dispatch as dispatch_workflow

    repo, wt = flow_repo
    _mutation_flow(repo, "advisory")
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))

    batch = ledger_ops._load_batch(root, created["batch_id"])
    history._validate_batch_integrity(root, batch)
    assert batch["flow_contract"]["stages"]["mutate"]["role"] == "mutation-qa"
    assert batch["mutation_policy"]["mode"] == "advisory"
    # The phase still needs an accepted qa of the same candidate, as it does without a flow.
    _approve_batch(repo, created["batch_id"])
    with pytest.raises(CoordinatorError, match="accepted green QA evidence"):
        dispatch_workflow.create_dispatch(
            _dispatch_args(repo, created["batch_id"], "mutation-qa", propose=True)
        )


def test_a_refused_mutation_policy_stops_the_batch_before_the_flow_is_pinned(
    flow_repo: tuple[Path, Path],
) -> None:
    repo, wt = flow_repo
    _seed_state(repo)

    with (
        mock.patch.object(
            mutation_phase,
            "freeze_policy",
            side_effect=CoordinatorError("broken policy", remedy="fix it"),
        ),
        mock.patch.object(flow_execution, "pin_flow_contract") as pin,
        pytest.raises(CoordinatorError, match="broken policy"),
    ):
        batch_workflow.create_batch(_create_batch_args(repo, wt))

    pin.assert_not_called()


def _role_stage(role: str, purpose: str | None = None, **on: str) -> JsonObject:
    stage: JsonObject = {"kind": "role", "role": role, "max_visits": 2, "on": on}
    return stage if purpose is None else {**stage, "purpose": purpose}


_PUBLISH = _role_stage("developer", "publish", completed="end")
_GUARDED: JsonObject = {
    "implement": _role_stage("developer", completed="check"),
    "check": _role_stage("qa", completed="mutate"),
    "mutate": _role_stage("mutation-qa", completed="ship", changes_requested="implement"),
    "ship": _PUBLISH,
}


def _publishing_flow(repo: Path, mode: str | None, stages: JsonObject) -> None:
    """Make ``stages`` the default flow of a project whose mutation mode is ``mode``."""
    _mutation_flow(repo, mode)
    _copy_role(repo, "qa")
    flows = json.loads((repo / ".harness/flows.json").read_text(encoding="utf-8"))
    # The profile gives the batch a snapshot to pin, so a refusal can prove that it pinned none.
    implement = {**cast(JsonObject, stages["implement"]), "profile": "dev"}
    flows["flows"]["dev_review"] = {
        "start": "implement",
        "stages": {**stages, "implement": implement},
    }
    _write_json(repo / ".harness/flows.json", flows)


@pytest.mark.parametrize("mode", ["advisory", "blocking"])
@pytest.mark.parametrize(
    "stages",
    [
        pytest.param(
            {
                "implement": _role_stage("developer", completed="check"),
                "check": _role_stage("qa", completed="ship"),
                "ship": _PUBLISH,
            },
            id="no-mutation-stage",
        ),
        pytest.param(
            {
                **_GUARDED,
                "mutate": _role_stage("mutation-qa", completed="confirm"),
                "confirm": {
                    "kind": "gate",
                    "gate": "human-approval",
                    "max_visits": 2,
                    "on": {"approved": "ship", "rejected": "fix"},
                },
                "fix": _role_stage("developer", completed="ship"),
            },
            id="fix-after-the-mutation-stage",
        ),
    ],
)
def test_a_flow_that_publishes_past_the_mutation_phase_is_refused_at_create(
    flow_repo: tuple[Path, Path], mode: str, stages: JsonObject
) -> None:
    repo, wt = flow_repo
    _publishing_flow(repo, mode, stages)
    root = _seed_state(repo)

    with pytest.raises(CoordinatorError, match="flow 'dev_review'.*'ship'.*mutation-qa") as refused:
        batch_workflow.create_batch(_create_batch_args(repo, wt))

    assert "quality_metrics.mutation" in str(refused.value.remedy)
    assert not list((ledger_ops._records_root(root) / "batches").glob("*.json"))
    refs = repo / ".harness/.sandboxes/resource-snapshots/refs"
    assert not refs.is_dir() or not list(refs.iterdir())


@pytest.mark.parametrize(
    ("mode", "stages"),
    [
        pytest.param("blocking", _GUARDED, id="every-path-is-guarded"),
        pytest.param(
            "blocking",
            {"implement": _role_stage("developer", completed="end")},
            id="no-publish-stage",
        ),
        pytest.param(
            "off",
            {"implement": _role_stage("developer", completed="ship"), "ship": _PUBLISH},
            id="mode-off",
        ),
    ],
)
def test_a_flow_that_the_mutation_policy_allows_is_created(
    flow_repo: tuple[Path, Path], mode: str, stages: JsonObject
) -> None:
    repo, wt = flow_repo
    _publishing_flow(repo, mode, stages)
    _seed_state(repo)

    created = batch_workflow.create_batch(_create_batch_args(repo, wt))

    assert set(created["flow_contract"]["stages"]) == set(stages)


def _at_ship(flow_repo: tuple[Path, Path]) -> JsonObject:
    """A batch that reached ``ship``, a publish stage without ``max_visits`` outside every cycle."""
    repo, wt = flow_repo
    ship: JsonObject = {**_PUBLISH}
    del ship["max_visits"]
    _publishing_flow(repo, "blocking", {**_GUARDED, "ship": ship})
    root = _seed_state(repo)
    created = batch_workflow.create_batch(_create_batch_args(repo, wt))
    batch = ledger_ops._load_batch(root, created["batch_id"])
    for number in range(3):
        _complete(batch, f"d{number}")
    assert batch["flow_state"]["current_stage"] == "ship"
    return batch


def _complete(batch: JsonObject, dispatch_id: str) -> JsonObject:
    return flow_execution.advance(
        batch, outcome="completed", dispatch_id=dispatch_id, moment="2026-12-29T12:00:00+00:00"
    )


def _rewind_to(batch: JsonObject, stage_id: str) -> str:
    return flow_execution.prepare_rewind(batch, stage_id, moment="2026-12-29T12:30:00+00:00")


def test_a_stage_outside_every_cycle_is_entered_again_after_a_rewind(
    flow_repo: tuple[Path, Path],
) -> None:
    batch = _at_ship(flow_repo)

    assert _rewind_to(batch, "mutate") == "mutation-qa"
    result = _complete(batch, "d3")

    assert (result["status"], result["current_stage"]) == ("running", "ship")
    assert batch["flow_state"]["visits"] == {"implement": 1, "check": 1, "mutate": 2, "ship": 2}


def test_rewinds_stay_finite(flow_repo: tuple[Path, Path]) -> None:
    batch = _at_ship(flow_repo)
    with pytest.raises(CoordinatorError, match=r"'ship': visit budget exhausted \(1/1\)"):
        _rewind_to(batch, "ship")

    _rewind_to(batch, "mutate")
    _complete(batch, "d3")

    with pytest.raises(CoordinatorError, match=r"'mutate': visit budget exhausted \(2/2\)"):
        _rewind_to(batch, "mutate")


def test_a_stage_on_a_cycle_keeps_its_limit_after_a_rewind(flow_repo: tuple[Path, Path]) -> None:
    batch = _at_ship(flow_repo)
    _rewind_to(batch, "mutate")
    _complete(batch, "d3")
    _rewind_to(batch, "check")

    result = _complete(batch, "d4")

    assert (result["status"], result["halt_reason"]) == ("halted", "max_visits_exhausted")
    assert result["halt_details"]["stage_id"] == "mutate"


@pytest.mark.parametrize(
    ("target", "kept"),
    [("implement", []), ("check", ["implement"]), ("mutate", ["implement", "check"])],
)
def test_a_rewind_keeps_the_evidence_of_the_stages_that_led_to_its_target(
    flow_repo: tuple[Path, Path], target: str, kept: list[str]
) -> None:
    batch = _at_ship(flow_repo)
    stages = ["implement", "check", "mutate"]
    state = batch["flow_state"]
    state["delivery_evidence"] = [
        {"stage_id": stage_id, "visit": 1, "dispatch_id": f"d{number}"}
        for number, stage_id in enumerate(stages)
    ]

    superseded = flow_execution.supersede_delivery_evidence(
        batch, reason="rewind", target_stage=target
    )

    archived = stages[len(kept) :]
    assert [item["stage_id"] for item in state["delivery_evidence"]] == kept
    assert [item["stage_id"] for item in state["superseded_delivery_evidence"]] == archived
    assert superseded == [f"d{stages.index(stage_id)}" for stage_id in archived]
