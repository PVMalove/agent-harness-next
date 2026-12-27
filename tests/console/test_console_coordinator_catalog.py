"""Unit tests of console logic; no application startup or external processes."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from harness.console.kernel.catalog import Reversibility
from harness.console.kernel.coordinator_catalog import (
    COORDINATOR_COMMANDS,
    CoordinatorCommand,
    subparser,
)
from harness.orchestration import coordinator

REPO = Path("/work/project")

ENTRIES = {entry.key: entry for entry in COORDINATOR_COMMANDS}

MINIMAL_VALUES = {
    "batch-create": {
        "ticket": "#1",
        "branch": "feature/x",
        "worktree": "wt",
        "definition_of_done": "done",
        "prohibited_change": "nothing",
    },
    "batch-approve": {"batch": "batch-1", "approved_by": "dev", "approved_at": "now"},
    "batch-abandon": {
        "batch": "batch-1",
        "approved_by": "dev",
        "approved_at": "now",
        "reason": "why",
    },
    "batch-mark-delete": {
        "batch": "batch-1",
        "approved_by": "dev",
        "approved_at": "now",
        "reason": "why",
    },
    "batch-purge": {"batch": "batch-1"},
    "batch-decide": {
        "batch": "batch-1",
        "decision": "accept",
        "approved_by": "dev",
        "approved_at": "now",
    },
    "batch-decision-packet": {"batch": "batch-1"},
    "dispatch-propose": {"batch": "batch-1"},
    "dispatch-create": {"batch": "batch-1"},
    "dispatch-cancel": {
        "dispatch": "dispatch-1",
        "approved_by": "dev",
        "approved_at": "now",
        "reason": "why",
    },
    "dispatch-send": {"dispatch": "dispatch-1"},
    "risk-assess": {
        "batch": "batch-1",
        "candidate_commit": "abc123",
        "changed_file": "a.py",
    },
    "context-package-register": {"batch": "batch-1", "candidate_commit": "abc123"},
    "batch-list": {"open": "1"},
    "batch-resume": {"batch": "batch-1", "reason": "why"},
    "batch-attention-check": {"batch": "batch-1"},
    "batch-attention-resolve": {
        "batch": "batch-1",
        "note": "handled",
        "approved_by": "dev",
        "approved_at": "now",
    },
    "recovery-status": {"batch": "batch-1"},
    "recovery-reload": {"batch": "batch-1"},
    "recovery-resume": {"batch": "batch-1"},
    "recovery-fix": {"batch": "batch-1", "json": "1"},
    "recovery-fix-apply": {"batch": "batch-1", "json": "1"},
    "recovery-abort": {"batch": "batch-1"},
    "dispatch-status": {},
    "qa-status": {},
    "ledger-status": {},
    "ledger-lock-status": {},
    "ledger-release-lock": {
        "force": "1",
        "approved_by": "dev",
        "approved_at": "now",
        "reason": "orphaned worker",
    },
}

EXPECTED_HANDLER = {
    "batch-create": "create_batch",
    "batch-approve": "approve_batch",
    "batch-abandon": "abandon_batch",
    "batch-mark-delete": "mark_delete_batch",
    "batch-purge": "purge_batch",
    "batch-decide": "decide_batch",
    "batch-decision-packet": "decision_packet",
    "dispatch-propose": "create_dispatch",
    "dispatch-create": "create_dispatch",
    "dispatch-cancel": "cancel_dispatch",
    "dispatch-send": "send_dispatch",
    "risk-assess": "assess_risk",
    "context-package-register": "register_context_package",
    "batch-list": "list_batches",
    "batch-resume": "resume_batch",
    "batch-attention-check": "attention_check",
    "batch-attention-resolve": "attention_resolve",
    "recovery-status": "recovery_status",
    "recovery-reload": "recovery_reload",
    "recovery-resume": "recovery_resume",
    "recovery-fix": "recovery_fix",
    "recovery-fix-apply": "recovery_fix",
    "recovery-abort": "recovery_abort",
    "dispatch-status": "dispatch_status",
    "qa-status": "qa_status",
    "ledger-status": "ledger_status",
    "ledger-lock-status": "ledger_lock_status",
    "ledger-release-lock": "release_ledger_lock",
}

EXPECTED_REVERSIBILITY = {
    "batch-create": Reversibility.REVERSIBLE,
    "batch-approve": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "batch-abandon": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "batch-mark-delete": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "batch-purge": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "batch-decide": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "batch-decision-packet": Reversibility.REVERSIBLE,
    "dispatch-propose": Reversibility.REVERSIBLE,
    "dispatch-create": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "dispatch-cancel": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "dispatch-send": Reversibility.EXTERNAL_CHANGE,
    "risk-assess": Reversibility.REVERSIBLE,
    "context-package-register": Reversibility.REVERSIBLE,
    "batch-list": Reversibility.REVERSIBLE,
    "batch-resume": Reversibility.REVERSIBLE,
    "batch-attention-check": Reversibility.REVERSIBLE,
    "batch-attention-resolve": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "recovery-status": Reversibility.REVERSIBLE,
    "recovery-reload": Reversibility.REVERSIBLE,
    "recovery-resume": Reversibility.TERMINAL_COORDINATOR_ACTION,
    "recovery-fix": Reversibility.REVERSIBLE,
    "recovery-fix-apply": Reversibility.OVERWRITES_MANAGED_FILES,
    "recovery-abort": Reversibility.REVERSIBLE,
    "dispatch-status": Reversibility.REVERSIBLE,
    "qa-status": Reversibility.REVERSIBLE,
    "ledger-status": Reversibility.REVERSIBLE,
    "ledger-lock-status": Reversibility.REVERSIBLE,
    "ledger-release-lock": Reversibility.TERMINAL_COORDINATOR_ACTION,
}

# dispatch-status records only the first proof that a docker dispatch stopped; it stays a poll.
EXPECTED_READS = {
    "batch-list",
    "batch-decision-packet",
    "dispatch-status",
    "qa-status",
    "ledger-status",
    "ledger-lock-status",
}


def test_catalog_covers_exactly_the_operator_facing_coordinator_subcommands() -> None:
    """Проверить, что каталог содержит ровно все подкоманды координатора для оператора."""
    assert set(ENTRIES) == set(EXPECTED_REVERSIBILITY)
    assert len(ENTRIES) == len(COORDINATOR_COMMANDS)


def test_reversibility_matches_the_approved_architect_design() -> None:
    """Проверить соответствие классов обратимости команд утверждённому дизайну архитектора."""
    assert {
        key: entry.reversibility for key, entry in ENTRIES.items()
    } == EXPECTED_REVERSIBILITY


def test_coordinator_commands_mutate_unless_declared_reads() -> None:
    """Reversible coordinator writers still occupy the server's project mutation slot."""
    assert {key for key, entry in ENTRIES.items() if entry.read_only} == EXPECTED_READS
    assert all(
        ENTRIES[key].reversibility is Reversibility.REVERSIBLE for key in EXPECTED_READS
    )
    assert ENTRIES["batch-create"].reversibility is Reversibility.REVERSIBLE
    assert not ENTRIES["batch-create"].read_only


def _live_actions(entry: CoordinatorCommand) -> list[argparse.Action]:
    """Извлечь список действий парсера аргументов для указанной команды координатора."""
    return list(subparser(coordinator.parser(), entry.path)._actions)  # noqa: SLF001


@pytest.mark.parametrize("entry", COORDINATOR_COMMANDS, ids=lambda e: e.key)
def test_required_fields_match_the_live_parser(entry: CoordinatorCommand) -> None:
    """Проверить совпадение обязательных полей команды с реальным парсером аргументов."""
    live_required = {
        action.dest
        for action in _live_actions(entry)
        if getattr(action, "required", False)
    }
    assert {field.dest for field in entry.fields if field.required} == live_required


@pytest.mark.parametrize("entry", COORDINATOR_COMMANDS, ids=lambda e: e.key)
def test_choices_and_repeatable_fields_match_the_live_parser(
    entry: CoordinatorCommand,
) -> None:
    """Проверить совпадение допустимых значений и повторяемых полей с парсером аргументов."""
    live_by_dest = {action.dest: action for action in _live_actions(entry)}
    for field in entry.fields:
        live = live_by_dest[field.dest]
        assert field.repeatable == isinstance(live, argparse._AppendAction)
        expected_choices = tuple(str(c) for c in live.choices) if live.choices else None
        assert field.choices == expected_choices


@pytest.mark.parametrize("entry", COORDINATOR_COMMANDS, ids=lambda e: e.key)
def test_cli_argv_round_trips_into_the_named_handler(entry: CoordinatorCommand) -> None:
    """Проверить, что сформированные аргументы командной строки попадают в ожидаемый обработчик."""
    argv = entry.cli_argv(REPO, MINIMAL_VALUES[entry.key])
    assert argv[:4] == [
        "python",
        ".harness/orchestration/coordinator.py",
        "--repo",
        str(REPO),
    ]
    args = coordinator.parser().parse_args(argv[4:])
    assert args.handler is getattr(coordinator, EXPECTED_HANDLER[entry.key])


def test_repeatable_field_serialises_one_flag_value_pair_per_non_empty_line() -> None:
    """Проверить сериализацию повторяемого поля в пары флаг-значение для каждой непустой строки."""
    entry = ENTRIES["risk-assess"]
    values = {
        "batch": "batch-1",
        "candidate_commit": "abc123",
        "changed_file": "a.py\n\n  b.py  \n",
    }
    argv = entry.cli_argv(REPO, values)
    assert argv.count("--changed-file") == 2
    assert argv[argv.index("--changed-file") + 1] == "a.py"
    assert argv[-1] == "b.py"


def test_value_less_flag_is_passed_alone_only_when_set() -> None:
    """Проверить, что булев флаг без значения передаётся одиночным аргументом только при установке."""
    entry = ENTRIES["batch-list"]
    open_field = next(field for field in entry.fields if field.dest == "open")
    assert open_field.takes_value is False
    assert open_field.default is None
    assert entry.cli_argv(REPO, {"open": "1"})[-1] == "--open"
    assert "--open" not in entry.cli_argv(REPO, {"open": ""})


def test_dispatch_propose_renders_the_transition_without_an_approval() -> None:
    """The first step of a dispatch approval parses as a proposal and takes no approval fields."""
    entry = ENTRIES["dispatch-propose"]
    assert not entry.read_only
    assert not {"approved_by", "approved_at", "transition_digest"} & {
        field.dest for field in entry.fields
    }
    argv = entry.cli_argv(REPO, {"batch": "batch-1", "role": "developer"})
    args = coordinator.parser().parse_args(argv[4:])
    assert args.propose is True
    assert args.role == "developer"


def test_the_recovery_fix_preview_never_carries_apply_and_the_apply_entry_always_does() -> (
    None
):
    preview, apply = ENTRIES["recovery-fix"], ENTRIES["recovery-fix-apply"]
    assert "apply" not in {field.dest for field in preview.fields}
    assert not preview.accepts({"batch": "batch-1", "apply": "1"})
    assert "--apply" not in preview.cli_argv(REPO, {"batch": "batch-1", "json": "1"})
    assert not apply.accepts({"batch": "batch-1", "apply": "1"})
    argv = apply.cli_argv(REPO, {"batch": "batch-1", "json": "1"})
    assert argv[-1] == "--apply" and argv.count("--apply") == 1
    assert coordinator.parser().parse_args(argv[4:]).apply is True
    assert apply.needs_confirmation and not preview.needs_confirmation


def test_the_mark_delete_entry_asks_for_confirmation_and_never_offers_the_policy_approval() -> (
    None
):
    """The console approves a deletion as a human only: ``policy:after-merge`` stays a CLI path."""
    entry = ENTRIES["batch-mark-delete"]
    assert {"after_merge", "merge_commit"}.isdisjoint(
        field.dest for field in entry.fields
    )
    assert not entry.accepts({"batch": "batch-1", "merge_commit": "a" * 40})
    assert entry.needs_confirmation


@pytest.mark.parametrize("selector", ["ticket", "batch", "dispatch"])
def test_the_mark_delete_entry_passes_one_selector_and_the_operator_approval(
    selector: str,
) -> None:
    """The work-progress trash icon sends one selector with the approval (#1355); the parser of
    the coordinator reads them back unchanged."""
    entry = ENTRIES["batch-mark-delete"]
    values = {
        selector: "#1355" if selector == "ticket" else f"{selector}-1",
        "approved_by": "operator",
        "approved_at": "2026-12-04T07:00:00Z",
        "reason": "closed work",
    }
    assert entry.accepts(values)

    parsed = coordinator.parser().parse_args(entry.cli_argv(REPO, values)[4:])

    assert getattr(parsed, selector) == values[selector]
    assert (parsed.approved_by, parsed.approved_at, parsed.reason) == (
        "operator",
        "2026-12-04T07:00:00Z",
        "closed work",
    )
    assert parsed.after_merge is False


def test_the_purge_entry_asks_for_confirmation_and_takes_an_optional_batch() -> None:
    """A purge deletes rows for good, so the console confirms it; without a batch it purges every
    batch marked deleting."""
    entry = ENTRIES["batch-purge"]
    assert entry.needs_confirmation
    assert entry.accepts({})
    assert entry.accepts({"batch": "batch-1"})


@pytest.mark.parametrize("key", ["recovery-fix-apply", "recovery-resume"])
def test_the_job_service_refuses_an_unconfirmed_recovery_write(
    tmp_path: Path, key: str
) -> None:
    from harness.console.backend.composition import job_service
    from harness.console.backend.domain.jobs import JobRejected

    async def never(*args: object, **kwargs: object) -> int:
        raise AssertionError("an unconfirmed write must not run")

    service = job_service(tmp_path, executor=never)
    with pytest.raises(JobRejected) as rejected:
        service.start(
            {"command_id": key, "values": {"batch": "batch-1"}, "client": "tui"}
        )
    assert rejected.value.code == "confirmation_required"
