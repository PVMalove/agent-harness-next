"""Contracts for the built-in frontend-developer writer role (#1172)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.builtin_flows import BUILTIN_BACKEND_FLOW_NAME, get_builtin_flow
from harness.orchestration.contract import (
    ContractError,
    load_role_manifest,
    resolve_assignment,
)
from harness.orchestration.core.constants import (
    BATCH_WRITER_ROLES,
    ISSUE_WORKTREE_WRITER_ROLES,
    RISK_ASSESSED_ROLES,
    SPECIALIST_WRITER_ROLES,
    WORKER_ROLES_REQUIRING_ISSUE_WORKTREE,
    dispatch_role_for_action,
)
from harness.orchestration.core.role_compatibility import (
    STANDARD_CONTEXT_PACKAGE_ROLES,
)
from harness.orchestration.workflow.recovery import STAGE_RANKS

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "harness/orchestration/roles"


def test_frontend_developer_manifest_contract() -> None:
    path = ROLES / "frontend-developer.md"
    assert path.is_file()

    manifest = load_role_manifest(path)
    assert manifest["name"] == "frontend-developer"
    assert manifest["mode"] == "write"
    assert manifest["required_capabilities"] == ["frontend-development"]
    assert manifest["required_resources"] == ["skill:modern-web-guidance"]
    assert manifest["risk_triggers"] == [
        "api-public-contract",
        "authorization-security",
    ]

    body = " ".join(path.read_text(encoding="utf-8").split())
    assert "`common.md`" in body
    assert "`--writer-role frontend-developer`" in body
    assert "modern-web-guidance" in body
    assert "$HARNESS_MWG_CLI" in body
    assert "npx" in body and "@latest" in body
    assert "blocked" in body


def test_frontend_developer_joins_every_writer_role_class() -> None:
    assert "frontend-developer" in SPECIALIST_WRITER_ROLES
    assert "frontend-developer" in BATCH_WRITER_ROLES
    assert "frontend-developer" in ISSUE_WORKTREE_WRITER_ROLES
    assert "frontend-developer" in WORKER_ROLES_REQUIRING_ISSUE_WORKTREE
    assert "frontend-developer" in RISK_ASSESSED_ROLES
    assert "frontend-developer" in STANDARD_CONTEXT_PACKAGE_ROLES
    assert "frontend-developer" in STAGE_RANKS
    assert (
        dispatch_role_for_action({"writer_role": "frontend-developer"}, "developer")
        == "frontend-developer"
    )


def test_backend_only_profile_is_rejected_for_frontend_developer() -> None:
    role = load_role_manifest(ROLES / "frontend-developer.md")
    config = {
        "provider_profiles": {
            "backend-only": {
                "capabilities": ["backend-development"],
                "fallback": [],
                "known_limitations": [],
            }
        },
        "assignment_plans": {
            "frontend-developer": {
                "transport": "external",
                "write_paths": ["**"],
                "default_runtime": "claude",
                "runtimes": {
                    "claude": {
                        "profiles": ["backend-only"],
                        "model": "claude-sonnet-5-5",
                        "effort": "high",
                    }
                },
            }
        },
    }
    with pytest.raises(ContractError, match="incompatible with role 'frontend-developer'"):
        resolve_assignment(config, role, "frontend-developer", "claude")


def test_backend_developer_and_builtin_backend_flow_remain_unchanged() -> None:
    developer = load_role_manifest(ROLES / "developer.md")
    assert developer["name"] == "developer"
    assert developer["mode"] == "write"
    assert developer["required_capabilities"] == ["backend-development"]
    assert "required_resources" not in developer

    backend_flow = get_builtin_flow(BUILTIN_BACKEND_FLOW_NAME)
    stage_roles = {
        stage["role"] for stage in backend_flow["stages"].values() if "role" in stage
    }
    assert "developer" in stage_roles
    assert "frontend-developer" not in stage_roles
