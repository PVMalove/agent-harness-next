"""Tests for flow graph execution in the orchestrator (#1168)."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from pathlib import Path
from unittest import mock

import pytest

from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.ledger import (
    BatchRecord,
    LifecycleLedger,
    PlanRecord,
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
