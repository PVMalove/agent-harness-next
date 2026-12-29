"""Pure rules of the ``mutation-qa`` phase (ADR 0054): its frozen policy, limits and verdict.

The module runs nothing and reads no ledger: ``mutation_lane`` executes the phase, and the
coordinator, the brief validator and the report validator ask the same functions here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from ..health.mutation_policy import effective_policy
from . import operational_guards
from .core.constants import MUTATION_QA_ROLE, MUTATION_REPORT_FIELDS
from .core.utils import CoordinatorError, JsonObject
from .mutation import (
    MutationError,
    MutationPolicy,
    MutationReport,
    adapter_for,
    policy_from_mapping,
)
from .mutation.model import REASON_NO_MUTANTS as REASON_NO_MUTANTS

POLICY_FIELD = "mutation_policy"
POLICY_SHA256_FIELD = "mutation_policy_sha256"
POLICY_FIELDS = (POLICY_FIELD, POLICY_SHA256_FIELD)
# The keys of the frozen policy that the mutation core does not know.
_PHASE_KEYS = frozenset({"tools", "tool_args", "scope", "hardening"})

REASON_PREPARATION = "preparation-failed"
REASON_TOOL = "tool-failure"
REASON_BASELINE = "baseline-flaky"
REASON_PARTIAL = "partial"
REASON_UNDECIDED = "no-decided-mutants"
# The registry field ``mutation.reason``: why the phase has no score to compare with the threshold.
REASONS = (
    REASON_PREPARATION,
    REASON_TOOL,
    REASON_BASELINE,
    REASON_PARTIAL,
    REASON_UNDECIDED,
    REASON_NO_MUTANTS,
)
# The run stopped before the engine wrote a report: no mutant was executed.
WITHOUT_REPORT = frozenset({REASON_PREPARATION, REASON_TOOL, REASON_BASELINE})
# The phase finished its work or judged the code, so nothing about its run needs a repeat.
_INCOMPLETE = frozenset({REASON_PARTIAL, REASON_UNDECIDED})
MODE_ADVISORY = "advisory"


@dataclass(frozen=True)
class Verdict:
    """What a run means: the result of its check and stage, the outcome of the dispatch, and
    whether an advisory run must state its finding in ``risks``."""

    check: str
    outcome: str
    risk: bool = False


def reason_of(report: MutationReport) -> str | None:
    """Why a finished engine run has no usable score, or ``None`` when its score decides."""
    if report.not_executed:
        return REASON_PARTIAL
    if report.denominator:
        return None
    if any(item.outcome in ("timeout", "error") for item in report.mutants):
        return REASON_UNDECIDED
    return REASON_NO_MUTANTS


def verdict(mode: str, reason: str | None, score: float | None, min_score: float) -> Verdict:
    """The one rule the runner and the report validator share.

    A run that says nothing about the tests is ``blocked``, never a pass. ``advisory`` never stops
    the ticket on what a run found, only on a run that could not start.
    """
    advisory = mode == MODE_ADVISORY
    if reason in WITHOUT_REPORT:
        return Verdict("not_run", "blocked")
    if reason in _INCOMPLETE:
        return Verdict("not_run", "completed", True) if advisory else Verdict("not_run", "blocked")
    if reason is not None:
        return Verdict("not_run", "completed")
    if score is not None and score >= min_score:
        return Verdict("pass", "completed")
    return Verdict("fail", "completed", True) if advisory else Verdict("fail", "failed")


DEFAULT_LEASE_SECONDS = 1800
DEFAULT_INFRASTRUCTURE_RETRIES = 2


@dataclass(frozen=True)
class OperationLimits:
    """``operations.mutation_qa``: the lease and the repeats of the phase, apart from those of qa."""

    lease_seconds: int
    max_infrastructure_retries: int


def operation_limits(config: Mapping[str, object]) -> OperationLimits:
    """The limits of a validated configuration, with the defaults of ADR 0054, section 5."""
    operations = config.get("operations")
    settings = operations.get("mutation_qa") if isinstance(operations, dict) else None
    values = settings if isinstance(settings, dict) else {}
    return OperationLimits(
        values.get("lease_seconds", DEFAULT_LEASE_SECONDS),
        values.get("max_infrastructure_retries", DEFAULT_INFRASTRUCTURE_RETRIES),
    )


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


def is_advisory(record: Mapping[str, object]) -> bool:
    """Whether the frozen policy of a batch or brief is an advisory one."""
    policy = record.get(POLICY_FIELD)
    return isinstance(policy, dict) and policy.get("mode") == MODE_ADVISORY


def checks_are_settled(report: Mapping[str, object]) -> bool:
    """Whether a check without a pass is no obstacle to accept the report.

    A completed mutation-qa report already states the verdict of its mode: a ``not_run`` check has
    nothing to count, and an advisory failure is a risk that never stops the ticket.
    """
    return report.get("role") == MUTATION_QA_ROLE and report.get("outcome") == "completed"


def is_retry_of_phase(routing: object) -> bool:
    """Whether a routing record repeats this phase, whose repeats have a budget of their own."""
    return isinstance(routing, Mapping) and routing.get("previous_role") == MUTATION_QA_ROLE


def stage_command(policy: Mapping[str, object]) -> list[str]:
    """The runner operation of a frozen policy, such as ``mutation-qa python-ast``."""
    tools = policy["tools"]
    tool = tools["python"] if isinstance(tools, dict) else tools
    return [MUTATION_QA_ROLE, str(tool)]


def brief_problem(brief: Mapping[str, object], batch: Mapping[str, object]) -> str | None:
    """Why the mutation fields of a brief break its contract, or ``None``.

    Exactly a ``mutation-qa`` brief carries the frozen policy, and it equals the policy of the
    batch; its plan is the one ``mutation`` stage this policy describes.
    """
    present = [field for field in POLICY_FIELDS if field in brief]
    if brief.get("role") != MUTATION_QA_ROLE:
        return f"only a {MUTATION_QA_ROLE} brief carries {present[0]}" if present else None
    problem = policy_problem(brief)
    if problem is not None or len(present) != len(POLICY_FIELDS):
        return problem or f"a {MUTATION_QA_ROLE} brief needs {' and '.join(POLICY_FIELDS)}"
    policy = brief[POLICY_FIELD]
    if frozen_fields(brief) != frozen_fields(batch) or not isinstance(policy, dict):
        return f"{POLICY_FIELD} does not match the policy its batch froze"
    plan = brief.get("verification_plan")
    stages = plan.get("stages") if isinstance(plan, dict) else None
    if (
        not isinstance(plan, dict)
        or plan.get("role") != MUTATION_QA_ROLE
        or plan.get("candidate_sha") != brief.get("candidate_commit")
        or not isinstance(stages, list)
        or len(stages) != 1
        or stages[0]["kind"] != "mutation"
        or stages[0]["argv"] != stage_command(policy)
        or stages[0]["timeout_seconds"] != policy["stage_timeout_seconds"]
    ):
        return "verification_plan is not the mutation stage of its frozen policy"
    return None


def _file_ref(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"path", "sha256"}
        and isinstance(value["path"], str)
        and bool(value["path"])
        and isinstance(value["sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is not None
    )


def report_problem(report: Mapping[str, object], brief: Mapping[str, object]) -> str | None:
    """Why the ``mutation`` section of a completion report is wrong, or ``None``.

    The section must follow the policy of the brief, and the check, the outcome and the risks must
    be exactly those ``verdict`` derives from it.
    """
    section = report.get("mutation")
    if brief.get("role") != MUTATION_QA_ROLE:
        return f"belongs only to a {MUTATION_QA_ROLE} report" if "mutation" in report else None
    if not isinstance(section, dict) or set(section) != MUTATION_REPORT_FIELDS:
        return f"must have exactly: {', '.join(sorted(MUTATION_REPORT_FIELDS))}"
    policy = brief[POLICY_FIELD]
    if not isinstance(policy, dict):
        return "has no policy in its brief"
    expected = {
        "mode": policy["mode"],
        "policy_sha256": brief[POLICY_SHA256_FIELD],
        "tool": stage_command(policy)[1],
        "min_score": policy["min_score"],
    }
    if any(section[field] != value for field, value in expected.items()):
        return f"{', '.join(sorted(expected))} must equal the policy of the brief"
    reason, score = section["reason"], section["score"]
    if reason is not None and reason not in REASONS:
        return f"reason must be null or one of: {', '.join(REASONS)}"
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
        or not 0 <= score <= 1
    ):
        return "score must be null or a number between 0 and 1"
    # Only a complete run with a score has no reason; a partial one may still know a score.
    if reason is None and score is None or reason not in (None, REASON_PARTIAL) and score is not None:
        return "score contradicts its reason"
    completeness = (
        None
        if reason in WITHOUT_REPORT
        else "partial"
        if reason == REASON_PARTIAL
        else "complete"
    )
    if section["completeness"] != completeness:
        return "completeness contradicts its reason"
    stored = section["report"]
    if (stored is None) != (reason in WITHOUT_REPORT) or not (stored is None or _file_ref(stored)):
        return "report must reference the stored mutation report by path and sha256 when one exists"
    decided = verdict(str(policy["mode"]), reason, score, policy["min_score"])
    checks = report["checks_run"]
    results = [check["result"] for check in checks] if isinstance(checks, list) else []
    if section["result"] != decided.check or results != [decided.check]:
        return f"requires the check result {decided.check}"
    if report["outcome"] != decided.outcome:
        return f"requires outcome {decided.outcome}"
    risks = report["risks"]
    if decided.risk and not (isinstance(risks, dict) and risks.get("status") == "present"):
        return "needs risks that state what the advisory run found"
    return None
