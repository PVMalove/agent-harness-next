"""A batch: the unit of work the coordinator plans, approves and closes.

Planning is bounded on purpose -- the scope preflight rejects a batch whose definition of done,
dependencies or expected size exceed the project's preflight policy, because an oversized batch is
what produces an oversized dispatch.  Approval, inventory and the two ways a batch can be closed
without a decision (abandon, not-required) live here.
"""

from __future__ import annotations

import argparse
import hashlib
import uuid
from collections.abc import Iterator
from dataclasses import replace as _vo_replace
from pathlib import Path
from typing import cast

from harness.fmea.ids import FmeaId
from harness.orchestration import acceptance_commands, mutation_phase, operational_hold
from harness.orchestration.contract import (
    ContractError,
    is_clean_path_pattern,
    paths_inside,
    role_write_ceiling,
)
from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.config import (
    _approval_policy,
    _batch_verification_commands,
    _communication_policy,
    _preflight_policy,
    _qa_gate_commands,
    _reject_sensitive,
    _verification_commands,
)
from harness.orchestration.core.constants import (
    ATTENTION_STATE_FIELDS,
    BATCH_WRITER_ROLES,
    DELETABLE_BATCH_STATES,
    INTEGRATION_SHA_PATTERN,
    LIVE_DISPATCH_STATES,
    PLAN_FIELDS,
    TERMINAL_BATCH_STATES,
    BatchState,
    batch_writer_role,
)
from harness.orchestration.core.git_utils import (
    _fetch_ref_tip,
    _git,
    _git_is_ancestor,
    _head_commit,
    _run_git,
)
from harness.orchestration.core.scope import effective_allowed_paths
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
    _safe_id,
    _strings,
)
from harness.orchestration.core.workspace import (
    _harness_runtime_sha256,
    _reject_non_english,
    _runtime_snapshot_root,
    _store_runtime_snapshot,
    _required_base_branch,
    _validate_branch,
    _validate_worktree,
)
from harness.orchestration.core import state_view
from harness.orchestration.worktree_lifecycle import require_committable_worktree
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    read_state,
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _records_root,
    _replace_record,
    _state_root,
    _write_record,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchRecord,
    DispatchStatusRecord,
    LedgerError,
    LifecycleLedger,
    PlanRecord,
    open_dispatch_statuses,
)
from harness.orchestration.ledger.repository import (
    open_state_repository,
    read_state_record,
)
from harness.orchestration.ledger.recovery_chain import terminal
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow import bugfix, flow_execution, supersede
from harness.orchestration.workflow.batch_progress import batch_progress
from harness.orchestration.workflow.bugfix_target import bugfix_target_preflight
from harness.orchestration.workflow.preserved_progress import PRESERVED_REWIND_REMEDY
from harness.orchestration.workflow.approval import (
    _approval,
)
from harness.orchestration.workflow.decisions import (
    _abandon_open_dispatches,
    _close_open_statuses,
    _discard_batch_leftovers,
    _record_abandon,
)
from harness.orchestration.workflow.history import (
    _settled,
    coding_gate,
    _validate_batch_integrity,
)

BRANCH_START_MISSING_BASE = "branch_start_missing_base"


def _reject_start_without_base(
    repo: Path, worktree: str, base: str, start: str | None
) -> None:
    """Refuse a batch whose worktree branch does not contain the integration base it pins.

    The batch measures its changes from that base when the branch starts below it, so the files
    of the upstream commits would count as changes of the ticket. ``batch create`` never moves the
    branch: the coordinator brings the base into it and repeats ``batch create``."""
    if start is None or _git_is_ancestor(repo, base, start):
        return
    raise CoordinatorError(
        f"{BRANCH_START_MISSING_BASE}: the branch of worktree {worktree} starts at {start}, "
        f"which does not contain the integration base {base}; the files of the upstream "
        "commits would count as changes of this batch. Fast-forward the issue branch with "
        f"'git -C {worktree} merge --ff-only {base}' (merge or rebase onto {base} when the "
        "branch has commits of its own)",
        fmea=FmeaId.BATCH_BASE_MISSING,
    )


def _batch_records(root: Path) -> Iterator[JsonObject]:
    """Every batch record of the ledger, in batch-id order."""
    for path in state_view.glob(
        _records_root(root) / BatchRecord.directory, "batch-*.json"
    ):
        yield read_state_record(root, path, "batch record")


def _check_batch_conflicts(root: Path, config: JsonObject, batch: JsonObject) -> None:
    """Admit another running batch only while the project's concurrency budget has room.

    Batches run in their own issue branch and worktree, so overlapping files and a shared zone
    label no longer exclude each other; the budget is the only limit on how many run at once.
    """
    budget = config.get("concurrency_budget")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
        raise CoordinatorError(
            "project orchestration config has an invalid concurrency_budget",
            remedy="set concurrency_budget to a positive integer in the project orchestration config",
        )
    active = 0
    for other in _batch_records(root):
        if (
            other.get("batch_id") == batch.get("batch_id")
            or terminal(other)
            or other.get("state")
            not in {
                "active",
                "awaiting-approval",
                "paused",
                "blocked",
                "failed",
            }
        ):
            continue
        active += 1
    # The count read every batch: a command that admits another batch in the meantime moves the
    # generation, and the write of this command is refused instead of exceeding the budget.
    state_view.depend_on_shared()
    if active >= budget:
        raise CoordinatorError(
            f"concurrency_budget ({budget}) is exhausted: {active} other batch(es) are already active",
            remedy=f"wait for an active batch to finish or close it, or raise concurrency_budget (currently {budget}) in .harness/orchestration.json",
        )


def _reject_duplicate_work(root: Path, ticket: str, branch: str, worktree: str) -> None:
    """Refuse a batch that repeats the ticket, issue branch or worktree of unfinished work.

    The guard is about the same work, not the same files: two tickets that touch one file are
    independent batches, but a second batch for one unfinished ticket would double the writer.
    Completed and abandoned batches stay audit evidence. Paused, blocked and failed batches
    retain their ticket, branch and worktree until an explicit operator refusal.
    """
    mine_worktree = str(Path(worktree).resolve())
    # The check reads every batch: a batch another command creates in the meantime moves the
    # generation, and the creation of this one is refused instead of doubling the work.
    others = list(_batch_records(root))
    state_view.depend_on_shared()
    for other in others:
        if terminal(other):
            continue
        other_worktree = other.get("worktree")
        for label, mine, theirs in (
            ("ticket", ticket, other.get("ticket")),
            ("branch", branch, other.get("branch")),
            (
                "worktree",
                mine_worktree,
                str(Path(other_worktree).resolve())
                if isinstance(other_worktree, str)
                else None,
            ),
        ):
            if mine == theirs:
                raise CoordinatorError(
                    f"batch {other.get('batch_id')} already holds unfinished work on this {label} ({mine})",
                    remedy=f"continue or close batch {other.get('batch_id')} ('batch list --open', then 'batch resume' or 'batch abandon') instead of planning a second batch for the same work",
                )


def _reject_role_ceiling_overflow(
    repo: Path, config: JsonObject, allowed_paths: list[str], role: str
) -> None:
    """Check the selected owner's assignment and write ceiling before planning.

    Args:
        repo: Project checkout used to load the role manifest.
        config: Validated project orchestration configuration.
        allowed_paths: Repository-relative paths and globs requested for the batch.
        role: Implementation role selected for the batch.

    Raises:
        CoordinatorError: A specialist lacks a write-mode assignment or the requested scope
            exceeds the role's configured write ceiling.
    """
    plans = config.get("assignment_plans")
    plan = plans.get(role) if isinstance(plans, dict) else None
    if role != "developer":
        if not isinstance(plan, dict):
            raise CoordinatorError(
                f"role {role!r} has no assignment plan",
                remedy=f"configure assignment_plans[{role!r}] before planning this batch",
            )
        if core_config._role(repo, role).get("mode") != "write":
            raise CoordinatorError(
                f"batch writer {role!r} must have a write-mode manifest",
                remedy=f"install the write-mode manifest for {role!r}",
            )
    if not isinstance(plan, dict) or not core_config._configured(repo):
        return
    try:
        ceiling = role_write_ceiling(config, plan, role)
    except ContractError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    if not paths_inside(allowed_paths, ceiling):
        raise CoordinatorError(
            f"allowed_paths {allowed_paths} exceed the {role} write ceiling {ceiling}",
            remedy=f"narrow --allowed-path, or widen assignment_plans[{role!r}].write_paths in the project orchestration config",
        )


def _planned_writer(args: argparse.Namespace) -> str:
    """Resolve the intended implementation owner for an unapproved plan.

    Args:
        args: Batch command arguments with an optional ``writer_role``.

    Returns:
        The selected role, defaulting to ``developer`` for an omitted argument.

    Raises:
        CoordinatorError: The value is outside the supported implementation roles.
    """
    role = getattr(args, "writer_role", None)
    if role is None:
        return "developer"
    if role not in BATCH_WRITER_ROLES:
        raise CoordinatorError(
            f"invalid batch writer role {role!r}",
            remedy=f"select --writer-role from {', '.join(BATCH_WRITER_ROLES)}",
        )
    return cast(str, role)


def _legacy_zone_paths(config: JsonObject, zone: object) -> list[str]:
    """The scope a pre-scope invocation meant: ``--zone`` naming a zone the project still declares."""
    zones = config.get("backend_zones")
    declared = (
        zones.get(zone.strip())
        if isinstance(zones, dict) and _non_empty(zone)
        else None
    )
    paths = declared.get("paths") if isinstance(declared, dict) else None
    return list(paths) if isinstance(paths, list) and paths else []


def _allowed_paths(args: argparse.Namespace) -> list[str]:
    """The explicit write scope a batch pins for its writer: repo-relative paths or globs."""
    value = getattr(args, "allowed_path", None)
    if value is None:
        return []
    paths = _strings(value, "allowed_paths", allow_empty=True)
    for path in paths:
        if not is_clean_path_pattern(path):
            raise CoordinatorError(
                f"allowed_paths must hold relative paths or globs without a leading '/', a backslash, or a '.', '..' or empty segment (got {path!r})",
                remedy="pass --allowed-path as a repo-relative path or glob such as 'src/orders/**'",
            )
    return sorted(set(paths))


def _scope_values(args: argparse.Namespace, name: str) -> list[str]:
    value = getattr(args, name, None)
    if value is None:
        return []
    return _strings(value, name, allow_empty=True)


def _expected_positive(args: argparse.Namespace, name: str) -> int | None:
    value = getattr(args, name, None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CoordinatorError(
            f"{name.replace('_', '-')} must be a positive integer when provided",
            remedy=f"pass a positive integer for --{name.replace('_', '-')}",
        )
    return value


def _scope_preflight(
    config: JsonObject,
    ticket: str,
    allowed_paths: list[str],
    definition_of_done: list[str],
    dependencies: list[str],
    args: argparse.Namespace,
) -> JsonObject:
    """Reject an oversized ticket before a batch, worktree dispatch, or model session exists."""
    policy = _preflight_policy(config)
    expected_files = sorted(set(_scope_values(args, "expected_file")))
    expected_services = sorted(set(_scope_values(args, "expected_service")))
    expected_changed_lines = _expected_positive(args, "expected_changed_lines")
    supplied_context_tokens = _expected_positive(args, "expected_context_tokens")
    real_dependencies = [item for item in dependencies if item != "none"]
    missing: list[str] = []
    if policy["require_estimates"]:
        if not expected_files:
            missing.append("--expected-file")
        if not expected_services:
            missing.append("--expected-service")
        if expected_changed_lines is None:
            missing.append("--expected-changed-lines")
    if missing:
        raise CoordinatorError(
            "batch preflight requires "
            + ", ".join(missing)
            + "; split the ticket or declare a bounded expected scope before any model dispatch",
            remedy="split the ticket or declare a bounded expected scope (definition-of-done/expected-files/etc.) before dispatching",
        )
    # A deterministic conservative admission estimate.  It prevents a tiny-looking line count
    # spread across many files from escaping the same context budget.  A caller can supply a
    # stricter observed estimate, but cannot lower this floor.
    derived_context_tokens = (expected_changed_lines or 0) * policy[
        "estimated_tokens_per_changed_line"
    ] + len(expected_files) * policy["estimated_tokens_per_file"]
    expected_context_tokens = max(supplied_context_tokens or 0, derived_context_tokens)
    problems: list[str] = []
    checks = {
        "definition_of_done_items": (
            len(definition_of_done),
            policy["max_definition_of_done_items"],
        ),
        "dependencies": (len(real_dependencies), policy["max_dependencies"]),
        "expected_files": (len(expected_files), policy["max_expected_files"]),
        "expected_services": (len(expected_services), policy["max_expected_services"]),
        "expected_changed_lines": (
            expected_changed_lines or 0,
            policy["max_expected_changed_lines"],
        ),
        "expected_context_tokens": (
            expected_context_tokens,
            policy["max_expected_context_tokens"],
        ),
    }
    for label, (actual, limit) in checks.items():
        if actual > limit:
            problems.append(f"{label}={actual} exceeds {limit}")
    if problems:
        raise CoordinatorError(
            "batch preflight rejected this ticket: "
            + "; ".join(problems)
            + ". Split it with /to-tickets before creating a batch.",
            remedy="split this ticket with /to-tickets before creating a batch",
        )
    return {
        "ticket": ticket,
        "allowed_paths": allowed_paths,
        "policy": policy,
        "definition_of_done_items": len(definition_of_done),
        "dependencies": real_dependencies,
        "expected_files": expected_files,
        "expected_services": expected_services,
        "expected_changed_lines": expected_changed_lines or 0,
        "expected_context_tokens": expected_context_tokens,
        "status": "pass",
        "checked_at": utils._now(),
    }


def preflight_batch(args: argparse.Namespace) -> JsonObject:
    """Check the requested scope and owner before creating a batch.

    Args:
        args: Batch preflight arguments, including the ticket, scope, and optional owner.

    Returns:
        The scope preflight result and the owner when explicitly selected.

    Raises:
        CoordinatorError: The assignment, scope, or estimated batch size fails preflight.
    """
    repo = _repo(args)
    config = core_config._config(repo)
    ticket = getattr(args, "ticket", None)
    if not _non_empty(ticket):
        raise CoordinatorError(
            "ticket must be a non-empty string",
            remedy="pass a non-empty --ticket",
        )
    # Issue #1542: the bugfix target stops on a label or an epic before the scope is estimated.
    target = bugfix_target_preflight(args)
    definition_of_done = _strings(
        getattr(args, "definition_of_done", None), "definition_of_done"
    )
    dependencies = _strings(
        getattr(args, "dependency", None) or ["none"], "dependencies"
    )
    allowed_paths = _allowed_paths(args)
    role = _planned_writer(args)
    if getattr(args, "writer_role", None) is not None:
        _reject_role_ceiling_overflow(repo, config, allowed_paths, role)
    result = _scope_preflight(
        config,
        ticket.strip(),
        allowed_paths,
        definition_of_done,
        dependencies,
        args,
    )
    # Always present, so the coordinator sees that no criterion names a command of QA (#1715).
    result[acceptance_commands.FIELD] = acceptance_commands.find(
        definition_of_done, _verification_commands(config)
    )
    if getattr(args, "writer_role", None) is not None:
        result["writer_role"] = role
    if target is not None:
        result["bugfix_target"] = target
    # Issue #1330: a test of an expected module that the scope leaves out is the most frequent
    # path a batch later has to be extended with; name it before the batch is planned.
    if allowed_paths:
        result["scope_hints"] = _companion_tests(
            repo, _scope_values(args, "expected_file"), allowed_paths
        )
    return result


def _companion_tests(
    repo: Path, expected_files: list[str], allowed_paths: list[str]
) -> list[str]:
    """Tracked test files that import one of the expected Python modules and lie outside
    ``allowed_paths``; advisory, so a failed Git query gives no hints."""
    modules = [
        path[: -len(".py")].replace("/", ".")
        for path in expected_files
        if path.endswith(".py") and not path.startswith("tests/")
    ]
    if not modules:
        return []
    found: set[str] = set()
    for module in modules:
        package, _, name = module.rpartition(".")
        escaped = package.replace(".", r"\.")
        pattern = (
            rf"{escaped}\.{name}([^a-z0-9_]|$)"
            rf"|from {escaped} import (.*[^a-z0-9_])?{name}([^a-z0-9_]|$)"
        )
        try:
            listing = _git(repo, "grep", "-l", "-E", pattern, "--", "tests")
        except CoordinatorError:
            continue
        found.update(line for line in listing.splitlines() if line.endswith(".py"))
    return sorted(path for path in found if not paths_inside([path], allowed_paths))


def create_batch(args: argparse.Namespace) -> JsonObject:
    """Create a planned batch and store its immutable scope and owner.

    Args:
        args: Batch creation arguments, including the ticket, issue checkout, and write scope.

    Returns:
        The new batch record in the ``planned`` state.

    Raises:
        CoordinatorError: The request fails scope, assignment, checkout, or lifecycle checks.
    """
    repo = _repo(args)
    config = core_config._config(repo)
    ticket = getattr(args, "ticket", None)
    branch = cast(
        str, getattr(args, "branch", None)
    )  # validated non-empty by _validate_branch below
    worktree = cast(
        str, getattr(args, "worktree", None)
    )  # validated non-empty by _validate_worktree below
    zone = getattr(args, "zone", None)  # legacy audit label; never a scheduling lock
    integration_ref = getattr(args, "integration_ref", None)
    dod = _strings(getattr(args, "definition_of_done", None), "definition_of_done")
    prohibited = _strings(
        getattr(args, "prohibited_change", None), "prohibited_changes"
    )
    dependencies = _strings(
        getattr(args, "dependency", None) or ["none"], "dependencies"
    )
    if not _non_empty(ticket):
        raise CoordinatorError(
            "ticket must be a non-empty string",
            remedy="pass a non-empty --ticket",
        )
    if zone is not None and not _non_empty(zone):
        raise CoordinatorError(
            "zone, when passed, must be a non-empty string",
            remedy="drop --zone (batches state their scope with --allowed-path) or pass a non-empty label",
        )
    _validate_branch(repo, branch)
    allowed_paths = _allowed_paths(args) or _legacy_zone_paths(config, zone)
    if not allowed_paths:
        raise CoordinatorError(
            "a batch must pin the explicit write scope of its writer",
            remedy="pass --allowed-path one or more times (for example --allowed-path 'src/orders/**', or '**' for the whole repository)",
        )
    _validate_worktree(repo, worktree)
    require_committable_worktree(repo, worktree)
    writer_role = _planned_writer(args)
    _reject_role_ceiling_overflow(repo, config, allowed_paths, writer_role)
    # ADR 0052, section 5: a bugfix batch takes its base from its target, and only a runtime
    # whose store has the schema version 9 may hold it. A batch without --kind skips both.
    planned_bugfix = bugfix.bugfix_plan(args, integration_ref)
    if planned_bugfix is not None:
        integration_ref = planned_bugfix[0]
        bugfix.require_bugfix_store(repo)
    # Nullable for epic-less tasks: falls back to the project's base_branch, the same field
    # `_validate_branch` falls back to, rather than inventing a second convention.
    fetch_ref = (
        integration_ref.strip()
        if _non_empty(integration_ref)
        else _required_base_branch(repo)
    )
    pinned_base = _fetch_ref_tip(repo, fetch_ref)
    goal = getattr(args, "goal", None)
    if goal is not None and (not _non_empty(goal) or len(goal) > 4096):
        raise CoordinatorError(
            "goal must be a non-empty string of at most 4096 characters",
            remedy="pass the approved bounded ticket goal through --goal",
        )
    _reject_non_english([goal] if goal else [], "goal")
    _reject_non_english(dod, "definition_of_done")
    _reject_non_english(prohibited, "prohibited_changes")
    scope_preflight = _scope_preflight(
        config, ticket.strip(), allowed_paths, dod, dependencies, args
    )
    # A superseding batch is approved by a human before the lock (issue #506).
    superseded = supersede.request(args)
    has_worktree = Path(worktree).is_dir()
    branch_start = _head_commit(Path(worktree) if has_worktree else repo)
    # A superseding batch keeps its branch: its rebase target brings the base in (issue #506).
    # A conflict-resolver batch (issue #534) exists to merge the moved base into its branch.
    if has_worktree and superseded is None and not getattr(args, "merges_base", False):
        _reject_start_without_base(repo, worktree, pinned_base, branch_start)
    root = _state_root(args, repo)
    developer_commands, review_commands = _batch_verification_commands(
        config, allowed_paths
    )
    requested_flow = getattr(args, "flow", None)
    allow_default_flow = True
    if getattr(args, "_disable_flow", False):
        if requested_flow is not None:
            raise CoordinatorError(
                f"cannot pass --flow {requested_flow!r} for a batch without flow execution",
                remedy="omit --flow",
            )
        allow_default_flow = False
    if planned_bugfix is not None:
        if requested_flow is not None:
            raise CoordinatorError(
                f"cannot pass --flow {requested_flow!r} with --kind bugfix",
                remedy="omit --flow: bugfix batches follow the bugfix lifecycle (ADR 0052)",
            )
        allow_default_flow = False
    if superseded is not None:
        source_batch = supersede._load_source(root, superseded[0])
        if not flow_execution.has_flow(source_batch):
            if requested_flow is not None:
                raise CoordinatorError(
                    f"cannot pass --flow {requested_flow!r} when superseding legacy batch "
                    f"{superseded[0]} without a flow_contract",
                    remedy="omit --flow to keep the superseded batch on the built-in pipeline, "
                    "or create a new batch without --supersedes",
                )
            allow_default_flow = False
    batch_id = f"batch-{uuid.uuid4()}"
    project_snapshot = getattr(config, "project_snapshot", None)
    if not isinstance(project_snapshot, dict):
        project_snapshot = core_config._project(repo)
    # ADR 0054, section 5: the phase reads only this frozen copy, never a later project.json. It is
    # frozen before the flow, whose graph depends on it.
    mutation_fields = mutation_phase.freeze_policy(project_snapshot, config)
    pinned_flow = flow_execution.pin_flow_contract(
        repo,
        batch_id,
        requested_flow,
        config=config,
        project_snapshot=project_snapshot,
        allow_default=allow_default_flow,
        writer_role=writer_role,
        mutation_qa=bool(mutation_fields),
    )
    record: JsonObject = {
        "batch_id": batch_id,
        "created_at": utils._now(),
        "base_commit": pinned_base,
        "integration_ref": integration_ref.strip()
        if _non_empty(integration_ref)
        else None,
        "integration_base_commit": pinned_base,
        "branch_start_commit": branch_start,
        "state": "planned",
        "ticket": ticket.strip(),
        "branch": branch.strip(),
        "worktree": worktree.strip(),
        "zone": zone.strip() if _non_empty(zone) else None,
        "allowed_paths": allowed_paths,
        "definition_of_done": dod,
        "goal": getattr(args, "goal", None) or "",
        "prohibited_changes": prohibited,
        "developer_verification_commands": developer_commands,
        "review_verification_commands": review_commands,
        "verification_commands": _qa_gate_commands(config),
        "required_gates": _strings(
            getattr(args, "required_gate", None) or ["none"], "required_gates"
        ),
        "dependencies": dependencies,
        "approval_policy": _approval_policy(config),
        "auto_retry_min_severity": core_config._auto_retry_min_severity(
            config, override=getattr(args, "auto_retry_min_severity", None)
        ),
        "communication_policy": _communication_policy(config),
        "scope_preflight": scope_preflight,
        "harness_runtime_sha256": _harness_runtime_sha256(repo),
        "dispatches": [],
        "risk_assessments": [],
        "risk_escalations": [],
        "risk_reassessment_required": False,
    }
    if pinned_flow is not None:
        flow_contract, flow_state = pinned_flow
        record["flow_contract"] = flow_contract
        record["flow_state"] = flow_state
        next_action = flow_execution.stage_next_action(record)
        if next_action is not None:
            record["next_action"] = next_action
    if getattr(args, "writer_role", None) is not None:
        record["writer_role"] = writer_role
    # Only when a criterion names a project command: any other batch keeps its shape (#1715). A flow
    # without a QA stage has nobody else to run the command, so its roles keep their lists.
    acceptance = acceptance_commands.find(dod, _verification_commands(config))
    if acceptance and (pinned_flow is None or flow_execution.has_role_stage(record, "qa")):
        record[acceptance_commands.FIELD] = acceptance
        for field, role_commands in (
            ("developer_verification_commands", developer_commands),
            ("review_verification_commands", review_commands),
        ):
            record[field] = acceptance_commands.leave_to_qa(
                role_commands,
                _verification_commands(config),
                acceptance_commands.commands(record),
            )
    if planned_bugfix is not None:
        record.update(bugfix.bugfix_fields(planned_bugfix[1]))
    # Frozen like the command lists, and only when configured: a legacy batch keeps its shape.
    if isinstance(config.get("retry_verification"), dict):
        record["retry_verification"] = config["retry_verification"]
    if isinstance(config.get("verification_plan_policy"), dict):
        record["verification_plan_policy"] = config["verification_plan_policy"]
        # The Repo Map policy shapes the import graph behind the plan, so it is frozen beside it.
        repo_map_policy = config.get("repo_map_policy")
        record["repo_map_policy"] = (
            repo_map_policy if isinstance(repo_map_policy, dict) else {}
        )
    try:
        record.update(mutation_fields)
        _reject_sensitive(record, "batch")
        ledger = LifecycleLedger(root)
        try:
            # Before the snapshot of the runtime: a refused batch leaves nothing behind.
            ledger.refuse_new_project(repo)
        except LedgerError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        _store_runtime_snapshot(
            root, _runtime_snapshot_root(repo).parent, record["harness_runtime_sha256"]
        )
        with _ledger_lock(ledger):
            try:
                ledger.ensure()
            except LedgerError as exc:
                raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
            _safe_id(record["batch_id"], "batch")
            _reject_duplicate_work(
                root, record["ticket"], record["branch"], record["worktree"]
            )
            audit = (
                supersede.attach(repo, root, record, *superseded)
                if superseded is not None
                else None
            )
            _write_record(
                ledger,
                PlanRecord.from_dict(
                    {
                        **{field: record[field] for field in PLAN_FIELDS},
                        "goal": record["goal"],
                        **({"writer_role": writer_role} if "writer_role" in record else {}),
                        **(
                            {acceptance_commands.FIELD: record[acceptance_commands.FIELD]}
                            if acceptance_commands.FIELD in record
                            else {}
                        ),
                        # ADR 0052, section 1: the kind and the bugfix object are immutable.
                        **(
                            {"kind": record["kind"], "bugfix": record["bugfix"]}
                            if "bugfix" in record
                            else {}
                        ),
                        **mutation_fields,
                        # The link is immutable: integrity compares it with the batch's own copy.
                        **(
                            {"supersedes": record["supersedes"]}
                            if "supersedes" in record
                            else {}
                        ),
                        **(
                            {"flow_contract": record["flow_contract"]}
                            if "flow_contract" in record
                            else {}
                        ),
                    }
                ),
            )
            _write_record(ledger, BatchRecord.from_dict(record))
            if audit is not None:
                # The supersede decision is stored on a batch transition audit record, as every
                # `batch decide` decision is; the planned batch itself does not change.
                _replace_record(ledger, BatchRecord.from_dict(record), decision=audit)
    except BaseException:
        if pinned_flow is not None:
            flow_execution.release_flow_pins(repo, record)
        raise
    return record


def _auto_batch_approval(
    repo: Path, root: Path, args: argparse.Namespace, record: JsonObject
) -> JsonObject | None:
    """The ``policy:auto`` planning approval of ``record``, recorded on it, or ``None`` when a
    human must approve: an approval was passed, or ``auto`` does not apply (issue #643)."""
    if _non_empty(getattr(args, "approved_by", None)) or _non_empty(
        getattr(args, "approved_at", None)
    ):
        return None
    try:
        config = core_config._config(repo)
    except CoordinatorError:
        return None
    if not approvals.auto_active(config, record):
        return None
    plan = open_state_repository(root).read_record(
        f"plans/{_safe_id(record['batch_id'], 'batch')}.json",
        "immutable batch plan",
    )
    moment = utils._now()
    preflight = record.get("scope_preflight")
    approvals.record_auto(
        record,
        kind="batch-approve",
        dispatch_id=None,
        rationale="the immutable batch plan passed its scope preflight",
        evidence={
            "plan_sha256": hashlib.sha256(_canonical(plan).encode("utf-8")).hexdigest(),
            "scope_preflight_status": preflight.get("status")
            if isinstance(preflight, dict)
            else None,
            "definition_of_done_items": len(record["definition_of_done"]),
        },
        moment=moment,
    )
    return {"approved_by": approvals.AUTO_APPROVER, "approved_at": moment}


def approve_batch(args: argparse.Namespace) -> JsonObject:
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        record = _load_batch(root, args.batch)
        _validate_batch_integrity(root, record)
        if record.get("state") != "planned":
            raise CoordinatorError(
                "only a planned batch can receive its planning approval",
                remedy="only approve a batch that is still in the planned state",
            )
        approval = _auto_batch_approval(repo, root, args, record) or _approval(args)
        updated = _vo_replace(
            BatchRecord.from_dict(record),
            coordinator_approval=approval,
            state=BatchState.AWAITING_APPROVAL,
        )
        _safe_id(updated.batch_id, "batch")
        _replace_record(ledger, updated)
        record = updated.to_dict()
    return record


def list_batches(args: argparse.Namespace) -> JsonObject:
    """Inventory of every batch the coordinator holds, with what is still open in each.

    Without this there is no way to find the leftovers of an earlier attempt short of reading the
    state directory by hand, which is exactly how hand-edited state starts.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with read_state(ledger, repo):
        batches = []
        for batch in _batch_records(root):
            dispatches = batch.get("dispatches", [])
            open_dispatches = [
                item["dispatch_id"] for item in dispatches if not _settled(item)
            ]
            state = batch.get("state")
            if args.ticket and batch.get("ticket") != args.ticket:
                continue
            if args.state and state != args.state:
                continue
            if args.open and terminal(batch):
                continue
            closed = batch.get("abandoned")
            batches.append(
                {
                    "batch_id": batch.get("batch_id"),
                    "ticket": batch.get("ticket"),
                    "branch": batch.get("branch"),
                    "zone": batch.get("zone"),
                    "allowed_paths": effective_allowed_paths(batch),
                    "state": state,
                    "created_at": batch.get("created_at"),
                    "terminal": terminal(batch),
                    "dispatches": len(dispatches),
                    "open_dispatches": open_dispatches,
                    "next_action": batch.get("next_action"),
                    "progress": batch_progress(batch),
                    "abandoned": {
                        key: closed.get(key)
                        for key in (
                            "approved_by",
                            "approved_at",
                            "abandoned_at",
                            "reason",
                        )
                    }
                    if isinstance(closed, dict)
                    else None,
                }
            )
    return {"batches": batches}


def resume_batch(args: argparse.Namespace) -> JsonObject:
    """Continue a startup-blocked or stale batch without discarding accepted evidence.

    The failed immutable dispatch is retired; the next dispatch is a new brief in the
    same batch. A human `block` decision and an abandoned batch are never resumable.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    reason = args.reason.strip() if _non_empty(args.reason) else ""
    if not reason:
        raise CoordinatorError(
            "resuming a blocked batch requires a recorded reason",
            remedy="pass --reason describing the resolved startup or infrastructure failure",
        )
    _reject_sensitive({"reason": reason}, "resume reason")
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        operational_hold.require_no_hold(root, args.batch)
        _validate_batch_integrity(root, batch)
        if (
            approvals.auto_configured(core_config._config(repo), batch)
            or batch.get("auto_stop")
            or batch.get("manual_recovery")
        ):
            raise CoordinatorError(
                "legacy resume cannot bypass a recorded stop",
                remedy="use batch resume-stop with explicit human approval, or batch rewind; "
                + PRESERVED_REWIND_REMEDY,
            )
        entries = batch.get("dispatches", [])
        latest = entries[-1] if entries else None
        if not isinstance(latest, dict):
            raise CoordinatorError(
                "batch resume requires a failed dispatch",
                remedy="inspect the batch ledger before choosing a recovery path",
            )
        startup_blocked = (
            batch.get("state") == "blocked" and latest.get("state") == "blocked"
        )
        stale_worker = (
            batch.get("state") == "active"
            and latest.get("state") == "dispatched"
            and batch.get("needs_attention") is True
            and batch.get("attention_reason") == "stale-dispatch"
        )
        if not startup_blocked and not stale_worker:
            raise CoordinatorError(
                "batch resume requires a startup-blocked or stale dispatch",
                remedy="resume only an attestation-blocked or observed stale dispatch; use the existing decision or abandon route otherwise",
            )
        operator = None
        if stale_worker:
            if not getattr(args, "runtime_stopped", False):
                raise CoordinatorError(
                    "timeout is not proof that the runtime worker stopped",
                    remedy="stop the runtime worker first, then pass --runtime-stopped and explicit human approval; use batch rewind for a new gate",
                )
            from harness.orchestration.workflow.recovery import human_approval

            operator = human_approval(args)
        status = _load_dispatch_status(root, latest["dispatch_id"])
        if not (
            (startup_blocked and status.get("state") == "blocked")
            or (stale_worker and status.get("state") in LIVE_DISPATCH_STATES)
        ):
            raise CoordinatorError(
                "batch resume requires matching blocked or live dispatch status",
                remedy="inspect the dispatch status and preserve its immutable evidence before retrying",
            )
        next_action = batch.get("next_action")
        if flow_execution.has_flow(batch):
            flow_execution.verify_recovery_snapshots(repo, batch)
            next_action = flow_execution.stage_next_action(batch)
            if not isinstance(next_action, str):
                raise CoordinatorError(
                    "blocked flow batch has no resumable stage",
                    remedy="inspect flow_state before choosing a recovery path",
                )
            if operator is None:
                verdict = flow_execution.assess_retry_safety(
                    repo,
                    root,
                    batch,
                    _load_dispatch(root, latest["dispatch_id"]),
                    status=status,
                    config=core_config._config(repo),
                )
                if not verdict.safe:
                    raise CoordinatorError(
                        f"automatic operational recovery refused for flow batch ({verdict.reason}): "
                        f"{verdict.details}",
                        remedy="stop or verify the worker outcome, then pass explicit human "
                        "--approved-by, --approved-at and --note",
                    )
        else:
            if not isinstance(next_action, str):
                if (
                    latest.get("role") == batch_writer_role(batch)
                    and coding_gate(batch, batch_writer_role(batch)) is None
                ):
                    next_action = (
                        "publish" if latest.get("purpose") == "publish" else "developer"
                    )
                elif latest.get("role") == "diagnostician":
                    next_action = "diagnose"
                else:
                    next_action = latest.get("role")
            if not isinstance(next_action, str) or next_action not in {
                "architect",
                "diagnose",
                "developer",
                "developer-retry",
                "verification",
                "code-review",
                "qa",
                "mutation-qa",
                "publish",
                "resolve-conflict",
            }:
                raise CoordinatorError(
                    "blocked batch has no resumable next action",
                    remedy="inspect the accepted ledger history and choose an explicit recovery path",
                )
        moment = utils._now()
        retired = _abandon_open_dispatches(repo, ledger, root, batch, moment)
        if stale_worker:
            keys = list(batch.get("attention_open_keys", []))
            batch["attention_acknowledged"] = sorted(
                set(batch.get("attention_acknowledged", [])) | set(keys)
            )
            batch["attention_open_keys"] = []
            batch["needs_attention"] = False
            for field in ATTENTION_STATE_FIELDS:
                batch.pop(field, None)
            batch.setdefault("attention_events", []).append(
                {
                    "event": "resolved",
                    "at": moment,
                    "keys": keys,
                    "note": reason,
                    "approved_by": operator["approved_by"]
                    if operator
                    else "policy:operational-recovery",
                    "approved_at": operator["approved_at"] if operator else moment,
                }
            )
        batch["next_action"] = next_action
        batch["state"] = "awaiting-approval"
        resume_entry: JsonObject = {
            "decision": "resume",
            "dispatch_id": latest["dispatch_id"],
            "approved_by": operator["approved_by"]
            if operator
            else "policy:operational-recovery",
            "approved_at": operator["approved_at"] if operator else moment,
            "note": reason,
            "next_role": next_action,
        }
        if flow_execution.has_flow(batch):
            stage_id = flow_execution.current_stage_id(batch)
            ctx = flow_execution.build_decision_context(
                batch,
                decision="resume",
                gate_kind="recovery",
                gate_name="resume",
                stage_id=stage_id,
                visit=flow_execution._stage_visit(batch.get("flow_state") or {}, stage_id),
                outcome="stage_retry",
                timestamp=resume_entry["approved_at"],
                identity_kind="human" if operator else "policy",
                identity_name=resume_entry["approved_by"],
                dispatch_id=latest["dispatch_id"],
                to_stage=stage_id,
                stage_retry=flow_execution._stage_retry_count(
                    batch.get("flow_state") or {}, stage_id
                ),
                reason=reason,
                note=reason,
            )
            resume_entry["gate"] = ctx["gate"]
            resume_entry["timestamp"] = ctx["timestamp"]
            resume_entry["identity"] = ctx["identity"]
            resume_entry["run_context"] = ctx["run_context"]
            resume_entry["reason"] = ctx["reason"]
        batch.setdefault("coordinator_decisions", []).append(resume_entry)
        _replace_record(ledger, BatchRecord.from_dict(batch))
    return {
        "batch_id": batch["batch_id"],
        "state": batch["state"],
        "next_action": next_action,
        "retired_dispatches": retired,
    }


def abandon_batch(args: argparse.Namespace) -> JsonObject:
    """Close a batch that can no longer reach a decision, with a recorded reason.

    A dispatch whose worker died before confirming its model can never report, and a batch with no
    pending report can never be decided — so an interrupted attempt would otherwise stay open for
    good, and the only way out was editing the state files by hand. This is that way out, kept inside
    the audit trail: nothing is deleted, the open dispatches are named, and the reason is stored
    beside the approval.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    approval = _approval(args)
    reason = args.reason.strip() if _non_empty(args.reason) else ""
    if not reason:
        raise CoordinatorError(
            "abandoning a batch requires a recorded reason",
            remedy="pass --reason explaining why this batch cannot be decided",
        )
    _reject_sensitive({"reason": reason}, "abandon reason")
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        _validate_batch_integrity(root, batch)
        open_dispatches = [
            item["dispatch_id"]
            for item in batch.get("dispatches", [])
            if not _settled(item)
        ]
        if terminal(batch):
            raise CoordinatorError(
                f"batch is already {batch['state']} and has nothing open to close",
                remedy=f"this batch is already {batch['state']!r}; nothing further to close",
            )
        moment = utils._now()
        _abandon_open_dispatches(repo, ledger, root, batch, moment)
        _record_abandon(repo, root, batch, approval, reason, moment, open_dispatches)
        batch.setdefault("coordinator_decisions", []).append(
            {
                "decision": "abandon",
                "approved_by": approval["approved_by"],
                "approved_at": approval["approved_at"],
                "note": reason,
            }
        )
        _safe_id(batch["batch_id"], "batch")
        # The transition audit names who closed the batch and why, like `batch decide` does.
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision={
                "decision": "abandon",
                "approver": {"kind": "human", "name": approval["approved_by"]},
                "approved_at": approval["approved_at"],
                "reason": reason,
                "open_dispatches": open_dispatches,
            },
        )
        _discard_batch_leftovers(repo, ledger, batch, open_dispatches)
        flow_execution.release_flow_pins(repo, batch)
    return {
        "batch_id": batch["batch_id"],
        "ticket": batch["ticket"],
        "state": "abandoned",
        "abandoned_dispatches": open_dispatches,
    }


def mark_batch_not_required(args: argparse.Namespace) -> JsonObject:
    """Terminally record a batch whose pinned snapshot already satisfies its definition of done.

    This is deliberately distinct from abandonment: no implementation failure occurred. Open
    dispatches are cancelled because a truthful no-change write report has neither a commit nor a
    changed-file list, which ordinary write-report validation must continue to reject.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    approval = _approval(args)
    reason = args.reason.strip() if _non_empty(args.reason) else ""
    if not reason:
        raise CoordinatorError(
            "marking a batch not-required requires recorded evidence",
            remedy="pass --reason stating why the pinned snapshot requires no implementation",
        )
    _reject_sensitive({"reason": reason}, "not-required reason")
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        _validate_batch_integrity(root, batch)
        if batch.get("state") in TERMINAL_BATCH_STATES:
            raise CoordinatorError(
                f"batch is already {batch['state']}",
                remedy="create a new batch only if a new implementation requirement appears",
            )
        moment = utils._now()
        cancelled_dispatches = []
        for entry in batch.get("dispatches", []):
            if _settled(entry):
                continue
            entry["state"] = "cancelled"
            cancelled_dispatches.append(entry["dispatch_id"])
        _close_open_statuses(repo, ledger, root, batch, "cancelled", moment)
        batch["state"] = "completed"
        batch["completion_kind"] = "no-implementation"
        batch.pop("next_action", None)
        batch.pop("required_next_role", None)
        batch["not_required"] = {
            "approved_by": approval["approved_by"],
            "approved_at": approval["approved_at"],
            "recorded_at": moment,
            "reason": reason,
            "tracker_resolution": "resolution::wontfix",
            "cancelled_dispatches": cancelled_dispatches,
        }
        batch.setdefault("coordinator_decisions", []).append(
            {
                "decision": "not-required",
                "approved_by": approval["approved_by"],
                "approved_at": approval["approved_at"],
                "note": reason,
            }
        )
        _replace_record(ledger, BatchRecord.from_dict(batch))
        flow_execution.release_flow_pins(repo, batch)
    return {
        "batch_id": batch["batch_id"],
        "ticket": batch["ticket"],
        "state": "completed",
        "tracker_resolution": "resolution::wontfix",
        "cancelled_dispatches": cancelled_dispatches,
    }


_MARK_DELETE_SELECTORS = ("batch", "ticket", "integration_ref", "dispatch")
_MARK_DELETE_ABANDON_REMEDY = (
    "close the batch first with `batch abandon`; only a completed, not-required or abandoned "
    "batch is marked for deletion (ADR 0048)"
)


def _mark_delete_selector(args: argparse.Namespace) -> tuple[str, str]:
    """The one selector of ``batch mark-delete`` as ``(kind, value)``."""
    chosen = [
        (kind, value.strip())
        for kind in _MARK_DELETE_SELECTORS
        if _non_empty(value := getattr(args, kind, None))
    ]
    if len(chosen) != 1:
        raise CoordinatorError(
            "batch mark-delete needs exactly one selector",
            remedy="pass one of --batch, --ticket, --integration-ref or --dispatch",
        )
    kind, value = chosen[0]
    if kind == "integration_ref" and not value.startswith("integration/"):
        raise CoordinatorError(
            f"--integration-ref {value} names no epic integration branch",
            remedy="pass an integration/<epic> branch; select the batches of a ticket without "
            "an epic with --ticket",
        )
    return kind, value


def _merge_in_base(repo: Path, sha: str) -> str:
    """The base branch whose ``origin/<base>`` in the local git holds ``sha``."""
    base = _required_base_branch(repo)
    remote = f"refs/remotes/origin/{base}"
    merged = (
        INTEGRATION_SHA_PATTERN.fullmatch(sha) is not None
        and _run_git(repo, ("rev-parse", "--verify", "--quiet", remote)).returncode == 0
        and _run_git(repo, ("cat-file", "-e", f"{sha}^{{commit}}")).returncode == 0
        and _git_is_ancestor(repo, sha, remote)
    )
    if not merged:
        raise CoordinatorError(
            f"merge commit {sha} is not in origin/{base} of the local repository",
            remedy=f"run `git fetch origin {base}` and repeat; nothing was marked",
        )
    return base


def _mark_delete_approval(
    args: argparse.Namespace, repo: Path, kind: str
) -> tuple[str, JsonObject]:
    """The approver name and the audit decision base of ``batch mark-delete``.

    Exactly one path: a human (``--approved-by``, ``--approved-at``, ``--reason``) or the merge
    policy (``--after-merge --merge-commit``), which the local git verifies before any write."""
    after_merge = bool(getattr(args, "after_merge", False))
    merge_commit = getattr(args, "merge_commit", None)
    human = any(
        _non_empty(getattr(args, key, None))
        for key in ("approved_by", "approved_at", "reason")
    )
    if merge_commit is not None and not after_merge:
        raise CoordinatorError(
            "--merge-commit belongs to the after-merge approval",
            remedy="pass --after-merge with --merge-commit, or approve as a human",
        )
    if after_merge:
        if human:
            raise CoordinatorError(
                "batch mark-delete takes one approval: a human or --after-merge",
                remedy="drop --approved-by, --approved-at and --reason, or drop --after-merge",
            )
        if kind == "dispatch":
            raise CoordinatorError(
                "--after-merge marks whole batches only",
                remedy="select the batch with --batch, --ticket or --integration-ref",
            )
        if not _non_empty(merge_commit):
            raise CoordinatorError(
                "--after-merge needs the merge commit",
                remedy="pass --merge-commit <sha> of the merge into the base branch",
            )
        sha = merge_commit.strip()
        base = _merge_in_base(repo, sha)
        return approvals.AFTER_MERGE_APPROVER, {
            "approver": {"kind": "policy", "name": approvals.AFTER_MERGE_APPROVER},
            "approved_at": utils._now(),
            "reason": f"merged into origin/{base} by {sha}",
            "merge_commit": sha,
            "base_branch": base,
        }
    approval = _approval(args)
    reason = args.reason.strip() if _non_empty(getattr(args, "reason", None)) else ""
    if not reason:
        raise CoordinatorError(
            "marking for deletion requires a recorded reason",
            remedy="pass --reason explaining why this work may be deleted",
        )
    _reject_sensitive({"reason": reason}, "mark-delete reason")
    return approval["approved_by"], {
        "approver": {"kind": "human", "name": approval["approved_by"]},
        "approved_at": approval["approved_at"],
        "reason": reason,
    }


def _mark_batch_deleting(
    repo: Path,
    ledger: LifecycleLedger,
    root: Path,
    batch_id: str,
    kind: str,
    decision: JsonObject,
) -> tuple[str, JsonObject]:
    """Mark one batch and its live dispatch statuses ``deleting`` in one store request.

    The answer is ``("marked" | "already_deleting" | "skipped", entry)``."""
    with _ledger_lock(ledger):
        batch = _load_batch(root, batch_id)
        state = batch.get("state")
        if state == BatchState.DELETING:
            return "already_deleting", {"batch_id": batch_id}
        if state not in DELETABLE_BATCH_STATES:
            if kind == "batch":
                raise CoordinatorError(
                    f"batch {batch_id} is {state!r} and cannot be marked for deletion",
                    remedy=_MARK_DELETE_ABANDON_REMEDY,
                )
            return "skipped", {"batch_id": batch_id, "state": state}
        moment = utils._now()
        live = [
            dispatch
            for dispatch, _ in open_dispatch_statuses(_records_root(root), batch)
        ]
        for entry in batch.get("dispatches", []):
            if not _settled(entry):
                entry["state"] = BatchState.DELETING.value
        # Statuses move before the batch: the coordinator checks invariant I2 on staged records.
        _close_open_statuses(
            repo, ledger, root, batch, BatchState.DELETING.value, moment
        )
        batch["state"] = BatchState.DELETING.value
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision={**decision, "dispatch_statuses": live},
        )
    return "marked", {"batch_id": batch_id, "dispatch_statuses": live}


def _mark_dispatch_deleting(
    ledger: LifecycleLedger, root: Path, dispatch_id: str, decision: JsonObject
) -> tuple[str, JsonObject]:
    """Mark the status of one dispatch of a closed batch ``deleting``; the batch stays as is."""
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, dispatch_id)
        batch_id = str(dispatch.get("batch_id"))
        batch = _load_batch(root, batch_id)
        state = batch.get("state")
        if state == BatchState.DELETING:
            return "already_deleting", {"dispatch_id": dispatch_id}
        if state not in DELETABLE_BATCH_STATES:
            raise CoordinatorError(
                f"dispatch {dispatch_id} belongs to live batch {batch_id} ({state})",
                remedy=_MARK_DELETE_ABANDON_REMEDY,
            )
        status_path = (
            _records_root(root)
            / DispatchStatusRecord.directory
            / f"{_safe_id(dispatch_id, 'dispatch')}.json"
        )
        if not state_view.exists(status_path):
            raise CoordinatorError(
                f"dispatch {dispatch_id} has no dispatch status to mark",
                remedy="select its batch with --batch instead",
            )
        status = _load_dispatch_status(root, dispatch_id)
        if status.get("state") == BatchState.DELETING:
            return "already_deleting", {"dispatch_id": dispatch_id}
        status.update({"state": BatchState.DELETING.value, "updated_at": utils._now()})
        _replace_record(
            ledger,
            DispatchStatusRecord.from_dict(status),
            decision={**decision, "dispatch_statuses": [dispatch_id]},
        )
    return "marked", {"dispatch_id": dispatch_id, "dispatch_statuses": [dispatch_id]}


def mark_delete_batch(args: argparse.Namespace) -> JsonObject:
    """Mark closed batches, or one dispatch of a closed batch, for deletion (ADR 0048).

    Nothing is deleted here: the state ``deleting`` hides the work and hands it to purge. Only a
    completed, not-required or abandoned batch is marked; the runtime-store epoch alone has the
    state, so the file ledger refuses the command before any read."""
    repo = _repo(args)
    root = _state_root(args, repo)
    open_state_repository(root).require_runtime(
        "batch mark-delete works only in the runtime-store epoch",
        remedy="migrate with `ledger migrate`; the file ledger keeps every batch",
    )
    kind, value = _mark_delete_selector(args)
    approver, approval = _mark_delete_approval(args, repo, kind)
    selector = {"kind": kind, "value": value}
    decision: JsonObject = {"decision": "mark-delete", **approval, "selector": selector}
    ledger = LifecycleLedger(root)
    answer: JsonObject = {
        "selector": selector,
        "approved_by": approver,
        "marked": [],
        "already_deleting": [],
        "skipped": [],
    }
    if kind == "dispatch":
        outcomes = [_mark_dispatch_deleting(ledger, root, value, decision)]
    else:
        if kind == "batch":
            batch_ids = [str(_load_batch(root, value)["batch_id"])]
        else:
            field = "ticket" if kind == "ticket" else "integration_ref"
            batch_ids = [
                str(record["batch_id"])
                for record in _batch_records(root)
                if record.get(field) == value
            ]
        outcomes = [
            _mark_batch_deleting(repo, ledger, root, batch_id, kind, decision)
            for batch_id in batch_ids
        ]
    for bucket, entry in outcomes:
        cast(list[JsonObject], answer[bucket]).append(entry)
    return answer


# The reason of every deletion record of a purge; the runtime's ``purge::PURGE_REASON`` is the same.
PURGE_REASON = "batch purge (ADR 0048)"
_PURGE_MARK_DELETE_REMEDY = (
    "mark the batch for deletion first with `batch mark-delete`; only a batch marked deleting "
    "is purged (ADR 0048)"
)


def _purge_one(
    repo: Path, ledger: LifecycleLedger, root: Path, batch_id: str
) -> tuple[str, JsonObject]:
    """Delete every row of one batch marked ``deleting`` in one store request.

    The rows come from reads filtered by the batch, because the store refuses the batch while any
    row that names it remains. A refusal of the store, such as an execution that may still run,
    leaves the batch ``deleting``. The answer is ``("purged" | "refused", entry)``."""
    from harness.orchestration.runtime_client import RuntimeClientError

    records = _records_root(root)
    try:
        with _ledger_lock(ledger):
            view = state_view.current_view()
            if view is None:
                raise CoordinatorError(
                    "batch purge works only in the runtime-store epoch",
                    remedy="migrate with `ledger migrate`; the file ledger keeps every batch",
                )
            batch_record = _load_batch(root, batch_id)
            statuses = view.collection(
                DispatchStatusRecord.directory, batch_id=batch_id
            )
            dispatches = view.collection(DispatchRecord.directory, batch_id=batch_id)
            for relative in sorted(statuses) + sorted(dispatches):
                ledger.delete(records / relative, reason=PURGE_REASON)
            plan = records / PlanRecord.directory / f"{batch_id}.json"
            if state_view.exists(plan):
                ledger.delete(plan, reason=PURGE_REASON)
            ledger.delete(
                records / BatchRecord.directory / f"{batch_id}.json",
                reason=PURGE_REASON,
            )
            flow_execution.release_flow_pins(repo, batch_record)
    except RuntimeClientError as exc:
        if exc.code != "invariant_violation":
            raise
        return "refused", {"batch_id": batch_id, "reason": exc.message}
    dispatch_ids = sorted(
        str(record.get("dispatch_id") or Path(relative).stem)
        for relative, record in dispatches.items()
    )
    return "purged", {"batch_id": batch_id, "dispatches": dispatch_ids}


def purge_batch(args: argparse.Namespace) -> JsonObject:
    """Delete the rows of batches marked ``deleting`` from the runtime store (ADR 0048).

    ``--batch`` names one batch, which must be ``deleting``; without it every batch in
    ``deleting`` is purged. Each batch is one ``state.write`` request: its dispatch statuses, its
    dispatches with their finished executions, its plan and the batch. Evidence (reports, QA
    artifacts, the audit chain) stays. The file ledger refuses the command before any read."""
    repo = _repo(args)
    root = _state_root(args, repo)
    open_state_repository(root).require_runtime(
        "batch purge works only in the runtime-store epoch",
        remedy="migrate with `ledger migrate`; the file ledger keeps every batch",
    )
    selected = getattr(args, "batch", None)
    if _non_empty(selected):
        batch = _load_batch(root, selected.strip())
        if batch.get("state") != BatchState.DELETING:
            raise CoordinatorError(
                f"batch {batch['batch_id']} is {batch.get('state')!r} and is not purged",
                remedy=_PURGE_MARK_DELETE_REMEDY,
            )
        batch_ids = [str(batch["batch_id"])]
    else:
        batch_ids = [
            str(record["batch_id"])
            for record in _batch_records(root)
            if record.get("state") == BatchState.DELETING
        ]
    ledger = LifecycleLedger(root)
    answer: JsonObject = {"purged": [], "refused": []}
    for batch_id in batch_ids:
        bucket, entry = _purge_one(repo, ledger, root, batch_id)
        cast(list[JsonObject], answer[bucket]).append(entry)
    return answer
