"""The diagnostician role contract and the bugfix exception to the architect rule in the shipped
documents (ADR 0052, section 2; DoD 4)."""

from __future__ import annotations

from pathlib import Path

from harness.orchestration.core.constants import (
    NEXT_ACTION_DISPATCH_ROLE,
    PLANNING_ROLES,
    WORKER_ROLES_REQUIRING_ISSUE_WORKTREE,
)

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "harness" / "orchestration" / "roles"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_diagnostician_manifest_is_a_writer_that_plans_a_bugfix_batch() -> None:
    manifest = _text(ROLES / "diagnostician.md")

    assert manifest.startswith("---\nname: diagnostician\nmode: write\n")
    assert NEXT_ACTION_DISPATCH_ROLE["diagnose"] == "diagnostician"
    assert "diagnostician" in PLANNING_ROLES
    assert "diagnostician" in WORKER_ROLES_REQUIRING_ISSUE_WORKTREE


def test_the_diagnostician_contract_names_both_routes_and_every_report_field() -> None:
    manifest = _text(ROLES / "diagnostician.md")

    assert "`rca::done`" in manifest
    assert "`/diagnosing-bugs`" in manifest
    for field in (
        "`red_test",
        "`root_cause",
        "`commit_plan`",
        "`context_seeds`",
        "`test_paths`",
    ):
        assert field in manifest, field


def test_the_documents_describe_the_bugfix_exception_to_the_architect_rule() -> None:
    documents = {
        "playbook": _text(ROOT / "harness" / "orchestration" / "playbook.md"),
        "architect": _text(ROLES / "architect.md"),
        "skill": _text(
            ROOT
            / "skills"
            / "first-party"
            / "engineering"
            / "diagnosing-bugs"
            / "SKILL.md"
        ),
    }

    for name, text in documents.items():
        assert "bugfix batch" in text, name
        assert "diagnostician" in text, name
    assert "batch red-test" in documents["playbook"]
    assert "`diagnose-retry`" in documents["playbook"]
    assert "`cause-confirmation-required`" in documents["playbook"]
    assert "--ticket-rca-file" in documents["playbook"]
