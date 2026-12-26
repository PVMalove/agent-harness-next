"""Контракты встроенных read-only ролей осей ревью: Standards, Spec, Unslop (#1173)."""

from __future__ import annotations

from pathlib import Path

from harness import builtin_flows
from harness.orchestration import contract, operational_guards, runtime_attestation
from harness.orchestration.core import constants, role_compatibility
from harness.orchestration.core.system_fields import load_registry
from harness.orchestration.workflow import recovery

ROOT = Path(__file__).resolve().parents[2]
ROLES_DIR = ROOT / "harness" / "orchestration" / "roles"


def test_axis_role_manifests_load_and_stay_read_only() -> None:
    expected_roles = ("review-standards", "review-spec", "review-unslop")
    assert constants.REVIEW_AXES == ("standards", "spec", "unslop")
    assert constants.REVIEW_AXIS_ROLES == expected_roles
    assert constants.REVIEW_ROLES == ("code-review", *expected_roles)
    assert constants.AXIS_BY_ROLE == {
        "review-standards": "standards",
        "review-spec": "spec",
        "review-unslop": "unslop",
    }
    assert constants.VISUAL_EVIDENCE_SOURCES == (
        "playwright",
        "browser-mcp",
        "screenshot-artifact",
        "devtools",
    )
    assert constants.FORBIDDEN_AGGREGATE_SCORE_KEYS == frozenset(
        {"score", "aggregate_score", "overall_score", "total_score", "combined_severity"}
    )
    assert constants.REVIEW_GATE_OUTCOMES == (
        "approved",
        "changes_requested",
        "changes_requested_unslop",
        "blocked",
    )

    for role_name in expected_roles:
        path = ROLES_DIR / f"{role_name}.md"
        assert path.is_file(), f"missing manifest: {path}"
        manifest = contract.load_role_manifest(path)
        assert contract.validate_role_manifest_data(manifest, role_name, path.name) == []
        assert manifest["name"] == role_name
        assert manifest["mode"] == "read-only"
        assert manifest["required_capabilities"] == ["code-review"]
        if role_name == "review-unslop":
            assert manifest["required_resources"] == ["skill:unslop"]
        else:
            assert "required_resources" not in manifest


def test_review_unslop_manifest_states_read_only_priority_and_evidence_rules() -> None:
    text = (ROLES_DIR / "review-unslop.md").read_text(encoding="utf-8")
    for required in (
        "read-only",
        "definition_of_done",
        "prohibited_changes",
        "applicability",
        "skip_justification",
        "visual_evidence",
        "candidate_commit",
        "not applicable — read-only role",
    ):
        assert required in text


def test_axis_roles_registered_in_orchestration_classes_and_registry() -> None:
    registry = load_registry()
    assert tuple(registry.fields["review.axis"].values) == constants.REVIEW_AXES
    assert (
        tuple(registry.fields["review.visual_evidence_source"].values)
        == constants.VISUAL_EVIDENCE_SOURCES
    )
    assert (
        tuple(registry.fields["flow.review_gate_outcome"].values)
        == constants.REVIEW_GATE_OUTCOMES
    )
    assert "review_axis" in constants.REPORT_OPTIONAL_FIELDS

    for role_name in constants.REVIEW_AXIS_ROLES:
        assert role_name in registry.fields["pipeline.role"].values
        assert role_name in constants.WORKER_ROLES_REQUIRING_ISSUE_WORKTREE
        assert role_name in runtime_attestation.WORKER_ROLES_REQUIRING_ISSUE_WORKTREE
        assert role_name in constants.BLOCK_BYPASS_STAGES
        assert role_name in constants.CARRIED_ITEM_BRIEF_ROLES["incomplete-item"]
        assert constants.INCOMPLETE_ITEM_TARGET_ROLES[role_name] == (role_name,)
        assert role_name in operational_guards.KEYED_READ_ONLY_ROLES
        assert role_name in role_compatibility.STANDARD_CONTEXT_PACKAGE_ROLES
        assert role_name in contract.FOCUSED_GATE_WORK_ROLES
        assert role_name in contract.REPO_MAP_POLICY_ROLES
        assert contract.PROFILE_FIELD_BY_ROLE[role_name] == "review"
        assert recovery.STAGE_RANKS[role_name] == recovery.STAGE_RANKS["code-review"]

    for writer_role in constants.BATCH_WRITER_ROLES:
        assert writer_role in constants.CARRIED_ITEM_BRIEF_ROLES["review-finding"]


def test_existing_code_review_and_builtin_backend_stay_intact() -> None:
    code_review = contract.load_role_manifest(ROLES_DIR / "code-review.md")
    assert code_review["mode"] == "read-only"
    assert code_review["required_capabilities"] == ["code-review"]
    assert "required_resources" not in code_review
    assert set(code_review["risk_triggers"]) == contract.CODE_REVIEW_REQUIRED_RISK_TRIGGERS

    flow = builtin_flows.get_builtin_flow("builtin-backend")
    stage_roles = {
        stage["role"]
        for stage in flow["stages"].values()
        if stage.get("kind") == "role"
    }
    assert "code-review" in stage_roles
    assert not (stage_roles & set(constants.REVIEW_AXIS_ROLES))
