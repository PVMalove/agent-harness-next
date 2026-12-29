"""Pure rules of the ``mutation-qa`` phase (ADR 0054): its frozen policy, limits and verdict.

The module runs nothing and reads no ledger: ``mutation_lane`` executes the phase, and the
coordinator, the brief validator and the report validator ask the same functions here.
"""

from __future__ import annotations

from collections.abc import Mapping

from ..health.mutation_policy import effective_policy
from . import operational_guards
from .core.utils import CoordinatorError, JsonObject
from .mutation import (
    MutationError,
    MutationPolicy,
    adapter_for,
    policy_from_mapping,
)

ROLE = "mutation-qa"
POLICY_FIELD = "mutation_policy"
POLICY_SHA256_FIELD = "mutation_policy_sha256"
POLICY_FIELDS = (POLICY_FIELD, POLICY_SHA256_FIELD)
# The keys of the frozen policy that the mutation core does not know.
_PHASE_KEYS = frozenset({"tools", "tool_args", "scope", "hardening"})


def frozen_fields(batch: Mapping[str, object]) -> JsonObject:
    """The frozen policy and its sha256 of a batch, or nothing when its phase is off."""
    return {field: batch[field] for field in POLICY_FIELDS if field in batch}


def core_policy(policy: Mapping[str, object]) -> MutationPolicy:
    """The part of a frozen policy the mutation core takes; the phase keeps the other keys."""
    return policy_from_mapping(
        {key: value for key, value in policy.items() if key not in _PHASE_KEYS}
    )


def policy_problem(record: Mapping[str, object]) -> str | None:
    """Why the policy pair of a batch, plan or brief is broken, or ``None``."""
    if POLICY_FIELD not in record and POLICY_SHA256_FIELD not in record:
        return None
    policy = record.get(POLICY_FIELD)
    if not isinstance(policy, dict) or record.get(
        POLICY_SHA256_FIELD
    ) != operational_guards.policy_digest(policy):
        return f"{POLICY_FIELD} does not match its {POLICY_SHA256_FIELD}"
    return None


def require_host_run(config: Mapping[str, object]) -> None:
    """Refuse a configuration whose mutation run would move candidate code out of a container.

    The phase runs on the host only, so a container for QA or for the phase itself cannot be
    honoured, and dropping it silently would weaken the isolation the project asked for.
    """
    operations = config.get("operations")
    settings = operations.get("mutation_qa") if isinstance(operations, dict) else None
    for field in ("worker_image", "resources"):
        if isinstance(settings, dict) and field in settings:
            raise CoordinatorError(
                f"operations.mutation_qa.{field} needs a container, and mutation-qa runs on the "
                "host only",
                remedy=f"remove operations.mutation_qa.{field} from .harness/orchestration.json, or "
                "set quality_metrics.mutation.mode to off in .harness/project.json",
            )
    access = config.get("access_policy")
    overrides = access.get("operations") if isinstance(access, dict) else None
    qa = overrides.get("qa") if isinstance(overrides, dict) else None
    if isinstance(qa, dict) and "container" in qa:
        raise CoordinatorError(
            "access_policy.operations.qa runs candidate code in a container, and mutation-qa "
            "would run it on the host",
            remedy="set quality_metrics.mutation.mode to off in .harness/project.json, or remove "
            "access_policy.operations.qa.container from .harness/orchestration.json",
        )


def freeze_policy(project: JsonObject, config: Mapping[str, object]) -> JsonObject:
    """The policy fields a new batch freezes, or nothing when the mutation phase is off.

    Raises:
        CoordinatorError: The policy is invalid, its Python tool has no adapter, or the
            configuration asks for a container the phase cannot use.
    """
    try:
        policy = effective_policy(project)
    except ValueError as exc:
        raise CoordinatorError(
            str(exc),
            remedy="fix quality_metrics.mutation in .harness/project.json; run 'harness health' "
            "for the exact problems",
        ) from exc
    if policy is None:
        return {}
    try:
        adapter_for(policy["tools"]["python"])
    except MutationError as exc:
        raise CoordinatorError(
            f"quality_metrics.mutation.tools.python: {exc.message}", remedy=exc.remedy
        ) from exc
    require_host_run(config)
    return {
        POLICY_FIELD: policy,
        POLICY_SHA256_FIELD: operational_guards.policy_digest(policy),
    }
