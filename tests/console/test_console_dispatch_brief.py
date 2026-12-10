"""The brief of one dispatch for «Отчёты и публикация»: an allowlist of the immutable dispatch
record the ledger view already holds, with recognizable secrets masked."""

from __future__ import annotations

from harness.configuration import SECRET_MASK
from harness.console.kernel.dispatch_brief import BRIEF_FIELDS, dispatch_brief
from harness.console.kernel.reports import LedgerView
from harness.json_types import JsonObject

RECORD: JsonObject = {
    "dispatch_id": "d-qa",
    "batch_id": "b-887",
    "ticket": "#887",
    "role": "qa",
    "access": "read-only",
    "purpose": "work",
    "branch": "feature/issue-887",
    "created_at": "2026-11-08T11:15:00+00:00",
    "definition_of_done": ["Отчёт QA перечисляет каждую проверку.", 7],
    "write_paths": [],
    "allowed_paths": ["harness/console/"],
    "review_scope": ["harness/console/kernel/reports.py"],
    "prohibited_changes": ["Не коммитить в master.", "token=abcdef123456"],
    "verification_commands": ["make lint"],
    "required_gates": ["review", "qa"],
    # Everything below is in the record and must never reach the console.
    "worktree": "/home/someone/project/.harness/worktrees/b-887",
    "report_staging_path": "/home/someone/project/.harness/inbox/d-qa.json",
    "coordinator_approval": {"approved_by": "human:someone"},
    "resolved_model": "model-x",
    "context_package_summary": {"files": ["a.py"]},
    "transition": {"next_role": "qa"},
    "state": "approved",
}


def _view(record: JsonObject) -> LedgerView:
    return LedgerView(_dispatches={"d-qa": record})


def test_the_brief_carries_only_the_allowlisted_fields() -> None:
    brief = dispatch_brief(_view(RECORD), "d-qa")
    assert brief is not None
    assert set(brief) == set(BRIEF_FIELDS)
    assert brief == {
        "dispatch_id": "d-qa",
        "batch_id": "b-887",
        "ticket": "#887",
        "role": "qa",
        "access": "read-only",
        "purpose": "work",
        "branch": "feature/issue-887",
        "created_at": "2026-11-08T11:15:00+00:00",
        "objective": ["Отчёт QA перечисляет каждую проверку."],
        "write_paths": [],
        "allowed_paths": ["harness/console/"],
        "review_scope": ["harness/console/kernel/reports.py"],
        "prohibited_changes": ["Не коммитить в master.", SECRET_MASK],
        "verification_commands": ["make lint"],
        "required_gates": ["review", "qa"],
    }
    text = repr(brief)
    for private in ("/home/someone", "human:someone", "model-x", "abcdef123456"):
        assert private not in text


def test_a_record_without_brief_fields_gives_empty_values() -> None:
    brief = dispatch_brief(_view({"role": "developer", "allowed_paths": None}), "d-qa")
    assert brief is not None
    assert brief["dispatch_id"] == "d-qa" and brief["role"] == "developer"
    assert brief["purpose"] == "" and brief["objective"] == []
    assert brief["allowed_paths"] == []


def test_an_unknown_dispatch_has_no_brief() -> None:
    assert dispatch_brief(_view(RECORD), "d-9") is None
