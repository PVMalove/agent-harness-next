"""The batch contract of ``ledger validate`` is a precondition of ``harness-runtime migrate``.

ADR 0020, section 5, step 1: a state that the 1.x ``ledger validate`` rejects is refused with exit
code 2 and nothing changes. Every case runs both commands on the same state, so the Rust port in
``crates/state/src/policy.rs`` cannot drift from ``history._validate_batch_integrity`` unnoticed:
a state is built with every sealed record kind a batch carries, it passes both commands, and then
one rule at a time is broken.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from harness.json_types import JsonObject
from harness.orchestration.core.constants import DispatchState
from harness.orchestration.core.utils import sealed
from harness.orchestration.ledger.lifecycle import (
    LedgerError,
    LifecycleLedger,
    _canonical,
)
from harness.orchestration.ledger.recovery_chain import event_audit
from harness.orchestration.workflow import startup

from .legacy_state import seed_file_ledger
from .runtime_store_support import (
    BATCH_ID,
    DISPATCH_IDS,
    SNAPSHOT_COMMIT,
    STATE_REL,
    ServingRuntime,
    Store,
    build_state,
    coordinator,
    coordinator_with,
    legacy_closed_batch_with_live_status,
    load as load_object,
    migrate,
    store_call,
    store_records,
    tree,
    write_coordinator_state,
)

FIRST, SECOND = DISPATCH_IDS
MOMENT = "2026-10-02T00:00:00+00:00"
AUTO = "policy:auto"
HEAD = "5" * 40
Edit = Callable[[JsonObject], None]


def load(path: Path) -> JsonObject:
    return dict(load_object(path))


def _hash(value: JsonObject) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _reseal(record: JsonObject) -> JsonObject:
    return sealed(
        {key: value for key, value in record.items() if key != "record_sha256"}
    )


def _generation(repo: Path) -> Path:
    """The selected generation, read from the pointer: a broken state must stay reachable."""
    state = repo / STATE_REL
    return state / "generations" / str(load(state / "ledger.json")["generation"])


def _write(path: Path, value: JsonObject) -> None:
    path.write_text(_canonical(value), encoding="utf-8", newline="\n")


def edit_batch(repo: Path, edit: Edit) -> None:
    path = _generation(repo) / "batches" / f"{BATCH_ID}.json"
    batch = load(path)
    edit(batch)
    _write(path, batch)


def edit_plan(repo: Path, edit: Edit) -> None:
    path = _generation(repo) / "plans" / f"{BATCH_ID}.json"
    plan = load(path)
    edit(plan)
    _write(path, plan)


def write_audit(repo: Path, decision: JsonObject) -> None:
    audit: JsonObject = {
        "audit_id": f"audit-{uuid.uuid4()}",
        "at": MOMENT,
        "action": "transition",
        "details": {"path": f"batches/{BATCH_ID}.json", "decision": decision},
    }
    audit["record_sha256"] = _hash(audit)
    _write(_generation(repo) / "audit" / f"{audit['audit_id']}.json", audit)


def _carried(audit: JsonObject) -> JsonObject:
    """The sealed record an audit record of a recovery event or of startup evidence carries."""
    evidence = audit["details"].get("decision", {}).get("evidence", {})
    carried: JsonObject = (
        evidence.get("recovery_event") or evidence.get("startup") or {}
    )
    return carried


def rewrite_audit(repo: Path, old_sha: str, decision: JsonObject) -> None:
    """Point the audit record of a sealed record at its edited copy."""
    for path in (_generation(repo) / "audit").glob("*.json"):
        audit = load(path)
        carried = _carried(audit)
        if carried.get("record_sha256") == old_sha:
            audit["details"]["decision"] = decision
            del audit["record_sha256"]
            audit["record_sha256"] = _hash(audit)
            _write(path, audit)
            return
    raise AssertionError("no audit record names the sealed record")


def drop_audit(repo: Path, record_sha: str) -> None:
    for path in (_generation(repo) / "audit").glob("*.json"):
        if _carried(load(path)).get("record_sha256") == record_sha:
            path.unlink()
            return
    raise AssertionError("no audit record names the sealed record")


def edit_event(repo: Path, index: int, edit: Edit) -> None:
    """Edit one recovery event, seal it again and keep its audit record in step."""
    seen: list[JsonObject] = []

    def apply(batch: JsonObject) -> None:
        event = batch["recovery_events"][index]
        seen.append(dict(event))
        edit(event)
        batch["recovery_events"][index] = _reseal(event)
        seen.append(batch["recovery_events"][index])

    edit_batch(repo, apply)
    rewrite_audit(repo, seen[0]["record_sha256"], event_audit(seen[1]))


def edit_point(repo: Path, edit: Edit) -> None:
    """Edit the startup evidence, seal it again and keep its audit record in step."""
    seen: list[JsonObject] = []

    def apply(batch: JsonObject) -> None:
        point = batch["startup_evidence"][0]
        seen.append(dict(point))
        edit(point)
        batch["startup_evidence"][0] = _reseal(point)
        seen.append(batch["startup_evidence"][0])

    edit_batch(repo, apply)
    rewrite_audit(repo, seen[0]["record_sha256"], startup.audit(seen[1]))


def edit_sealed(
    field: str, edit: Edit, *, seal: bool = True, index: int | None = None
) -> Edit:
    """An edit of a sealed batch field (a record, or the ``index``-th record of a list)."""

    def apply(batch: JsonObject) -> None:
        record = batch[field] if index is None else batch[field][index]
        edit(record)
        if seal:
            record = _reseal(record)
        if index is None:
            batch[field] = record
        else:
            batch[field][index] = record

    return apply


def _event(sequence: int, kind: str, approver: str, **evidence: object) -> JsonObject:
    return sealed(
        {
            "sequence": sequence,
            "kind": kind,
            "before_state": "active",
            "state": "paused",
            "next_action": "developer" if kind == "rewind" else None,
            "dispatch_id": SECOND if kind == "rewind" else FIRST,
            "snapshot_commit": SNAPSHOT_COMMIT,
            "transition_digest": None,
            "approved_by": approver,
            "approved_at": MOMENT,
            "note": "an example",
            "evidence": dict(evidence),
        }
    )


def _auto(
    sequence: int, kind: str, dispatch_id: str | None, evidence: JsonObject
) -> JsonObject:
    return sealed(
        {
            "sequence": sequence,
            "kind": kind,
            "dispatch_id": dispatch_id,
            "approved_by": AUTO,
            "approved_at": MOMENT,
            "rationale": "policy",
            "evidence": evidence,
        }
    )


def rich_state(repo: Path) -> None:
    """A state whose one batch carries every kind of sealed record the batch contract checks."""
    build_state(repo, second_status=DispatchState.CANCELLED)
    brief = load(_generation(repo) / "dispatches" / f"{FIRST}.json")
    worktree = load(_generation(repo) / "plans" / f"{BATCH_ID}.json")["worktree"]
    pause = _event(1, "pause", AUTO)
    resume = _event(2, "resume-stop", "operator")
    progress = {
        "source_dispatch_id": SECOND,
        "snapshot_commit": SNAPSHOT_COMMIT,
        "head_commit": HEAD,
        "checkout": worktree,
        "files": {"a/x.py": "6" * 64},
        "index_sha256": "7" * 64,
        "worktree_sha256": "8" * 64,
    }
    rewind = _event(
        3,
        "rewind",
        "operator",
        superseded_dispatches=[SECOND],
        writer_start_commit=HEAD,
        preserved_progress=progress,
    )
    scope = {
        key: brief[key]
        for key in (
            "definition_of_done",
            "dependencies",
            "write_paths",
            "prohibited_changes",
        )
    }
    point = sealed(
        {
            "dispatch_id": FIRST,
            "commit_sha": SNAPSHOT_COMMIT,
            "brief_sha256": _hash(brief),
            "scope_sha256": _hash(scope),
            "worktree": worktree,
            "recorded_at": MOMENT,
        }
    )
    pressure = sealed(
        {
            "pressure_id": "context-pressure-0001",
            "dispatch_id": FIRST,
            "observed_tokens": 90,
            "context_limit": 100,
            "warning_threshold": 80,
            "level": "warning",
            "recorded_at": MOMENT,
            "source": "probe",
            "action_required": False,
            "required_worker_action": None,
        }
    )
    carried = sealed(
        {
            "item_id": "finding-1",
            "source": {"kind": "coordinator-finding"},
            "summary": "An example finding.",
            "files": [],
            "expected_evidence": "A test.",
            "attached_at": MOMENT,
            "attached_by": "operator",
        }
    )
    reported = _auto(
        4,
        "decision",
        FIRST,
        {
            "decision": "accept",
            "report_sha256": None,
            "route_preview": None,
            "reason_category": None,
            "basis": "review",
            "accepted_risks": [],
            "commit_plan_sha256": None,
            "bug_ticket": None,
            "carried_item_ids": [],
        },
    )
    stop = sealed(
        {
            "category": "integrity-failure",
            "reason": "stale",
            "detected_at": MOMENT,
            "detected_by": AUTO,
            "evidence": {},
        }
    )

    def apply(batch: JsonObject) -> None:
        entry = batch["dispatches"][0]
        entry["decision"] = {
            "approved_by": AUTO,
            "routing": {"route": "fix-forward", "reason_category": "code"},
        }
        reported["evidence"]["report_sha256"] = entry["report_sha256"]
        decisions = [
            _auto(
                1,
                "batch-approve",
                None,
                {
                    "plan_sha256": "9" * 64,
                    "scope_preflight_status": "clean",
                    "definition_of_done_items": 1,
                },
            ),
            _auto(
                2,
                "dispatch",
                FIRST,
                {
                    "transition_digest": None,
                    "brief_sha256": entry["brief_sha256"],
                    "lifted_milestones": [],
                    "route_preview": None,
                    "reason_category": None,
                    "report_sha256": None,
                },
            ),
            _auto(
                3,
                "continuation",
                FIRST,
                {
                    "trigger": "context",
                    "checkpoint_id": None,
                    "continuations_spent": 1,
                    "max_continuations": 2,
                },
            ),
            _reseal({**reported, "sequence": 4}),
            _auto(
                5, "carry-over", FIRST, {"report_sha256": None, "carried_item_ids": []}
            ),
        ]
        decisions[3] = _reseal(
            {
                **decisions[3],
                "evidence": {
                    **decisions[3]["evidence"],
                    "report_sha256": entry["report_sha256"],
                },
            }
        )
        batch["dispatches"][1].update(
            {"state": "cancelled", "cancellation": {"runtime_stopped": True}}
        )
        batch["coordinator_approval"] = {"approved_by": AUTO, "approved_at": MOMENT}
        batch["coordinator_decisions"] = [
            {"dispatch_id": FIRST, "decision": "continue", "approved_by": AUTO},
            {"dispatch_id": FIRST, "decision": "carry-over", "approved_by": AUTO},
        ]
        batch["auto_decisions"] = decisions
        batch["auto_stop"] = stop
        batch["auto_report"] = sealed(
            {
                "schema_version": 1,
                "batch_id": BATCH_ID,
                "ticket": "#1",
                "branch": "feature/issue-1-example",
                "outcome": "stopped",
                "stop": stop,
                "candidate_commit": None,
                "decisions": [],
                "accepted_risks": [],
                "findings": [],
                "retries": {},
                "budget": {},
                "commit_plan": [],
                "dod_coverage": [],
                "review": None,
                "qa": None,
                "next_human_action": "look",
                "recorded_at": MOMENT,
            }
        )
        batch["recovery_events"] = [pause, resume, rewind]
        batch["manual_recovery"] = True
        batch["startup_evidence"] = [point]
        batch["context_pressure"] = [pressure]
        batch["carried_items"] = [carried]
        batch["needs_attention"] = True
        batch.update(
            attention_reason="stale-dispatch",
            attention_since=MOMENT,
            last_safe_action="none",
            recommended_human_action="look",
            attention_events=[{"event": "raised", "at": MOMENT}],
            attention_open_keys=["stale-dispatch"],
            attention_acknowledged=[],
        )

    edit_batch(repo, apply)
    for event in (pause, resume, rewind):
        write_audit(repo, event_audit(event))
    write_audit(repo, startup.audit(point))
    dispatch_path = _generation(repo) / "dispatches" / f"{SECOND}.json"
    second = load(dispatch_path)
    second["role"] = "developer"
    _write(dispatch_path, second)

    def rebind(batch: JsonObject) -> None:
        batch["dispatches"][1]["brief_sha256"] = _hash(second)

    edit_batch(repo, rebind)


def first_event(edit: Edit) -> Callable[[Path], None]:
    return lambda repo: edit_event(repo, 0, edit)


def batch_edit(edit: Edit) -> Callable[[Path], None]:
    return lambda repo: edit_batch(repo, edit)


def _drop_first_audit(repo: Path) -> None:
    drop_audit(
        repo,
        load(_generation(repo) / "batches" / f"{BATCH_ID}.json")["recovery_events"][0][
            "record_sha256"
        ],
    )


def _drop_startup_audit(repo: Path) -> None:
    drop_audit(
        repo,
        load(_generation(repo) / "batches" / f"{BATCH_ID}.json")["startup_evidence"][0][
            "record_sha256"
        ],
    )


def _drop_from_both(field: str) -> Callable[[Path], None]:
    def apply(repo: Path) -> None:
        edit_batch(repo, lambda batch: batch.pop(field))
        edit_plan(repo, lambda plan: plan.pop(field))

    return apply


def _rewind(edit: Edit) -> Callable[[Path], None]:
    return lambda repo: edit_event(repo, 2, edit)


CASES: dict[str, Callable[[Path], None]] = {
    # recovery events
    "event-tampered": batch_edit(
        lambda b: b["recovery_events"][0].update(note="edited")
    ),
    "event-sequence": first_event(lambda e: e.update(sequence=7)),
    "event-kind-unknown": first_event(lambda e: e.update(kind="teleport")),
    "pause-approved-by-a-human": first_event(
        lambda e: e.update(approved_by="operator")
    ),
    "resume-approved-by-a-policy": lambda repo: edit_event(
        repo, 1, lambda e: e.update(approved_by="policy:other")
    ),
    "approver-blank": lambda repo: edit_event(
        repo, 1, lambda e: e.update(approved_by=" ")
    ),
    "event-without-audit": _drop_first_audit,
    "event-diverged-from-its-dispatch": first_event(
        lambda e: e.update(snapshot_commit="9" * 40)
    ),
    "event-names-an-unknown-dispatch": first_event(
        lambda e: e.update(dispatch_id="dispatch-ffffffff")
    ),
    "event-supersedes-unknown-evidence": lambda repo: edit_event(
        repo,
        1,
        lambda e: e["evidence"].update(superseded_dispatches=["dispatch-ffffffff"]),
    ),
    "runtime-upgrade-invalid": lambda repo: edit_event(
        repo,
        1,
        lambda e: e["evidence"].update(
            runtime_upgrade={"from": "a", "to": "b", "original": "c"}
        ),
    ),
    "manual-recovery-flag-diverged": batch_edit(
        lambda b: b.update(manual_recovery=False)
    ),
    "environmental-restart-diverged": batch_edit(
        lambda b: b.update(
            environmental_restart={"dispatch_id": FIRST, "snapshot_commit": "9" * 40}
        )
    ),
    "rewind-head-diverged": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(head_commit="9" * 40)
    ),
    "rewind-file-outside-the-scope": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(
            files={"b/outside.py": "6" * 64}
        )
    ),
    "rewind-file-path-not-relative": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(
            files={"a/../b.py": "6" * 64}
        )
    ),
    "rewind-source-not-superseded": _rewind(
        lambda e: e["evidence"].update(superseded_dispatches=[])
    ),
    "rewind-by-a-reported-dispatch": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(source_dispatch_id=FIRST)
    ),
    "rewind-index-hash-malformed": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(index_sha256="xyz")
    ),
    "rewind-progress-has-an-extra-key": _rewind(
        lambda e: e["evidence"]["preserved_progress"].update(extra=1)
    ),
    # startup evidence
    "startup-tampered": batch_edit(
        lambda b: b["startup_evidence"][0].update(commit_sha="9" * 40)
    ),
    "startup-commit-diverged": lambda repo: edit_point(
        repo, lambda p: p.update(commit_sha="9" * 40)
    ),
    "startup-scope-diverged": lambda repo: edit_point(
        repo, lambda p: p.update(scope_sha256="0" * 64)
    ),
    "startup-brief-diverged": lambda repo: edit_point(
        repo, lambda p: p.update(brief_sha256="0" * 64)
    ),
    "startup-worktree-diverged": lambda repo: edit_point(
        repo, lambda p: p.update(worktree="/elsewhere")
    ),
    "startup-without-audit": _drop_startup_audit,
    # the immutable plan
    "goal-differs-from-the-plan": batch_edit(lambda b: b.update(goal="another goal")),
    "supersedes-differs-from-the-plan": batch_edit(
        lambda b: b.update(supersedes="batch-ffffffff")
    ),
    "scope-dropped-from-the-batch": batch_edit(lambda b: b.pop("allowed_paths")),
    "approval-policy-dropped-from-the-batch": batch_edit(
        lambda b: b.pop("approval_policy")
    ),
    "required-field-lacking-in-both": _drop_from_both("branch"),
    # context pressure, carried items, attention
    "pressure-tampered": batch_edit(
        lambda b: b["context_pressure"][0].update(observed_tokens=1)
    ),
    "pressure-level-wrong": batch_edit(
        edit_sealed("context_pressure", lambda r: r.update(level="critical"), index=0)
    ),
    "pressure-tokens-negative": batch_edit(
        edit_sealed(
            "context_pressure",
            lambda r: r.update(observed_tokens=-1, level="ok"),
            index=0,
        )
    ),
    "pressure-threshold-above-limit": batch_edit(
        edit_sealed(
            "context_pressure",
            lambda r: r.update(warning_threshold=200, level="ok"),
            index=0,
        )
    ),
    "pressure-source-unknown": batch_edit(
        edit_sealed("context_pressure", lambda r: r.update(source="claim"), index=0)
    ),
    "pressure-has-an-extra-key": batch_edit(
        edit_sealed("context_pressure", lambda r: r.update(extra=1), index=0)
    ),
    "carried-item-tampered": batch_edit(
        lambda b: b["carried_items"][0].update(summary="edited")
    ),
    "carried-item-lacks-a-key": batch_edit(
        edit_sealed("carried_items", lambda r: r.pop("files"), index=0)
    ),
    "route-unknown": batch_edit(
        lambda b: b["dispatches"][0].update(
            decision={"routing": {"route": "teleport"}, "approved_by": AUTO}
        )
    ),
    "reason-category-unknown": batch_edit(
        lambda b: b["dispatches"][0].update(
            decision={"routing": {"reason_category": "lunch"}, "approved_by": AUTO}
        )
    ),
    "attention-flag-not-boolean": batch_edit(lambda b: b.update(needs_attention="yes")),
    "attention-without-a-reason": batch_edit(lambda b: b.pop("attention_reason")),
    "attention-reason-unlisted": batch_edit(
        lambda b: b.update(attention_reason="boredom")
    ),
    "attention-event-unknown": batch_edit(
        lambda b: b.update(attention_events=[{"event": "x", "at": MOMENT}])
    ),
    "attention-keys-blank": batch_edit(lambda b: b.update(attention_open_keys=[""])),
    # automatic decisions
    "auto-decision-out-of-sequence": batch_edit(
        lambda b: b["auto_decisions"].reverse()
    ),
    "auto-decision-kind-unknown": batch_edit(
        edit_sealed("auto_decisions", lambda r: r.update(kind="lunch"), index=0)
    ),
    "auto-decision-evidence-keys": batch_edit(
        edit_sealed("auto_decisions", lambda r: r.update(evidence={}), index=1)
    ),
    "auto-decision-approver": batch_edit(
        edit_sealed(
            "auto_decisions", lambda r: r.update(approved_by="operator"), index=1
        )
    ),
    "auto-decision-tampered": batch_edit(
        lambda b: b["auto_decisions"][2].update(rationale="edited")
    ),
    "auto-approval-not-the-batch-approval": batch_edit(
        lambda b: b.update(coordinator_approval={"approved_by": "operator"})
    ),
    "auto-dispatch-brief-diverged": batch_edit(
        lambda b: b["auto_decisions"].__setitem__(
            1,
            _reseal(
                {
                    **b["auto_decisions"][1],
                    "evidence": {
                        **b["auto_decisions"][1]["evidence"],
                        "brief_sha256": "0" * 64,
                    },
                }
            ),
        )
    ),
    "auto-continuation-not-recorded": batch_edit(
        lambda b: b.update(coordinator_decisions=[])
    ),
    "auto-stop-reason-unlisted": batch_edit(
        edit_sealed("auto_stop", lambda r: r.update(reason="boredom"))
    ),
    "auto-stop-detector-blank": batch_edit(
        edit_sealed("auto_stop", lambda r: r.update(detected_by=""))
    ),
    "auto-report-for-another-batch": batch_edit(
        edit_sealed("auto_report", lambda r: r.update(batch_id="batch-ffffffff"))
    ),
    "auto-report-stop-diverged": batch_edit(
        edit_sealed(
            "auto_report", lambda r: r["stop"].update(reason="stale", evidence={"x": 1})
        )
    ),
}


def _validate(repo: Path) -> int:
    return coordinator(repo, "ledger", "validate").returncode


def test_a_batch_with_every_sealed_record_kind_passes_both_commands(
    tmp_path: Path,
) -> None:
    rich_state(tmp_path)

    assert coordinator(tmp_path, "ledger", "validate").returncode == 0
    result = migrate(tmp_path)

    assert result.returncode == 0, result.stderr


def test_a_batch_planned_before_the_approval_policy_passes_both_commands(
    tmp_path: Path,
) -> None:
    build_state(tmp_path)
    for drop in (edit_batch, edit_plan):
        drop(tmp_path, lambda record: record.pop("approval_policy"))

    assert _validate(tmp_path) == 0
    assert migrate(tmp_path).returncode == 0


def test_a_batch_carrying_a_confirmed_architect_report_passes_both_commands(
    tmp_path: Path,
) -> None:
    rich_state(tmp_path)
    link: JsonObject = {
        "batch_id": "batch-00000000-0000-4000-8000-000000000001",
        "approved_by": "Malove",
        "approved_at": MOMENT,
        "last_accepted": None,
        "definition_of_done_matches": True,
        "architect": {
            "batch_id": "batch-00000000-0000-4000-8000-000000000001",
            "dispatch_id": "dispatch-00000000-0000-4000-8000-000000000001",
            "report": "reports/dispatch-00000000-0000-4000-8000-000000000001.json",
            "report_sha256": "a" * 64,
            "commit_plan_sha256": None,
            "confirmed_by": "Reviewer",
            "confirmed_at": MOMENT,
        },
        "start_commit": None,
        "rebase_target_commit": None,
    }
    for edit in (edit_batch, edit_plan):
        edit(tmp_path, lambda record: record.update(supersedes=link))

    assert _validate(tmp_path) == 0
    assert migrate(tmp_path).returncode == 0


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_state_ledger_validate_rejects_is_refused_by_migrate_and_nothing_changes(
    case: str, tmp_path: Path
) -> None:
    rich_state(tmp_path)
    CASES[case](tmp_path)
    before = tree(tmp_path / STATE_REL)

    validated = coordinator(tmp_path, "ledger", "validate")
    result = migrate(tmp_path)

    assert validated.returncode != 0, f"ledger validate accepts the {case} state"
    assert result.returncode == 2, result.stderr
    # Both name the same defect: Rust words it as Python does, then names the record.
    reason = (
        validated.stderr.splitlines()[0].removeprefix("ERROR: ").split(": batch-")[0]
    )
    assert reason in result.stderr.splitlines()[0]
    assert result.stdout == ""
    assert "REMEDY:" in result.stderr
    assert tree(tmp_path / STATE_REL) == before
    assert not (tmp_path / ".harness/orchestration/state-snapshots").exists()


def _progress_dispatch(
    role: str, state: str, decision: str | None = None
) -> JsonObject:
    entry: JsonObject = {
        "dispatch_id": f"dispatch-{uuid.uuid4()}",
        "role": role,
        "state": state,
    }
    if decision is not None:
        entry["decision"] = {"decision": decision}
    return entry


def test_progress_shows_an_accepted_architect_and_a_running_second_developer() -> None:
    from harness.orchestration.workflow.batch_progress import batch_progress

    batch: JsonObject = {
        "required_gates": ["review", "qa"],
        "dispatches": [
            _progress_dispatch("architect", "reported", "accept"),
            _progress_dispatch("developer", "reported", "retry"),
            _progress_dispatch("developer", "dispatched"),
        ],
    }

    assert batch_progress(batch) == {
        "segments": [
            {"role": "architect", "status": "done", "attempts": 1},
            {"role": "developer", "status": "running", "attempts": 2},
            {"role": "code-review", "status": "waiting", "attempts": 0},
            {"role": "qa", "status": "waiting", "attempts": 0},
            {"role": "publish", "status": "waiting", "attempts": 0},
        ]
    }


def test_progress_counts_a_writer_after_accepted_qa_as_publish() -> None:
    from harness.orchestration.workflow.batch_progress import batch_progress

    batch: JsonObject = {
        "required_gates": ["review", "qa"],
        "dispatches": [
            _progress_dispatch("architect", "reported", "accept"),
            _progress_dispatch("developer", "reported", "accept"),
            _progress_dispatch("code-review", "reported", "accept"),
            _progress_dispatch("qa", "reported", "accept"),
            _progress_dispatch("developer", "working"),
        ],
    }

    segments = batch_progress(batch)["segments"]

    assert segments[1] == {"role": "developer", "status": "done", "attempts": 1}
    assert segments[-1] == {"role": "publish", "status": "running", "attempts": 1}


def test_batch_list_carries_progress_for_each_batch(tmp_path: Path) -> None:
    import argparse

    from harness.orchestration.workflow import batch as batch_module

    from .runtime_store_support import write_coordinator_state

    repo, _ = write_coordinator_state(tmp_path, report=False)

    listed = batch_module.list_batches(
        argparse.Namespace(
            repo=str(repo), state_dir=None, ticket=None, state=None, open=False
        )
    )

    (only,) = listed["batches"]
    assert only["progress"]["segments"][0] == {
        "role": "architect",
        "status": "running",
        "attempts": 1,
    }


# -- ADR 0048: a closed batch is marked for deletion by the state ``deleting`` --------------------


def _batch_in(tmp_path: Path, state: str) -> tuple[LifecycleLedger, Path]:
    """A file ledger holding one batch without dispatches in ``state``."""
    ledger = seed_file_ledger(tmp_path / "state")
    root = ledger.records_root()
    ledger.write_immutable(
        root / "plans" / "batch-deleting.json", {"batch_id": "batch-deleting"}
    )
    path = root / "batches" / "batch-deleting.json"
    ledger.write_immutable(
        path, {"batch_id": "batch-deleting", "state": state, "dispatches": []}
    )
    return ledger, path


@pytest.mark.parametrize("closed", ["completed", "not-required", "abandoned"])
def test_a_closed_batch_moves_to_deleting(tmp_path: Path, closed: str) -> None:
    ledger, path = _batch_in(tmp_path, closed)

    ledger.replace(path, {**load(path), "state": "deleting"})

    assert load(path)["state"] == "deleting"


@pytest.mark.parametrize("open_state", ["active", "failed", "blocked", "paused"])
def test_an_open_batch_is_refused_deleting_with_a_batch_abandon_hint(
    tmp_path: Path, open_state: str
) -> None:
    ledger, path = _batch_in(tmp_path, open_state)
    before = path.read_bytes()

    with pytest.raises(LedgerError) as refused:
        ledger.replace(path, {**load(path), "state": "deleting"})

    assert "batch-deleting" in str(refused.value)
    assert open_state in str(refused.value)
    assert "batch abandon" in (refused.value.remedy or "")
    assert path.read_bytes() == before


def test_a_batch_marked_deleting_stays_deleting(tmp_path: Path) -> None:
    ledger, path = _batch_in(tmp_path, "completed")
    ledger.replace(path, {**load(path), "state": "deleting"})

    with pytest.raises(LedgerError):
        ledger.replace(path, {**load(path), "state": "completed"})


# -- ADR 0048: ``batch mark-delete`` ----------------------------------------------------------------

HUMAN = ("--approved-by", "operator", "--approved-at", "2026-11-13T09:00:00Z")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    if sys.platform == "win32":
        pytest.skip("the seam tests drive a Unix-socket runtime")
    opened = Store(tmp_path)
    yield opened
    opened.stop_runtime()


def _record(store: Store, path: str) -> JsonObject:
    return store_records(store.repo, store.runtime, path)[path]


def _abandon(store: Store, batch: str) -> None:
    done = store.run("batch", "abandon", "--batch", batch, *HUMAN, "--reason", "closed")
    assert done.returncode == 0, done.stderr


def _mark(store: Store, *arguments: str) -> subprocess.CompletedProcess[str]:
    return store.run("batch", "mark-delete", *arguments)


def _marked(done: subprocess.CompletedProcess[str]) -> JsonObject:
    assert done.returncode == 0, done.stderr
    result: JsonObject = json.loads(done.stdout)
    return result


def _decisions(store: Store) -> list[JsonObject]:
    """The ``mark-delete`` decisions of the store audit, in order."""
    with sqlite3.connect(store.database) as connection:
        rows = connection.execute(
            "SELECT details_json FROM audit ORDER BY seq"
        ).fetchall()
    found: list[JsonObject] = []
    for (details,) in rows:
        decision = json.loads(details).get("decision")
        if isinstance(decision, dict) and decision.get("decision") == "mark-delete":
            found.append(decision)
    return found


def _with_base_branch(store: Store) -> None:
    (store.repo / ".harness" / "project.json").write_text(
        json.dumps({"qa_gate_commands": ["true"], "base_branch": "master"}),
        encoding="utf-8",
    )


def test_mark_delete_refuses_an_open_batch_with_a_batch_abandon_hint(
    store: Store,
) -> None:
    before = _record(store, store.batch_path)

    done = _mark(store, "--batch", store.batch, *HUMAN, "--reason", "merged")

    assert done.returncode != 0
    assert "batch abandon" in done.stderr
    assert _record(store, store.batch_path) == before


def test_mark_delete_marks_a_closed_batch_and_records_the_human_approval(
    store: Store,
) -> None:
    _abandon(store, store.batch)

    result = _marked(_mark(store, "--batch", store.batch, *HUMAN, "--reason", "merged"))

    assert result["marked"] == [{"batch_id": store.batch, "dispatch_statuses": []}]
    assert result["already_deleting"] == []
    assert result["skipped"] == []
    assert _record(store, store.batch_path)["state"] == "deleting"
    [decision] = _decisions(store)
    assert decision["approver"] == {"kind": "human", "name": "operator"}
    assert decision["approved_at"] == "2026-11-13T09:00:00Z"
    assert decision["reason"] == "merged"
    assert decision["selector"] == {"kind": "batch", "value": store.batch}

    again = _marked(_mark(store, "--batch", store.batch, *HUMAN, "--reason", "merged"))

    assert again["marked"] == []
    assert again["already_deleting"] == [{"batch_id": store.batch}]


def test_mark_delete_moves_a_live_status_of_a_closed_batch_in_the_same_request(
    tmp_path: Path,
) -> None:
    if sys.platform == "win32":
        pytest.skip("the seam tests drive a Unix-socket runtime")
    # The store refuses to give a dispatch of a closed batch a live status again (#1370), so only
    # a file ledger an older coordinator left brings this state into the store.
    repo, batch, dispatch = legacy_closed_batch_with_live_status(tmp_path)
    runtime = ServingRuntime(repo)
    try:
        marking = (
            "batch",
            "mark-delete",
            "--batch",
            batch,
            *HUMAN,
            "--reason",
            "merged",
        )
        result = _marked(coordinator_with(repo, runtime, *marking))

        assert result["marked"] == [
            {"batch_id": batch, "dispatch_statuses": [dispatch]}
        ]
        batch_path, status_path = (
            f"batches/{batch}.json",
            f"dispatch-status/{dispatch}.json",
        )
        records = store_records(repo, runtime, batch_path, status_path)
        assert records[batch_path]["state"] == "deleting"
        assert records[status_path]["state"] == "deleting"
        assert (
            store_call(repo, runtime, "state.validate", {"full": True})["valid"] is True
        )
    finally:
        runtime.stop()


def test_mark_delete_by_ticket_skips_an_open_batch_and_marks_it_once_closed(
    store: Store,
) -> None:
    ticket = str(_record(store, store.batch_path)["ticket"])

    open_result = _marked(
        _mark(store, "--ticket", ticket, *HUMAN, "--reason", "merged")
    )

    assert open_result["marked"] == []
    assert open_result["skipped"] == [{"batch_id": store.batch, "state": "active"}]
    _abandon(store, store.batch)

    closed = _marked(_mark(store, "--ticket", ticket, *HUMAN, "--reason", "merged"))

    assert closed["marked"] == [{"batch_id": store.batch, "dispatch_statuses": []}]
    empty = _marked(_mark(store, "--ticket", "#424242", *HUMAN, "--reason", "merged"))
    assert empty == {
        "selector": {"kind": "ticket", "value": "#424242"},
        "approved_by": "operator",
        "marked": [],
        "already_deleting": [],
        "skipped": [],
    }


def test_mark_delete_by_integration_ref_marks_only_the_batches_of_that_epic(
    store: Store, tmp_path: Path
) -> None:
    _abandon(store, store.batch)
    subprocess.run(
        ["git", "push", "origin", "master:integration/epic"],
        cwd=store.repo,
        check=True,
        capture_output=True,
    )
    worktree = tmp_path / "epic-worktree"
    subprocess.run(
        [
            "git",
            "worktree",
            "add",
            "-b",
            "feature/issue-798-epic",
            str(worktree),
            "master",
        ],
        cwd=store.repo,
        check=True,
        capture_output=True,
    )
    created = store.run(
        "batch", "create", "--ticket", "#798", "--branch", "feature/issue-798-epic",
        "--worktree", str(worktree), "--allowed-path", "services/**",
        "--integration-ref", "integration/epic", "--definition-of-done", "epic work",
        "--prohibited-change", "secrets", "--expected-file", "services/x.py",
        "--expected-service", "core", "--expected-changed-lines", "10",
    )  # fmt: skip
    epic = str(_marked(created)["batch_id"])
    _abandon(store, epic)

    refused = _mark(store, "--integration-ref", "master", *HUMAN, "--reason", "merged")
    result = _marked(
        _mark(
            store, "--integration-ref", "integration/epic", *HUMAN, "--reason", "merged"
        )
    )

    assert refused.returncode != 0
    assert "--ticket" in refused.stderr
    assert result["marked"] == [{"batch_id": epic, "dispatch_statuses": []}]
    assert _record(store, store.batch_path)["state"] == "abandoned"


def test_mark_delete_after_merge_records_the_policy_and_the_merge_commit(
    store: Store,
) -> None:
    _with_base_branch(store)
    _abandon(store, store.batch)
    merged = subprocess.run(
        ["git", "rev-parse", "refs/remotes/origin/master"],
        cwd=store.repo, check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip

    result = _marked(
        _mark(store, "--batch", store.batch, "--after-merge", "--merge-commit", merged)
    )

    assert result["approved_by"] == "policy:after-merge"
    assert result["marked"] == [{"batch_id": store.batch, "dispatch_statuses": []}]
    [decision] = _decisions(store)
    assert decision["approver"] == {"kind": "policy", "name": "policy:after-merge"}
    assert decision["merge_commit"] == merged
    assert decision["base_branch"] == "master"
    assert decision["reason"] == f"merged into origin/master by {merged}"


def test_mark_delete_after_merge_refuses_a_commit_outside_the_base_and_marks_nothing(
    store: Store,
) -> None:
    _with_base_branch(store)
    _abandon(store, store.batch)
    elsewhere = subprocess.run(
        ["git", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "not merged"],
        cwd=store.repo, check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    audit_before = store.audit_records()

    done = _mark(
        store, "--batch", store.batch, "--after-merge", "--merge-commit", elsewhere
    )

    assert done.returncode != 0
    assert "git fetch origin master" in done.stderr
    assert store.audit_records() == audit_before
    assert _record(store, store.batch_path)["state"] == "abandoned"


@pytest.mark.parametrize(
    "arguments",
    [
        ("--after-merge", "--merge-commit", "a" * 40, *HUMAN, "--reason", "both"),
        ("--merge-commit", "a" * 40),
        (),
        ("--approved-by", "operator", "--approved-at", "2026-11-13T09:00:00Z"),
    ],
    ids=["mixed", "commit-without-after-merge", "no-approval", "no-reason"],
)
def test_mark_delete_needs_exactly_one_approval_path(
    store: Store, arguments: tuple[str, ...]
) -> None:
    _abandon(store, store.batch)

    done = _mark(store, "--batch", store.batch, *arguments)

    assert done.returncode != 0
    assert _record(store, store.batch_path)["state"] == "abandoned"


def test_mark_delete_by_dispatch_refuses_a_live_batch_and_marks_the_status_of_a_closed_one(
    store: Store,
) -> None:
    refused = _mark(store, "--dispatch", store.dispatch, *HUMAN, "--reason", "merged")

    assert refused.returncode != 0
    assert store.batch in refused.stderr
    assert "batch abandon" in refused.stderr
    _abandon(store, store.batch)
    batch_before = _record(store, store.batch_path)

    result = _marked(
        _mark(store, "--dispatch", store.dispatch, *HUMAN, "--reason", "merged")
    )

    assert result["marked"] == [
        {"dispatch_id": store.dispatch, "dispatch_statuses": [store.dispatch]}
    ]
    assert _record(store, store.status_path)["state"] == "deleting"
    assert _record(store, store.batch_path) == batch_before
    again = _marked(
        _mark(store, "--dispatch", store.dispatch, *HUMAN, "--reason", "merged")
    )
    assert again["already_deleting"] == [{"dispatch_id": store.dispatch}]
    after_merge = _mark(
        store, "--dispatch", store.dispatch, "--after-merge", "--merge-commit", "a" * 40
    )
    assert after_merge.returncode != 0


def test_mark_delete_refuses_the_file_ledger_epoch(tmp_path: Path) -> None:
    repo, ids = write_coordinator_state(tmp_path, report=False)
    before = tree(repo / STATE_REL)

    done = coordinator(
        repo,
        "batch",
        "mark-delete",
        "--batch",
        ids["batch_id"],
        *HUMAN,
        "--reason",
        "merged",
    )

    assert done.returncode != 0
    assert "runtime-store epoch" in done.stderr
    assert tree(repo / STATE_REL) == before


# -- ADR 0048: ``batch purge`` ----------------------------------------------------------------------


def _purge(store: Store, *arguments: str) -> subprocess.CompletedProcess[str]:
    return store.run("batch", "purge", *arguments)


def _writes(store: Store) -> int:
    """The number of ``state.write`` requests the store committed."""
    with sqlite3.connect(store.database) as connection:
        (count,) = connection.execute(
            "SELECT COUNT(*) FROM operations WHERE operation = 'state.write' AND state = 'committed'"
        ).fetchone()
    return int(count)


def _mark_deleting(store: Store) -> None:
    _abandon(store, store.batch)
    _marked(_mark(store, "--batch", store.batch, *HUMAN, "--reason", "merged"))


def test_purge_deletes_a_deleting_batch_in_one_request_and_hides_it_everywhere(
    store: Store,
) -> None:
    _mark_deleting(store)
    writes_before = _writes(store)

    result = _marked(_purge(store, "--batch", store.batch))

    assert result == {
        "purged": [{"batch_id": store.batch, "dispatches": [store.dispatch]}],
        "refused": [],
    }
    assert _writes(store) == writes_before + 1
    listed = store.run("batch", "list")
    assert listed.returncode == 0, listed.stderr
    assert store.batch not in listed.stdout
    status = store.run("dispatch", "status")
    assert status.returncode == 0, status.stderr
    assert store.dispatch not in status.stdout
    assert store.validate(full=True)["valid"] is True


def test_purge_without_a_selector_purges_every_deleting_batch(store: Store) -> None:
    _mark_deleting(store)

    result = _marked(_purge(store))

    assert [entry["batch_id"] for entry in result["purged"]] == [store.batch]


def test_purge_refuses_a_batch_that_is_not_deleting_with_a_mark_delete_hint(
    store: Store,
) -> None:
    _abandon(store, store.batch)
    audit_before = store.audit_records()

    done = _purge(store, "--batch", store.batch)

    assert done.returncode != 0
    assert "batch mark-delete" in done.stderr
    assert store.audit_records() == audit_before
    assert _record(store, store.batch_path)["state"] == "abandoned"


def test_purge_keeps_a_batch_with_a_live_execution_deleting_and_names_the_reason(
    store: Store,
) -> None:
    _mark_deleting(store)
    # A process on another host: the supervisor cannot observe it, so it stays alive (`unknown`).
    with sqlite3.connect(store.database) as connection:
        connection.execute(
            "DELETE FROM executions WHERE dispatch_id = ?", (store.dispatch,)
        )
        connection.execute(
            "INSERT INTO executions (id, dispatch_id, state, launch_json, execution_deadline,"
            " stop_grace_seconds, poll_interval_seconds, lease_owner_json, created_at, updated_at,"
            " host, pid, start_time)"
            " VALUES ('execution-live', ?, 'unknown', '{}', ?, 30, 15, '{}', ?, ?,"
            " 'another-host', 42, '1')",
            (store.dispatch, MOMENT, MOMENT, MOMENT),
        )

    result = _marked(_purge(store, "--batch", store.batch))

    assert result["purged"] == []
    [refused] = result["refused"]
    assert refused["batch_id"] == store.batch
    assert "execution-live" in refused["reason"]
    assert _record(store, store.batch_path)["state"] == "deleting"


def test_purge_refuses_the_file_ledger_epoch(tmp_path: Path) -> None:
    repo, ids = write_coordinator_state(tmp_path, report=False)
    before = tree(repo / STATE_REL)

    done = coordinator(repo, "batch", "purge", "--batch", ids["batch_id"])

    assert done.returncode != 0
    assert "runtime-store epoch" in done.stderr
    assert "ledger migrate" in done.stderr
    assert tree(repo / STATE_REL) == before
