"""Acceptance matrix for runtimes, visual evidence, recovery, and backend parity (#1177)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest

from harness import builtin_flows, flows, worktree_profiles
from harness.adapters import (
    claude_worker,
    codex_worker,
    modern_web_guidance as mwg,
    skill_session,
    worktree_profile_lock as profile_lock,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.ledger import BatchRecord, LifecycleLedger, ledger_ops
from harness.orchestration.workflow import (
    decisions,
    flow_execution,
    recovery,
    three_axis_review,
)
from tests.core.hooks.support import install_hooks
from tests.orchestration import _frontend_flow_fixture as fx

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks without Developer Mode")


def _run_adapter_dry_run(
    adapter: object,
    env: fx.ControlledEnv,
    brief: JsonObject,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    extra_args: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> JsonObject:
    brief_path = tmp_path / f"{brief['dispatch_id']}.json"
    fx.write_json(brief_path, brief)
    monkeypatch.chdir(env.worktree)
    args = argparse.Namespace(
        repo=str(env.repo),
        brief=str(brief_path),
        extra_prompt_file=None,
        dry_run=True,
        **extra_args,
    )
    code = adapter.start(args)  # type: ignore[attr-defined]
    assert code == 0
    raw = capsys.readouterr().out
    return cast(JsonObject, json.loads(raw))


def _tamper_report_and_evidence(
    env: fx.ControlledEnv,
    batch_id: str,
    dispatch_id: str,
    mutate_fn: object,
) -> None:
    report_path = ledger_ops._records_root(env.root) / "reports" / f"{dispatch_id}.json"
    report = cast(JsonObject, json.loads(report_path.read_text(encoding="utf-8")))
    mutate_fn(report)  # type: ignore[operator]
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    new_sha = hashlib.sha256(_canonical(report).encode("utf-8")).hexdigest()
    batch = ledger_ops._load_batch(env.root, batch_id)
    for item in cast(list[JsonObject], batch["flow_state"]["delivery_evidence"]):
        if item.get("dispatch_id") == dispatch_id:
            item["report_sha256"] = new_sha
    ledger_ops._replace_record(LifecycleLedger(env.root), BatchRecord.from_dict(batch))


def test_both_runtimes_claude_and_codex_prompts_cli_and_discovery_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    install_hooks(env.repo)
    monkeypatch.setattr(mwg, "load_pin", lambda path=None: env.mwg_pin)

    # Confirm pinned CLI executes cleanly via cli_environment without calling npx.
    with mwg.cli_environment(env.mwg_installed):
        resolved_cli = shutil.which("modern-web-guidance")
        assert resolved_cli is not None
        assert Path(resolved_cli).resolve().parent == env.mwg_installed.bin_dir.resolve()
        proc = subprocess.run(
            [resolved_cli, "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout.strip() == "1.0.5"
        assert os.environ[mwg.CLI_ENV_VAR] == str(env.mwg_installed.wrapper)

    batch = fx.create_batch(env)
    batch_id = str(batch["batch_id"])

    # Stage `dev`: MWG present, unslop absent, .claude/agents/ui-helper.md linked.
    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer", runtime="claude")
    batch_now = ledger_ops._load_batch(env.root, batch_id)
    flow_execution.apply_stage_profile(env.repo, env.worktree, dev_brief, batch_now)
    assert (env.worktree / ".claude/skills/modern-web-guidance/SKILL.md").is_file()
    assert (env.worktree / ".agents/skills/modern-web-guidance/SKILL.md").is_file()
    assert (env.worktree / ".claude/agents/ui-helper.md").is_file()
    assert not (env.worktree / ".claude/skills/unslop").exists()

    claude_dev = _run_adapter_dry_run(
        claude_worker,
        env,
        dev_brief,
        tmp_path,
        monkeypatch,
        extra_args={"claude_bin": "claude"},
        capsys=capsys,
    )
    codex_dev = _run_adapter_dry_run(
        codex_worker,
        env,
        dev_brief,
        tmp_path,
        monkeypatch,
        extra_args={"codex_bin": "codex", "network_access": "disabled"},
        capsys=capsys,
    )
    for out in (claude_dev, codex_dev):
        prompt = str(out["prompt"])
        assert f"${mwg.CLI_ENV_VAR}" in prompt
        assert "npx modern-web-guidance@latest" in prompt
        assert "skill:unslop" not in prompt

    # Explicit ADR 0058 §6 boundary: Codex does not load or reference .claude/agents.
    assert ".claude/agents" not in json.dumps(codex_dev)

    # Complete dev -> rev_standards -> rev_spec -> rev_unslop to test review_unslop and fix_unslop.
    c1 = fx.commit_ui_change(
        env,
        "export const Button = () => <button>Click</button>;\n",
        "feat: initial button",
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
        fx.make_axis_report(std_brief, axis="standards", candidate_commit=c1),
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
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, unslop_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    assert (env.worktree / ".claude/skills/unslop/SKILL.md").is_file()
    assert (env.worktree / ".agents/skills/unslop/SKILL.md").is_file()

    claude_rev = _run_adapter_dry_run(
        claude_worker,
        env,
        unslop_brief,
        tmp_path,
        monkeypatch,
        extra_args={"claude_bin": "claude"},
        capsys=capsys,
    )
    codex_rev = _run_adapter_dry_run(
        codex_worker,
        env,
        unslop_brief,
        tmp_path,
        monkeypatch,
        extra_args={"codex_bin": "codex", "network_access": "disabled"},
        capsys=capsys,
    )
    for out in (claude_rev, codex_rev):
        assert "design system always take precedence" not in str(out["prompt"]).lower()

    fx.submit_report(
        env,
        batch_id,
        str(unslop_brief["dispatch_id"]),
        fx.make_axis_report(
            unslop_brief,
            axis="unslop",
            candidate_commit=c1,
            severity="warning",
            visual_evidence=[fx.make_screenshot_evidence(env, c1)],
            findings=[
                {
                    "severity": "warning",
                    "summary": "Refine spacing rhythm",
                    "evidence": "tight vertical alignment on desktop",
                    "file": "src/Button.tsx",
                    "line": 1,
                }
            ],
        ),
    )
    fx.settle_pending_auto(env, batch_id)
    fx.auto_decide(env, batch_id)

    # Stage `fix_unslop`: both adapters emit skill:unslop priority instruction.
    fix_brief = fx.dispatch_stage(env, batch_id, "frontend-developer", candidate_commit=c1)
    assert fix_brief["flow_stage"]["stage_id"] == "fix_unslop"
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, fix_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    claude_fix = _run_adapter_dry_run(
        claude_worker,
        env,
        fix_brief,
        tmp_path,
        monkeypatch,
        extra_args={"claude_bin": "claude"},
        capsys=capsys,
    )
    codex_fix = _run_adapter_dry_run(
        codex_worker,
        env,
        fix_brief,
        tmp_path,
        monkeypatch,
        extra_args={"codex_bin": "codex", "network_access": "disabled"},
        capsys=capsys,
    )
    for out in (claude_fix, codex_fix):
        prompt = str(out["prompt"])
        assert "skill:unslop" in prompt
        assert "design system" in prompt.lower()
        assert "take precedence" in prompt.lower()
        assert f"${mwg.CLI_ENV_VAR}" in prompt


def test_both_runtimes_fail_closed_when_mwg_skill_or_cli_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    monkeypatch.setattr(mwg, "load_pin", lambda path=None: env.mwg_pin)
    batch = fx.create_batch(env)
    batch_id = str(batch["batch_id"])
    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    brief_path = tmp_path / "brief-missing.json"
    fx.write_json(brief_path, dev_brief)
    monkeypatch.chdir(env.worktree)

    # Without applying profile (no SKILL.md), both adapters fail closed.
    for adapter, extra in (
        (claude_worker, {"claude_bin": "claude"}),
        (codex_worker, {"codex_bin": "codex", "network_access": "disabled"}),
    ):
        with pytest.raises((skill_session.SkillSessionError, mwg.ModernWebGuidanceError)):
            adapter.start(
                argparse.Namespace(
                    repo=str(env.repo),
                    brief=str(brief_path),
                    extra_prompt_file=None,
                    dry_run=True,
                    **extra,
                )
            )

    # Apply profile, then remove prepared CLI directory -> both adapters refuse fail-closed.
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, dev_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    mwg._rmtree_readonly(mwg.install_dir(env.repo, env.mwg_pin))
    for adapter, extra in (
        (claude_worker, {"claude_bin": "claude"}),
        (codex_worker, {"codex_bin": "codex", "network_access": "disabled"}),
    ):
        with pytest.raises(mwg.ModernWebGuidanceError, match="not prepared"):
            adapter.start(
                argparse.Namespace(
                    repo=str(env.repo),
                    brief=str(brief_path),
                    extra_prompt_file=None,
                    dry_run=True,
                    **extra,
                )
            )


def test_visual_evidence_presence_absence_and_applicability_gates(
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
        "export const Button = () => <button aria-label='OK'>OK</button>;\n",
        "feat: button for visual evidence checks",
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
        fx.make_axis_report(std_brief, axis="standards", candidate_commit=c1),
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
    unslop_id = str(unslop_brief["dispatch_id"])

    # Absence: confirmed=True with empty visual_evidence rejected on completed submit.
    with pytest.raises(CoordinatorError, match="visual_evidence"):
        fx.submit_report(
            env,
            batch_id,
            unslop_id,
            fx.make_axis_report(
                unslop_brief, axis="unslop", candidate_commit=c1, visual_evidence=[]
            ),
        )

    # Absence: wrong revision rejected.
    with pytest.raises(CoordinatorError, match="does not match candidate_commit"):
        fx.submit_report(
            env,
            batch_id,
            unslop_id,
            fx.make_axis_report(
                unslop_brief,
                axis="unslop",
                candidate_commit=c1,
                visual_evidence=[
                    {
                        "source": "playwright",
                        "inspected_screens": ["/button"],
                        "revision": "0" * 40,
                        "command": "playwright test tests/web/button.spec.ts",
                    }
                ],
            ),
            already_working=True,
        )

    # Absence: missing screenshot file rejected.
    with pytest.raises(CoordinatorError, match="does not exist"):
        fx.submit_report(
            env,
            batch_id,
            unslop_id,
            fx.make_axis_report(
                unslop_brief,
                axis="unslop",
                candidate_commit=c1,
                visual_evidence=[
                    {
                        "source": "screenshot-artifact",
                        "inspected_screens": ["/button"],
                        "revision": c1,
                        "artifact_path": ".playwright/missing.png",
                        "artifact_sha256": "a" * 64,
                    }
                ],
            ),
            already_working=True,
        )

    # Stale skip (suggested=False on UI diff) rejected at submit.
    with pytest.raises(CoordinatorError, match="applicability.suggested"):
        fx.submit_report(
            env,
            batch_id,
            unslop_id,
            fx.make_axis_report(
                unslop_brief,
                axis="unslop",
                candidate_commit=c1,
                applicability={
                    "suggested": False,
                    "confirmed": False,
                    "skip_justification": "not UI",
                },
            ),
            already_working=True,
        )

    # Presence: valid playwright command + real screenshot-artifact passes validation.
    valid_shot = fx.make_screenshot_evidence(env, c1)
    fx.submit_report(
        env,
        batch_id,
        unslop_id,
        fx.make_axis_report(
            unslop_brief,
            axis="unslop",
            candidate_commit=c1,
            visual_evidence=[
                {
                    "source": "playwright",
                    "inspected_screens": ["desktop /button 1440x900"],
                    "revision": c1,
                    "command": "playwright test tests/web/button.spec.ts",
                },
                valid_shot,
            ],
        ),
        already_working=True,
    )
    fx.settle_pending_auto(env, batch_id)

    # Tampered stored report with empty visual_evidence blocks review-gate directly.
    original_report = json.loads(
        (ledger_ops._records_root(env.root) / "reports" / f"{unslop_id}.json").read_text(
            encoding="utf-8"
        )
    )
    _tamper_report_and_evidence(
        env,
        batch_id,
        unslop_id,
        lambda rep: rep["review_axis"].update({"visual_evidence": []}),
    )
    blocked = three_axis_review.evaluate_review_gate(
        env.repo, env.root, ledger_ops._load_batch(env.root, batch_id)
    )
    assert blocked["outcome"] == "blocked"
    assert "missing-visual-evidence" in cast(list[str], blocked["blocking_reasons"])

    # Restore valid stored report -> review-gate approves cleanly.
    _tamper_report_and_evidence(
        env,
        batch_id,
        unslop_id,
        lambda rep: rep["review_axis"].update(
            {"visual_evidence": original_report["review_axis"]["visual_evidence"]}
        ),
    )
    approved = fx.auto_decide(env, batch_id)
    assert approved["outcome"] == "decided"
    assert ledger_ops._load_batch(env.root, batch_id)["flow_state"]["current_stage"] == "qa"


def test_visual_evidence_skip_allowed_only_on_non_ui_diff(tmp_path: Path) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    batch = fx.create_batch(env)
    batch_id = str(batch["batch_id"])

    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, dev_brief, ledger_ops._load_batch(env.root, batch_id)
    )
    doc = env.worktree / "src/helper.ts"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("export const formatCount = (n: number) => String(n);\n", encoding="utf-8")
    fx.git_cmd(env.worktree, "add", "src/helper.ts")
    fx.git_cmd(env.worktree, "commit", "-m", "refactor: add non-ui helper")
    c1 = fx.git_cmd(env.worktree, "rev-parse", "HEAD")

    fx.submit_report(
        env,
        batch_id,
        str(dev_brief["dispatch_id"]),
        fx.base_report(dev_brief, commit_sha=c1, changed_files=["src/helper.ts"]),
    )
    fx.settle_pending_auto(env, batch_id)
    std_brief = fx.dispatch_stage(env, batch_id, "review-standards", candidate_commit=c1)
    fx.submit_report(
        env,
        batch_id,
        str(std_brief["dispatch_id"]),
        fx.make_axis_report(std_brief, axis="standards", candidate_commit=c1),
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
            applicability={
                "suggested": False,
                "confirmed": False,
                "skip_justification": "Diff touches only pure TypeScript utility logic without UI.",
            },
            visual_evidence=[],
        ),
    )
    fx.settle_pending_auto(env, batch_id)
    gate = fx.auto_decide(env, batch_id)
    assert gate["outcome"] == "decided"
    assert ledger_ops._load_batch(env.root, batch_id)["flow_state"]["current_stage"] == "qa"


def test_interruption_recovery_profile_journal_snapshot_and_batch_rewind(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = fx.setup_controlled_repo(tmp_path)
    monkeypatch.setattr(mwg, "load_pin", lambda path=None: env.mwg_pin)
    batch = fx.create_batch(env)
    batch_id = str(batch["batch_id"])
    dev_brief = fx.dispatch_stage(env, batch_id, "frontend-developer")
    flow_execution.apply_stage_profile(
        env.repo, env.worktree, dev_brief, ledger_ops._load_batch(env.root, batch_id)
    )

    # 1. Interrupted profile-switch journal -> both adapters refuse, recover_profile fixes it.
    unrelated = env.worktree / "notes.local.txt"
    unrelated.write_text("keep me\n", encoding="utf-8")
    git_dir = profile_lock.git_dir(env.worktree)
    assert git_dir is not None
    current_manifest = json.loads(
        (git_dir / profile_lock.MANIFEST_NAME).read_text(encoding="utf-8")
    )
    journal_path = git_dir / profile_lock.JOURNAL_NAME
    profile_lock.write(
        journal_path,
        {
            "operation": "apply",
            "owner": {"hostname": "localhost", "pid": os.getpid(), "started_at": fx.now_iso()},
            "from": current_manifest,
            "to": current_manifest,
        },
    )
    brief_path = tmp_path / "dev-journal.json"
    fx.write_json(brief_path, dev_brief)
    monkeypatch.chdir(env.worktree)
    for adapter, extra in (
        (claude_worker, {"claude_bin": "claude"}),
        (codex_worker, {"codex_bin": "codex", "network_access": "disabled"}),
    ):
        with pytest.raises(skill_session.SkillSessionError, match="interrupted|journal"):
            adapter.start(
                argparse.Namespace(
                    repo=str(env.repo),
                    brief=str(brief_path),
                    extra_prompt_file=None,
                    dry_run=True,
                    **extra,
                )
            )

    recovered = worktree_profiles.recover_profile(env.repo, env.worktree)
    assert recovered["status"] == "recovered"
    assert not journal_path.exists()
    assert unrelated.read_text(encoding="utf-8") == "keep me\n"
    assert fx.git_cmd(env.worktree, "status", "--porcelain", "--untracked-files=no") == ""
    unrelated.unlink()

    # 2. Corrupted snapshot fails verify_recovery_snapshots without re-reading flows.json.
    snap_id = str(dev_brief["flow_stage"]["snapshot"])
    prov_path = env.repo / profile_lock.SNAPSHOTS_REL / snap_id / profile_lock.PROVENANCE_NAME
    original_bytes = prov_path.read_bytes()
    (env.repo / flows.CONFIG_REL).write_text("{corrupt json", encoding="utf-8")
    os.chmod(prov_path.parent, 0o755)
    os.chmod(prov_path, 0o644)
    try:
        prov_path.write_text("{tampered", encoding="utf-8")
        with pytest.raises(CoordinatorError, match="not intact"):
            flow_execution.verify_recovery_snapshots(
                env.repo, ledger_ops._load_batch(env.root, batch_id)
            )
    finally:
        prov_path.write_bytes(original_bytes)
        os.chmod(prov_path, 0o444)
        os.chmod(prov_path.parent, 0o555)
    flow_execution.verify_recovery_snapshots(
        env.repo, ledger_ops._load_batch(env.root, batch_id)
    )

    # 3. Real blocked report halted by human block; resume-stop retries with monotonic stage_retries.
    blocked_report = fx.base_report(
        dev_brief,
        commit_sha=fx.git_cmd(env.worktree, "rev-parse", "HEAD"),
        outcome="blocked",
        changed_files=[],
        blockers={"status": "present", "details": "Simulated transient interruption."},
    )
    fx.submit_report(env, batch_id, str(dev_brief["dispatch_id"]), blocked_report)
    decisions.decide_batch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            decision="block",
            approved_by="human-reviewer",
            approved_at=fx.now_iso(),
            note="halt on simulated interruption",
            reason="simulated interruption",
            reason_category=None,
            retry_role=None,
            narrowed=False,
            carry_incomplete=False,
            findings_file=None,
            commit_plan_file=None,
        )
    )
    halted = ledger_ops._load_batch(env.root, batch_id)
    assert halted["flow_state"]["status"] == "halted"

    recovery.resume_stopped_batch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            approved_by="human-reviewer",
            approved_at=fx.now_iso(),
            note="resume after interruption",
            restart=False,
            resume_auto=True,
        )
    )
    resumed = ledger_ops._load_batch(env.root, batch_id)
    assert resumed["flow_state"]["status"] == "running"
    assert int(resumed["flow_state"]["stage_retries"]["dev"]) == 1

    # 4. Advance to pr_confirm on C1, rewind to dev -> monotonic counts & superseded evidence.
    dev_retry = fx.dispatch_stage(env, batch_id, "frontend-developer")
    c1 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='v1'>v1</button>;\n",
        "feat: button v1",
    )
    fx.submit_report(
        env,
        batch_id,
        str(dev_retry["dispatch_id"]),
        fx.base_report(dev_retry, commit_sha=c1, changed_files=["src/Button.tsx"]),
    )
    fx.settle_pending_auto(env, batch_id)
    for role, axis in (
        ("review-standards", "standards"),
        ("review-spec", "spec"),
        ("review-unslop", "unslop"),
    ):
        brief = fx.dispatch_stage(env, batch_id, role, candidate_commit=c1)
        ve = [fx.make_screenshot_evidence(env, c1)] if axis == "unslop" else None
        fx.submit_report(
            env,
            batch_id,
            str(brief["dispatch_id"]),
            fx.make_axis_report(brief, axis=axis, candidate_commit=c1, visual_evidence=ve),
        )
        fx.settle_pending_auto(env, batch_id)
    fx.auto_decide(env, batch_id)

    qa_brief = fx.dispatch_stage(env, batch_id, "qa", candidate_commit=c1)
    fx.record_qa_report(env, batch_id, qa_brief)
    fx.settle_pending_auto(env, batch_id)
    pr_brief = fx.dispatch_stage(env, batch_id, "pr-preparation", candidate_commit=c1)
    fx.submit_report(
        env,
        batch_id,
        str(pr_brief["dispatch_id"]),
        fx.make_pr_report(
            pr_brief,
            candidate_commit=c1,
            target_branch="integration/frontend",
            description="v1 button.\n\nRelated to #1177",
        ),
    )
    fx.settle_pending_auto(env, batch_id)

    batch_before_rewind = ledger_ops._load_batch(env.root, batch_id)
    assert batch_before_rewind["flow_state"]["current_stage"] == "pr_confirm"
    prev_visits = int(batch_before_rewind["flow_state"]["visits"]["dev"])
    prev_transitions = int(batch_before_rewind["flow_state"]["total_transitions"])

    recovery.rewind_batch(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            to="dev",
            approved_by="human-reviewer",
            approved_at=fx.now_iso(),
            note="rework button copy",
        )
    )
    rewound = ledger_ops._load_batch(env.root, batch_id)
    assert rewound["flow_state"]["current_stage"] == "dev"
    assert int(rewound["flow_state"]["visits"]["dev"]) == prev_visits + 1
    assert int(rewound["flow_state"]["total_transitions"]) == prev_transitions + 1
    assert any(
        item.get("kind") == "pr-preparation" and item.get("candidate_commit") == c1
        for item in cast(list[JsonObject], rewound["flow_state"]["superseded_delivery_evidence"])
    )

    # 5. Confirm C2 at pr_confirm under manual recovery, then advance HEAD to C3 -> no carryover.
    def _accept_manual() -> None:
        decisions.decide_batch(
            argparse.Namespace(
                repo=str(env.repo),
                state_dir=None,
                batch=batch_id,
                decision="accept",
                approved_by="human-reviewer",
                approved_at=fx.now_iso(),
                note="manual acceptance after rewind",
                reason=None,
                reason_category=None,
                retry_role=None,
                narrowed=False,
                carry_incomplete=False,
                findings_file=None,
                commit_plan_file=None,
            )
        )

    dev_v2 = fx.dispatch_stage(env, batch_id, "frontend-developer")
    c2 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='v2'>v2</button>;\n",
        "feat: button v2",
    )
    fx.submit_report(
        env,
        batch_id,
        str(dev_v2["dispatch_id"]),
        fx.base_report(dev_v2, commit_sha=c2, changed_files=["src/Button.tsx"]),
    )
    _accept_manual()
    for role, axis in (
        ("review-standards", "standards"),
        ("review-spec", "spec"),
        ("review-unslop", "unslop"),
    ):
        brief = fx.dispatch_stage(env, batch_id, role, candidate_commit=c2)
        ve = [fx.make_screenshot_evidence(env, c2)] if axis == "unslop" else None
        fx.submit_report(
            env,
            batch_id,
            str(brief["dispatch_id"]),
            fx.make_axis_report(brief, axis=axis, candidate_commit=c2, visual_evidence=ve),
        )
        _accept_manual()
    three_axis_review.decide_review_gate(
        argparse.Namespace(
            repo=str(env.repo),
            state_dir=None,
            batch=batch_id,
            approved_by="human-reviewer",
            approved_at=fx.now_iso(),
            override_warning=False,
            note="evaluate review gate after rewind",
        )
    )
    qa2_brief = fx.dispatch_stage(env, batch_id, "qa", candidate_commit=c2)
    fx.record_qa_report(env, batch_id, qa2_brief)
    _accept_manual()
    pr2_brief = fx.dispatch_stage(env, batch_id, "pr-preparation", candidate_commit=c2)
    fx.submit_report(
        env,
        batch_id,
        str(pr2_brief["dispatch_id"]),
        fx.make_pr_report(
            pr2_brief,
            candidate_commit=c2,
            target_branch="integration/frontend",
            description="v2 button.\n\nRelated to #1177",
        ),
    )
    _accept_manual()
    fx.decide_human_gate(env, batch_id, outcome="approved", candidate_commit=c2)

    c3 = fx.commit_ui_change(
        env,
        "export const Button = () => <button aria-label='v3'>v3</button>;\n",
        "feat: button v3",
    )
    with pytest.raises(CoordinatorError):
        fx.run_pr_handoff(env, batch_id, candidate_commit=c3)
    # The publish stage follows the confirmation, so it must refuse the unconfirmed revision too.
    with pytest.raises(CoordinatorError, match="does not match pinned flow candidate_commit"):
        fx.dispatch_stage(
            env, batch_id, "frontend-developer", purpose="publish", candidate_commit=c3
        )


def test_backend_flow_non_regression_and_legacy_isolation(tmp_path: Path) -> None:
    # 1. Legacy batch without .harness/flows.json stays without flow_contract even after file appears.
    env = fx.setup_controlled_repo(
        tmp_path,
        with_flows_file=False,
        approval_policy="manual_all",
        ticket="#1178",
        branch="feature/issue-1178-legacy-backend",
        integration_branch=None,
    )
    legacy = fx.create_batch(env, flow=None)
    assert "flow_contract" not in legacy
    fx.write_json(env.repo / flows.CONFIG_REL, env.flows_config)
    reloaded = ledger_ops._load_batch(env.root, str(legacy["batch_id"]))
    assert "flow_contract" not in reloaded

    # 2. Explicit builtin-backend runs cleanly alongside frontend .harness/flows.json without MWG/unslop.
    builtin_tmp = tmp_path / "builtin"
    builtin_tmp.mkdir()
    env2 = fx.setup_controlled_repo(
        builtin_tmp,
        with_flows_file=True,
        approval_policy="manual_all",
        ticket="#1179",
        branch="feature/issue-1179-backend-parity",
        integration_branch=None,
    )
    backend = fx.create_batch(env2, flow=builtin_flows.BUILTIN_BACKEND_FLOW_NAME)
    contract = cast(JsonObject, backend["flow_contract"])
    assert contract["flow_name"] == builtin_flows.BUILTIN_BACKEND_FLOW_NAME
    assert contract["flow_source"] == "builtin"
    stages = cast(dict[str, JsonObject], contract["stages"])
    assert [
        stages["architect"]["role"],
        stages["developer"]["role"],
        stages["code-review"]["role"],
        stages["qa"]["role"],
    ] == ["architect", "developer", "code-review", "qa"]
    assert "publish" in stages
    assert "profile" not in stages["developer"]
    assert "modern-web-guidance" not in json.dumps(contract["profiles"])
    assert "unslop" not in json.dumps(contract["profiles"])
    assert "pr-preparation" not in json.dumps(stages)
