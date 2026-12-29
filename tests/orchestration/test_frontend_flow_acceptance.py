"""Controlled end-to-end acceptance tests for the frontend flow lifecycle (#1177)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import cast

import pytest

from harness import flows
from harness.adapters import worktree_profile_lock as profile_lock
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import ledger_ops
from harness.orchestration.workflow import decisions, flow_execution, integration
from tests.orchestration import _frontend_flow_fixture as fx

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def _snapshot_provenance(env: fx.ControlledEnv, snapshot_id: str) -> JsonObject:
    path = env.repo / profile_lock.SNAPSHOTS_REL / snapshot_id / profile_lock.PROVENANCE_NAME
    return cast(JsonObject, json.loads(path.read_text(encoding="utf-8")))


def _has_skill_link(worktree: Path, skill_name: str) -> bool:
    return (worktree / ".claude/skills" / skill_name).exists() or (
        worktree / ".agents/skills" / skill_name
    ).exists()


def _current_stage(env: fx.ControlledEnv, batch_id: str) -> object:
    return ledger_ops._load_batch(env.root, batch_id)["flow_state"]["current_stage"]


def _pass_clean_reviews(env: fx.ControlledEnv, batch_id: str, candidate: str) -> None:
    for axis in ("standards", "spec", "unslop"):
        brief = fx.dispatch_stage(env, batch_id, f"review-{axis}", candidate_commit=candidate)
        evidence = [fx.make_screenshot_evidence(env, candidate)] if axis == "unslop" else None
        fx.submit_report(
            env,
            batch_id,
            str(brief["dispatch_id"]),
            fx.make_axis_report(
                brief, axis=axis, candidate_commit=candidate, visual_evidence=evidence
            ),
        )
        fx.settle_pending_auto(env, batch_id)
    fx.auto_decide(env, batch_id)


def _publish(env: fx.ControlledEnv, batch_id: str, candidate: str) -> None:
    brief = fx.dispatch_stage(
        env, batch_id, "frontend-developer", purpose="publish", candidate_commit=candidate
    )
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, brief, ledger_ops._load_batch(env.root, batch_id)
    )
    fx.git_cmd(env.worktree, "push", "origin", env.branch)
    fx.submit_report(
        env,
        batch_id,
        str(brief["dispatch_id"]),
        fx.base_report(brief, commit_sha=candidate, changed_files=["src/Button.tsx"]),
    )
    fx.settle_pending_auto(env, batch_id)


def test_frontend_flow_full_lifecycle_review_findings_fix_unslop_rereview_and_pr_confirmation(
    tmp_path: Path,
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    config_data, read_problems = flows.load_config(env.repo)
    assert read_problems == []
    assert config_data is not None
    assert flows.validate_config(config_data, set(fx.ROLE_FILES)) == []

    batch = fx.create_batch(env, required_gate=["review", "qa"])
    batch_id = str(batch["batch_id"])
    contract = cast(JsonObject, batch["flow_contract"])
    original_flows_sha = str(contract["flows_sha256"])

    # Read-only snapshots include licenses/ entries in provenance.json.
    profiles = cast(dict[str, JsonObject], contract["profiles"])
    dev_snap_id = str(profiles["frontend_dev"]["snapshot"])
    dev_prov = _snapshot_provenance(env, dev_snap_id)
    dev_resources = {
        str(entry["id"]): entry for entry in cast(list[JsonObject], dev_prov["resources"])
    }
    assert any(
        path.startswith("licenses/modern-web-guidance/")
        for path in cast(dict[str, object], dev_resources["modern-web-guidance"]["licenses"])
    )
    unslop_snap_id = str(profiles["review_unslop_prof"]["snapshot"])
    unslop_prov = _snapshot_provenance(env, unslop_snap_id)
    unslop_resources = {
        str(entry["id"]): entry for entry in cast(list[JsonObject], unslop_prov["resources"])
    }
    assert any(
        path.startswith("licenses/unslop/")
        for path in cast(dict[str, object], unslop_resources["unslop"]["licenses"])
    )

    # Mutating .harness/flows.json after batch creation must not affect the running batch.
    mutated = json.loads((env.repo / flows.CONFIG_REL).read_text(encoding="utf-8"))
    mutated["flows"]["frontend"]["stages"]["dev"]["max_visits"] = 99
    fx.write_json(env.repo / flows.CONFIG_REL, mutated)

    # 1. Stage `dev`: frontend_dev profile includes MWG and excludes skill:unslop.
    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    assert str(batch_now["flow_contract"]["flows_sha256"]) == original_flows_sha
    assert int(batch_now["flow_contract"]["stages"]["dev"]["max_visits"]) == 3

    flow_execution.apply_stage_profile(env.repo, env.worktree, dev_brief, batch_now)
    assert _has_skill_link(env.worktree, "modern-web-guidance")
    assert not _has_skill_link(env.worktree, "unslop")

    c1 = fx.commit_ui_change(
        env,
        "export const Button = () => <button className='btn-raw'>Save</button>;\n",
        "feat: add primary button component",
    )
    dev_report = fx.base_report(
        dev_brief,
        commit_sha=c1,
        changed_files=["src/Button.tsx"],
        output="Реализован компонент кнопки в src/Button.tsx.",
    )
    fx.submit_report(env, batch_id, str(dev_brief["dispatch_id"]), dev_report)
    fx.settle_pending_auto(env, batch_id)

    # 2. Sequential 3-axis read-only review on C1 with findings across all three axes.
    std_brief = fx.dispatch_stage(env, batch_id, "review-standards", candidate_commit=c1)
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    flow_execution.apply_stage_profile(env.repo, env.worktree, std_brief, batch_now)
    std_report = fx.make_axis_report(
        std_brief,
        axis="standards",
        candidate_commit=c1,
        severity="warning",
        findings=[
            {
                "severity": "warning",
                "summary": "Replace raw button class with design-system token",
                "evidence": "btn-raw bypasses project button token",
                "file": "src/Button.tsx",
                "line": 1,
            }
        ],
    )
    bad_aggregate = json.loads(json.dumps(std_report))
    bad_aggregate["review_axis"]["overall_score"] = 7
    with pytest.raises(CoordinatorError, match="aggregate score"):
        fx.submit_report(env, batch_id, str(std_brief["dispatch_id"]), bad_aggregate)
    fx.submit_report(
        env, batch_id, str(std_brief["dispatch_id"]), std_report, already_working=True
    )
    fx.settle_pending_auto(env, batch_id)

    spec_brief = fx.dispatch_stage(env, batch_id, "review-spec", candidate_commit=c1)
    dod = cast(list[str], spec_brief["definition_of_done"])
    spec_report = fx.make_axis_report(
        spec_brief,
        axis="spec",
        candidate_commit=c1,
        severity="blocker",
        criteria=[
            {"criterion": dod[0], "status": "met", "evidence": f"Button rendered at {c1}"},
            {
                "criterion": dod[1],
                "status": "missing",
                "evidence": "aria-label is missing on the button element",
            },
        ],
        findings=[
            {
                "severity": "blocker",
                "summary": f"{dod[1]}",
                "evidence": "no aria-label attribute on <button>",
                "file": "src/Button.tsx",
                "line": 1,
            }
        ],
    )
    fx.submit_report(env, batch_id, str(spec_brief["dispatch_id"]), spec_report)
    fx.settle_pending_auto(env, batch_id)

    unslop_brief = fx.dispatch_stage(env, batch_id, "review-unslop", candidate_commit=c1)
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    flow_execution.apply_stage_profile(env.repo, env.worktree, unslop_brief, batch_now)
    assert _has_skill_link(env.worktree, "unslop")
    unslop_report = fx.make_axis_report(
        unslop_brief,
        axis="unslop",
        candidate_commit=c1,
        severity="warning",
        visual_evidence=[fx.make_screenshot_evidence(env, c1)],
        findings=[
            {
                "severity": "warning",
                "summary": "Tighten horizontal padding for visual balance",
                "evidence": "button padding looks loose on desktop 1440x900",
                "file": "src/Button.tsx",
                "line": 1,
            }
        ],
    )
    fx.submit_report(env, batch_id, str(unslop_brief["dispatch_id"]), unslop_report)
    fx.settle_pending_auto(env, batch_id)

    # 3. Deterministic review-gate aggregates findings, supersedes C1, routes to fix_unslop.
    gate_decision = fx.auto_decide(env, batch_id)
    assert gate_decision["outcome"] == "decided"
    batch_after_gate = ledger_ops._load_batch(env.root, batch_id)
    state_after_gate = cast(JsonObject, batch_after_gate["flow_state"])
    assert state_after_gate["current_stage"] == "fix_unslop"
    rgf = cast(list[JsonObject], state_after_gate["review_gate_findings"])
    assert len(rgf) == 3
    assert {
        str(cast(JsonObject, item["source"])["axis"]) for item in rgf
    } == {"standards", "spec", "unslop"}
    superseded = cast(list[JsonObject], state_after_gate["superseded_delivery_evidence"])
    assert any(item.get("candidate_commit") == c1 for item in superseded)

    # 4. Consolidated fix_unslop stage requires skill:unslop and carried_item_closure.
    fix_brief = fx.dispatch_stage(
        env, batch_id, "frontend-developer", candidate_commit=c1
    )
    assert fix_brief["flow_stage"]["stage_id"] == "fix_unslop"
    carried = cast(list[JsonObject], fix_brief["carried_items"]["review-finding"])
    assert len(carried) == 3

    batch_now = ledger_ops._load_batch(env.root, batch_id)
    flow_execution.apply_stage_profile(env.repo, env.worktree, fix_brief, batch_now)
    assert _has_skill_link(env.worktree, "modern-web-guidance")
    assert _has_skill_link(env.worktree, "unslop")

    c2 = fx.commit_ui_change(
        env,
        "export const Button = () => (\n"
        "  <button className='ds-btn-primary' aria-label='Save changes'>Save</button>\n"
        ");\n",
        "fix: address standards, spec and unslop findings",
    )
    missing_closure_report = fx.base_report(
        fix_brief,
        commit_sha=c2,
        changed_files=["src/Button.tsx"],
        output="Исправлены замечания трёх осей.",
    )
    with pytest.raises(CoordinatorError, match="carried_item_closure"):
        fx.submit_report(env, batch_id, str(fix_brief["dispatch_id"]), missing_closure_report)

    closed_report = dict(missing_closure_report)
    closed_report["carried_item_closure"] = [
        {"item_id": item["item_id"], "commits": [c2]} for item in carried
    ]
    fx.submit_report(
        env,
        batch_id,
        str(fix_brief["dispatch_id"]),
        closed_report,
        already_working=True,
    )
    fx.settle_pending_auto(env, batch_id)

    # 5. Re-review all 3 axes on C2; stale C1 review report is rejected.
    std2_brief = fx.dispatch_stage(env, batch_id, "review-standards", candidate_commit=c2)
    stale_std2 = fx.make_axis_report(std2_brief, axis="standards", candidate_commit=c1)
    with pytest.raises(CoordinatorError, match="does not match the approved review brief"):
        fx.submit_report(env, batch_id, str(std2_brief["dispatch_id"]), stale_std2)
    fx.submit_report(
        env,
        batch_id,
        str(std2_brief["dispatch_id"]),
        fx.make_axis_report(std2_brief, axis="standards", candidate_commit=c2),
        already_working=True,
    )
    fx.settle_pending_auto(env, batch_id)

    spec2_brief = fx.dispatch_stage(env, batch_id, "review-spec", candidate_commit=c2)
    fx.submit_report(
        env,
        batch_id,
        str(spec2_brief["dispatch_id"]),
        fx.make_axis_report(spec2_brief, axis="spec", candidate_commit=c2),
    )
    fx.settle_pending_auto(env, batch_id)

    unslop2_brief = fx.dispatch_stage(env, batch_id, "review-unslop", candidate_commit=c2)
    fx.submit_report(
        env,
        batch_id,
        str(unslop2_brief["dispatch_id"]),
        fx.make_axis_report(
            unslop2_brief,
            axis="unslop",
            candidate_commit=c2,
            visual_evidence=[fx.make_screenshot_evidence(env, c2)],
        ),
    )
    fx.settle_pending_auto(env, batch_id)

    # Gate approves C2 and advances to clean-room QA of the same candidate.
    gate2 = fx.auto_decide(env, batch_id)
    assert gate2["outcome"] == "decided"
    assert _current_stage(env, batch_id) == "qa"
    qa_brief = fx.dispatch_stage(env, batch_id, "qa", candidate_commit=c2)
    fx.record_qa_report(env, batch_id, qa_brief)
    fx.settle_pending_auto(env, batch_id)
    assert _current_stage(env, batch_id) == "pr_prep"

    # 6. PR preparation (Related to #1177 for integration/frontend, zero auto-merge).
    pr_brief = fx.dispatch_stage(env, batch_id, "pr-preparation", candidate_commit=c2)
    forbidden_pr = fx.make_pr_report(
        pr_brief,
        candidate_commit=c2,
        target_branch="integration/frontend",
        description="Updates primary button.\n\nRelated to #1177",
        extra_payload={"auto_merge": False},
    )
    with pytest.raises(CoordinatorError, match="auto_merge"):
        fx.submit_report(env, batch_id, str(pr_brief["dispatch_id"]), forbidden_pr)

    wrong_footer_pr = fx.make_pr_report(
        pr_brief,
        candidate_commit=c2,
        target_branch="integration/frontend",
        description="Updates primary button.\n\nCloses #1177",
    )
    with pytest.raises(CoordinatorError, match="Related to #1177"):
        fx.submit_report(
            env, batch_id, str(pr_brief["dispatch_id"]), wrong_footer_pr, already_working=True
        )

    valid_pr = fx.make_pr_report(
        pr_brief,
        candidate_commit=c2,
        target_branch="integration/frontend",
        description="Updates primary button with accessible label.\n\nRelated to #1177",
    )
    fx.submit_report(env, batch_id, str(pr_brief["dispatch_id"]), valid_pr, already_working=True)
    fx.settle_pending_auto(env, batch_id)

    # auto-decide pauses at human-approval gate `pr_confirm`.
    batch_confirm = ledger_ops._load_batch(env.root, batch_id)
    assert batch_confirm["flow_state"]["current_stage"] == "pr_confirm"
    with pytest.raises(CoordinatorError, match="pr-confirmation"):
        fx.run_pr_handoff(env, batch_id, candidate_commit=c2)

    # Explicit human confirmation bound to C2 unblocks non-merging pr-handoff.
    fx.decide_human_gate(env, batch_id, outcome="approved", candidate_commit=c2)
    handoff = fx.run_pr_handoff(env, batch_id, candidate_commit=c2, stage_body_file=True)
    assert handoff["ready_to_open_pr"] is True
    assert handoff["auto_merge"] is False
    assert handoff["candidate_commit"] == c2
    assert handoff["target_branch"] == "integration/frontend"
    assert handoff["body_file_staged"] is True
    assert "gh pr create" in str(handoff["pr_create_command"])

    # 7. Publish follows the human confirmation; its accepted report completes the batch.
    assert _current_stage(env, batch_id) == "publish"
    _publish(env, batch_id, c2)
    assert ledger_ops._load_batch(env.root, batch_id)["state"] == "completed"

    # The confirmed PR stays openable, and integration accounting finds the published candidate.
    after_publish = fx.run_pr_handoff(env, batch_id, candidate_commit=c2)
    assert after_publish["ready_to_open_pr"] is True
    prepared = integration.integration_prepare(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            ticket=env.ticket,
            branch=env.branch,
            remote="origin",
            candidate_commit=None,
            batch=batch_id,
            target=None,
        )
    )
    assert prepared["integration_record_id"]


@pytest.mark.parametrize("decision", ["retry", "fail"])
def test_frontend_flow_red_qa_returns_to_fix_and_repeats_every_review_axis(
    tmp_path: Path, decision: str
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    batch_id = str(fx.create_batch(env, required_gate=["review", "qa"])["batch_id"])

    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    c1 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='Save'>Save</button>;\n",
        "feat: add button that breaks the project checks",
    )
    fx.submit_report(
        env,
        batch_id,
        str(dev_brief["dispatch_id"]),
        fx.base_report(dev_brief, commit_sha=c1, changed_files=["src/Button.tsx"]),
    )
    fx.settle_pending_auto(env, batch_id)
    _pass_clean_reviews(env, batch_id, c1)

    qa_brief = fx.dispatch_stage(env, batch_id, "qa", candidate_commit=c1)
    fx.record_qa_report(env, batch_id, qa_brief, outcome="failed")
    decisions.decide_batch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            decision=decision,
            approved_by="human-reviewer",
            approved_at=fx.now_iso(),
            note="the change breaks the project checks",
            reason=None,
            reason_category=None,
            retry_role=None,
        )
    )
    assert _current_stage(env, batch_id) == "fix"

    fix_brief = fx.dispatch_stage(env, batch_id, "frontend-developer", candidate_commit=c1)
    c2 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='Save'>Save all</button>;\n",
        "fix: repair the project checks",
    )
    fx.submit_report(
        env,
        batch_id,
        str(fix_brief["dispatch_id"]),
        fx.base_report(fix_brief, commit_sha=c2, changed_files=["src/Button.tsx"]),
    )
    fx.settle_pending_auto(env, batch_id)
    assert _current_stage(env, batch_id) == "rev_standards"
    _pass_clean_reviews(env, batch_id, c2)
    assert _current_stage(env, batch_id) == "qa"


def test_frontend_flow_non_unslop_findings_route_to_fix_without_unslop_profile(
    tmp_path: Path,
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    batch = fx.create_batch(env)
    batch_id = str(batch["batch_id"])

    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, dev_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    c1 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='Save'>Save</button>;\n",
        "feat: button needing standards cleanup",
    )
    fx.submit_report(
        env,
        batch_id,
        str(dev_brief["dispatch_id"]),
        fx.base_report(dev_brief, commit_sha=c1, changed_files=["src/Button.tsx"]),
    )
    fx.settle_pending_auto(env, batch_id)

    std_brief = fx.dispatch_stage(env, batch_id, "review-standards", candidate_commit=c1)
    fx.submit_report(
        env,
        batch_id,
        str(std_brief["dispatch_id"]),
        fx.make_axis_report(
            std_brief,
            axis="standards",
            candidate_commit=c1,
            severity="warning",
            findings=[
                {
                    "severity": "warning",
                    "summary": "Extract shared button type",
                    "evidence": "inline props used across variants",
                    "file": "src/Button.tsx",
                    "line": 1,
                }
            ],
        ),
    )
    fx.settle_pending_auto(env, batch_id)

    spec_brief = fx.dispatch_stage(env, batch_id, "review-spec", candidate_commit=c1)
    fx.submit_report(
        env,
        batch_id,
        str(spec_brief["dispatch_id"]),
        fx.make_axis_report(spec_brief, axis="spec", candidate_commit=c1),
    )
    fx.settle_pending_auto(env, batch_id)

    unslop_brief = fx.dispatch_stage(env, batch_id, "review-unslop", candidate_commit=c1)
    fx.submit_report(
        env,
        batch_id,
        str(unslop_brief["dispatch_id"]),
        fx.make_axis_report(
            unslop_brief,
            axis="unslop",
            candidate_commit=c1,
            severity="clean",
            visual_evidence=[fx.make_screenshot_evidence(env, c1)],
        ),
    )
    fx.settle_pending_auto(env, batch_id)

    # review-gate routes to `fix` (without skill:unslop).
    fx.auto_decide(env, batch_id)
    batch_after = ledger_ops._load_batch(env.root, batch_id)
    assert batch_after["flow_state"]["current_stage"] == "fix"

    fix_brief = fx.dispatch_stage(env, batch_id, "frontend-developer", candidate_commit=c1)
    assert fix_brief["flow_stage"]["profile"] == "frontend_dev"
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, fix_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    assert _has_skill_link(env.worktree, "modern-web-guidance")
    assert not _has_skill_link(env.worktree, "unslop")
