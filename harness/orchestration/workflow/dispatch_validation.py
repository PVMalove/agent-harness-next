"""Decomposed dispatch-brief validator split from ``history._validate_dispatch``."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Protocol, cast

from harness.errors import INTERNAL_INVARIANT_REMEDY
from harness.orchestration import (
    acceptance_commands,
    mutation_phase,
    runtime_access,
    verification_plan,
)
from harness.orchestration.contract import (
    ContractError,
    accepted_verification_commands,
    valid_tool_list,
    validate_brief_policy,
)
from harness.orchestration.core import role_compatibility
from harness.orchestration.core.config import (
    _project,
    _reject_sensitive,
    _resolve_assignment,
    _role_with_source,
    _roles_dir,
)
from harness.orchestration.core.constants import (
    BATCH_WRITER_ROLES,
    DEFAULT_COMMUNICATION_POLICY,
    DISPATCH_PURPOSES,
    PR_PREPARATION_ROLE,
    REVIEW_ROLES,
    RUNNER_OWNED_ROLES,
    batch_writer_role,
)
from harness.orchestration.core.git_utils import _candidate_commit, _git_is_ancestor
from harness.orchestration.core.scope import historical_scopes
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _non_empty,
)
from harness.orchestration.core.workspace import (
    _validate_branch,
    _validate_harness_runtime_snapshot,
)
from harness.orchestration.ledger.ledger_ops import _load_context_package


class _HistoryHelpers(Protocol):
    def _dispatch_fields_accepted(self, keys: frozenset[str]) -> bool: ...
    def _validate_carried_section(self, dispatch: JsonObject) -> None: ...
    def _validate_delta_review_scope(self, dispatch: JsonObject) -> None: ...
    def _validate_resolver_section(self, dispatch: JsonObject) -> None: ...
    def _validate_context_package(
        self, root: Path, batch: JsonObject, package: JsonObject
    ) -> None: ...
    def _review_context_summary(
        self,
        package: JsonObject,
        review_scope: object,
        carried_items: object,
    ) -> JsonObject: ...
    def _context_package_summary(self, package: JsonObject) -> JsonObject: ...
    def _dispatch_context_summary(
        self,
        package: JsonObject,
        *,
        role: str,
        review_focus: bool = False,
        review_scope: list[str] | None = None,
        carried: JsonObject | None = None,
    ) -> JsonObject: ...
    def _validate_transition_binding(
        self, dispatch: JsonObject, batch: JsonObject
    ) -> None: ...
    def _validate_skill_profile(self, dispatch: JsonObject) -> None: ...
    def _accepted_qa_for_candidate(
        self, root: Path, batch: JsonObject, candidate: str
    ) -> object: ...
    def require_mutation_qa(
        self, root: Path, batch: JsonObject, candidate: str
    ) -> None: ...
    def _latest_registered_verification_candidate(
        self, repo: Path, batch: JsonObject
    ) -> str | None: ...
    def _risk_for_candidate(
        self, root: Path, batch: JsonObject, candidate: str
    ) -> JsonObject | None: ...
    def _initial_developer_work(self, dispatch: JsonObject) -> bool: ...
    def _initial_architect_work(self, dispatch: JsonObject) -> bool: ...


def _validate_runtime_and_snapshot(
    repo: Path, config: JsonObject, batch: JsonObject, dispatch: JsonObject
) -> tuple[JsonObject, JsonObject | None]:
    """Stage 1: resolve pinned configuration, runtime snapshot, preserved progress, and access binding."""
    pinned: JsonObject | None = None
    policy = dispatch.get("orchestration_policy")
    if isinstance(policy, dict) and "configuration" in policy:
        from harness.orchestration.pinned_configuration import read_snapshot

        pinned = read_snapshot(dispatch)
        config = pinned["config"]
    _validate_harness_runtime_snapshot(repo, batch)
    from harness.orchestration.workflow import preserved_progress

    preserved_progress.validate_dispatch(batch, dispatch)
    _reject_sensitive(dispatch, "dispatch record")
    try:
        runtime_access.validate_binding(dispatch)
    except runtime_access.AccessError as exc:
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    return config, pinned


def _validate_shape_and_sections(
    history_mod: _HistoryHelpers, batch: JsonObject, dispatch: JsonObject
) -> None:
    """Stage 2: validate dispatch schema shape and optional typed subsections."""
    if not history_mod._dispatch_fields_accepted(frozenset(dispatch)):
        raise CoordinatorError(
            "dispatch record schema mismatch",
            remedy="the dispatch record schema is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    reason = dispatch.get("retry_reason")
    if reason is not None and (
        dispatch.get("role") != "architect"
        or not isinstance(reason, dict)
        or set(reason)
        != {
            "previous_dispatch_id",
            "note",
            "source",
            "reason_category",
            "decision_sha256",
        }
        or not _non_empty(reason.get("note"))
        or reason["note"].strip().lower() == "none"
        or reason.get("source") not in {"decision.note", "decision.routing.rationale"}
        or not isinstance(reason.get("previous_dispatch_id"), str)
        or not isinstance(reason.get("decision_sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", reason["decision_sha256"]) is None
    ):
        raise CoordinatorError(
            "dispatch retry_reason must contain a non-empty architect retry reason and its source",
            remedy="create a new proposal from the recorded retry decision",
        )
    divergence = dispatch.get("commit_plan_divergence")
    if divergence is not None and (
        dispatch.get("role") != "code-review" or not isinstance(divergence, dict)
    ):
        raise CoordinatorError(
            "dispatch commit_plan_divergence must be null or, on a code-review brief, an object",
            remedy="the dispatch record's commit_plan_divergence is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if "carried_items" in dispatch:
        history_mod._validate_carried_section(dispatch)
    history_mod._validate_delta_review_scope(dispatch)
    history_mod._validate_resolver_section(dispatch)
    if "verification_plan" in dispatch and (
        problems := verification_plan.plan_problems(dispatch["verification_plan"])
    ):
        raise CoordinatorError(
            "dispatch verification_plan is malformed: " + "; ".join(problems),
            remedy="the dispatch record's verification_plan is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if (
        acceptance_commands.FIELD in dispatch
        and dispatch[acceptance_commands.FIELD] != batch.get(acceptance_commands.FIELD)
    ):
        raise CoordinatorError(
            "dispatch acceptance_commands do not match its batch",
            remedy="the dispatch record's acceptance_commands diverged from its batch -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    mutation_problem = mutation_phase.brief_problem(dispatch, batch)
    if mutation_problem is not None:
        raise CoordinatorError(
            f"dispatch mutation policy is malformed: {mutation_problem}",
            remedy="the dispatch record's mutation policy is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    pinned_hook_policy = dispatch.get("hook_policy_sha256")
    if "hook_policy_sha256" in dispatch and (
        not isinstance(pinned_hook_policy, str)
        or re.fullmatch(r"[0-9a-f]{64}", pinned_hook_policy) is None
    ):
        raise CoordinatorError(
            "dispatch hook_policy_sha256 must be a sha256 hex digest",
            remedy="the dispatch record's hook_policy_sha256 is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    target = dispatch.get("rebase_target_commit")
    if target is not None and (
        not isinstance(target, str)
        or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", target) is None
        or not isinstance(dispatch.get("transition"), dict)
        or (
            dispatch.get("role"),
            dispatch.get("purpose"),
            dispatch["transition"].get("next_action"),
        )
        not in {
            (batch_writer_role(batch), "work", "developer-retry"),
            ("rebaser", "work", "rebase"),
        }
    ):
        raise CoordinatorError(
            "dispatch rebase_target_commit must be null or, on a developer-retry or rebaser "
            "work brief, a full commit SHA",
            remedy="the dispatch record's rebase_target_commit is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )


def _validate_identity_and_context_package(
    history_mod: _HistoryHelpers, root: Path, batch: JsonObject, dispatch: JsonObject
) -> None:
    """Stage 3: validate dispatch state, purpose, writer role, Context Package hash/summary, and brief binding."""
    if dispatch.get("state") != "approved":
        raise CoordinatorError(
            "dispatch record is not an approved immutable brief",
            remedy="the dispatch record has no approved coordinator_approval -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if dispatch.get("batch_id") != batch.get("batch_id"):
        raise CoordinatorError(
            "dispatch record does not belong to its batch",
            remedy="the dispatch record does not belong to its batch -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    expected_communication_policy = batch.get(
        "communication_policy", DEFAULT_COMMUNICATION_POLICY
    )
    if (
        dispatch.get("communication_policy", expected_communication_policy)
        != expected_communication_policy
    ):
        raise CoordinatorError(
            "dispatch communication policy does not match its batch",
            remedy="the dispatch record's communication policy diverged from its batch -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if dispatch.get("purpose") not in DISPATCH_PURPOSES:
        raise CoordinatorError(
            "dispatch record has an invalid purpose",
            remedy="the dispatch record has an invalid purpose -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    flow_stage = dispatch.get("flow_stage")
    flow_contract = batch.get("flow_contract")
    flow_stage_writer_ok = (
        isinstance(flow_contract, dict)
        and not (
            flow_contract.get("flow_source") == "builtin"
            and flow_contract.get("flow_name") == "builtin-backend"
        )
        and isinstance(flow_stage, dict)
        and flow_stage.get("role") == dispatch.get("role")
    )
    if (
        dispatch.get("purpose") == "work"
        and dispatch.get("role") in BATCH_WRITER_ROLES
        and dispatch["role"] != batch_writer_role(batch)
        and not flow_stage_writer_ok
    ):
        raise CoordinatorError(
            "dispatch writer role does not match its immutable batch plan",
            remedy=INTERNAL_INVARIANT_REMEDY,
        )
    package_id = dispatch.get("context_package_id")
    package_sha = dispatch.get("context_package_sha256")
    role_source: str | None = None
    contract = batch.get("flow_contract")
    if isinstance(contract, dict) and isinstance(contract.get("roles"), dict):
        entry_meta = contract["roles"].get(dispatch["role"])
        if isinstance(entry_meta, dict) and entry_meta.get("source") in ("builtin", "project"):
            role_source = str(entry_meta["source"])
    if role_source is None and "unenforced_restrictions" in dispatch:
        role_source = "project"
    if role_compatibility.uses_context_package(dispatch["role"], role_source=role_source):
        if not isinstance(package_id, str) or not isinstance(package_sha, str):
            raise CoordinatorError(
                "architect, developer, verification and code-review briefs require a Context Package reference",
                remedy="reference a registered Context Package in the dispatch brief for this role",
            )
        package = _load_context_package(root, package_id)
        history_mod._validate_context_package(root, batch, package)
        if package.get("role") not in {"shared", dispatch["role"]}:
            raise CoordinatorError(
                "dispatch Context Package is neither shared nor assigned to this role",
                remedy="share the Context Package with this role, or register one assigned to it",
            )
        if (
            hashlib.sha256(_canonical(package).encode("utf-8")).hexdigest()
            != package_sha
        ):
            raise CoordinatorError(
                "dispatch Context Package hash does not match its immutable package",
                remedy="the dispatch's Context Package hash does not match its immutable package -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
        summary = dispatch.get("context_package_summary")
        if summary is not None:
            expected_summary = history_mod._dispatch_context_summary(
                package,
                role=dispatch["role"],
                review_focus=(
                    dispatch["role"] in REVIEW_ROLES
                    and isinstance(summary, dict)
                    and summary.get("review_focus") is True
                ),
                review_scope=dispatch["review_scope"],
                carried=dispatch.get("carried_items") or {},
            )
            if summary != expected_summary:
                raise CoordinatorError(
                    "dispatch Context Package summary does not match its immutable package",
                    remedy="the dispatch's Context Package summary does not match its immutable package -- "
                    + INTERNAL_INVARIANT_REMEDY,
                )
    elif (
        package_id is not None
        or package_sha is not None
        or dispatch.get("context_package_summary") is not None
    ):
        raise CoordinatorError(
            "only architect, developer, verification and code-review briefs may reference a Context Package",
            remedy="only reference a Context Package from an architect, developer, verification or code-review brief",
        )
    entry = next(
        (
            item
            for item in batch.get("dispatches", [])
            if item.get("dispatch_id") == dispatch.get("dispatch_id")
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
    if "unenforced_restrictions" in dispatch:
        restriction_problems = role_compatibility.validate_unenforced_restrictions(
            dispatch["unenforced_restrictions"]
        )
        if restriction_problems:
            raise CoordinatorError(
                "; ".join(restriction_problems),
                remedy=INTERNAL_INVARIANT_REMEDY,
            )
    if "transition" in dispatch:
        history_mod._validate_transition_binding(dispatch, batch)
    history_mod._validate_skill_profile(dispatch)
    from harness.orchestration.workflow import flow_execution

    flow_execution.validate_flow_stage(batch, dispatch)
    if "transition" in dispatch:
        if "writer_role" in batch and (
            dispatch["transition"].get("writer_role") != batch["writer_role"]
            or dispatch["transition"].get("allowed_paths")
            not in historical_scopes(batch)
        ):
            raise CoordinatorError(
                "dispatch approval does not match its planned writer and scope",
                remedy=INTERNAL_INVARIANT_REMEDY,
            )


def _validate_batch_parity_and_assignment(
    repo: Path,
    config: JsonObject,
    pinned: JsonObject | None,
    batch: JsonObject,
    dispatch: JsonObject,
) -> None:
    """Stage 4: validate parity with batch fields, verification commands, role assignment, scope, and tools."""
    for field in (
        "ticket",
        "branch",
        "worktree",
        "zone",
        "definition_of_done",
        "prohibited_changes",
        "required_gates",
        "dependencies",
    ):
        if dispatch[field] != batch[field]:
            raise CoordinatorError(
                f"dispatch record {field} does not match its batch",
                remedy=f"the dispatch record's {field} does not match its batch -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
    accepted_commands = accepted_verification_commands(
        batch, dispatch["role"], dispatch["purpose"], brief=dispatch
    )
    if dispatch["verification_commands"] not in accepted_commands:
        raise CoordinatorError(
            "dispatch record verification_commands do not match its batch and role",
            remedy="the dispatch record's verification_commands diverged from its batch/role -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    from harness.orchestration.workflow import flow_execution

    pinned_manifest = (
        pinned["role"]
        if pinned is not None
        else (
            flow_execution.pinned_role_manifest(batch, dispatch["role"])
            if flow_execution.has_flow(batch)
            else None
        )
    )
    if pinned_manifest is None and not (
        _roles_dir(repo) / f"{dispatch['role']}.md"
    ).is_file():
        try:
            pinned_manifest, _ = _role_with_source(repo, dispatch["role"])
        except CoordinatorError:
            pinned_manifest = None
    if config.get("assignment_plans"):
        try:
            _, assignment = validate_brief_policy(
                dispatch,
                pinned["project"] if pinned is not None else _project(repo),
                config,
                _roles_dir(repo),
                role_manifest=pinned_manifest,
                allowed_paths=cast(list[str] | None, batch.get("allowed_paths")),
            )
        except ContractError as exc:
            raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
        ceiling = assignment["write_ceiling"]
    else:
        _validate_branch(repo, dispatch["branch"])
        role, ceiling, profile_id, model, effort, transport, resolved_runtime = (
            _resolve_assignment(
                repo,
                config,
                dispatch["role"],
                dispatch["resolved_runtime"],
                session_model=dispatch["resolved_model"],
                session_effort=dispatch["resolved_effort"],
                replay=True,
                role_manifest=pinned_manifest,
            )
        )
        if (
            dispatch["access"] != role["mode"]
            or dispatch["resolved_provider_profile"] != profile_id
            or dispatch["resolved_model"] != model
            or dispatch["resolved_effort"] != effort
            or dispatch["resolved_transport"] != transport
            or dispatch["resolved_runtime"] != resolved_runtime
        ):
            raise CoordinatorError(
                "dispatch record does not match the role assignment",
                remedy="the dispatch record does not match the role assignment -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
    recorded_scope = (
        dispatch["allowed_paths"]
        if "allowed_paths" in dispatch and dispatch["allowed_paths"] is not None
        else batch.get("allowed_paths", ceiling)
    )
    expected_paths = recorded_scope if dispatch["access"] == "write" else []
    if dispatch["role"] == "diagnostician":
        # The diagnostician writes only in the project's test paths (ADR 0052, section 2).
        project = pinned["project"] if pinned is not None else _project(repo)
        expected_paths = list(project.get("test_paths") or [])
    design = dispatch.get("accepted_design")
    core_design = {"dispatch_id", "report_sha256", "output"}
    if design is not None and (
        not isinstance(design, dict)
        or not core_design <= set(design) <= core_design | {"red_test", "root_cause"}
        or not all(isinstance(design[key], str) and design[key] for key in core_design)
        or not all(isinstance(design[key], dict) for key in set(design) - core_design)
    ):
        raise CoordinatorError(
            "dispatch record accepted_design is malformed",
            remedy="the dispatch record accepted_design is malformed -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if "allowed_paths" in dispatch and dispatch[
        "allowed_paths"
    ] not in historical_scopes(batch):
        raise CoordinatorError(
            "dispatch record allowed paths do not match the batch scope",
            remedy="the dispatch record allowed_paths do not match the batch scope -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if dispatch["write_paths"] != expected_paths:
        raise CoordinatorError(
            "dispatch record write paths do not match the batch scope",
            remedy="the dispatch record write paths do not match the batch scope -- "
            + INTERNAL_INVARIANT_REMEDY,
        )
    if "allowed_tools" in dispatch:
        if not valid_tool_list(dispatch["allowed_tools"]):
            raise CoordinatorError(
                "dispatch record allowed_tools must be a non-empty list of unique tool names",
                remedy="the dispatch record allowed_tools is malformed -- "
                + INTERNAL_INVARIANT_REMEDY,
            )
        budget = dispatch["context_budget"]
        if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
            raise CoordinatorError(
                "dispatch record context_budget must be a positive integer",
                remedy="the dispatch record context_budget is malformed -- "
                + INTERNAL_INVARIANT_REMEDY,
            )


def _validate_candidate_and_risk_binding(
    history_mod: _HistoryHelpers,
    repo: Path,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
) -> None:
    """Stage 5: validate pinned candidate commit, publish QA gate, risk assessment, and review scope."""
    candidate = dispatch.get("candidate_commit")
    if dispatch["role"] in {
        "verification",
        *REVIEW_ROLES,
        PR_PREPARATION_ROLE,
        *RUNNER_OWNED_ROLES,
    } and not isinstance(candidate, str):
        raise CoordinatorError(
            "review and QA dispatches must pin a candidate commit",
            remedy="pass --candidate-commit for a review or QA dispatch",
        )
    if dispatch["purpose"] == "publish":
        if dispatch["role"] != batch_writer_role(batch) or not isinstance(
            candidate, str
        ):
            raise CoordinatorError(
                "publish dispatches must be pinned developer briefs",
                remedy="only a pinned developer brief may be published",
            )
        history_mod._accepted_qa_for_candidate(root, batch, candidate)
        history_mod.require_mutation_qa(root, batch, candidate)
    if dispatch["role"] == "verification":
        if candidate != history_mod._latest_registered_verification_candidate(
            repo, batch
        ):
            raise CoordinatorError(
                "verification dispatch must pin the latest registered candidate",
                remedy="pin the candidate_commit recorded by the infrastructure retry decision",
            )
    elif candidate is not None:
        resolved = _candidate_commit(repo, candidate)
        if resolved != candidate:
            raise CoordinatorError(
                "dispatch candidate_commit must be the full resolved commit SHA",
                remedy="set the dispatch's candidate_commit to its full resolved commit SHA",
            )
        risk = history_mod._risk_for_candidate(root, batch, candidate)
        from harness.orchestration.workflow import flow_execution

        is_flow = flow_execution.has_flow(batch)
        is_builtin_backend = flow_execution.is_builtin_backend_flow(batch)
        if (
            risk is None
            and is_flow
            and not is_builtin_backend
            and dispatch.get("risk_assessment_id") is None
        ):
            return
        if (
            risk is None
            and (
                history_mod._initial_developer_work(dispatch)
                or history_mod._initial_architect_work(dispatch)
            )
            and dispatch.get("risk_assessment_id") is None
            and dispatch.get("review_base") is None
            and not dispatch.get("review_scope")
        ):
            if not _git_is_ancestor(repo, batch["base_commit"], candidate):
                raise CoordinatorError(
                    "initial developer snapshot must contain the batch base commit",
                    remedy="pin existing issue-branch progress that descends from the batch base",
                )
            return
        if (
            risk is None
            or dispatch.get("risk_assessment_id") != risk["risk_assessment_id"]
        ):
            raise CoordinatorError(
                "dispatch candidate is not linked to its immutable risk assessment",
                remedy=(
                    f"if candidate {candidate} has no risk assessment, register one with 'risk "
                    f"assess --batch {batch['batch_id']} --candidate-commit {candidate} "
                    "--changed-file <path>...' while the batch awaits approval; then propose and "
                    "create a new dispatch (cancel an unsent brief first)"
                ),
            )
        if (
            dispatch["role"] == "code-review"
            and dispatch.get("review_scope") != risk["review_scope"]
        ):
            raise CoordinatorError(
                "review dispatch scope does not match its immutable risk assessment",
                remedy="regenerate the review dispatch scope from its immutable risk assessment",
            )
        if (
            dispatch["role"] == "code-review"
            and dispatch.get("review_base") != risk["base_commit"]
        ):
            raise CoordinatorError(
                "review dispatch base does not match its immutable risk assessment",
                remedy="regenerate the review dispatch base from its immutable risk assessment",
            )
    elif dispatch.get("review_scope") or dispatch.get("risk_assessment_id"):
        raise CoordinatorError(
            "dispatch contains review metadata without a candidate commit",
            remedy="remove review metadata from a dispatch with no candidate_commit, or pin one",
        )


def validate_dispatch(
    history_mod: _HistoryHelpers,
    repo: Path,
    config: JsonObject,
    root: Path,
    batch: JsonObject,
    dispatch: JsonObject,
) -> None:
    """Validate an approved immutable dispatch brief across all 5 contract stages."""
    effective_config, pinned = _validate_runtime_and_snapshot(
        repo, config, batch, dispatch
    )
    _validate_shape_and_sections(history_mod, batch, dispatch)
    _validate_identity_and_context_package(history_mod, root, batch, dispatch)
    _validate_batch_parity_and_assignment(
        repo, effective_config, pinned, batch, dispatch
    )
    _validate_candidate_and_risk_binding(history_mod, repo, root, batch, dispatch)
