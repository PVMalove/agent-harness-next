"""A dispatch: one approved, immutable brief handed to exactly one role.

Creating a dispatch is the gated step of the lifecycle -- the batch must be clean of attention, its
base must still be fresh, the transition must be approved, and the brief is written once and never
edited.  Cancelling that brief lives here too; sending, waiting on and publishing it live in
``delivery.py``, which only carries the fixed brief.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
import uuid
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import cast

from harness.errors import INTERNAL_INVARIANT_REMEDY, PolicyError
from harness.fmea.ids import FmeaId
from harness.orchestration import (
    acceptance_commands,
    hook_policy,
    infrastructure_retry,
    mutation_phase,
    operational_guards,
    operational_hold,
    runtime_access,
    verification_plan,
)
from harness.orchestration.contract import (
    REPO_MAP_TIER_ORDER,
    ContractError,
    low_risk_eligible,
    mutation_plan_commands,
    paths_inside,
    require_accepted_verification_commands,
    resolve_allowed_tools,
    resolve_min_repo_map_tier,
    resolve_runtime_name,
    retry_verification_commands,
    role_verification_commands,
    ticket_diff_plan_commands,
)
from harness.orchestration.core import config as core_config
from harness.orchestration.core import role_compatibility
from harness.orchestration.core import utils
from harness.orchestration.core.constants import (
    ACCEPTED_DECISIONS,
    BATCH_WRITER_ROLES,
    MUTATION_QA_ROLE,
    PR_PREPARATION_ROLE,
    REVIEW_AXIS_ROLES,
    REVIEW_ROLES,
    RUNNER_OWNED_ROLES,
    ContextPackageFreshness,
    batch_writer_role,
)
from harness.orchestration.core.config import (
    _adaptive_continuation_policy,
    _approval_policy,
    _communication_policy,
    _configured,
    _execution_policy,
    _is_test_path,
    _orchestration_policy,
    _reject_sensitive,
    _resolve_assignment,
    _test_path_patterns,
    _worker_attestation_required,
)
from harness.orchestration.core.git_utils import (
    _candidate_commit,
    _changed_files_between,
    _commit_evidence,
    _git_is_ancestor,
)
from harness.orchestration.core.scope import effective_allowed_paths
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
    _repo,
    _safe_id,
)
from harness.orchestration.core.workspace import (
    _agent_inbox,
    _integration_ref,
    _prepare_agent_inbox,
)
from harness.orchestration.dispatch_preflight import (
    PreflightError,
)
from harness.orchestration.dispatch_preflight import (
    prepare as prepare_dispatch,
)
from harness.orchestration.worktree_lifecycle import require_committable_worktree
from harness.orchestration.ledger.ledger_ops import (
    open_state_repository,
    _ledger_lock,
    _load_batch,
    _load_dispatch,
    _load_dispatch_status,
    _replace_record,
    _state_root,
    _write_record,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    DispatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
)
from harness.orchestration.ledger.recovery_chain import active_dispatches
from harness.orchestration.workflow import bugfix, carried_items, conditions
from harness.orchestration.workflow import commit_plan as plan_rules
from harness.orchestration.workflow import delta_review, execution_reaction, flow_execution
from harness.orchestration.workflow import rebase as rebase_rules
from harness.orchestration.workflow import resolver as resolver_route
from harness.orchestration.workflow import rebaser
from harness.orchestration.workflow import resolver_state
from harness.orchestration.workflow import supersede
from harness.orchestration.workflow.preserved_progress import PRESERVED_REWIND_REMEDY
from harness.orchestration.workflow import risk as risk_policy
from harness.orchestration.workflow import approval as approvals
from harness.orchestration.workflow.approval import (
    _approval,
)
from harness.orchestration.workflow.attention import (
    _require_no_attention,
)
from harness.orchestration.workflow.batch import (
    _check_batch_conflicts,
)
from harness.orchestration.workflow.context_package import (
    _persist_context_package,
)
from harness.orchestration.workflow.decisions import (
    _review_severity,
)
from harness.orchestration.workflow.history import (
    _accepted_qa_for_candidate,
    require_mutation_qa,
    coding_gate,
    is_bugfix,
    _context_package_freshness,
    _context_package_quality_warning,
    _dispatch_context_summary,
    _context_package_tier,
    _current_developer_candidate,
    _effective_base,
    _latest_context_package,
    _latest_developer_candidate,
    _latest_registered_verification_candidate,
    _pending_report,
    _retry_handoff,
    _risk_for_candidate,
    _settled,
    _validate_batch_integrity,
    _validate_dispatch,
)
from harness.orchestration.workflow.risk import (
    _matching_triggers,
    _risk_triggers,
)
from harness.repo_map.policy import policy_from_section as repo_map_policy_from_section

# A dispatch that already ended needs no cancel; its writer commits survive a preserved rewind.
CANCEL_REMEDY = (
    "only cancel an approved, unsent dispatch, or a sent one with --runtime-stopped while its "
    "worker may still run; " + PRESERVED_REWIND_REMEDY
)
# The skill sessions of external workers and the installed adapter module that restores them
# (ADR 0044 §2); the paths of harness/adapters/skill_session.py.
SKILL_SESSIONS_REL = ".harness/.sandboxes/skill-sessions"
SKILL_SESSION_STATE = "state.json"
SKILL_SESSION_MODULE_REL = ".harness/adapters/skill_session.py"


def _dispatch_verification_commands(
    batch: JsonObject,
    role_name: str,
    purpose: str,
    *,
    next_action: object = None,
    context_package: JsonObject | None = None,
) -> list[str]:
    """Вернуть неизменяемый список проверок роли, замороженный в ``batch``.

    Developer-retry batch с замороженным ``retry_verification`` получает lint и тесты из
    ``related_tests`` своего Context Package; без связанных тестов остаётся список developer.
    """
    if (
        next_action == "developer-retry"
        and (role_name, purpose) == ("developer", "work")
        and context_package is not None
    ):
        retry = retry_verification_commands(
            batch.get("retry_verification"), context_package.get("related_tests")
        )
        if retry is not None:
            return retry
    return cast(list[str], role_verification_commands(batch, role_name, purpose))


def _verification_plan(
    repo: Path,
    batch: JsonObject,
    role_name: str,
    purpose: str,
    next_action: object,
    candidate: str | None,
    snapshot_commit: str,
    runtime_images: JsonObject | None = None,
) -> JsonObject | None:
    """План проверки brief по замороженной ``verification_plan_policy`` (ADR 0023), либо ``None``.

    План строится для developer-retry (diff до кандидата, который он дорабатывает), code-review
    и qa (diff до кандидата роли). У mutation-qa план свой и от этой политики не зависит
    (ADR 0054). Первый developer своего diff не имеет: план ему строится только
    при выборе по diff тикета (``build_expected_plan``), чтобы сохранить статические стадии политики
    и уже закоммиченные тесты ``base..snapshot``, не угадывая тесты по ``expected_files`` (#1617).
    Без ``expected_files``, при выключенном флаге или при цели не ``integration/*`` он остаётся без
    плана, как и batch без политики.
    ``runtime_images`` — образы docker-dispatch, которые входят в ``environment_fingerprint`` стадий.
    """
    if role_name == MUTATION_QA_ROLE and candidate is not None:
        # The phase plans its own stage, with or without a policy for the ordinary stages.
        frozen = batch[mutation_phase.POLICY_FIELD]
        return verification_plan.build_mutation_plan(
            repo,
            base=_effective_base(batch),
            candidate=candidate,
            tool=mutation_phase.stage_command(frozen)[1],
            timeout_seconds=frozen["stage_timeout_seconds"],
            repo_map_policy=repo_map_policy_from_section(
                cast(dict[str, object], batch.get("repo_map_policy") or {})
            ),
        )
    policy = batch.get("verification_plan_policy")
    if not isinstance(policy, dict) or purpose != "work":
        return None
    head: str | None
    if role_name == "developer" and next_action == "developer-retry":
        head = snapshot_commit
    elif role_name in {"code-review", "qa"} and candidate is not None:
        head = candidate
    elif role_name == "developer":
        head = None
    else:
        return None
    # The ref is read only when the frozen flag asks for it: a flag-off plan never depends on it.
    integration_ref = (
        _integration_ref(repo, batch) if policy.get("ticket_diff_selection") else None
    )
    expected = _expected_files(batch) if head is None else []
    if head is None and not (
        expected and verification_plan.ticket_diff_active(policy, integration_ref)
    ):
        return None
    repo_map_policy = repo_map_policy_from_section(
        cast(dict[str, object], batch.get("repo_map_policy") or {})
    )
    if head is None:
        return verification_plan.build_expected_plan(
            repo,
            policy,
            base=_effective_base(batch),
            snapshot=snapshot_commit,
            expected_files=expected,
            repo_map_policy=repo_map_policy,
            runtime_images=runtime_images,
        )
    return verification_plan.build_plan(
        repo,
        policy,
        base=_effective_base(batch),
        candidate=head,
        role=role_name,
        repo_map_policy=repo_map_policy,
        runtime_images=runtime_images,
        integration_ref=integration_ref,
        qa_scope=_bugfix_qa_scope(batch) if role_name == "qa" else None,
        acceptance_commands=acceptance_commands.commands(batch),
    )


def _bugfix_qa_scope(batch: JsonObject) -> str | None:
    """The frozen ``qa_scope`` of a bugfix batch, or ``None`` for any other batch (#1539)."""
    if batch.get("kind") != "bugfix":
        return None
    return str(cast(JsonObject, batch["bugfix"])["qa_scope"])


def _expected_files(batch: JsonObject) -> list[str]:
    """The files ``batch preflight`` expects the ticket to change, or none for an older batch."""
    preflight = batch.get("scope_preflight")
    expected = preflight.get("expected_files") if isinstance(preflight, dict) else None
    if not isinstance(expected, list):
        return []
    return [path for path in expected if isinstance(path, str) and path]


def _developer_commit_plan(
    batch: JsonObject, write_paths: list[str]
) -> list[JsonObject]:
    """The compact, immutable commit-plan interface of a developer brief.

    The coordinator owns the structure; a worker only supplies the SHA-to-entry evidence. A plan
    the operator pinned on the architect accept is used as recorded; otherwise every DoD item gets
    its own entry, which keeps each logical DoD item independently reviewable.
    """
    pinned = batch.get("commit_plan")
    if pinned is None:
        return plan_rules.default_plan(batch["definition_of_done"], write_paths)
    if not isinstance(pinned, list) or plan_rules.plan_sha256(
        pinned
    ) != plan_rules.accepted_plan_sha256(batch):
        raise CoordinatorError(
            "the batch commit plan does not match the plan pinned on the architect accept",
            remedy="the batch commit_plan diverged from its architect accept -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    return [dict(entry) for entry in pinned]


# The diagnostician report fields a developer of a bugfix batch receives in accepted_design.
DIAGNOSIS_DESIGN_FIELDS = ("red_test", "root_cause")


def _accepted_design(root: Path, batch: JsonObject) -> JsonObject | None:
    """The accepted planning report a developer works from, pinned by its integrity hash: the
    architect's, or the diagnostician's of a bugfix batch with its red test and root cause.

    The developer takes its seam from this design instead of a coordinator retelling (#1015).
    A batch without an accepted planning report of its own carries none.
    """
    for item in plan_rules.decided_entries(
        batch, plan_rules.planning_role(batch), ACCEPTED_DECISIONS
    ):
        report = _pending_report(root, batch, item)
        design: JsonObject = {
            "dispatch_id": item["dispatch_id"],
            "report_sha256": item["report_sha256"],
            "output": report["output"],
        }
        for field in DIAGNOSIS_DESIGN_FIELDS:
            if isinstance(report.get(field), dict):
                design[field] = report[field]
        return design
    return None


def _accepted_divergence(
    repo: Path, root: Path, batch: JsonObject
) -> JsonObject | None:
    """The commit-plan divergence of the last accepted initial or rebase developer report.

    A developer-retry builds on that history and keeps its strict commit_map, so the commit
    boundaries a reviewer has to judge are the ones the initial or rebase report recorded.
    """
    for item in plan_rules.decided_entries(batch, "developer", ACCEPTED_DECISIONS):
        developer = _load_dispatch(root, item["dispatch_id"])
        if developer.get("purpose", "work") != "work" or plan_rules.is_developer_retry(
            developer
        ):
            continue
        return plan_rules.divergence(
            _pending_report(root, batch, item),
            developer,
            partial(_candidate_commit, repo),
        )
    return None


def _milestones(
    batch: JsonObject,
    policy: str,
    role: str,
    purpose: str,
    risk: JsonObject | None,
    rebase_target: str | None,
) -> list[str]:
    """The risk milestones this dispatch transition crosses, in a fixed order (no I/O).

    Under every policy but ``auto`` any milestone needs an explicit approval; ``auto`` lifts them
    and records them as ``lifted_milestones`` (issue #643).
    """
    previous = _newest_decided_dispatch(batch)
    routing = previous["decision"].get("routing") if previous else None
    route = routing.get("route") if isinstance(routing, dict) else None
    crossed = {
        "publish": purpose == "publish",
        "qa": role == "qa" and policy not in {"low_risk", *approvals.AUTO_POLICIES},
        "risk-trigger": bool(risk and risk.get("matched_triggers")),
        "risk-reassessment-required": bool(batch.get("risk_reassessment_required")),
        "bypass-rerun": route == "bypass-rerun",
        "rebase-fix-forward": route == "rebase-fix-forward",
        "rebase": route == "rebase",
        "rebase-target": rebase_target is not None,
    }
    return [name for name, hit in crossed.items() if hit]


def _dispatch_approval_mode(
    args: argparse.Namespace,
    batch: JsonObject,
    config: JsonObject,
    role: str,
    purpose: str,
    risk: JsonObject | None,
    rebase_target: str | None = None,
) -> str:
    """How this dispatch is approved: ``explicit`` (a human) or ``policy:<name>``.

    A project-approved continuation is allowed only outside the preserved risk milestones. A
    re-run after a role worked around a block (``bypass-rerun``) is always one of them, and so is
    the developer-retry that rebases onto a proposed target (``rebase-fix-forward``, issue #504)
    or onto the ``rebase_target`` of a superseding batch (issue #506): no policy but ``auto``
    ever approves a rebase target. ``auto`` approves every transition, milestones included, while
    both the project config and the batch plan choose it and no stop is recorded (issue #643);
    otherwise every transition of an ``auto`` batch needs a human.
    """
    recovery_sha = getattr(args, "_restart_recovery_sha256", None)
    if recovery_sha is not None:
        events = batch.get("recovery_events", [])
        event = events[-1] if events else {}
        if (
            event.get("kind") != "resume-stop"
            or event.get("record_sha256") != recovery_sha
            or not batch.get("environmental_restart")
            or event.get("dispatch_id")
            != batch["environmental_restart"].get("dispatch_id")
            or str(event.get("approved_by", "")).startswith("policy:")
        ):
            raise CoordinatorError(
                "same-contract restart lacks its recorded human recovery",
                remedy="use batch resume-stop --restart for this confirmed startup failure",
            )
        approvals._require_current_approval(event["approved_at"], config)
        args._recorded_recovery_approval = {
            "approved_by": event["approved_by"],
            "approved_at": event["approved_at"],
        }
        return "recorded-recovery"
    if _non_empty(getattr(args, "approved_by", None)) or _non_empty(
        getattr(args, "approved_at", None)
    ):
        return "explicit"
    resumed = approvals.auto_resumed(batch)
    if getattr(args, "_policy_infrastructure_retry", False) and resumed:
        return "policy:infrastructure-retry"
    policy = (
        "manual_all"
        if batch.get("manual_recovery") and not resumed
        else batch.get("approval_policy", _approval_policy(config))
    )
    if policy in approvals.AUTO_POLICIES:
        if not resumed:
            stop = batch.get("auto_stop") or {}
            raise CoordinatorError(
                "the automatic path of this batch stopped "
                f"({stop.get('category', 'unknown')}: {stop.get('reason', 'unknown')}), so this "
                "transition requires --approved-by and --approved-at",
                remedy="show the final auto report (batch auto-report) to a human; every later "
                "step of this batch needs --approved-by and --approved-at",
            )
        if not approvals.auto_configured(config, batch):
            raise CoordinatorError(
                "approval_policy auto approves only while the project config and the batch plan "
                "both choose it, so this transition requires --approved-by and --approved-at",
                remedy="pass --approved-by and --approved-at: a human approves every transition "
                "of this batch while the project config and the batch plan disagree",
            )
        return approvals.AUTO_APPROVER
    milestones = _milestones(batch, policy, role, purpose, risk, rebase_target)
    if policy == "manual_all" or milestones:
        raise CoordinatorError(
            "this transition requires --approved-by and --approved-at under its approval policy",
            remedy="pass --approved-by and --approved-at, as required by this project's approval_policy",
        )
    if policy == "low_risk" and not low_risk_eligible(config, batch):
        raise CoordinatorError(
            "low_risk continuation requires the batch allowed_paths to lie inside low_risk_paths",
            remedy="add the batch's paths to low_risk_paths in the project orchestration config, narrow the batch's --allowed-path, or use a different approval_policy",
        )
    return f"policy:{policy}"


def _record_auto_dispatch(
    batch: JsonObject,
    dispatch_id: str,
    approval: dict[str, str],
    lifted: list[str],
) -> None:
    """Record the ``policy:auto`` approval of a new dispatch with the evidence it rests on: the
    transition digest, the brief, the lifted milestones and the decision that led here."""
    entry = next(
        item for item in batch["dispatches"] if item["dispatch_id"] == dispatch_id
    )
    previous = _newest_decided_dispatch(batch)
    routing = previous["decision"].get("routing") if previous else None
    route = routing if isinstance(routing, dict) else None
    approvals.record_auto(
        batch,
        kind="dispatch",
        dispatch_id=dispatch_id,
        rationale=(
            f"the {entry['role']} dispatch is the transition the coordinator prepared"
            + (f"; lifted milestones: {', '.join(lifted)}" if lifted else "")
        ),
        evidence={
            "transition_digest": approval["transition_digest"],
            "brief_sha256": entry["brief_sha256"],
            "lifted_milestones": lifted,
            "route_preview": route,
            "reason_category": route.get("reason_category") if route else None,
            "report_sha256": previous.get("report_sha256") if previous else None,
        },
        moment=approval["approved_at"],
    )


def _bind_dispatch_approval(
    args: argparse.Namespace, mode: str, digest: str
) -> dict[str, str]:
    """Record the approval bound to the exact transition it was given for.

    An explicit approval must name the digest the human saw in the proposal; a different digest --
    any change of scope, candidate, role, verification command, reason category or Context Package
    -- means it approved another transition, and nothing is created. A policy approval is derived
    from the very transition being created, so it binds to its own digest.
    """
    if mode == "recorded-recovery":
        return {**args._recorded_recovery_approval, "transition_digest": digest}
    if mode != "explicit":
        return {
            "approved_by": mode,
            "approved_at": utils._now(),
            "transition_digest": digest,
        }
    supplied = getattr(args, "transition_digest", None)
    if not _non_empty(supplied):
        raise CoordinatorError(
            "an explicit approval must name the transition digest it approves "
            f"(currently proposed: {digest})",
            fmea=FmeaId.DISPATCH_TRANSITION_DIGEST_MISSING,
        )
    if supplied.strip() != digest:
        raise CoordinatorError(
            f"approval digest does not match the proposed transition: approved {supplied.strip()}, proposed {digest}",
            remedy="a changed scope, candidate, role, verification command, reason category, Context Package or pinned runtime image needs a new approval: run 'dispatch propose' again and approve its digest",
        )
    return {**_approval(args, digest), "transition_digest": digest}


def preflight_dispatch(args: argparse.Namespace) -> JsonObject:
    """Check the selected role and worker checkout before approving a dispatch.

    Args:
        args: Dispatch preflight arguments, including the batch, role, and optional checkout.

    Returns:
        A preview of the assignment, checkout, startup SHA, and verification commands.

    Raises:
        CoordinatorError: The assignment or checkout is invalid, or the planned writer is not
            eligible to start work.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    if not _configured(repo):
        raise CoordinatorError(
            "dispatch preflight requires a project-owned .harness/orchestration.json",
            remedy="create .harness/orchestration.json for this project (see harness init/update) before dispatching",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        _validate_batch_integrity(root, batch)
        if (
            args.purpose == "work"
            and args.role in BATCH_WRITER_ROLES
            and ("writer_role" in batch or args.role != "developer")
        ):
            if args.role != batch_writer_role(batch):
                raise CoordinatorError(
                    "dispatch does not match the coordinator-prepared next action",
                    remedy=f"preflight the planned writer {batch_writer_role(batch)}",
                )
            refusal = coding_gate(batch, args.role)
            if refusal is not None:
                raise CoordinatorError(
                    f"writer preflight refused: {refusal[0]}", remedy=refusal[1]
                )
            if (
                batch.get("state") != "awaiting-approval"
                or batch.get("next_action")
                not in {None, "developer", "developer-retry"}
                or any(
                    entry.get("state") == "reported" and "decision" not in entry
                    for entry in active_dispatches(batch)
                )
            ):
                raise CoordinatorError(
                    "the batch is not awaiting a new writer dispatch",
                    remedy="finish the current dispatch and record its decision before preparing another writer",
                )
            _resolve_assignment(repo, config, args.role, args.runtime)
        candidate = (
            _candidate_commit(repo, args.candidate_commit)
            if args.candidate_commit
            else None
        )
        if candidate is None:
            candidate = _current_developer_candidate(repo, root, batch)
        snapshot = candidate or batch.get("branch_start_commit") or batch["base_commit"]
        if args.role == "diagnostician":
            snapshot = _previous_diagnostician_commit(root, batch) or snapshot
        from harness.orchestration.workflow import preserved_progress

        progress = preserved_progress.pending(batch)
        if progress is not None:
            preserved_progress.require_current(repo, root, batch, progress)
        package = _latest_context_package(root, batch)
        # Preflight writes nothing: before `dispatch create` registers the package it names who
        # will, instead of an empty pointer that reads like an empty package (#1015).
        package_pointer: JsonObject = {
            "status": "not-registered",
            "registered_by": "dispatch create",
        }
        if package is not None:
            package_pointer = {
                "package_id": package["context_package_id"],
                "sha256": hashlib.sha256(
                    _canonical(package).encode("utf-8")
                ).hexdigest(),
                "freshness": _context_package_freshness(
                    repo, root, batch, context_package_id=package["context_package_id"]
                ),
            }
        checks = _dispatch_verification_commands(
            batch,
            args.role,
            args.purpose,
            next_action=batch.get("next_action"),
            context_package=package,
        )
        # The same command check as `dispatch create`, which runs it only for a project with
        # assignment plans (validate_brief_policy). A work brief under a verification plan or a
        # developer-retry gets commands that only create derives, so create alone checks those.
        if config.get("assignment_plans") and not (
            args.purpose == "work"
            and (
                isinstance(batch.get("verification_plan_policy"), dict)
                or batch.get("next_action") == "developer-retry"
            )
        ):
            try:
                require_accepted_verification_commands(
                    checks,
                    {
                        **config,
                        acceptance_commands.FIELD: acceptance_commands.pairs(batch),
                    },
                    args.role,
                    args.purpose,
                    allowed_paths=cast(list[str] | None, batch.get("allowed_paths")),
                )
            except ContractError as exc:
                raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        state = {
            "repo": str(repo),
            "config": config,
            "branch": batch["branch"],
            "worktree": batch["worktree"],
            "worker_worktree": getattr(args, "worktree", None) or batch["worktree"],
            "zone": batch.get("zone"),
            "allowed_paths": effective_allowed_paths(batch),
            "base_sha": batch["base_commit"],
            "candidate_sha": candidate,
            "snapshot_sha": snapshot,
            "integration_ref": _integration_ref(repo, batch),
            "runtime": args.runtime,
            "purpose": args.purpose,
            "mandatory_checks": checks,
            "starting_files": package_pointer,
            "architecture_decision": batch.get("architecture_decision"),
            "affected_symbols": batch.get("affected_symbols", []),
            "related_tests": package.get("related_tests", []) if package else [],
            "pinned_diff": package.get("diff", "") if package else "",
            "prior_findings": batch.get("prior_findings", []),
            "retry_handoff": _retry_handoff(root, batch, package)
            if args.role == batch_writer_role(batch) and args.purpose == "work"
            else None,
            "retry_package": package,
        }
    try:
        prepared = prepare_dispatch(batch["ticket"], args.role, state)
    except PreflightError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    # A writer commits in the issue worktree: a session that cannot write it learns so here,
    # before the brief exists, not from the writer's failed commit (#1126). Read-only git
    # metadata passes while the runtime commits for the writer (#1246).
    role_manifest: JsonObject
    role_source: str
    flow_stage: JsonObject | None = None
    if flow_execution.has_flow(batch):
        pinned_manifest = flow_execution.pinned_role_manifest(batch, args.role)
        pinned_source = flow_execution.pinned_role_source(batch, args.role)
        if pinned_manifest is not None:
            role_manifest = pinned_manifest
            role_source = pinned_source or "builtin"
        else:
            role_manifest, role_source = core_config._role_with_source(repo, args.role)
        flow_stage = flow_execution.build_flow_stage(batch)
    else:
        role_manifest, role_source = core_config._role_with_source(repo, args.role)
    if role_manifest["mode"] == "write":
        require_committable_worktree(repo, batch["worktree"])
    session_model = getattr(args, "model", None)
    session_effort = getattr(args, "effort", None)
    assignment_plans = config.get("assignment_plans")
    if (isinstance(assignment_plans, dict) and assignment_plans) or (
        _non_empty(session_model) and _non_empty(session_effort)
    ):
        try:
            _, _, _, _, _, pf_transport, pf_runtime = _resolve_assignment(
                repo,
                config,
                args.role,
                args.runtime,
                session_model=session_model,
                session_effort=session_effort,
                role_manifest=role_manifest,
            )
        except CoordinatorError:
            plan = (
                assignment_plans.get(args.role)
                if isinstance(assignment_plans, dict)
                else None
            )
            pf_transport = (
                str(plan.get("transport", "in-process"))
                if isinstance(plan, dict)
                else "in-process"
            )
            try:
                pf_runtime = (
                    resolve_runtime_name(plan, args.runtime)
                    if isinstance(plan, dict)
                    else (
                        args.runtime.strip()
                        if _non_empty(args.runtime)
                        else "session"
                    )
                )
            except ContractError:
                pf_runtime = (
                    args.runtime.strip() if _non_empty(args.runtime) else "session"
                )
    else:
        pf_transport = "in-process"
        pf_runtime = args.runtime.strip() if _non_empty(args.runtime) else "session"
    try:
        pf_tools = resolve_allowed_tools(
            config, args.role, role_manifest["mode"], role_manifest=role_manifest
        )
    except ContractError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    pf_access = runtime_access.resolve_plan(
        repo,
        Path(batch["worktree"]),
        config,
        args.role,
        role_manifest["mode"],
        operation=runtime_access.dispatch_operation(args.role, args.purpose),
    )
    compat = role_compatibility.evaluate(
        role_name=args.role,
        role_manifest=role_manifest,
        role_source=role_source,
        runtime=pf_runtime,
        transport=pf_transport,
        allowed_tools=pf_tools,
        write_paths=(effective_allowed_paths(batch) or []) if role_manifest["mode"] == "write" else [],
        access_mode=str(pf_access.get("mode", "inherit")),
        profile_resources=role_compatibility.profile_resource_pairs(batch, flow_stage),
    )
    if compat.hard_errors:
        raise CoordinatorError(
            "; ".join(compat.hard_errors),
            remedy="fix the role manifest, stage profile resources, or runtime selection before dispatching",
        )
    result = prepared.to_dict()
    if compat.unenforced_restrictions:
        result["unenforced_restrictions"] = list(compat.unenforced_restrictions)
    return result


def _newest_decided_dispatch(batch: JsonObject) -> JsonObject | None:
    """The newest dispatch entry that carries a coordinator decision."""
    return next(
        (
            item
            for item in reversed(active_dispatches(batch))
            if isinstance(item.get("decision"), dict)
        ),
        None,
    )


def _previous_diagnostician_commit(root: Path, batch: JsonObject) -> str | None:
    """The commit of the decided diagnostician report a diagnose-retry continues, if any.

    The diagnostician commits its red test, so the issue branch never returns to its start:
    the retry starts where the previous diagnosis left the branch (#1576)."""
    latest = _newest_decided_dispatch(batch)
    if latest is None or latest.get("role") != "diagnostician":
        return None
    return str(_pending_report(root, batch, latest)["commit_sha"])


def _architect_retry_reason(batch: JsonObject, role: str) -> JsonObject | None:
    previous = _newest_decided_dispatch(batch)
    if role != "architect" or not previous or previous.get("role") != "architect":
        return None
    decision = previous.get("decision", {})
    if decision.get("decision") != "retry":
        return None
    note = decision.get("note")
    source = "decision.note"
    if not _non_empty(note) or note.strip().lower() == "none":
        # Older decisions and structured tooling retries may have no operator note. Preserve
        # their sealed routing evidence, without presenting it as a human explanation.
        note = decision.get("routing", {}).get("rationale")
        source = "decision.routing.rationale"
    if not _non_empty(note) or note.strip().lower() == "none":
        raise CoordinatorError(
            "architect retry requires a non-empty recorded reason",
            remedy="record an explained retry decision; never pass an empty extra prompt file",
        )
    return {
        "previous_dispatch_id": previous["dispatch_id"],
        "note": note,
        "source": source,
        "reason_category": decision.get("routing", {}).get("reason_category"),
        "decision_sha256": hashlib.sha256(_canonical(decision).encode()).hexdigest(),
    }


def _proposed_transition(
    batch: JsonObject,
    next_action: object,
    role_name: str,
    purpose: str,
    candidate: str | None,
    risk: JsonObject | None,
    verification_commands: list[str],
    context_package: JsonObject | None,
    carried: JsonObject,
    delta_scope: JsonObject | None = None,
    supersede_target: str | None = None,
    plan: JsonObject | None = None,
) -> JsonObject:
    """The canonical transition an approval binds: what came before, and exactly what is about to run.

    "What came before" is the newest dispatch a human decided on, so a brief that was created but is
    still unsent (or was cancelled) does not change the transition it was created for. A non-empty
    carried-items section is bound by its digest, so a finding attached after the proposal needs a
    new approval. The developer-retry of a ``rebase-fix-forward`` decision binds the rebase target
    its routing record proposed (issue #504), else the ``supersede_target`` of a superseding batch
    (issue #506), and a code-review brief after a fix-forward binds its ``delta_review_scope``
    (issue #625). A brief that carries a verification plan binds its digest (ADR 0023)."""
    previous = _newest_decided_dispatch(batch)
    decision = previous.get("decision") if previous else None
    routing = decision.get("routing") if isinstance(decision, dict) else None
    rebase_target = (
        routing.get("rebase_target_commit")
        if isinstance(routing, dict)
        and (
            (routing.get("route"), next_action, role_name, purpose)
            == (
                "rebase-fix-forward",
                "developer-retry",
                batch_writer_role(batch),
                "work",
            )
            # A rebase, or a repeated one, binds the target its routing record carries (#1010).
            or (next_action, role_name, purpose)
            == (rebaser.REBASE_NEXT_ACTION, rebaser.REBASER_ROLE, "work")
        )
        else None
    )
    if not isinstance(rebase_target, str):
        rebase_target = supersede_target
    transition = operational_guards.build_transition(
        batch_id=batch["batch_id"],
        previous_dispatch_id=previous["dispatch_id"] if previous else None,
        previous_role=previous["role"] if previous else None,
        reason_category=routing.get("reason_category")
        if isinstance(routing, dict)
        else None,
        next_role=role_name,
        next_action=str(next_action or "initial"),
        purpose=purpose,
        candidate_sha=candidate,
        base_sha=_effective_base(batch),
        review_scope=list(risk["review_scope"]) if risk else [],
        verification_commands=verification_commands,
        context_package_id=context_package["context_package_id"]
        if context_package
        else None,
        required_gates=batch["required_gates"],
    )
    return operational_guards.bind_transition(
        transition,
        {
            "carried_items": carried,
            "retry_reason": _architect_retry_reason(batch, role_name),
            "rebase_target_commit": rebase_target
            if isinstance(rebase_target, str)
            else None,
            "delta_review_scope": delta_scope,
            "verification_plan": plan,
        },
    )


def _reject_active_duplicate(root: Path, batch: JsonObject, key: str) -> None:
    """At most one active read-only dispatch per idempotency key within a batch. A settled dispatch
    (decided, cancelled or abandoned) never blocks a new one, which always gets a new immutable ID.

    The key names no batch, so another batch at the same base would collide with it by accident.
    Repeating the work of an unfinished batch is refused at batch creation (ticket, branch and
    worktree), which is what lets independent batches run in parallel."""
    for entry in active_dispatches(batch):
        if _settled(entry):
            continue
        if (
            _load_dispatch(root, entry["dispatch_id"]).get("retry_idempotency_key")
            == key
        ):
            raise CoordinatorError(
                f"an active dispatch with the same retry idempotency key already exists: {entry['dispatch_id']}",
                remedy=f"let {entry['dispatch_id']} settle or cancel it before creating another dispatch for the same role, candidate, base, scope, reason and verification",
            )


def restore_skill_session_links(repo: Path, dispatch_ids: list[str]) -> None:
    """Return the worktree discovery links an adapter left switched for these dispatches.

    The adapter restores them when its worker exits; a stopped runtime or a crashed adapter leaves
    the saved `state.json` of the session behind, and the coordinator restores from it with the
    installed `.harness/adapters/skill_session.py` that wrote it. The adapters live outside the
    hashed runtime package, so a pinned runtime cannot import them as `harness.adapters`."""
    sessions = repo / SKILL_SESSIONS_REL
    pending = [
        dispatch_id
        for dispatch_id in dispatch_ids
        if (sessions / dispatch_id / SKILL_SESSION_STATE).is_file()
    ]
    if not pending:
        return
    module = _installed_skill_session(repo, pending[0])
    for dispatch_id in pending:
        try:
            module.restore_dispatch(repo, dispatch_id)
        except module.SkillSessionError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc


def _installed_skill_session(repo: Path, dispatch_id: str) -> ModuleType:
    """Load the installed adapter module `skill_session.py` by path, writing no bytecode."""
    path = repo / SKILL_SESSION_MODULE_REL
    spec = importlib.util.spec_from_file_location(
        "harness_installed_skill_session", path
    )
    if not path.is_file() or spec is None or spec.loader is None:
        raise CoordinatorError(
            f"{dispatch_id} left a skill session, but '{path}' is missing",
            remedy="run harness update to reinstall the adapters, then repeat the command; or, in "
            "the worktree, run git update-index --no-skip-worktree -- <path> and "
            "git restore --source=HEAD --worktree -- <path> for each tracked discovery link and "
            f"delete '{repo / SKILL_SESSIONS_REL / dispatch_id}'",
        )
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def cancel_dispatch(args: argparse.Namespace) -> JsonObject:
    """Cancel one approved brief before it reaches any runtime.

    This is deliberately narrower than batch abandonment: the immutable brief remains available
    for audit, but a discovered assignment/transport mistake can be corrected without failing the
    otherwise valid batch or consuming a worker slot.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    policy_retry = getattr(args, "_policy_infrastructure_retry", False)
    approval = {} if policy_retry else _approval(args)
    reason = args.reason.strip() if _non_empty(args.reason) else ""
    if not reason:
        raise CoordinatorError(
            "cancelling a dispatch requires a recorded reason",
            remedy="pass --reason explaining why this dispatch is being cancelled",
        )
    _reject_sensitive({"reason": reason}, "dispatch cancellation reason")
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        dispatch = _load_dispatch(root, args.dispatch)
        batch = _load_batch(root, dispatch["batch_id"])
        _validate_batch_integrity(root, batch)
        entry = next(
            (
                item
                for item in batch.get("dispatches", [])
                if item.get("dispatch_id") == dispatch["dispatch_id"]
            ),
            None,
        )
        if (
            not entry
            or entry.get("brief_sha256")
            != hashlib.sha256(_canonical(dispatch).encode("utf-8")).hexdigest()
        ):
            raise CoordinatorError(
                "dispatch record failed immutable brief integrity check",
                remedy="the dispatch record was modified after its brief integrity hash was recorded -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
        runtime_stopped = (
            bool(getattr(args, "runtime_stopped", False)) and not policy_retry
        )
        cancellable = (
            {"approved", "dispatched", "checkpointed", "rate_limited"}
            if runtime_stopped
            else {"approved"}
        )
        if entry.get("state") not in cancellable:
            raise CoordinatorError(
                "only an approved, unsent dispatch may be cancelled",
                remedy=CANCEL_REMEDY,
            )
        status = _load_dispatch_status(root, dispatch["dispatch_id"])
        if status.get("state") not in (
            cancellable | {"working"} if runtime_stopped else cancellable
        ):
            raise CoordinatorError(
                "only an approved, unsent dispatch may be cancelled",
                remedy=CANCEL_REMEDY,
            )
        readiness = (
            infrastructure_retry.authorize_unsent(repo, root, batch, dispatch)
            if policy_retry
            else None
        )
        if policy_retry:
            approval = {
                "approved_by": "policy:infrastructure-retry",
                "approved_at": utils._now(),
            }
        # Before the links are restored: a running worker still owns its skill session.
        execution_reaction.require_closable(repo, root, dispatch["dispatch_id"])
        # A worker stopped by its runtime may leave the skill session links switched (ADR 0044 §2).
        restore_skill_session_links(repo, [dispatch["dispatch_id"]])
        moment = utils._now()
        entry["state"] = "cancelled"
        entry["cancellation"] = {**approval, "cancelled_at": moment, "reason": reason}
        if runtime_stopped:
            entry["cancellation"]["runtime_stopped"] = True
        if readiness is not None:
            entry["cancellation"]["infrastructure_readiness"] = readiness
        if batch["state"] != "paused":
            batch["state"] = "awaiting-approval"
        batch.setdefault("coordinator_decisions", []).append(
            {
                "dispatch_id": dispatch["dispatch_id"],
                "decision": "cancel",
                **approval,
                "note": reason,
                **(
                    {
                        "routing": {
                            "route": "same-candidate-rerun",
                            "reason_category": "verification-infrastructure",
                            "candidate_commit": dispatch["candidate_commit"],
                            "infrastructure_readiness": readiness,
                        }
                    }
                    if policy_retry
                    else {}
                ),
            }
        )
        _safe_id(dispatch["dispatch_id"], "dispatch")
        _replace_record(
            ledger,
            DispatchStatusRecord.from_dict(
                {
                    "dispatch_id": dispatch["dispatch_id"],
                    "state": "cancelled",
                    "updated_at": moment,
                    "cancellation": entry["cancellation"],
                    **(
                        {
                            k: status[k]
                            for k in (
                                "worktree_attestation",
                                "model_self_report",
                                "worker_worktree",
                                "worker_snapshot_commit",
                                # The receipt and the worker's exit evidence outlive the cancel.
                                "runtime_access",
                                "worker_exit",
                                "worker_teardown",
                            )
                            if k in status
                        }
                        if runtime_stopped
                        else {}
                    ),
                    **(
                        {"infrastructure_failure": status["infrastructure_failure"]}
                        if policy_retry
                        else {}
                    ),
                }
            ),
        )
        _safe_id(batch["batch_id"], "batch")
        _replace_record(ledger, BatchRecord.from_dict(batch))
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "batch_id": batch["batch_id"],
        "state": "cancelled",
    }


def _prior_review_entry(batch: JsonObject, dispatch_id: str) -> JsonObject:
    entry = next(
        (
            item
            for item in batch.get("dispatches", [])
            if item.get("dispatch_id") == dispatch_id
        ),
        None,
    )
    if entry is None or entry.get("role") != "code-review":
        raise CoordinatorError(
            "delta-review-of must reference a code-review dispatch in this batch",
            remedy="pass --delta-review-of naming a code-review dispatch that belongs to this batch",
        )
    if (
        entry.get("state") != "reported"
        or entry.get("decision", {}).get("decision") != "retry"
    ):
        raise CoordinatorError(
            "delta-review-of must reference a retried code-review dispatch",
            remedy="pass --delta-review-of naming a code-review dispatch that was actually retried",
        )
    return cast(JsonObject, entry)


def _delta_review_eligibility(
    repo: Path,
    config: JsonObject,
    known: list[str],
    prior_dispatch: JsonObject,
    prior_report: JsonObject,
    candidate: str,
) -> str:
    """Whether ``candidate`` may be delta-reviewed against ``prior_dispatch``'s review.

    Eligible only for a test-only fix after the prior Spec axis raised a Warning or Blocker. The
    Standards evidence is inherited only when it was Clean; Spec is always re-evaluated against the
    new candidate. Any production or risk-triggering diff falls back to a full independent review.
    """
    severities = _review_severity(prior_report["review"])
    if severities.get("standards") != "clean" or severities.get("spec") not in {
        "warning",
        "blocker",
    }:
        raise CoordinatorError(
            "delta-review requires prior Standards=Clean and prior Spec=Warning or Blocker",
            remedy="only delta-review a dispatch whose prior review was Standards=Clean and Spec=Warning or Blocker; otherwise dispatch a full review",
        )
    prior_candidate = prior_dispatch.get("candidate_commit")
    if (
        not isinstance(prior_candidate, str)
        or prior_candidate == candidate
        or not _git_is_ancestor(repo, prior_candidate, candidate)
    ):
        raise CoordinatorError(
            "delta-review requires a new candidate descended from the prior reviewed candidate",
            remedy="delta-review requires the new candidate to descend from the prior reviewed candidate; rebase or dispatch a full review instead",
        )
    delta_files = _changed_files_between(repo, prior_candidate, candidate)
    if not delta_files:
        raise CoordinatorError(
            "delta-review requires a non-empty fix diff since the prior reviewed candidate",
            remedy="delta-review requires a non-empty fix diff since the prior reviewed candidate",
        )
    patterns = _test_path_patterns(config)
    non_test = sorted(path for path in delta_files if not _is_test_path(path, patterns))
    if non_test:
        raise CoordinatorError(
            "delta-review is rejected because the fix diff touches non-test file(s): "
            + ", ".join(non_test),
            remedy="keep a delta-review fix diff to test files only, or dispatch a full review",
        )
    evidence = _commit_evidence(repo, prior_candidate, candidate)
    matched = _matching_triggers(evidence, known)
    if matched:
        raise CoordinatorError(
            "delta-review is rejected because the fix diff matches risk trigger(s): "
            + ", ".join(sorted(matched)),
            remedy="a fix diff touching a risk trigger needs a full review, not a delta-review",
        )
    return "spec"


def _qa_execution_section(
    repo: Path, root: Path, config: JsonObject, brief: JsonObject
) -> JsonObject | None:
    """The QA run harness-runtime executes, pinned into a container QA brief (ADR 0022, section
    3): the timeout of each command, the stop grace and the poll interval. ``None`` keeps the
    historical host QA of every other brief. A container QA needs the runtime store and a runtime
    that serves ``qa.run``; otherwise propose and create refuse it with a remedy."""
    plan = brief.get("runtime_access")
    if not isinstance(plan, dict) or not runtime_access.qa_container(
        plan, brief.get("role")
    ):
        return None
    open_state_repository(root).require_runtime(
        "a container QA runs only on the runtime store epoch, and this repository still "
        "uses the file ledger",
        remedy=f"cut the ledger over with `harness-runtime migrate --repo {repo}`, start "
        f"`harness-runtime serve --repo {repo}`, then repeat dispatch propose",
    )
    from harness.orchestration import runtime_client

    client = runtime_client.RuntimeClient(repo)
    try:
        hello = client.call(
            "status", operation_id=f"status-{client.paths.repo_id}-{uuid.uuid4().hex}"
        ).hello
    except runtime_client.RuntimeClientError as exc:
        raise CoordinatorError(
            f"harness-runtime did not answer [{exc.code}]: {exc.message}",
            remedy=exc.remedy,
        ) from exc
    features = hello.get("features")
    if not isinstance(features, list) or "qa.run" not in features:
        raise CoordinatorError(
            "harness-runtime does not serve qa.run, so a container QA cannot run",
            remedy="run the harness-runtime of this harness version on Linux, or remove "
            "access_policy.operations.qa.container, then repeat dispatch propose",
        )
    policy = _execution_policy(config)
    return {
        "supervisor": "harness-runtime",
        "command_timeout_seconds": policy["qa_command_timeout_seconds"],
        "stop_grace_seconds": policy["stop_grace_seconds"],
        "poll_interval_seconds": policy["dispatch_poll_interval_seconds"],
    }


def _execution_section(
    repo: Path, root: Path, config: JsonObject, brief: JsonObject
) -> JsonObject | None:
    """The execution the runtime supervises, pinned into the approved brief (ADR 0022): for an
    external worker dispatch on the runtime store whose runtime serves ``execution.launch``.
    ``None`` keeps the adapter launch of ``dispatch send`` for every other dispatch."""
    if (
        brief.get("resolved_transport") != "external"
        or brief.get("role") in RUNNER_OWNED_ROLES
        or brief.get("purpose") == "publish"
        or not open_state_repository(root).capabilities.supports_runtime_supervision
    ):
        return None
    from harness.orchestration.runtime_client import RuntimeClient

    client = RuntimeClient(repo)
    hello = client.call(
        "status", operation_id=f"status-{client.paths.repo_id}-{uuid.uuid4().hex}"
    ).hello
    features = hello.get("features")
    if not isinstance(features, list) or "execution.launch" not in features:
        return None
    policy = _execution_policy(config)
    return {
        "supervisor": "harness-runtime",
        "timeout_seconds": policy["worker_execution_timeout_seconds"],
        "stop_grace_seconds": policy["stop_grace_seconds"],
        "poll_interval_seconds": policy["dispatch_poll_interval_seconds"],
    }


def _diagnostician_write_paths(repo: Path, config: object) -> list[str]:
    """The write paths of a diagnostician: the project's ``test_paths`` (ADR 0052, section 2).
    Its red test needs a ``test_runner`` the coordinator can run."""
    project = getattr(config, "project_snapshot", None)
    if not isinstance(project, dict):
        project = core_config._project(repo)
    paths = project.get("test_paths")
    if not isinstance(paths, list) or not paths or not project.get("test_runner"):
        raise CoordinatorError(
            "a diagnostician dispatch needs test_paths and test_runner in .harness/project.json",
            remedy="declare test_paths and test_runner in .harness/project.json, then repeat "
            "dispatch create",
        )
    return [str(path) for path in paths]


def create_dispatch(args: argparse.Namespace) -> JsonObject:
    """Propose a dispatch or create its approved immutable brief.

    Args:
        args: Batch, role, purpose, and candidate. Set ``propose`` to request a proposal or supply
            the approval fields required by the batch policy to create a brief.

    Returns:
        The canonical transition and approval digest for a proposal, or the approved dispatch
        and its brief after creation. A proposal can register a shared Context Package.

    Raises:
        CoordinatorError: The transition, role assignment, candidate, or approval is invalid.
    """
    repo = _repo(args)
    root = _state_root(args, repo)
    config = core_config._config(repo)
    propose = bool(getattr(args, "propose", False))
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        operational_hold.require_no_hold(root, args.batch)
        _validate_batch_integrity(root, batch)
        is_flow = flow_execution.has_flow(batch)
        is_builtin_backend = flow_execution.is_builtin_backend_flow(batch)
        requires_backend_checks = (not is_flow) or is_builtin_backend
        pinned_flow_cfg: JsonObject | None = None
        pinned_flow_project: JsonObject | None = None
        if is_flow:
            pinned_flow_cfg, pinned_flow_project = flow_execution.pinned_orchestration_config(
                batch
            )
            if pinned_flow_cfg is not None:
                config = pinned_flow_cfg
        if batch.get("state") != "awaiting-approval":
            raise CoordinatorError(
                "a dispatch requires a batch awaiting explicit approval",
                remedy="move the batch to awaiting explicit approval before creating this dispatch",
            )
        pending_report = any(
            item.get("state") == "reported" and "decision" not in item
            for item in active_dispatches(batch)
        )
        if pending_report:
            raise CoordinatorError(
                "the previous completion report requires an explicit coordinator decision",
                remedy="decide (accept/override-warning/retry/block/fail) the previous completion report before continuing",
            )
        _check_batch_conflicts(root, config, batch)
        if not propose:
            _require_no_attention(ledger, repo, root, config, batch)
        # Existing packages are recorded as audit evidence. A fresh role-specific package is
        # registered below before the immutable brief is written, so a stale snapshot cannot be
        # silently reused by a new role.
        context_package_freshness = _context_package_freshness(repo, root, batch)
        if context_package_freshness is not None:
            batch.setdefault("context_package_freshness_checks", []).append(
                context_package_freshness
            )
        role_name = args.role
        purpose = args.purpose
        rewind_writer = bool(
            batch.get("rewind_writer_pending")
            and role_name in {*BATCH_WRITER_ROLES, "conflict-resolver"}
            and purpose == "work"
            and not batch.get("environmental_restart")
        )
        from harness.orchestration.workflow import preserved_progress

        progress = preserved_progress.pending(batch) if rewind_writer else None
        if progress is not None:
            preserved_progress.require_current(repo, root, batch, progress)
        if rewind_writer:
            from harness.orchestration.workflow.decisions import (
                _developer_retry_budget_exhausted,
            )

            if _developer_retry_budget_exhausted(config, batch):
                raise CoordinatorError(
                    "developer retry budget is exhausted after rewind",
                    remedy="finish or abandon this bounded batch, or explicitly adjust retry_policy before a new human approval",
                )
        next_action = batch.get("next_action")
        writer_role = batch_writer_role(batch)
        # A bugfix batch starts with the diagnostician, never the architect (ADR 0052).
        planning = "diagnostician" if is_bugfix(batch) else "architect"
        required = {
            None: {(planning, "work"), (writer_role, "work")},
            "diagnose": {("diagnostician", "work")},
            "developer": {(writer_role, "work")},
            "code-review": {("code-review", "work")},
            # A low-risk candidate goes straight to QA, but the fixed pipeline may still review it.
            "qa": {("qa", "work"), ("code-review", "work")},
            MUTATION_QA_ROLE: {(MUTATION_QA_ROLE, "work")},
            "publish": {(writer_role, "publish")},
            "developer-retry": {(writer_role, "work")},
            "verification": {("verification", "work")},
            # A retried architect report gets a new architect, never a developer.
            "architect": {("architect", "work")} if planning == "architect" else set(),
            # Issue #534: the conflict-resolver is reached only through `integration resolve`.
            resolver_state.RESOLVER_NEXT_ACTION: {
                (resolver_state.RESOLVER_ROLE, "work")
            },
            # Issue #1010: a moved integration base is carried by the rebaser (ADR 0034).
            rebaser.REBASE_NEXT_ACTION: {(rebaser.REBASER_ROLE, "work")},
        }
        if is_flow:
            flow_execution.require_dispatch_allowed(batch, role_name, purpose)
            if is_builtin_backend:
                if role_name == "qa" and batch.get("risk_reassessment_required"):
                    message, remedy = risk_policy.reassessment_remedy(batch)
                    raise CoordinatorError(message, remedy=remedy)
                refusal = (
                    coding_gate(batch, role_name)
                    if role_name in BATCH_WRITER_ROLES and purpose == "work"
                    else None
                )
                if refusal is not None:
                    raise CoordinatorError(refusal[0], remedy=refusal[1])
        else:
            if role_name == "qa" and batch.get("risk_reassessment_required"):
                message, remedy = risk_policy.reassessment_remedy(batch)
                raise CoordinatorError(message, remedy=remedy)
            if next_action == "risk-assessment":
                raise CoordinatorError(
                    "risk assessment must prepare the next dispatch before another role starts",
                    remedy="register a risk assessment for this candidate before dispatching another role",
                )
            if (role_name, purpose) not in required.get(next_action, set()):
                raise CoordinatorError(
                    f"dispatch {role_name}/{purpose} does not match the coordinator-prepared next "
                    f"action {next_action!r}",
                    fmea=FmeaId.DISPATCH_NOT_NEXT_ACTION,
                )
            # The planning step cannot be skipped, whatever the entry point: no coding dispatch exists
            # for a batch whose architect report (or, in a bugfix batch, confirm-cause decision) has
            # not been accepted.
            refusal = (
                coding_gate(batch, role_name)
                if role_name in BATCH_WRITER_ROLES and purpose == "work"
                else None
            )
            if refusal is not None:
                raise CoordinatorError(refusal[0], remedy=refusal[1])
            stage_refusal = bugfix.stage_gate(batch, role_name, purpose, writer_role)
            if stage_refusal is not None:
                raise stage_refusal
        pinned_role_source = (
            flow_execution.pinned_role_source(batch, role_name) if is_flow else None
        )
        role_source = pinned_role_source or (
            core_config._role_location(repo, role_name)[0]
            if not is_flow
            else "builtin"
        )
        role, ceiling, profile_id, model, effort, transport, resolved_runtime = (
            _resolve_assignment(
                repo,
                config,
                role_name,
                args.runtime,
                session_model=getattr(args, "model", None),
                session_effort=getattr(args, "effort", None),
                role_manifest=flow_execution.pinned_role_manifest(batch, role_name)
                if is_flow
                else None,
            )
        )
        # A writer's scope is the batch's explicit scope; a batch planned before scopes existed
        # was bounded by the role's write ceiling alone.
        write_paths = (
            (effective_allowed_paths(batch) or ceiling)
            if role["mode"] == "write"
            else []
        )
        if role_name == "diagnostician":
            write_paths = _diagnostician_write_paths(repo, config)
        if not paths_inside(write_paths, ceiling):
            raise CoordinatorError(
                f"batch allowed_paths {write_paths} exceed the {role_name} write ceiling {ceiling}",
                remedy=f"widen assignment_plans[{role_name!r}].write_paths in the project orchestration config, or plan a new batch with a narrower --allowed-path",
            )
        commit_plan = (
            _developer_commit_plan(batch, write_paths)
            if role_name == "developer" and purpose == "work"
            else []
        )
        candidate = None
        risk = None
        review_base: str | None = None
        review_scope: list[str] = []
        delta_review_of: str | None = None
        delta_review_axis: str | None = None
        # The coordinator's own delta-or-full choice after a fix-forward (issue #625).
        delta_scope: JsonObject | None = None
        requested_delta_review_of = getattr(args, "delta_review_of", None)
        if args.candidate_commit is not None:
            candidate = _candidate_commit(repo, args.candidate_commit)
        if role_name != "developer" and role_name == writer_role and purpose == "work":
            flow_candidate = (
                (batch.get("flow_state") or {}).get("candidate_commit")
                if is_flow and isinstance(batch.get("flow_state"), dict)
                else None
            )
            expected_start = (
                (flow_candidate if isinstance(flow_candidate, str) else None)
                or _current_developer_candidate(repo, root, batch)
                or batch.get("branch_start_commit")
                or batch["base_commit"]
            )
            if candidate is not None and candidate != expected_start:
                raise CoordinatorError(
                    "writer candidate must match the planned batch snapshot",
                    remedy=f"omit --candidate-commit or use {expected_start}",
                )
        if is_flow and (
            role_name
            in {
                "code-review",
                *REVIEW_AXIS_ROLES,
                PR_PREPARATION_ROLE,
                *RUNNER_OWNED_ROLES,
                "verification",
            }
            or purpose == "publish"
        ):
            candidate = flow_execution.resolve_clean_candidate(
                repo, root, batch, requested_candidate=candidate
            )
        if (
            role_name
            in {
                "verification",
                "code-review",
                *REVIEW_AXIS_ROLES,
                PR_PREPARATION_ROLE,
                *RUNNER_OWNED_ROLES,
            }
            and candidate is None
        ):
            raise CoordinatorError(
                f"{role_name} dispatch requires candidate_commit",
                fmea=FmeaId.DISPATCH_CANDIDATE_MISSING,
            )
        if purpose == "publish":
            if role_name != writer_role or candidate is None:
                raise CoordinatorError(
                    f"publish requires the planned writer {writer_role} and candidate_commit",
                    remedy="publish requires the planned writer and a pinned candidate_commit",
                )
            if candidate != _latest_developer_candidate(repo, root, batch):
                raise CoordinatorError(
                    "publish must use the latest accepted developer candidate",
                    remedy="publish must use the latest accepted developer candidate_commit",
                )
            conditions.require_closed(batch)
            _accepted_qa_for_candidate(root, batch, candidate)
            require_mutation_qa(root, batch, candidate)
        elif purpose != "work":
            raise CoordinatorError(
                "dispatch purpose is invalid",
                remedy="pass a recognized dispatch purpose",
            )
        is_review_work = role_name in REVIEW_ROLES and purpose == "work"
        if candidate is not None:
            risk = _risk_for_candidate(root, batch, candidate)
        if role_name == "verification":
            if candidate != _latest_registered_verification_candidate(repo, batch):
                raise CoordinatorError(
                    "verification dispatch must pin the registered infrastructure candidate",
                    remedy="pass the candidate_commit recorded by the infrastructure retry decision",
                )
        if (
            requires_backend_checks
            and role_name in {"code-review", *RUNNER_OWNED_ROLES}
            and candidate != _latest_developer_candidate(repo, root, batch)
        ):
            raise CoordinatorError(
                "review and QA dispatches must use the latest accepted developer candidate",
                remedy="pin the latest accepted developer candidate_commit for this review/QA dispatch",
            )
        if (
            requires_backend_checks
            and role_name in {"code-review", *RUNNER_OWNED_ROLES}
            and risk is None
        ):
            raise CoordinatorError(
                "candidate commit has no coordinator risk assessment",
                remedy="register a risk assessment for this candidate commit before dispatching review/QA",
            )
        if role_name in REVIEW_ROLES:
            # The risk assessment decides when review is *mandatory*, never when it is permitted:
            # the fixed pipeline reviews every candidate, high-risk or not.
            if risk is None:
                if not is_flow:
                    # The guard above raised when a code-review dispatch has no risk.
                    raise CoordinatorError(
                        "a code-review dispatch reached its scope without a risk assessment",
                        remedy=INTERNAL_INVARIANT_REMEDY,
                    )
                review_base = rebase_rules.batch_base(repo, batch)
                review_scope = (
                    _changed_files_between(repo, review_base, candidate)
                    if review_base and candidate
                    else []
                )
            else:
                review_base = risk["base_commit"]
                review_scope = list(risk["review_scope"])
            if requested_delta_review_of is not None:
                if role_name != "code-review":
                    raise CoordinatorError(
                        "--delta-review-of is only valid for a code-review dispatch",
                        remedy="only pass --delta-review-of for a code-review dispatch",
                    )
                prior_entry = _prior_review_entry(batch, requested_delta_review_of)
                prior_dispatch = _load_dispatch(root, requested_delta_review_of)
                if prior_dispatch.get("batch_id") != batch["batch_id"]:
                    raise CoordinatorError(
                        "delta-review-of must reference a dispatch in this batch",
                        remedy="pass --delta-review-of naming a dispatch that belongs to this batch",
                    )
                prior_report = _pending_report(root, batch, prior_entry)
                delta_review_axis = _delta_review_eligibility(
                    repo,
                    config,
                    _risk_triggers(repo),
                    prior_dispatch,
                    prior_report,
                    cast(str, candidate),
                )
                delta_review_of = requested_delta_review_of
            elif risk is not None and role_name == "code-review":
                delta_scope = delta_review.scope_section(
                    repo, root, batch, cast(str, candidate), risk, _risk_triggers(repo)
                )
        elif requested_delta_review_of is not None:
            raise CoordinatorError(
                "--delta-review-of is only valid for a code-review dispatch",
                remedy="only pass --delta-review-of for a code-review dispatch",
            )
        if role_name == MUTATION_QA_ROLE:
            # A flow graph may name the stage although the batch froze no policy for it.
            if mutation_phase.POLICY_FIELD not in batch:
                raise CoordinatorError(
                    f"the batch froze no mutation policy, so it has no {MUTATION_QA_ROLE} gate",
                    remedy="enable quality_metrics.mutation in .harness/project.json and plan a new "
                    f"batch, or remove the {MUTATION_QA_ROLE} stage from the flow",
                )
            _accepted_qa_for_candidate(root, batch, cast(str, candidate))
            mutation_phase.require_host_run(config)
        if role_name == "qa" and requires_backend_checks:
            if risk is None:
                # The guard above raised when a qa dispatch has no risk.
                raise CoordinatorError(
                    "a QA dispatch reached its review check without a risk assessment",
                    remedy=INTERNAL_INVARIANT_REMEDY,
                )
            if is_builtin_backend or risk["review_required"]:
                # A candidate an accepted rebase (#1010) or the bugfix changelog stage (#1542)
                # carried keeps the review of its origin.
                reviewed = {
                    candidate,
                    *rebaser.carried_origins(batch, cast(str, candidate)),
                }
                accepted_review = False
                for item in active_dispatches(batch):
                    if (
                        item.get("role") != "code-review"
                        or item.get("state") != "reported"
                        or item.get("decision", {}).get("decision")
                        not in ACCEPTED_DECISIONS
                    ):
                        continue
                    review_dispatch = _load_dispatch(root, item["dispatch_id"])
                    if review_dispatch.get("candidate_commit") not in reviewed:
                        continue
                    if is_builtin_backend:
                        review_report = _pending_report(root, batch, item)
                        review_axes = review_report.get("review")
                        if (
                            not isinstance(review_axes, dict)
                            or not isinstance(review_axes.get("standards"), dict)
                            or not isinstance(review_axes.get("spec"), dict)
                        ):
                            continue
                    accepted_review = True
                    break
                if not accepted_review:
                    raise CoordinatorError(
                        "QA requires an accepted composite review for the candidate",
                        remedy="accept a composite review for this candidate before dispatching QA",
                    )
        required_role = batch.get("required_next_role")
        if required_role and role_name != required_role:
            raise CoordinatorError(
                f"the coordinator requires a new {required_role} dispatch before this role",
                remedy=f"dispatch a new {required_role} role before this one",
            )
        retry_source = infrastructure_retry.source(root, batch)
        policy_retry = bool(getattr(args, "_policy_infrastructure_retry", False))
        if policy_retry and retry_source is None:
            raise CoordinatorError(
                "no infrastructure policy decision authorizes this dispatch",
                remedy="use a manual dispatch approval",
            )
        # Only a policy retry binds its source decision into the transition and the brief.
        policy_source = retry_source if policy_retry else None
        # A superseding batch's first developer-retry rebases its start commit (issue #506).
        supersede_target = supersede.rebase_target(
            repo, root, batch, next_action, role_name, purpose, candidate
        )
        approval_mode = (
            None
            if propose
            else _dispatch_approval_mode(
                args, batch, config, role_name, purpose, risk, supersede_target
            )
        )
        context_package = None
        # A developer retry continues the candidate it retries: the unaccepted developer report's
        # own candidate, else the latest accepted (reviewed) one.  Pin its immutable startup
        # snapshot to that candidate too, so the worker keeps the ordered commit history instead
        # of rewinding HEAD and staging the whole diff.
        snapshot_commit = candidate or batch["base_commit"]
        if role_name == resolver_state.RESOLVER_ROLE:
            # The resolver starts where the conflicting candidate is, never at the target.
            snapshot_commit = (
                _current_developer_candidate(repo, root, batch)
                or batch["resolver"]["candidate_sha"]
            )
            latest = _newest_decided_dispatch(batch)
            if (
                latest is not None
                and latest.get("role") == resolver_state.RESOLVER_ROLE
            ):
                prior = next(
                    e
                    for e in active_dispatches(batch)
                    if e["dispatch_id"] == latest["dispatch_id"]
                )
                snapshot_commit = _pending_report(root, batch, prior)["commit_sha"]
        if role_name == rebaser.REBASER_ROLE:
            # The rebaser carries the latest accepted candidate, never an unaccepted one.
            snapshot_commit = _latest_developer_candidate(repo, root, batch)
        if role_compatibility.uses_context_package(role_name, role_source=role_source):
            flow_candidate = (
                (batch.get("flow_state") or {}).get("candidate_commit")
                if is_flow and isinstance(batch.get("flow_state"), dict)
                else None
            )
            snapshot_commit = (
                candidate
                or (
                    flow_candidate
                    if isinstance(flow_candidate, str)
                    and (
                        role["mode"] == "write"
                        or (role_source == "project" and role["mode"] == "read-only")
                    )
                    else None
                )
                or _current_developer_candidate(repo, root, batch)
                or batch.get("branch_start_commit")
                or batch["base_commit"]
            )
            if role_name == "diagnostician":
                snapshot_commit = (
                    _previous_diagnostician_commit(root, batch) or snapshot_commit
                )
            context_package = _persist_context_package(
                repo,
                root,
                ledger,
                batch,
                role="shared",
                snapshot=snapshot_commit,
                no_memory=getattr(args, "no_memory", False),
                inclusion_reason=(
                    f"automatic shared package for {role_name} at pinned snapshot {snapshot_commit}; "
                    "included before immutable brief creation"
                ),
            )
            context_package_freshness = _context_package_freshness(
                repo,
                root,
                batch,
                context_package_id=context_package["context_package_id"],
            )
            mismatch = (context_package_freshness or {}).get("memory_mismatch")
            if mismatch is not None:
                if mismatch["path"] is None:
                    found = "memory sources cannot be read"
                elif mismatch["actual_source_hash"] is None:
                    found = (
                        f"memory source {mismatch['path']} is unavailable or revoked, "
                        f"expected source_hash {mismatch['expected_source_hash']}"
                    )
                else:
                    found = (
                        f"memory source {mismatch['path']} has source_hash "
                        f"{mismatch['actual_source_hash']}, expected "
                        f"{mismatch['expected_source_hash']}"
                    )
                raise CoordinatorError(
                    f"newly registered Context Package is stale: frozen {found}",
                    remedy="run `harness memory rebuild .` from the main checkout and retry, "
                    "or dispatch with --no-memory",
                )
            if (
                context_package_freshness is None
                or context_package_freshness["status"] != ContextPackageFreshness.FRESH
            ):
                raise CoordinatorError(
                    "newly registered Context Package is stale; refresh before dispatch",
                    remedy="re-register the Context Package immediately before dispatching; it is validated fresh at dispatch time",
                )
            batch.setdefault("context_package_freshness_checks", []).append(
                context_package_freshness
            )
            # Admission compares the package estimate against the effective role budget
            # (`max(context_limit, explicit max_tokens)` bounded by window headroom). A reused
            # pre-estimate ledger record has no estimate to check (#1486).
            context_budget = _adaptive_continuation_policy(config)["context_limit"]
            package_max_tokens = core_config._context_package_policy(config)[
                "max_tokens"
            ]
            estimated_tokens = context_package.get("estimated_tokens")
            if isinstance(estimated_tokens, int) and estimated_tokens > context_budget:
                scope = batch.get("scope_preflight")
                expected_files = (
                    {
                        path
                        for path in scope.get("expected_files", [])
                        if isinstance(path, str)
                    }
                    if isinstance(scope, dict)
                    else set()
                )
                starting_paths = {
                    item.get("path")
                    for item in context_package.get("starting_files", [])
                    if isinstance(item, dict) and isinstance(item.get("path"), str)
                }
                expected_hint = (
                    "; narrow scope_preflight.expected_files if large seed documents inflated the package"
                    if package_max_tokens <= context_budget
                    and bool(expected_files & starting_paths)
                    else ""
                )
                raise CoordinatorError(
                    f"Context Package estimate {estimated_tokens} tokens exceeds "
                    f"the {role_name} context budget of {context_budget} tokens "
                    f"(effective adaptive_continuation_policy.context_limit={context_budget}, "
                    f"context_package_policy.max_tokens={package_max_tokens})"
                    f"{expected_hint}",
                    fmea=FmeaId.CONTEXT_PACKAGE_EXCEEDS_ROLE_BUDGET,
                )
            if role_name in {"architect", "developer", *REVIEW_ROLES}:
                required_tier = resolve_min_repo_map_tier(config, role_name)
                if required_tier is not None:
                    actual_tier = _context_package_tier(context_package)
                    if REPO_MAP_TIER_ORDER.index(
                        actual_tier
                    ) < REPO_MAP_TIER_ORDER.index(required_tier):
                        raise CoordinatorError(
                            f"Repo Map tier {actual_tier!r} for role {role_name!r} is below "
                            f"the configured minimum {required_tier!r}",
                            remedy=(
                                "repair or reinstall the offline tree-sitter parser bundle so "
                                "the Repo Map reaches the required tier, or lower "
                                "repo_map_policy.min_tier/min_tier_by_role for this role"
                            ),
                        )
        dispatch_id = f"dispatch-{uuid.uuid4()}"
        dispatch_commands = _dispatch_verification_commands(
            batch,
            role_name,
            purpose,
            next_action=next_action,
            context_package=context_package,
        )
        carried = delta_review.with_closure_items(
            carried_items.brief_section(root, batch, role_name, purpose),
            root,
            delta_scope,
        )
        access_plan = runtime_access.resolve_plan(
            repo,
            Path(batch["worktree"]),
            config,
            role_name,
            role["mode"],
            operation=runtime_access.dispatch_operation(role_name, purpose),
        )
        # A docker plan pins the image digests observed now, beside the plan and outside its
        # digest; propose and create each observe, so an image changed in between is refused.
        # The plan's environment fingerprint carries them (ADR 0023, section 2).
        runtime_images = runtime_access.pin_images(
            access_plan, transport, role_name, purpose
        )
        qa_execution = _qa_execution_section(
            repo, root, config, {"role": role_name, "runtime_access": access_plan}
        )
        plan = _verification_plan(
            repo,
            batch,
            role_name,
            purpose,
            next_action,
            candidate,
            snapshot_commit,
            runtime_images,
        )
        if plan is not None and role_name in {"code-review", "qa"}:
            verification_plan.require_covered(
                plan, acceptance_commands.commands(batch) if role_name == "qa" else ()
            )
        # A ticket-diff plan derives the commands the role reports from its own stages.
        derived_commands = mutation_plan_commands(plan) or ticket_diff_plan_commands(plan)
        if derived_commands is not None:
            dispatch_commands = derived_commands
        project_snapshot = (
            pinned_flow_project
            if pinned_flow_project is not None
            else getattr(config, "project_snapshot", None)
        )
        if not isinstance(project_snapshot, dict):
            project_snapshot = core_config._project(repo)
        try:
            project_hook_policy = hook_policy.normalize_policy(
                project_snapshot.get("hook_policy")
            )
        except PolicyError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        # Strict fails closed before the record is written (ADR 0024, section 2a).
        boundary_role = hook_policy.STRICT_BOUNDARY_ROLES.get(role_name)
        if boundary_role is not None and purpose == "work" and candidate:
            hook_policy.check_strict_boundary(
                repo,
                project_hook_policy,
                role=boundary_role,
                boundary=f"dispatch propose and create for {role_name}",
                batch=batch,
                candidate=candidate,
                plan=plan,
            )
        transition = _proposed_transition(
            batch,
            next_action,
            role_name,
            purpose,
            candidate,
            risk,
            dispatch_commands,
            context_package,
            carried,
            delta_scope,
            supersede_target,
            plan,
        )
        transition[operational_guards.ACCESS_TRANSITION_FIELD] = access_plan[
            "plan_digest"
        ]
        if "writer_role" in batch:
            transition["writer_role"] = writer_role
            transition["allowed_paths"] = effective_allowed_paths(batch)
        if runtime_images is not None:
            transition = operational_guards.bind_transition(
                transition, {"runtime_images": runtime_images}
            )
        mutation_fields = (
            mutation_phase.frozen_fields(batch) if role_name == MUTATION_QA_ROLE else {}
        )
        transition = operational_guards.bind_transition(transition, mutation_fields)
        if batch.get("recovery_events"):
            transition["recovery_event_sha256"] = batch["recovery_events"][-1][
                "record_sha256"
            ]
        from harness.orchestration import pinned_configuration

        orchestration_policy = _orchestration_policy(config)
        if qa_execution is not None:
            from harness.orchestration.qa_execution import with_executable_checks

            orchestration_policy["infrastructure_retry"] = with_executable_checks(
                orchestration_policy["infrastructure_retry"], dispatch_commands
            )
        # The hook policy and the tool list are pinned with the approval (issue #794): a later
        # edit of hook_policy or of the role tool policy does not change an approved dispatch.
        try:
            allowed_tools = resolve_allowed_tools(
                config,
                role_name,
                role["mode"],
                role_manifest=role,
                test_author=(
                    resolved_runtime == "claude"
                    and transport == "external"
                    and bool(project_snapshot.get("test_paths"))
                    and bool(project_snapshot.get("test_runner"))
                ),
            )
        except ContractError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        hook_policy_sha256 = hook_policy.hook_policy_sha256(project_hook_policy)
        transition = operational_guards.bind_transition(
            transition,
            {"hook_policy_sha256": hook_policy_sha256, "allowed_tools": allowed_tools},
        )
        # For a flow batch, resources come strictly from the pinned flow_contract snapshot,
        # never from live .harness/skill-profiles.json (#1168).
        pinned_profile: JsonObject | None = None
        flow_stage: JsonObject | None = None
        if is_flow:
            flow_stage = flow_execution.build_flow_stage(batch)
            transition = operational_guards.bind_transition(
                transition, {"flow_stage": flow_stage}
            )
        else:
            from harness import skill_profiles

            try:
                pinned_profile = skill_profiles.brief_snapshot(repo, role_name)
            except skill_profiles.SkillProfileError as exc:
                raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
            if pinned_profile is not None:
                transition = operational_guards.bind_transition(transition, pinned_profile)
        compat = role_compatibility.evaluate(
            role_name=role_name,
            role_manifest=role,
            role_source=role_source,
            runtime=resolved_runtime,
            transport=transport,
            allowed_tools=allowed_tools,
            write_paths=write_paths,
            access_mode=str(access_plan.get("mode", "inherit")),
            profile_resources=role_compatibility.profile_resource_pairs(batch, flow_stage),
        )
        if compat.hard_errors:
            raise CoordinatorError(
                "; ".join(compat.hard_errors),
                remedy="fix the role manifest, stage profile resources, or runtime selection before creating the dispatch",
            )
        unenforced = list(compat.unenforced_restrictions)
        if unenforced:
            transition = operational_guards.bind_transition(
                transition, {"unenforced_restrictions": unenforced}
            )
        pinned_config = pinned_configuration.snapshot(config, project_snapshot, role)
        orchestration_policy["configuration"] = pinned_config
        transition[pinned_configuration.TRANSITION_FIELD] = pinned_config[
            "canonical_sha256"
        ]
        transition[infrastructure_retry.TRANSITION_FIELD] = (
            operational_guards.policy_digest(
                orchestration_policy["infrastructure_retry"]
            )
        )
        if policy_source is not None:
            if _load_dispatch_status(root, policy_source["dispatch_id"]).get(
                "cancellation"
            ):
                readiness = infrastructure_retry.authorize_unsent(
                    repo, root, batch, policy_source
                )
                transition[infrastructure_retry.ATTEMPT_TRANSITION_FIELD] = readiness[
                    "attempt"
                ]["sha256"]
                transition["previous_dispatch_id"] = policy_source["dispatch_id"]
                transition["previous_role"] = policy_source["role"]
                transition["reason_category"] = "verification-infrastructure"
            else:
                prior_entry = next(
                    entry
                    for entry in batch["dispatches"]
                    if entry["dispatch_id"] == policy_source["dispatch_id"]
                )
                # The decision rests on the immutable report: verify it against its digest.
                prior_report = _pending_report(root, batch, prior_entry)
                infrastructure_retry.authorize(
                    repo, root, batch, policy_source, prior_report
                )
        digest = operational_guards.transition_digest(transition)
        idempotency_key = operational_guards.transition_key(transition)
        if idempotency_key is not None:
            _reject_active_duplicate(root, batch, idempotency_key)
        if propose:
            _safe_id(batch["batch_id"], "batch")
            _replace_record(ledger, BatchRecord.from_dict(batch))
            proposal = {
                "batch_id": batch["batch_id"],
                "state": "proposed",
                "transition": transition,
                "transition_digest": digest,
                "retry_idempotency_key": idempotency_key,
                "needs_attention": bool(batch.get("needs_attention", False)),
                "context_package_freshness": context_package_freshness,
                "runtime_access": access_plan,
                "orchestration_policy": orchestration_policy,
            }
            if context_package is not None:
                warning = _context_package_quality_warning(context_package)
                if warning is not None:
                    proposal["context_package_quality_warning"] = warning
            if delta_scope is not None:
                proposal["delta_review_scope"] = delta_scope
            if plan is not None:
                proposal["verification_plan"] = plan
            proposal.update(mutation_fields)
            if runtime_images is not None:
                proposal["runtime_images"] = runtime_images
            if qa_execution is not None:
                proposal["qa_execution"] = qa_execution
            if pinned_profile is not None:
                proposal["skill_profile"] = pinned_profile["skill_profile"]
            if flow_stage is not None:
                proposal["flow_stage"] = flow_stage
            if unenforced:
                proposal["unenforced_restrictions"] = unenforced
            return proposal
        if approval_mode is None:
            # Only a proposal skips the approval mode, and a proposal returned above.
            raise CoordinatorError(
                "a dispatch reached brief creation without an approval mode",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
        approval = _bind_dispatch_approval(args, approval_mode, digest)
        stale_after = cast(
            int, orchestration_policy["attention"]["stale_dispatch_seconds"]
        )
        # A heartbeat must leave enough margin for an occasional slow tool call.  The cadence is
        # frozen into the brief so a later project-config edit cannot silently change an active
        # worker's liveness contract.
        heartbeat_every = max(
            1,
            min(
                orchestration_policy["attention"]["heartbeat_interval_seconds"],
                stale_after // 3,
            ),
        )
        context_summary = (
            _dispatch_context_summary(
                context_package,
                role=role_name,
                review_focus=(
                    is_review_work and delta_review_of is None and delta_scope is None
                ),
                review_scope=review_scope,
                carried=carried,
            )
            if context_package is not None
            else None
        )
        brief: JsonObject = {
            "dispatch_id": dispatch_id,
            "batch_id": batch["batch_id"],
            "ticket": batch["ticket"],
            "role": role_name,
            "access": role["mode"],
            "zone": batch.get("zone"),
            "write_paths": write_paths,
            # The batch scope every role sees, so a read-only architect plans inside it (#1015).
            "allowed_paths": effective_allowed_paths(batch),
            "branch": batch["branch"],
            "worktree": batch["worktree"],
            "definition_of_done": batch["definition_of_done"],
            "prohibited_changes": batch["prohibited_changes"],
            "verification_commands": dispatch_commands,
            "required_gates": batch["required_gates"],
            "dependencies": batch["dependencies"],
            "resolved_runtime": resolved_runtime,
            "resolved_provider_profile": profile_id,
            "resolved_model": model,
            "resolved_effort": effort,
            "resolved_transport": transport,
            "allowed_tools": allowed_tools,
            "hook_policy_sha256": hook_policy_sha256,
            "context_budget": _adaptive_continuation_policy(config)["context_limit"],
            "coordinator_approval": approval,
            "candidate_commit": candidate,
            "review_base": review_base if review_base is not None else (risk["base_commit"] if risk else None),
            "review_scope": review_scope,
            "risk_assessment_id": risk["risk_assessment_id"] if risk else None,
            "purpose": purpose,
            "delta_review_of": delta_review_of,
            "delta_review_axis": delta_review_axis,
            # Delta or full review after a fix-forward, and why (issue #625); null otherwise.
            "delta_review_scope": delta_scope,
            "context_package_id": context_package["context_package_id"]
            if context_package
            else None,
            "context_package_sha256": (
                hashlib.sha256(_canonical(context_package).encode("utf-8")).hexdigest()
                if context_package
                else None
            ),
            "context_package_summary": context_summary,
            "worker_attestation_required": _worker_attestation_required(config),
            "communication_policy": batch.get(
                "communication_policy", _communication_policy(config)
            ),
            "snapshot_commit": snapshot_commit,
            # Absolute, so a role never resolves a relative reporting path against a guessed
            # current directory and never invents a home-directory folder of its own.
            "report_staging_path": str(_agent_inbox(repo) / f"{dispatch_id}.json"),
            "transition": transition,
            "transition_digest": digest,
            "retry_idempotency_key": idempotency_key,
            "retry_reason": _architect_retry_reason(batch, role_name),
            "orchestration_policy": orchestration_policy,
            "liveness": {
                "heartbeat_every_seconds": heartbeat_every,
                "startup_timeout_seconds": _execution_policy(config)[
                    "worker_startup_timeout_seconds"
                ],
                "stale_after_seconds": stale_after,
            },
            "commit_plan": commit_plan,
            "commit_plan_divergence": _accepted_divergence(repo, root, batch)
            if is_review_work
            else None,
            "carried_items": carried,
            "accepted_design": _accepted_design(root, batch)
            if role_name in BATCH_WRITER_ROLES and purpose == "work"
            else None,
            # The human-approved target a rebase-fix-forward developer-retry rebases onto.
            "rebase_target_commit": transition.get("rebase_target_sha"),
            "runtime_access": access_plan,
        }
        if runtime_images is not None:
            brief["runtime_images"] = runtime_images
        if qa_execution is not None:
            brief["qa_execution"] = qa_execution
        if plan is not None:
            brief["verification_plan"] = plan
        if acceptance_commands.FIELD in batch:
            brief[acceptance_commands.FIELD] = batch[acceptance_commands.FIELD]
        brief.update(mutation_fields)
        if pinned_profile is not None:
            # Absent rather than null for a role without a profile.
            brief.update(pinned_profile)
        if flow_stage is not None:
            brief["flow_stage"] = flow_stage
        if unenforced:
            brief["unenforced_restrictions"] = unenforced
        if role_name == rebaser.REBASER_ROLE:
            target = brief.get("rebase_target_commit")
            if not isinstance(target, str):
                raise CoordinatorError(
                    "a rebaser dispatch needs the rebase target of a rebase decision",
                    remedy="decide the report whose route_preview names the rebase route, then "
                    "create the rebaser dispatch",
                )
            brief["rebaser"] = rebaser.brief_section(repo, snapshot_commit, target)
        if role_name == resolver_state.RESOLVER_ROLE:
            brief["resolver"] = resolver_route.brief_section(
                root, config, batch, dispatch_commands, brief["report_staging_path"]
            )
        if progress is not None:
            brief["preserved_progress"] = progress
        execution = _execution_section(repo, root, config, brief)
        if execution is not None:
            brief["execution"] = execution
        if policy_source is not None:
            infrastructure_retry.require_same_contract(policy_source, brief)
        if batch.get("environmental_restart"):
            from harness.orchestration.workflow.recovery import require_restart_contract

            require_restart_contract(root, batch, brief)
        _reject_sensitive(brief, "dispatch brief")
        # The immutable dispatch file is itself the approved brief.  Keeping the brief at the
        # top level lets any runtime-neutral adapter consume exactly the reviewed contract.
        dispatch = dict(brief)
        dispatch["state"] = "approved"
        dispatch["created_at"] = utils._now()
        _safe_id(dispatch_id, "dispatch")
        batch["dispatches"].append(
            {
                "dispatch_id": dispatch_id,
                "role": role_name,
                "state": "approved",
                "brief_sha256": hashlib.sha256(
                    _canonical(dispatch).encode("utf-8")
                ).hexdigest(),
            }
        )
        # Never issue a brief that ``dispatch send`` would reject: run the send-time validation on
        # the assembled brief before anything is written, so a refusal leaves no brief behind.
        _validate_dispatch(repo, config, root, batch, dispatch)
        _write_record(ledger, DispatchRecord.from_dict(dispatch))
        _write_record(
            ledger,
            DispatchStatusRecord.from_dict(
                {
                    "dispatch_id": dispatch_id,
                    "state": "approved",
                    "updated_at": utils._now(),
                }
            ),
        )
        if approval_mode == approvals.AUTO_APPROVER:
            _record_auto_dispatch(
                batch,
                dispatch_id,
                approval,
                _milestones(
                    batch,
                    approvals.AUTO_POLICY,
                    role_name,
                    purpose,
                    risk,
                    supersede_target,
                ),
            )
        if required_role and role_name == required_role:
            batch.pop("required_next_role", None)
        if rewind_writer:
            batch.setdefault("coordinator_decisions", []).append(
                {
                    "decision": "rewind-developer",
                    "dispatch_id": dispatch_id,
                    **approval,
                    "note": "new code attempt after human rewind",
                    "next_role": writer_role,
                }
            )
            batch.pop("rewind_writer_pending", None)
        batch.pop("environmental_restart", None)
        batch["state"] = "active"
        _safe_id(batch["batch_id"], "batch")
        _replace_record(ledger, BatchRecord.from_dict(batch))
    _prepare_agent_inbox(repo)
    return {
        "dispatch_id": dispatch_id,
        "batch_id": batch["batch_id"],
        "state": "approved",
        "brief": brief,
        "report_staging_path": brief["report_staging_path"],
        "context_package_freshness": context_package_freshness,
    }
