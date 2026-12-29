"""Сквозные тесты общего гейта review-gate, маршрутизации flow и повтора осей (#1173)."""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from harness import flows
from harness.orchestration import coordinator
from harness.orchestration.core.constants import REVIEW_GATE_OUTCOMES
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _canonical
from harness.orchestration.recovery_status import resume
from harness.orchestration.workflow import carried_items, flow_execution, three_axis_review

NONE: JsonObject = {"status": "none", "details": ""}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def _init_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    ui = repo / "src" / "Button.tsx"
    ui.parent.mkdir(parents=True)
    ui.write_text("export const Button = () => <button>OK</button>;\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "feat: initial ui")
    commit = _git(repo, "rev-parse", "HEAD")
    return repo, commit


def _commit_update(repo: Path, text: str, msg: str) -> str:
    ui = repo / "src" / "Button.tsx"
    ui.write_text(text, encoding="utf-8")
    _git(repo, "add", "src/Button.tsx")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _flow_contract(*, include_unslop_route: bool = True) -> JsonObject:
    gate_on: dict[str, str] = {
        "approved": "end",
        "changes_requested": "fix",
        "blocked": "halt",
    }
    if include_unslop_route:
        gate_on["changes_requested_unslop"] = "fix_unslop"
    stages: JsonObject = {
        "build": {
            "kind": "role",
            "role": "frontend-developer",
            "on": {"completed": "rev_standards"},
            "max_visits": 3,
        },
        "rev_standards": {
            "kind": "role",
            "role": "review-standards",
            "on": {"completed": "rev_spec"},
            "max_visits": 3,
        },
        "rev_spec": {
            "kind": "role",
            "role": "review-spec",
            "on": {"completed": "rev_unslop"},
            "max_visits": 3,
        },
        "rev_unslop": {
            "kind": "role",
            "role": "review-unslop",
            "profile": "unslop_prof",
            "on": {"completed": "gate"},
            "max_visits": 3,
        },
        "gate": {
            "kind": "gate",
            "gate": "review-gate",
            "on": gate_on,
            "max_visits": 3,
        },
        "fix": {
            "kind": "role",
            "role": "frontend-developer",
            "on": {"completed": "rev_standards"},
            "max_visits": 3,
        },
    }
    if include_unslop_route:
        stages["fix_unslop"] = {
            "kind": "role",
            "role": "frontend-developer",
            "profile": "unslop_prof",
            "on": {"completed": "rev_standards"},
            "max_visits": 3,
        }
    contract: JsonObject = {
        "schema_version": 1,
        "flow_name": "frontend-three-axis",
        "selected_by": "explicit",
        "flows_sha256": "0" * 64,
        "start": "build",
        "stages": stages,
        "roles": {},
        "profiles": {},
        "resources": {},
    }
    contract["contract_sha256"] = flow_execution.contract_sha256(contract)
    return contract


def _seed_batch(
    repo: Path,
    commit: str,
    *,
    include_unslop_route: bool = True,
) -> JsonObject:
    contract = _flow_contract(include_unslop_route=include_unslop_route)
    return {
        "batch_id": "batch-11730000-0000-0000-0000-000000000001",
        "ticket": "#1173",
        "branch": "feature/issue-1173-three-axis-frontend-review",
        "worktree": str(repo),
        "base_commit": commit,
        "state": "awaiting-approval",
        "next_action": "flow-gate",
        "dispatches": [],
        "coordinator_decisions": [],
        "definition_of_done": ["Render button cleanly"],
        "flow_contract": contract,
        "flow_state": {
            "schema_version": 1,
            "status": "running",
            "current_stage": "gate",
            "visits": {
                "build": 1,
                "rev_standards": 1,
                "rev_spec": 1,
                "rev_unslop": 1,
                "gate": 1,
            },
            "stage_retries": {},
            "total_transitions": 4,
            "halt_reason": None,
            "halt_details": None,
            "candidate_commit": commit,
            "delivery_evidence": [],
            "superseded_delivery_evidence": [],
            "completed_candidate_commit": None,
            "history": [],
        },
    }


def _record_axis_report(
    store: dict[str, JsonObject],
    batch: JsonObject,
    *,
    stage_id: str,
    role: str,
    axis: str,
    commit: str,
    dispatch_id: str,
    severity: str = "clean",
    findings: list[JsonObject] | None = None,
    blockers: JsonObject | None = None,
    outcome: str = "completed",
    visual_evidence: list[JsonObject] | None = None,
    applicability: JsonObject | None = None,
    recommendation: str | None = None,
) -> None:
    review_axis: JsonObject = {
        "axis": axis,
        "candidate_commit": commit,
        "scope": ["src/Button.tsx"],
        "severity": severity,
        "findings": findings if findings is not None else [],
        "risks": NONE,
        "blockers": blockers if blockers is not None else NONE,
    }
    if recommendation is not None:
        review_axis["recommendation"] = recommendation
    if axis == "spec":
        review_axis["criteria"] = [
            {"criterion": "Render button cleanly", "status": "met", "evidence": "ok"}
        ]
    elif axis == "unslop":
        review_axis["applicability"] = (
            applicability
            if applicability is not None
            else {"suggested": True, "confirmed": True, "skip_justification": None}
        )
        review_axis["visual_evidence"] = (
            visual_evidence
            if visual_evidence is not None
            else [
                {
                    "source": "playwright",
                    "inspected_screens": ["/button 1280x720"],
                    "revision": commit,
                    "command": "npx playwright test",
                }
            ]
        )
    report: JsonObject = {
        "dispatch_id": dispatch_id,
        "ticket": "#1173",
        "role": role,
        "outcome": outcome,
        "output": "done",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": [],
        "risks": NONE,
        "blockers": blockers if blockers is not None else NONE,
        "next_coordinator_action": "review-gate",
        "review_axis": review_axis,
    }
    store[dispatch_id] = report
    sha = hashlib.sha256(_canonical(report).encode("utf-8")).hexdigest()
    flow_state = cast(JsonObject, batch["flow_state"])
    evidence = cast(list[JsonObject], flow_state["delivery_evidence"])
    evidence.append(
        {
            "stage_id": stage_id,
            "visit": 1,
            "kind": "review-axis",
            "role_or_gate": role,
            "axis": axis,
            "candidate_commit": commit,
            "dispatch_id": dispatch_id,
            "report_sha256": sha,
            "severity": severity,
            "outcome": "accepted",
            "approved_by": "policy:auto",
            "approved_at": "2026-12-26T09:00:00+00:00",
        }
    )


def _loader(store: dict[str, JsonObject]) -> Callable[[Path, str], JsonObject]:
    def load(_root: Path, dispatch_id: str) -> JsonObject:
        if dispatch_id not in store:
            raise CoordinatorError(f"missing {dispatch_id}", remedy="seed the report in store")
        return store[dispatch_id]

    return load


def test_flows_accepts_review_gate_and_validates_axis_dependencies() -> None:
    assert "review-gate" in flows.GATES
    assert flows.GATE_OUTCOMES == ("approved", "rejected")
    assert flows.REVIEW_GATE_OUTCOMES == REVIEW_GATE_OUTCOMES

    valid_cfg: JsonObject = {
        "version": 1,
        "default_flow": "ui",
        "resources": {
            "unslop": {"kind": "skill", "source": {"type": "installed", "name": "unslop"}},
            "mwg": {"kind": "skill", "source": {"type": "installed", "name": "modern-web-guidance"}},
        },
        "profiles": {
            "dev_prof": {"resources": ["mwg"]},
            "fix_unslop_prof": {"resources": ["mwg", "unslop"]},
            "ui_prof": {"resources": ["unslop"]},
        },
        "flows": {
            "ui": {
                "start": "dev",
                "stages": {
                    "dev": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "dev_prof",
                        "on": {"completed": "std"},
                        "max_visits": 3,
                    },
                    "fix": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "dev_prof",
                        "on": {"completed": "std"},
                        "max_visits": 3,
                    },
                    "fix_unslop": {
                        "kind": "role",
                        "role": "frontend-developer",
                        "profile": "fix_unslop_prof",
                        "on": {"completed": "std"},
                        "max_visits": 3,
                    },
                    "std": {"kind": "role", "role": "review-standards", "on": {"completed": "spec"}, "max_visits": 3},
                    "spec": {"kind": "role", "role": "review-spec", "on": {"completed": "unslop"}, "max_visits": 3},
                    "unslop": {
                        "kind": "role",
                        "role": "review-unslop",
                        "profile": "ui_prof",
                        "on": {"completed": "gate"},
                        "max_visits": 3,
                    },
                    "gate": {
                        "kind": "gate",
                        "gate": "review-gate",
                        "on": {
                            "approved": "end",
                            "changes_requested": "fix",
                            "changes_requested_unslop": "fix_unslop",
                            "blocked": "halt",
                        },
                        "max_visits": 3,
                    },
                },
            }
        },
    }
    roles = {"frontend-developer", "review-standards", "review-spec", "review-unslop"}
    assert flows.validate_config(valid_cfg, roles) == []

    no_axis_cfg: JsonObject = {
        "version": 1,
        "default_flow": "bad",
        "flows": {
            "bad": {
                "start": "dev",
                "stages": {
                    "dev": {"kind": "role", "role": "frontend-developer", "on": {"completed": "gate"}},
                    "gate": {"kind": "gate", "gate": "review-gate", "on": {"approved": "end"}},
                },
            }
        },
    }
    problems = flows.validate_config(no_axis_cfg, roles)
    assert any("review-gate requires at least one" in p for p in problems)

    no_unslop_cfg: JsonObject = {
        "version": 1,
        "default_flow": "bad2",
        "flows": {
            "bad2": {
                "start": "std",
                "stages": {
                    "std": {"kind": "role", "role": "review-standards", "on": {"completed": "gate"}, "max_visits": 2},
                    "gate": {
                        "kind": "gate",
                        "gate": "review-gate",
                        "on": {"approved": "end", "changes_requested_unslop": "std"},
                        "max_visits": 2,
                    },
                },
            }
        },
    }
    problems = flows.validate_config(no_unslop_cfg, roles)
    assert any("changes_requested_unslop" in p for p in problems)


def test_review_gate_clean_approves_without_aggregate_score(tmp_path: Path) -> None:
    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit)
    store: dict[str, JsonObject] = {}
    _record_axis_report(store, batch, stage_id="rev_standards", role="review-standards", axis="standards", commit=commit, dispatch_id="dispatch-1")
    _record_axis_report(store, batch, stage_id="rev_spec", role="review-spec", axis="spec", commit=commit, dispatch_id="dispatch-2")
    _record_axis_report(store, batch, stage_id="rev_unslop", role="review-unslop", axis="unslop", commit=commit, dispatch_id="dispatch-3")

    assert flow_execution.auto_stop_for_flow(batch) is None
    verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch, report_loader=_loader(store))
    assert verdict["outcome"] == "approved"
    assert verdict["blocking_reasons"] == []
    assert not ({"score", "aggregate_score", "overall_score", "total_score", "combined_severity"} & set(verdict))

    applied = three_axis_review.apply_review_gate_decision(
        repo,
        tmp_path,
        batch,
        approved_by="policy:auto",
        approved_at="2026-12-26T09:05:00+00:00",
        report_loader=_loader(store),
    )
    assert applied["outcome"] == "approved"
    assert applied["flow_status"] == "completed"
    flow_state = cast(JsonObject, batch["flow_state"])
    assert flow_state["completed_candidate_commit"] == commit


@pytest.mark.parametrize(("planned", "outcome"), [(True, "approved"), (False, "changes_requested")])
def test_review_gate_leaves_an_acceptance_command_to_qa(
    tmp_path: Path, planned: bool, outcome: str
) -> None:
    """Issue #1715: the QA stage runs the command, so the missing run asks for no change."""
    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit)
    if planned:
        batch["acceptance_commands"] = [{"dod_item": 1, "command": "make verify"}]
    store: dict[str, JsonObject] = {}
    for number, axis in enumerate(("standards", "spec", "unslop"), start=1):
        _record_axis_report(
            store,
            batch,
            stage_id=f"rev_{axis}",
            role=f"review-{axis}",
            axis=axis,
            commit=commit,
            dispatch_id=f"dispatch-11730000-0000-0000-0000-00000000000{number}",
        )
        if axis == "spec":
            report = store[f"dispatch-11730000-0000-0000-0000-00000000000{number}"]
            row = cast(JsonObject, report["review_axis"])["criteria"][0]
            row.update(status="unverified", unverified_reason="environment")
            evidence = cast(JsonObject, batch["flow_state"])["delivery_evidence"][-1]
            evidence["report_sha256"] = hashlib.sha256(
                _canonical(report).encode("utf-8")
            ).hexdigest()

    verdict = three_axis_review.evaluate_review_gate(
        repo, tmp_path, batch, report_loader=_loader(store)
    )

    assert verdict["outcome"] == outcome, verdict


def test_review_gate_combines_findings_and_routes_unslop_profile(tmp_path: Path) -> None:
    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit, include_unslop_route=True)
    store: dict[str, JsonObject] = {}
    _record_axis_report(
        store,
        batch,
        stage_id="rev_standards",
        role="review-standards",
        axis="standards",
        commit=commit,
        dispatch_id="dispatch-1",
        severity="warning",
        findings=[{"severity": "warning", "summary": "Rename prop", "evidence": "Button.tsx:1"}],
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_spec",
        role="review-spec",
        axis="spec",
        commit=commit,
        dispatch_id="dispatch-2",
        severity="clean",
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_unslop",
        role="review-unslop",
        axis="unslop",
        commit=commit,
        dispatch_id="dispatch-3",
        severity="warning",
        findings=[{"severity": "warning", "summary": "Fix contrast ratio", "evidence": "Button.tsx:1"}],
    )

    with pytest.raises(CoordinatorError, match="human actor"):
        three_axis_review.apply_review_gate_decision(
            repo,
            tmp_path,
            batch,
            approved_by="policy:auto",
            approved_at="2026-12-26T09:05:00+00:00",
            override_warning=True,
            note="auto cannot override",
            report_loader=_loader(store),
        )

    applied = three_axis_review.apply_review_gate_decision(
        repo,
        tmp_path,
        batch,
        approved_by="policy:auto",
        approved_at="2026-12-26T09:05:00+00:00",
        report_loader=_loader(store),
    )
    assert applied["outcome"] == "changes_requested_unslop"
    assert applied["current_stage"] == "fix_unslop"
    axes = [item["source"]["axis"] for item in cast(list[dict[str, dict[str, str]]], applied["findings"])]
    assert axes == ["standards", "unslop"]

    section = carried_items.brief_section(tmp_path, batch, "frontend-developer", "work")
    review_findings = cast(list[dict[str, dict[str, str]]], section["review-finding"])
    assert len(review_findings) == 2
    assert [i["source"]["axis"] for i in review_findings] == ["standards", "unslop"]


def test_review_gate_blocks_on_missing_visual_evidence_and_stale_revision(tmp_path: Path) -> None:
    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit)
    store: dict[str, JsonObject] = {}
    _record_axis_report(store, batch, stage_id="rev_standards", role="review-standards", axis="standards", commit=commit, dispatch_id="dispatch-1")
    _record_axis_report(store, batch, stage_id="rev_spec", role="review-spec", axis="spec", commit=commit, dispatch_id="dispatch-2")
    _record_axis_report(
        store,
        batch,
        stage_id="rev_unslop",
        role="review-unslop",
        axis="unslop",
        commit=commit,
        dispatch_id="dispatch-3",
        visual_evidence=[],
    )
    verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch, report_loader=_loader(store))
    assert verdict["outcome"] == "blocked"
    assert "missing-visual-evidence" in cast(list[str], verdict["blocking_reasons"])

    flow_state = cast(JsonObject, batch["flow_state"])
    flow_state["review_gate_findings"] = [{"item_id": "review-finding-1"}]
    new_commit = _commit_update(repo, "export const Button = () => <button>New</button>;\n", "fix: ui")
    flow_execution.bind_candidate(batch, new_commit, superseded_at="2026-12-26T09:10:00+00:00")
    assert flow_state["delivery_evidence"] == []
    assert len(cast(list[object], flow_state["superseded_delivery_evidence"])) == 3
    assert flow_state["review_gate_findings"] == []

    after_commit = three_axis_review.evaluate_review_gate(repo, tmp_path, batch, report_loader=_loader(store))
    assert after_commit["outcome"] == "blocked"
    assert "missing-review-axis" in cast(list[str], after_commit["blocking_reasons"])


def test_review_gate_cli_and_resume_hint_and_chain_detection(tmp_path: Path) -> None:
    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit)
    flow_state = cast(JsonObject, batch["flow_state"])
    flow_state["current_stage"] = "rev_standards"
    assert three_axis_review.axis_advances_to_review_chain(batch) is True
    flow_state["current_stage"] = "rev_unslop"
    assert three_axis_review.axis_advances_to_review_chain(batch) is True
    flow_state["current_stage"] = "gate"

    hint = resume._next_transition(tmp_path, SimpleNamespace(batch=batch))  # type: ignore[arg-type]
    assert hint is not None
    assert "batch review-gate" in str(hint["command"])

    parser = coordinator.parser()
    parsed = parser.parse_args(
        [
            "batch",
            "review-gate",
            "--batch",
            str(batch["batch_id"]),
            "--approved-by",
            "alice",
            "--approved-at",
            "2026-12-26T09:00:00+00:00",
        ]
    )
    assert parsed.handler is coordinator.decide_review_gate
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "batch",
                "review-gate",
                "--batch",
                str(batch["batch_id"]),
                "--outcome",
                "approved",
                "--approved-by",
                "alice",
                "--approved-at",
                "2026-12-26T09:00:00+00:00",
            ]
        )


def test_review_gate_consolidates_all_axes_and_requires_flow_fix_closure(tmp_path: Path) -> None:
    from harness.orchestration.core import constants
    from harness.orchestration.workflow import history

    repo, commit = _init_repo(tmp_path)
    batch = _seed_batch(repo, commit, include_unslop_route=True)
    store: dict[str, JsonObject] = {}
    _record_axis_report(
        store,
        batch,
        stage_id="rev_standards",
        role="review-standards",
        axis="standards",
        commit=commit,
        dispatch_id="dispatch-1",
        severity="blocker",
        findings=[
            {
                "severity": "warning",
                "summary": "Extract helper",
                "evidence": "duplicated logic",
                "file": "src/Button.tsx",
                "line": 12,
            },
            {
                "severity": "blocker",
                "summary": "Fix unsafe handler",
                "evidence": "missing validation",
                "file": "src/Button.tsx",
                "line": 4,
            },
        ],
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_spec",
        role="review-spec",
        axis="spec",
        commit=commit,
        dispatch_id="dispatch-2",
        severity="clean",
        recommendation="retry",
        findings=[],
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_unslop",
        role="review-unslop",
        axis="unslop",
        commit=commit,
        dispatch_id="dispatch-3",
        severity="warning",
        findings=[
            {
                "severity": "warning",
                "summary": "Tighten button spacing",
                "evidence": "padding mismatch",
                "file": "src/Button.tsx",
                "line": 1,
            }
        ],
    )

    verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch, report_loader=_loader(store))
    assert verdict["outcome"] == "changes_requested_unslop"
    findings = cast(list[dict[str, object]], verdict["findings"])
    assert [cast(str, f["item_id"]) for f in findings] == [
        "review-finding-1",
        "review-finding-2",
        "review-finding-3",
        "review-finding-4",
    ]
    sources = [cast(dict[str, object], f["source"]) for f in findings]
    assert [(s["axis"], s["severity"]) for s in sources] == [
        ("standards", "blocker"),
        ("standards", "warning"),
        ("spec", "warning"),
        ("unslop", "warning"),
    ]
    assert all(s["candidate_commit"] == commit for s in sources)
    assert "src/Button.tsx:4" in str(findings[0]["expected_evidence"])
    assert "src/Button.tsx:12" in str(findings[1]["expected_evidence"])
    assert "src/Button.tsx:1" in str(findings[3]["expected_evidence"])

    assert "frontend-developer" in constants.CARRIED_ITEM_BRIEF_ROLES["coordinator-finding"]
    assert "frontend-developer" in constants.CARRIED_ITEM_BRIEF_ROLES["incomplete-item"]

    flow_fix_brief: JsonObject = {
        "role": "frontend-developer",
        "purpose": "work",
        "snapshot_commit": commit,
        "transition": {"next_action": "frontend-developer"},
        "flow_stage": {"flow_name": "ui", "stage_id": "fix_unslop", "visit": 1, "role": "frontend-developer", "profile": "unslop_prof", "snapshot": None, "links": {}},
        "carried_items": {
            "review-finding": findings,
            "coordinator-finding": [
                {
                    "item_id": "coordinator-finding-1",
                    "source": {"kind": "coordinator-finding", "dispatch_id": "dispatch-0", "report_sha256": "0" * 64, "candidate_commit": commit},
                    "summary": "Keep aria-label",
                    "files": ["src/Button.tsx"],
                    "expected_evidence": "aria-label kept",
                }
            ],
        },
    }
    history._validate_carried_section(flow_fix_brief)
    assert carried_items.is_flow_fix_brief(flow_fix_brief) is True
    assert carried_items.owes_closure(flow_fix_brief) is True

    incomplete_report: JsonObject = {
        "role": "frontend-developer",
        "outcome": "completed",
        "commit_sha": commit,
        "changed_files": ["src/Button.tsx"],
    }
    with pytest.raises(CoordinatorError, match="carried_item_closure is missing"):
        carried_items.require_closure(incomplete_report, flow_fix_brief)

    new_commit = _commit_update(repo, "export const Button = () => <button aria-label='ok'>OK</button>;\n", "fix: address all axes")
    closed_report: JsonObject = {
        "role": "frontend-developer",
        "outcome": "completed",
        "commit_sha": new_commit,
        "changed_files": ["src/Button.tsx"],
        "carried_item_closure": [
            {"item_id": item["item_id"], "commits": [new_commit]}
            for item in [*findings, flow_fix_brief["carried_items"]["coordinator-finding"][0]]
        ],
    }
    carried_items.require_closure(closed_report, flow_fix_brief)
    carried_items.check_closure(closed_report, flow_fix_brief)
    carried_items.check_closure_commits(closed_report, [new_commit], lambda sha: sha)


def test_unslop_fix_profile_fail_closed_and_prompt_instruction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from harness.adapters import worker_common

    repo, commit = _init_repo(tmp_path)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(
        "harness.worktree_profiles.apply_pinned_profile",
        lambda *_args, **_kwargs: {"applied": True},
    )

    batch: JsonObject = {"flow_contract": {"flows_sha256": "0" * 64}}
    unslop_dispatch: JsonObject = {
        "role": "frontend-developer",
        "flow_stage": {
            "stage_id": "fix_unslop",
            "role": "frontend-developer",
            "profile": "fix_unslop_prof",
            "snapshot": "snap-1",
            "links": {".claude/skills/unslop": "skills/unslop"},
        },
    }
    with pytest.raises(CoordinatorError, match="unslop"):
        flow_execution.apply_stage_profile(repo, worktree, unslop_dispatch, batch)

    skill_md = worktree / ".claude" / "skills" / "unslop" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("# Unslop\n", encoding="utf-8")
    assert flow_execution.apply_stage_profile(repo, worktree, unslop_dispatch, batch) == {"applied": True}

    def _brief(links: dict[str, str]) -> JsonObject:
        return {
            "role": "frontend-developer",
            "dispatch_id": "dispatch-1",
            "report_staging_path": str(tmp_path / "report.json"),
            "liveness": {"heartbeat_every_seconds": 300},
            "context_package_id": "context-package-1",
            "allowed_tools": ["Read", "Edit", "Bash"],
            "flow_stage": {
                "stage_id": "fix_unslop" if links else "dev",
                "role": "frontend-developer",
                "profile": "fix_unslop_prof" if links else "dev_prof",
                "snapshot": "snap-1",
                "links": links,
            },
        }

    prompt_with_unslop = worker_common.build_worker_prompt(
        _brief({".claude/skills/unslop": "skills/unslop"}),  # type: ignore[arg-type]
        tmp_path / "brief.json",
        repo,
        worktree,
        commit,
    )
    prompt_without_unslop = worker_common.build_worker_prompt(
        _brief({".claude/skills/modern-web-guidance": "skills/modern-web-guidance"}),  # type: ignore[arg-type]
        tmp_path / "brief.json",
        repo,
        worktree,
        commit,
    )
    assert "skill:unslop" in prompt_with_unslop
    assert "design system" in prompt_with_unslop.lower()
    assert "skill:unslop" not in prompt_without_unslop

    assert worker_common.unslop_skill_links(
        {
            ".claude\\skills\\unslop/": "skills/unslop",
            ".agents/skills/unslop/": "skills/unslop",
            ".claude/skills/modern-web-guidance": "skills/modern-web-guidance",
        }
    ) == [".claude\\skills\\unslop/", ".agents/skills/unslop/"]
    assert worker_common.unslop_skill_links(None) == []


def test_review_gate_supersedes_rejected_round_and_blocks_stale_or_forged_evidence(
    tmp_path: Path,
) -> None:
    from harness.orchestration.workflow import auto_policy

    repo, base_commit = _init_repo(tmp_path)
    c1 = _commit_update(
        repo,
        "export const Button = () => <button>C1</button>;\n",
        "feat: button v1",
    )
    batch = _seed_batch(repo, c1, include_unslop_route=True)
    batch["base_commit"] = base_commit
    store: dict[str, JsonObject] = {}
    _record_axis_report(
        store,
        batch,
        stage_id="rev_standards",
        role="review-standards",
        axis="standards",
        commit=c1,
        dispatch_id="dispatch-1",
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_spec",
        role="review-spec",
        axis="spec",
        commit=c1,
        dispatch_id="dispatch-2",
    )
    _record_axis_report(
        store,
        batch,
        stage_id="rev_unslop",
        role="review-unslop",
        axis="unslop",
        commit=c1,
        dispatch_id="dispatch-3",
        severity="warning",
        findings=[{"severity": "warning", "summary": "Polish spacing", "evidence": "Button.tsx:1"}],
    )

    # (a) changes_requested_unslop immediately supersedes C1 evidence
    applied = three_axis_review.apply_review_gate_decision(
        repo,
        tmp_path,
        batch,
        approved_by="policy:auto",
        approved_at="2026-12-26T09:05:00+00:00",
        report_loader=_loader(store),
    )
    assert applied["outcome"] == "changes_requested_unslop"
    flow_state = cast(JsonObject, batch["flow_state"])
    assert flow_state["delivery_evidence"] == []
    assert len(cast(list[object], flow_state["superseded_delivery_evidence"])) == 3
    assert len(cast(list[object], flow_state["review_gate_findings"])) == 1

    # (b) tampered report_sha256 is rejected
    batch_tamper = _seed_batch(repo, c1, include_unslop_route=True)
    batch_tamper["base_commit"] = base_commit
    store_tamper: dict[str, JsonObject] = {}
    _record_axis_report(store_tamper, batch_tamper, stage_id="rev_standards", role="review-standards", axis="standards", commit=c1, dispatch_id="dispatch-1")
    _record_axis_report(store_tamper, batch_tamper, stage_id="rev_spec", role="review-spec", axis="spec", commit=c1, dispatch_id="dispatch-2")
    _record_axis_report(store_tamper, batch_tamper, stage_id="rev_unslop", role="review-unslop", axis="unslop", commit=c1, dispatch_id="dispatch-3")
    store_tamper["dispatch-1"]["output"] = "tampered"
    tamper_verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch_tamper, report_loader=_loader(store_tamper))
    assert tamper_verdict["outcome"] == "blocked"
    assert "revision-mismatch" in cast(list[str], tamper_verdict["blocking_reasons"])

    # (c) spec criteria with status missing cannot be masked by severity=clean
    batch_spec = _seed_batch(repo, c1, include_unslop_route=True)
    batch_spec["base_commit"] = base_commit
    store_spec: dict[str, JsonObject] = {}
    _record_axis_report(store_spec, batch_spec, stage_id="rev_standards", role="review-standards", axis="standards", commit=c1, dispatch_id="dispatch-1")
    _record_axis_report(store_spec, batch_spec, stage_id="rev_spec", role="review-spec", axis="spec", commit=c1, dispatch_id="dispatch-2", severity="clean")
    store_spec["dispatch-2"]["review_axis"]["criteria"] = [
        {"criterion": "Render button cleanly", "status": "missing", "evidence": "not implemented"}
    ]
    cast(list[JsonObject], batch_spec["flow_state"]["delivery_evidence"])[1]["report_sha256"] = (
        hashlib.sha256(_canonical(store_spec["dispatch-2"]).encode("utf-8")).hexdigest()
    )
    _record_axis_report(store_spec, batch_spec, stage_id="rev_unslop", role="review-unslop", axis="unslop", commit=c1, dispatch_id="dispatch-3")
    spec_verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch_spec, report_loader=_loader(store_spec))
    assert spec_verdict["outcome"] == "changes_requested"
    assert len(cast(list[object], spec_verdict["findings"])) == 1

    # (d) stale unslop skip (suggested=False, confirmed=False) on a revision with UI files is blocked
    batch_skip = _seed_batch(repo, c1, include_unslop_route=True)
    batch_skip["base_commit"] = base_commit
    store_skip: dict[str, JsonObject] = {}
    _record_axis_report(store_skip, batch_skip, stage_id="rev_standards", role="review-standards", axis="standards", commit=c1, dispatch_id="dispatch-1")
    _record_axis_report(store_skip, batch_skip, stage_id="rev_spec", role="review-spec", axis="spec", commit=c1, dispatch_id="dispatch-2")
    _record_axis_report(
        store_skip,
        batch_skip,
        stage_id="rev_unslop",
        role="review-unslop",
        axis="unslop",
        commit=c1,
        dispatch_id="dispatch-3",
        applicability={"suggested": False, "confirmed": False, "skip_justification": "no ui files earlier"},
        visual_evidence=[],
    )
    skip_verdict = three_axis_review.evaluate_review_gate(repo, tmp_path, batch_skip, report_loader=_loader(store_skip))
    assert skip_verdict["outcome"] == "blocked"
    assert "unconfirmed-applicability" in cast(list[str], skip_verdict["blocking_reasons"])

    # (e) auto_policy.accept_obstacles handles review_axis differently inside vs outside chain
    axis_report: JsonObject = {
        "outcome": "completed",
        "blockers": NONE,
        "checks_run": [],
        "review_axis": {
            "axis": "unslop",
            "severity": "warning",
            "blockers": NONE,
            "recommendation": "retry",
        },
    }
    assert auto_policy.accept_obstacles(
        "review-unslop",
        axis_report,
        {"role": "review-unslop"},
        scope_warnings=[],
        block_bypass=False,
        in_review_gate_chain=True,
    ) == []
    outside = auto_policy.accept_obstacles(
        "review-unslop",
        axis_report,
        {"role": "review-unslop"},
        scope_warnings=[],
        block_bypass=False,
        in_review_gate_chain=False,
    )
    assert any("warning/blocker" in o for o in outside)

    # (f) flow_execution._validate_flow_state rejects malformed review_gate_findings
    bad_state = dict(flow_state)
    bad_state["review_gate_findings"] = [{"item_id": "review-finding-1", "source": {"kind": "review-finding", "axis": "invalid"}}]
    with pytest.raises(CoordinatorError, match="review_gate_findings"):
        flow_execution._validate_flow_state(bad_state, cast(JsonObject, batch["flow_contract"]))



