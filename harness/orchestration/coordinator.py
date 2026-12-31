#!/usr/bin/env python3
# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""Координатор возможностей бэкенд-оркестрации, нейтральный к рантайму: точка входа CLI.

Координатор управляет состоянием пакетов (batch), подтверждений (approval), диспетчеризации (dispatch)
и отчётов о завершении. Адаптер рантайма представляет собой явно выбранный транспорт: он получает
задание только после того, как CLI сохранит утверждённое неизменяемое задание (brief).

Этот модуль является фасадом над жизненным циклом и не содержит собственной логики: он разбирает
аргументы командной строки, маршрутизирует args.action к обработчику в workflow/, преобразует
HarnessError в код возврата и выводит результат в формате JSON. Сам жизненный цикл реализован в
core/ (константы, конфигурация, git, рабочее пространство), ledger/ (сохраняемость) и workflow/
(по одному модулю на каждый этап).
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

# `harness/bin/harness.py`'s package_files() copies this file verbatim into target projects as
# `.harness/orchestration/coordinator.py` -- a different directory name than the source tree's
# `harness/`. Alias `harness` to whichever of the two this file actually lives under so
# `from harness...` resolves the same way in both places. See docs/adr/0001.
_HARNESS_ROOT: Path = Path(__file__).resolve().parents[1]
if __name__ == "__main__" or _HARNESS_ROOT.name != "harness":
    # Installed runtime imports are read-only operations; lazy imports must not dirty checkouts.
    sys.dont_write_bytecode = True
_REPO_ROOT: Path = _HARNESS_ROOT.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if _HARNESS_ROOT.name != "harness" or not (_HARNESS_ROOT / "__init__.py").is_file():
    import importlib.machinery
    import importlib.util

    _spec = importlib.machinery.ModuleSpec("harness", None, is_package=True)
    _spec.submodule_search_locations = [str(_HARNESS_ROOT)]
    sys.modules["harness"] = importlib.util.module_from_spec(_spec)

from harness.errors import HarnessError, print_and_exit
from harness.fmea import triggers
from harness.fmea.ids import FmeaId
from harness.health.hook_catalog import call_programs_directly
from harness.orchestration.config_commands import validate_config as validate_config
from harness.orchestration.coordinator_cli import build_parser
from harness.orchestration.core import constants
from harness.orchestration.core.logging_context import (
    bind_cli_handler,
    current_log_context,
    extract_enrich_fields,
    log_context,
    log_guard_event,
    new_correlation_id,
)

_cli_logger = logging.getLogger("harness.orchestration.cli")

# -- Compatibility exports ----------------------------------------------------------------------
# Existing Python callers use these lifecycle helpers through the CLI module. Batch QA gets its
# narrower adapter from workflow.qa_integration; queue and lease operations need no adapter.
from harness.orchestration.core.config import _config as _config
from harness.orchestration.core.config import _role as _role
from harness.orchestration.core.constants import QA_LEASE_FIELDS as QA_LEASE_FIELDS
from harness.orchestration.core.constants import QA_QUEUE_FIELDS as QA_QUEUE_FIELDS
from harness.orchestration.core.constants import STATE_REL as STATE_REL
from harness.orchestration.core.git_utils import _candidate_commit as _candidate_commit
from harness.orchestration.core.utils import CoordinatorError as CoordinatorError
from harness.orchestration.core.utils import _moment as _moment
from harness.orchestration.core.utils import _non_empty as _non_empty
from harness.orchestration.core.utils import _now as _now
from harness.orchestration.core.utils import _read_object as _read_object
from harness.orchestration.core.utils import _repo as _repo
from harness.orchestration.core.utils import _safe_id as _safe_id
from harness.orchestration.ledger.ledger_ops import command_state as command_state
from harness.orchestration.ledger.ledger_ops import _load_batch as _load_batch
from harness.orchestration.ledger.ledger_ops import _load_dispatch as _load_dispatch
from harness.orchestration.ledger.ledger_ops import (
    _load_dispatch_status as _load_dispatch_status,
)
from harness.orchestration.workflow.approval import _approval as _approval
from harness.orchestration.workflow.history import (
    _accepted_qa_for_candidate as _accepted_qa_for_candidate,
)
from harness.orchestration.workflow.history import (
    _batch_for_ticket_branch as _batch_for_ticket_branch,
)
from harness.orchestration.workflow.history import (
    _validate_batch_integrity as _validate_batch_integrity,
)
from harness.orchestration.workflow.history import (
    _validate_dispatch as _validate_dispatch,
)
from harness.orchestration.workflow.reports import _persist_report as _persist_report
from harness.orchestration.workflow.reports import _validate_report as _validate_report

# -- CLI handlers -------------------------------------------------------------------------------
# One name per subcommand `coordinator_cli.build_parser` wires up; this module is the `handlers`
# module it resolves them on.
from harness.orchestration.infrastructure_retry import (
    retry_infrastructure_dispatch as retry_infrastructure_dispatch,
)
from harness.orchestration.ledger.lifecycle import set_lock_operation
from harness.orchestration.ledger.ledger_admin import clean_ledger as clean_ledger
from harness.orchestration.ledger.ledger_admin import (
    ledger_lock_status as ledger_lock_status,
)
from harness.orchestration.ledger.ledger_admin import ledger_status as ledger_status
from harness.orchestration.ledger.ledger_admin import validate_ledger as validate_ledger
from harness.orchestration.ledger.ledger_admin import migrate_ledger as migrate_ledger
from harness.orchestration.ledger.ledger_admin import (
    release_ledger_lock as release_ledger_lock,
)
from harness.orchestration.ledger.ledger_admin import reset_ledger as reset_ledger
from harness.orchestration.runtime_client import autopilot_start as autopilot_start
from harness.orchestration.runtime_client import autopilot_status as autopilot_status
from harness.orchestration.runtime_client import autopilot_stop as autopilot_stop
from harness.orchestration.runtime_client import pilot_start as pilot_start
from harness.orchestration.runtime_client import pilot_status as pilot_status
from harness.orchestration.runtime_client import pilot_stop as pilot_stop
from harness.orchestration.runtime_client import runtime_status as runtime_status
from harness.orchestration.runtime_client import saga_status as saga_status
from harness.orchestration.worktree_lifecycle import commit_worktree as commit_worktree
from harness.orchestration.worktree_lifecycle import create_worktree as create_worktree
from harness.orchestration.worktree_lifecycle import merge_worktree as merge_worktree
from harness.orchestration.worktree_lifecycle import rebase_worktree as rebase_worktree
from harness.orchestration.worktree_lifecycle import remove_worktree as remove_worktree
from harness.orchestration.worktree_session import check_session as check_session
from harness.orchestration.worktree_session import prepare_session as prepare_session
from harness.orchestration.workflow.attention import attention_check as attention_check
from harness.orchestration.workflow.attention import (
    attention_resolve as attention_resolve,
)
from harness.orchestration.workflow.attention import (
    record_context_pressure as record_context_pressure,
)
from harness.orchestration.workflow.auto_policy import auto_decide as auto_decide
from harness.orchestration.workflow.auto_report import auto_report as auto_report
from harness.orchestration.workflow.batch import abandon_batch as abandon_batch
from harness.orchestration.workflow.red_test import run_red_test as run_red_test
from harness.orchestration.workflow.scope_extension import extend_scope as extend_scope
from harness.orchestration.workflow.batch import approve_batch as approve_batch
from harness.orchestration.workflow.batch import create_batch as create_batch
from harness.orchestration.workflow.batch import list_batches as list_batches
from harness.orchestration.workflow.batch import (
    mark_batch_not_required as mark_batch_not_required,
)
from harness.orchestration.workflow.batch import (
    mark_delete_batch as mark_delete_batch,
)
from harness.orchestration.workflow.batch import preflight_batch as preflight_batch
from harness.orchestration.workflow.bugfix_changelog import (
    record_changelog as record_changelog,
)
from harness.orchestration.workflow.bugfix_target import (
    create_release_branch as create_release_branch,
)
from harness.orchestration.workflow.batch import purge_batch as purge_batch
from harness.orchestration.workflow.batch import resume_batch as resume_batch
from harness.orchestration.workflow.flow_execution import (
    decide_flow_gate as decide_flow_gate,
)
from harness.orchestration.workflow.pr_preparation import (
    pr_handoff as pr_handoff,
)
from harness.orchestration.workflow.three_axis_review import (
    decide_review_gate as decide_review_gate,
)
from harness.orchestration.workflow.recovery import (
    resume_stopped_batch as resume_stopped_batch,
)
from harness.orchestration.workflow.recovery import rewind_batch as rewind_batch
from harness.orchestration.workflow.recovery_commands import (
    recovery_abort as recovery_abort,
)
from harness.orchestration.workflow.recovery_commands import (
    recovery_fix as recovery_fix,
)
from harness.orchestration.workflow.recovery_commands import (
    recovery_reload as recovery_reload,
)
from harness.orchestration.workflow.recovery_commands import (
    recovery_resume as recovery_resume,
)
from harness.orchestration.workflow.recovery_commands import (
    recovery_status as recovery_status,
)
from harness.orchestration.workflow.carried_items import (
    carry_over_findings as carry_over_findings,
)
from harness.orchestration.workflow.completion import complete_report as complete_report
from harness.orchestration.workflow.context_package import (
    register_context_package as register_context_package,
)
from harness.orchestration.workflow.context_package import (
    show_context_package as show_context_package,
)
from harness.orchestration.workflow.decisions import decide_batch as decide_batch
from harness.orchestration.workflow.decisions import decision_packet as decision_packet
from harness.orchestration.workflow.delivery import observe_dispatch as observe_dispatch
from harness.orchestration.workflow.worker_logs import dispatch_logs as dispatch_logs
from harness.orchestration.workflow.delivery import dispatch_status as dispatch_status
from harness.orchestration.workflow.delivery import publish_dispatch as publish_dispatch
from harness.orchestration.workflow.delivery import (
    probe_dispatch_runtime as probe_dispatch_runtime,
)
from harness.orchestration.workflow.delivery import send_dispatch as send_dispatch
from harness.orchestration.workflow.delivery import wait_dispatch as wait_dispatch
from harness.orchestration.workflow.dispatch import cancel_dispatch as cancel_dispatch
from harness.orchestration.workflow.dispatch import create_dispatch as create_dispatch
from harness.orchestration.workflow.dispatch import (
    preflight_dispatch as preflight_dispatch,
)
from harness.orchestration.workflow.integration import (
    integration_collect_ci as integration_collect_ci,
)
from harness.orchestration.workflow.integration import (
    integration_link_evidence as integration_link_evidence,
)
from harness.orchestration.workflow.integration import (
    integration_next as integration_next,
)
from harness.orchestration.workflow.integration import (
    integration_prepare as integration_prepare,
)
from harness.orchestration.workflow.integration import (
    integration_status as integration_status,
)
from harness.orchestration.workflow.local_qa import (
    integration_local_qa as integration_local_qa,
)
from harness.orchestration.workflow.pr_refresh import (
    integration_refresh as integration_refresh,
)
from harness.orchestration.workflow.qa_integration import (
    clear_qa_lease as clear_qa_lease,
)
from harness.orchestration.workflow.qa_integration import qa_evidence as qa_evidence
from harness.orchestration.workflow.qa_integration import qa_log as qa_log
from harness.orchestration.workflow.qa_integration import qa_status as qa_status
from harness.orchestration.workflow.qa_integration import run_qa as run_qa
from harness.orchestration.workflow.reports import (
    checkpoint_dispatch as checkpoint_dispatch,
)
from harness.orchestration.workflow.reports import (
    heartbeat_dispatch as heartbeat_dispatch,
)
from harness.orchestration.workflow.reports import (
    rate_limited_dispatch as rate_limited_dispatch,
)
from harness.orchestration.workflow.reports import record_telemetry as record_telemetry
from harness.orchestration.workflow.reports import resume_dispatch as resume_dispatch
from harness.orchestration.workflow.reports import (
    self_report_dispatch as self_report_dispatch,
)
from harness.orchestration.workflow.reports import submit_report as submit_report
from harness.orchestration.workflow.resolver import (
    integration_resolve as integration_resolve,
)
from harness.orchestration.workflow.resolver import resolver_event as resolver_event
from harness.orchestration.workflow.risk import assess_risk as assess_risk
from harness.orchestration.workflow.runtime_pin import (
    restore_batch_runtime as restore_batch_runtime,
)

# -- Entry point --------------------------------------------------------------------------------
# `main()` re-runs a command on its batch's pinned runtime before any handler runs.
from harness.orchestration.workflow.runtime_pin import (
    pinned_runtime_command as pinned_runtime_command,
)


def parser() -> argparse.ArgumentParser:
    """Сконструировать парсер аргументов командной строки для CLI координатора."""
    # The CLI's two module arguments are the two halves this facade routes between: the command
    # handlers it exposes, and the fixed default vocabulary they validate against.
    return build_parser(sys.modules[__name__], constants)


# Commands the runtime serves without reading coordinator state: the runtime of a linked worktree is
# the one of its main checkout (ADR 0021), so their ``--repo`` may name the worktree.
_RUNTIME_SERVED: dict[str, frozenset[str] | None] = {
    "runtime": None,
    "pilot": None,
    "saga": None,
    "worktree": frozenset({"create", "remove", "commit", "rebase", "merge"}),
}


def _reads_coordinator_state(command: str | None, subcommand: str | None) -> bool:
    if command not in _RUNTIME_SERVED:
        return True
    served = _RUNTIME_SERVED[command]
    return served is not None and subcommand not in served


def _refuse_linked_worktree(repo: Path) -> None:
    """Refuse a linked Git worktree as ``--repo``: its orchestration state is not the main
    checkout's ledger. A coordinator session lands there after a ``cd <worktree>`` (#1387)."""
    marker = repo / ".git"
    if not marker.is_file():
        return
    try:
        text = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if not text.startswith("gitdir:"):
        return
    if Path(text.removeprefix("gitdir:").strip()).parent.name != "worktrees":
        return
    log_guard_event(
        _cli_logger,
        "cli.linked_worktree_refused",
        "refused linked Git worktree as --repo: %s",
        repo,
        level=logging.WARNING,
        source_context="harness.orchestration.cli",
        repo=str(repo),
    )
    raise CoordinatorError(
        f"--repo {repo} is a linked Git worktree, not the main checkout of the project",
        fmea=FmeaId.COORDINATOR_REPO_IS_LINKED_WORKTREE,
    )


def main() -> int:
    """Основная точка входа CLI координатора."""
    # Git Bash on Windows can inherit a legacy Windows code page while displaying UTF-8.  Emit
    # UTF-8 independently of that inherited setting so JSON evidence is never merely *shown* as
    # corrupted and mistaken for a damaged state record.
    for stream in (sys.stdout, sys.stderr):
        try:
            cast(io.TextIOWrapper, stream).reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    call_programs_directly(os.environ)
    args: argparse.Namespace = parser().parse_args()
    # The lock owner record names the command, so `ledger lock-status` can say what holds it.
    command = getattr(args, "command", None)
    subcommand = getattr(args, f"{command}_command", None) if command else None
    operation = " ".join(str(part) for part in (command, subcommand) if part)
    set_lock_operation(operation)
    enrich = extract_enrich_fields(args)
    if "correlation_id" not in enrich and "correlation_id" not in current_log_context():
        enrich["correlation_id"] = new_correlation_id("cli")
    with log_context(**enrich):
        try:
            if _reads_coordinator_state(command, subcommand):
                _refuse_linked_worktree(_repo(args))
            pinned = pinned_runtime_command(args)
            if pinned is not None:
                # No timeout by design: the re-run is this same command on the pinned runtime, which
                # applies the bounds the command has (`dispatch wait` its own deadline, for example).
                return subprocess.call(pinned)
            with command_state(args):
                output = bind_cli_handler(
                    args.handler,
                    command=str(command or ""),
                    subcommand=str(subcommand) if subcommand else None,
                )(args)
        except HarnessError as exc:
            triggers.record_error(
                _repo(args),
                exc,
                source="coordinator",
                command=operation,
                batch=getattr(args, "batch", None),
                dispatch=getattr(args, "dispatch", None),
            )
            return print_and_exit(exc)
    triggers.record_success(_repo(args), source="coordinator", command=operation)
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    if args.command == "worktree" and subcommand == "prepare" and args.launch:
        exit_code = output["exit_code"]
        assert isinstance(exit_code, int)
        return 128 - exit_code if exit_code < 0 else exit_code
    if args.command == "config" and output.get("valid") is False:
        return 2
    # A recovery refusal prints its structured diagnostics and exits 2, never waiting for input.
    if args.command == "recovery" and output.get("outcome") == "refused":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
