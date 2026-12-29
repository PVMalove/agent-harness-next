"""Fixed vocabulary of the orchestration coordinator.

Every name here is a compile-time constant of the lifecycle contract: record field sets, the
state-machine vocabularies a request is validated against, and the policy defaults a project may
override.  The module imports nothing from the harness, so every other orchestration module may
depend on it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import cast

from harness.storage import ORCHESTRATION_STATE_REL

STATE_REL = ORCHESTRATION_STATE_REL

SENSITIVE_KEY = re.compile(
    r"(?:api[_-]?key|credential|password|secret|(?:access|auth|refresh|id|bearer)[_-]?token|(?:^|[_-])token(?:$|[_-](?:id|value|secret|key)$))",
    re.IGNORECASE,
)


class ReportOutcome(StrEnum):
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"


class ReportCheckResult(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_RUN = "not_run"


class EvidenceStatus(StrEnum):
    NONE = "none"
    PRESENT = "present"


class IntegrationCheckResult(StrEnum):
    PASSED = "passed"
    FAILED = "failed"


# Where the integration ref points now, compared with the target SHA an integration recorded.
class IntegrationTargetState(StrEnum):
    CURRENT = "current"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


# State of an integration local-QA attempt, of its result and of a request's pair observation.
class LocalQaState(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    EXHAUSTED = "exhausted"


# Verification mark of a local-QA result and of a linked pair check; integration collect-ci writes
# its own marks (INTEGRATION_CI_COLLECTED, INTEGRATION_CI_COLLECTED_FAILURE) instead.
class EvidenceVerification(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


# The verdict of the runtime operation qa.evidence.verify on a Release Gate pair (ADR 0021,
# section 7: qa_evidence_verify) and the violations it names (ADR 0023, section 5).
class QaEvidenceVerdict(StrEnum):
    OK = "ok"
    REFUSED = "refused"


class QaEvidenceViolation(StrEnum):
    PAIR_NOT_RECORDED = "pair_not_recorded"
    NO_FULL_QA = "no_full_qa"
    SELECTION_NOT_FULL = "selection_not_full"
    STAGE_NOT_PASSED = "stage_not_passed"
    STAGE_CANDIDATE_MISMATCH = "stage_candidate_mismatch"
    PLAN_MISMATCH = "plan_mismatch"
    EVIDENCE_UNVERIFIABLE = "evidence_unverifiable"
    CI_NOT_COLLECTED = "ci_not_collected"


# Why the Python Release Gate refuses a merge handoff or blocks after a merge (ADR 0026, section 4).
class ReleaseGateRefusal(StrEnum):
    BRANCH_HEAD_MISMATCH = "branch_head_mismatch"
    TARGET_NOT_IN_CANDIDATE_HISTORY = "target_not_in_candidate_history"
    EVIDENCE_REFUSED = "evidence_refused"
    MERGED_TREE_MISMATCH = "merged_tree_mismatch"


# A code-review report's optional overall recommendation (review.recommendation).
class ReviewRecommendation(StrEnum):
    ACCEPT = "accept"
    RETRY = "retry"


# Sequential three-axis frontend review vocabulary (#1173).
REVIEW_AXES = ("standards", "spec", "unslop")
REVIEW_AXIS_ROLES = ("review-standards", "review-spec", "review-unslop")
REVIEW_ROLES = ("code-review", *REVIEW_AXIS_ROLES)
PR_PREPARATION_ROLE = "pr-preparation"
AXIS_BY_ROLE = {
    "review-standards": "standards",
    "review-spec": "spec",
    "review-unslop": "unslop",
}
VISUAL_EVIDENCE_SOURCES = (
    "playwright",
    "browser-mcp",
    "screenshot-artifact",
    "devtools",
)
FORBIDDEN_AGGREGATE_SCORE_KEYS = frozenset(
    {
        "score",
        "aggregate_score",
        "overall_score",
        "total_score",
        "combined_severity",
    }
)
REVIEW_GATE_OUTCOMES = (
    "approved",
    "changes_requested",
    "changes_requested_unslop",
    "blocked",
)


# Owner of a QA lane queue entry or lease; a legacy entry without owner_kind is a dispatch's.
class QaOwnerKind(StrEnum):
    DISPATCH = "dispatch"
    LOCAL_QA = "local-qa"


class ContextPackageFreshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"


class RetryReason(StrEnum):
    VERIFICATION_INFRASTRUCTURE = "verification-infrastructure"
    TRANSPORT = "transport"
    CONTEXT_PRESSURE = "context-pressure"
    TOOLING = "tooling"
    BLOCK_BYPASS = "block-bypass"
    CODE = "code"
    REQUIREMENTS = "requirements"
    CANDIDATE_CHANGE = "candidate-change"
    UNKNOWN = "unknown"


class FailureDomain(StrEnum):
    """The failure-domain taxonomy of ADR 0019; ``runtime.failure_domain`` in the registry."""

    ENVIRONMENT_PREPARATION = "environment_preparation"
    INFRASTRUCTURE = "infrastructure"
    POLICY = "policy"
    TOOLING = "tooling"
    CODE_TEST = "code_test"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class RecoveryRoute(StrEnum):
    DEVELOPER_RETRY = "developer-retry"
    SAME_CANDIDATE_RERUN = "same-candidate-rerun"
    VERIFICATION = "verification"
    ARCHITECT_RETRY = "architect-retry"
    ABANDON = "abandon"
    REPORT_COMPLETION = "report-completion"
    CARRY_OVER = "carry-over"
    TOOLING_RETRY = "tooling-retry"
    BYPASS_RERUN = "bypass-rerun"
    NARROWED_RETRY = "narrowed-retry"
    FIX_FORWARD = "fix-forward"
    REBASE_FIX_FORWARD = "rebase-fix-forward"
    REBASE = "rebase"
    SUPERSEDE = "supersede"
    ENVIRONMENTAL_RESTART = "environmental-restart"
    REWIND = "rewind"
    ACCEPT_CONDITIONAL = "accept-conditional"
    SCOPE_EXTENSION = "scope-extension"
    DIAGNOSE_RETRY = "diagnose-retry"


class BatchState(StrEnum):
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting-approval"
    ACTIVE = "active"
    BLOCKED = "blocked"
    FAILED = "failed"
    COMPLETED = "completed"
    NOT_REQUIRED = "not-required"
    ABANDONED = "abandoned"
    PAUSED = "paused"
    DELETING = "deleting"


# ADR 0052, section 1: the kinds a batch names as its ``kind``; a batch without one is ordinary.
BATCH_KINDS = ("bugfix",)


class BugfixStage(StrEnum):
    """The stages of a bugfix batch, in their order (ADR 0052, section 1). The batch lifecycle
    (``BatchState``) stays shared; the stage is a separate field beside it."""

    DIAGNOSE = "diagnose"
    CONFIRM_CAUSE = "confirm-cause"
    DEVELOPER = "developer"
    CODE_REVIEW = "code-review"
    CHANGELOG = "changelog"
    QA = "qa"
    PUBLISH = "publish"
    RELEASE_GATE = "release-gate"


# The only stages a bugfix batch moves back to, each with an audited human approval.
BUGFIX_REWIND_STAGES = (
    BugfixStage.DIAGNOSE.value,
    BugfixStage.DEVELOPER.value,
    BugfixStage.QA.value,
)
# ``qa_scope`` of a bugfix batch; ``ticket-impact`` is the default (ADR 0052, section 5).
BUGFIX_QA_SCOPES = ("ticket-impact", "full")
# The branch prefixes of a bugfix target. A ``release/`` target is a hotfix whose stages end at
# ``release-gate`` (ADR 0053); an ``integration/`` target is a bug without that stage.
BUGFIX_TARGET_PREFIXES = ("integration/", "release/")
BUGFIX_HOTFIX_TARGET_PREFIX = "release/"
BUGFIX_STAGE_MOVES = ("advance", "rewind")
# The fields of the ``bugfix`` object of a batch and its plan.
BUGFIX_FIELDS = frozenset({"qa_scope", "target"})
# The fields of ``decision.bugfix_stage`` that binds one move of a bugfix stage.
BUGFIX_ADVANCE_FIELDS = frozenset({"from_stage", "move", "to_stage"})
BUGFIX_REWIND_FIELDS = frozenset(
    {"approved_at", "approved_by", "from_stage", "move", "reason", "to_stage"}
)
# The ``hello`` capability of a runtime whose store has the schema version 9.
BUGFIX_STORE_FEATURE = "state.bugfix"


class DispatchState(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    DISPATCHED = "dispatched"
    WORKING = "working"
    BLOCKED = "blocked"
    FAILED = "failed"
    REPORTED = "reported"
    CHECKPOINTED = "checkpointed"
    RATE_LIMITED = "rate_limited"
    ABANDONED = "abandoned"
    CANCELLED = "cancelled"
    DELETING = "deleting"


REPORT_OUTCOMES = frozenset(ReportOutcome)
DECISIONS = {
    "accept",
    "accept-conditional",
    "override-warning",
    "retry",
    "block",
    "fail",
    "abandon",
}
# Decisions that let the pipeline move past a reported stage. `accept-conditional` is a human
# attestation that an infrastructure failure stopped the stage; it leaves an open condition.
ACCEPTED_DECISIONS = frozenset({"accept", "override-warning", "accept-conditional"})
# Every decision kind the coordinator records: `batch decide` records DECISIONS, the coordinator
# records the others itself in coordinator_decisions, and `pause`, `startup-evidence`,
# `report-relay`, `mark-delete`, `bugfix-stage` and `red-test` appear only as the decision detail of a batch
# transition audit record.
COORDINATOR_DECISIONS = (
    "accept",
    "accept-conditional",
    "override-warning",
    "retry",
    "block",
    "fail",
    "abandon",
    "continue",
    "continue-automatic",
    "continue-rate-limit",
    "cancel",
    "rewind-developer",
    "resume",
    "not-required",
    "mark-delete",
    "carry-over",
    "supersede",
    "scope-extension",
    "resume-stop",
    "rewind",
    "pause",
    "startup-evidence",
    "report-relay",
    "flow-gate",
    "bugfix-stage",
    "red-test",
)
# coordinator_decisions entries the budgets count by these exact spellings: continuations and
# rate-limit resumes per dispatch, developer retries per batch and infrastructure retries per
# candidate.
CONTINUATION_DECISIONS = frozenset(
    {"continue", "continue-automatic", "continue-rate-limit"}
)
RATE_LIMIT_RESUME_DECISIONS = frozenset({"continue-automatic", "continue-rate-limit"})
DEVELOPER_RETRY_DECISIONS = frozenset({"retry", "rewind-developer"})
INFRASTRUCTURE_RETRY_DECISIONS = frozenset({"retry", "cancel"})
# Only a batch in one of these states may be marked for deletion (ADR 0048).
DELETABLE_BATCH_STATES = frozenset(
    {
        BatchState.COMPLETED,
        BatchState.NOT_REQUIRED,
        BatchState.ABANDONED,
    }
)
# A batch marked for deletion stays closed until purge removes it (ADR 0048).
TERMINAL_BATCH_STATES = {*DELETABLE_BATCH_STATES, BatchState.DELETING}
# Blocked and failed batches remain recoverable and retain their work until explicit abandon.
FINISHED_BATCH_STATES = TERMINAL_BATCH_STATES
# Why a role stopped, as the coordinator records it. Only the first two are operational evidence:
# they never change what a role would conclude, so they alone may re-run a read-only role (or the
# publish boundary) on the same candidate. Everything else, or anything unclear, needs a developer.
OPERATIONAL_REASON_CATEGORIES = (
    RetryReason.VERIFICATION_INFRASTRUCTURE,
    RetryReason.TRANSPORT,
    RetryReason.CONTEXT_PRESSURE,
)
DEVELOPER_REASON_CATEGORIES = (
    RetryReason.CODE,
    RetryReason.REQUIREMENTS,
    RetryReason.CANDIDATE_CHANGE,
)
# A tool (a hook, the safety classifier, the ledger) blocked a legitimate role action (issue #500).
# It is operational too, but only a blocked report's structured ``tooling_blocker`` proves it, and it
# has a route of its own (``tooling-retry``): the same stage on the same SHA, a developer from its
# last commit, without spending ``retry_policy.max_developer_retries``. It is deliberately not one
# of ``OPERATIONAL_REASON_CATEGORIES``, whose routes and attention count it must not join.
TOOLING_REASON_CATEGORY = RetryReason.TOOLING
TOOLING_BLOCKER_FIELDS = frozenset({"tool", "command", "message"})
# A developer whose ``git commit`` a tool blocked reverts nothing and lists the files it left
# uncommitted in its report's ``tooling_blocker``; the restart inherits exactly them (issue #502).
TOOLING_BLOCKER_UNCOMMITTED_FIELD = "uncommitted_files"
# A read-only role worked around a hook or tool block (issue #560). Only an approver names it, and
# none of that report is evidence: the same stage re-runs on the same SHA (``bypass-rerun``) under an
# explicit approval, since there is nothing for a developer to fix. A writing role that worked around
# a block is still retried with a developer category or blocked.
BLOCK_BYPASS_REASON_CATEGORY = RetryReason.BLOCK_BYPASS
BLOCK_BYPASS_STAGES = (
    "code-review",
    *REVIEW_AXIS_ROLES,
    PR_PREPARATION_ROLE,
    "qa",
    "verification",
)
RETRY_REASON_CATEGORIES = tuple(RetryReason)
# The recovery route a ``retry`` or ``abandon`` decision records in its routing record. Each value
# names a route the coordinator already computes; a new route adds its value here and its row to
# the playbook "Recovery route table" in the same change. ``report-completion`` is not a
# ``batch decide`` route: ``report submit`` names it when the policy chain after a recorded report
# stops, and the coordinator completes that chain with ``report complete``. ``carry-over`` is
# recorded by an ``accept`` with ``--findings-file`` and by ``batch carry-over`` (issue #499): a
# coordinator finding goes into review instead of costing a developer retry before it.
# ``tooling-retry`` (issue #500) re-runs the stage a tool blocked, for the ``tooling`` category only.
# ``bypass-rerun`` (issue #560) re-runs a read-only stage whose role worked around a block.
# ``narrowed-retry`` (issue #501) re-runs a read-only stage on the incomplete items its report
# listed, and only on them; an item a tool kept the role from makes that retry ``tooling-retry``.
# ``fix-forward`` (issue #503) is a ``developer-retry`` whose brief carries a non-empty closed list
# of carried items: new commits on top of the candidate close them without rewriting history.
# ``rebase-fix-forward`` (issue #504) is a ``developer-retry`` decided while ``origin/<integration_ref>``
# moved ahead of the pinned integration base: its brief carries the human-approved rebase target,
# and the developer rebases the candidate onto it and fixes on top in the same dispatch.
# ``rebase`` (issue #1010) carries an accepted candidate onto the moved ``origin/<integration_ref>``
# tip through the narrow ``rebaser`` role: no new code, no developer retry spent, and the accepted
# code-review keeps covering the rebased candidate, so QA follows directly (ADR 0034).
# ``supersede`` (issue #506) is recorded by ``batch create --supersedes`` on the new batch: after a
# forced abandon it resumes from the abandoned batch's ``last_accepted`` record instead of
# repeating the architect stage and cherry-picking the accepted commits by hand.
RECOVERY_ROUTES = tuple(RecoveryRoute)
# Dispatch actions and their default roles. An explicit batch owner replaces the developer
# default for implementation, retry and publication.
NEXT_ACTION_DISPATCH_ROLE = {
    "architect": "architect",
    # ADR 0052, section 2: the first role of a bugfix batch, and its retry after a green red_test.
    "diagnose": "diagnostician",
    "developer-retry": "developer",
    "verification": "verification",
    "code-review": "code-review",
    "qa": "qa",
    # ADR 0054, section 1: only a batch that froze a mutation policy takes this action.
    "mutation-qa": "mutation-qa",
    "publish": "developer",
    # Issue #534: a textual integration conflict is handed to the conflict-resolver writer.
    "resolve-conflict": "conflict-resolver",
    # Issue #1010: a moved integration base is carried by the narrow rebaser writer (ADR 0034).
    "rebase": "rebaser",
}
# The mutation phase after an accepted qa (ADR 0054, section 1): its role and its next action.
MUTATION_QA_ROLE = "mutation-qa"
# Roles the coordinator's own lane executes with ``qa run``: no worker session receives one, and
# no report of one is submitted by hand.
RUNNER_OWNED_ROLES = ("qa", MUTATION_QA_ROLE)
SPECIALIST_WRITER_ROLES = (
    "database-migrations",
    "messaging-integration",
    "frontend-developer",
)
BATCH_WRITER_ROLES = ("developer", *SPECIALIST_WRITER_ROLES)
# Role classes, all derived from the writer roles above so that a new writer joins every class
# at once (#1251; test_role_contracts checks the classes against each other).
# Roles that write in the issue worktree itself; other roles run in the checkout they select.
ISSUE_WORKTREE_WRITER_ROLES = frozenset(
    {"architect", "diagnostician", *BATCH_WRITER_ROLES, "conflict-resolver", "rebaser"}
)
# Roles whose worker must start in the issue worktree (runtime attestation).
WORKER_ROLES_REQUIRING_ISSUE_WORKTREE = (
    ISSUE_WORKTREE_WRITER_ROLES | set(REVIEW_ROLES) | {PR_PREPARATION_ROLE}
)
# An accepted report of these roles moves its batch to `risk-assessment` of the reported candidate.
RISK_ASSESSED_ROLES = frozenset(
    {*BATCH_WRITER_ROLES, "verification", "conflict-resolver", "rebaser"}
)
# The roles whose accepted report plans the coding work of a batch: `architect` for an ordinary
# batch, `diagnostician` for a bugfix batch (ADR 0052, section 2).
PLANNING_ROLES = ("architect", "diagnostician")


def batch_writer_role(batch: Mapping[str, object]) -> str:
    """Return the implementation role pinned to a batch.

    Args:
        batch: Batch record or immutable plan with an optional ``writer_role``.

    Returns:
        The selected role, or ``developer`` for records without an explicit owner.
    """
    return cast(str, batch.get("writer_role", "developer"))


def dispatch_role_for_action(batch: Mapping[str, object], action: str) -> str | None:
    """Resolve the dispatch role for the batch's next action.

    Args:
        batch: Batch record with the pinned implementation owner.
        action: Lifecycle action, such as ``developer-retry`` or ``publish``.

    Returns:
        The pinned owner for implementation, retry, and publish, the assigned role for another
        dispatch action, or ``None`` when the action has no associated dispatch.
    """
    if action in {"developer", "developer-retry", "publish"}:
        return batch_writer_role(batch)
    return NEXT_ACTION_DISPATCH_ROLE.get(action)


DISPATCH_PURPOSES = {"work", "verification", "publish"}
# The gates `batch create --required-gate` may name; a batch that names none records `none`.
REQUIRED_GATES = ("none", "review", "qa", "mutation-qa")
# ADR 0023 section 2: how a verification-plan stage picks its tests, and what the stage runs.
VERIFICATION_PLAN_SELECTIONS = (
    "full",
    "focused",
    "failed-only",
    "ticket-diff",
    "ticket-impact",
    "changed-files",
)
# The `diff_source.kind` of a first developer's plan over its expected diff (issue #1292).
EXPECTED_FILES_SOURCE = "expected_files"
VERIFICATION_STAGE_KINDS = (
    "lint",
    "typecheck",
    "pytest",
    "clean-room",
    "custom",
    "mutation",
)
# The kinds a project may name in `verification_plan_policy`: ordinary QA never runs a mutation
# stage, only the separate mutation-qa phase does (ADR 0054, section 1).
VERIFICATION_POLICY_STAGE_KINDS = tuple(
    kind for kind in VERIFICATION_STAGE_KINDS if kind != "mutation"
)
ROLE_TRANSPORTS = {"in-process", "external"}
ACCESS_MODES = ("inherit", "sandbox", "unsandboxed")
ACCESS_RESOURCES = ("checkout", "git_common", "shared_storage", "cache")
ACCESS_OPERATIONS = ("qa", "git", "publish")
# The container access component names its engine; docker is the default when it names none.
CONTAINER_ENGINES = ("docker", "podman")
ACCESS_PERMISSIONS = ("read", "write")
DEFAULT_PROFILE = "session"
# A developer can legitimately spend tens of minutes in one build, migration, or test command.
# Keep the default long enough for that work, while the handoff still requires frequent, explicit
# heartbeats so an actually lost worker is eventually surfaced.
DEFAULT_STALE_AFTER_SECONDS = 3_600
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 300
# `ledger release-lock` releases a lock without an owner record (taken by an older runtime) only
# once it is this old. `dispatch publish` legitimately holds the lock across `git push`, so the
# bound stays generous; a lock that records its owner is judged by that owner's process instead.
LEDGER_LOCK_STALE_SECONDS = 3_600
DEFAULT_COMMUNICATION_POLICY = {
    "agent_to_agent_language": "en",
    "coordinator_report_language": "ru",
}
LIVE_DISPATCH_STATES = {DispatchState.DISPATCHED, DispatchState.WORKING}
# Unlike LIVE_DISPATCH_STATES (who may send a heartbeat), these are the dispatch statuses that hold
# a batch open: a batch never moves to a TERMINAL_BATCH_STATES state while one of its dispatches
# keeps one of them (invariant I2, ADR 0048). Blocked and failed do not hold a batch open.
OPEN_DISPATCH_STATUSES = frozenset(
    {
        DispatchState.PROPOSED,
        DispatchState.APPROVED,
        DispatchState.DISPATCHED,
        DispatchState.WORKING,
        DispatchState.CHECKPOINTED,
        DispatchState.RATE_LIMITED,
    }
)
# A dispatch in one of these states needs no worker any more: its container resources may be released.
TERMINAL_DISPATCH_STATES = frozenset(
    {
        DispatchState.REPORTED,
        DispatchState.CANCELLED,
        DispatchState.ABANDONED,
        DispatchState.FAILED,
    }
)
# The read-only commands an operator inspects before choosing any recovery or abandon (#679).
RECOVERY_EVIDENCE_COMMANDS = (
    "batch auto-report, batch decision-packet, dispatch status and ledger validate"
)
REVIEW_SEVERITIES = {"none", "clean", "warning", "blocker"}
SPEC_CRITERION_STATUSES = ("met", "missing", "unverified")
SPEC_UNVERIFIED_REASONS = ("environment", "evidence-missing")
FINDING_SEVERITIES = {"info", "warning", "blocker"}
# Retry thresholds ordered by rank; `error` is a threshold only and ranks with `blocker`.
AUTO_RETRY_SEVERITY_RANKS = {"info": 0, "warning": 1, "error": 2, "blocker": 2}
AUTO_RETRY_SEVERITIES = tuple(AUTO_RETRY_SEVERITY_RANKS)
QA_LEASE_FIELDS = {"dispatch_id", "host", "pid", "acquired_at", "expires_at"}
QA_QUEUE_FIELDS = {"dispatch_id", "sequence", "queued_at"}
QA_OWNER_FIELDS = {"owner_kind", "owner_id"}
PLAN_FIELDS = (
    "batch_id",
    "created_at",
    "base_commit",
    "integration_ref",
    "branch_start_commit",
    "ticket",
    "branch",
    "worktree",
    "zone",
    "allowed_paths",
    "definition_of_done",
    "prohibited_changes",
    "developer_verification_commands",
    "verification_commands",
    "required_gates",
    "dependencies",
    "approval_policy",
    "communication_policy",
    "scope_preflight",
    "harness_runtime_sha256",
)
# A plan written before batches carried an explicit scope: its zone alone bounded the writer.
PRE_SCOPE_PLAN_FIELDS = tuple(
    field for field in PLAN_FIELDS if field != "allowed_paths"
)
LEGACY_PLAN_FIELDS = tuple(
    field
    for field in PLAN_FIELDS
    if field
    not in {
        "allowed_paths",
        "scope_preflight",
        "harness_runtime_sha256",
        "communication_policy",
    }
)
PRE_APPROVAL_LEGACY_PLAN_FIELDS = tuple(
    field for field in LEGACY_PLAN_FIELDS if field != "approval_policy"
)
DISPATCH_FIELDS = {
    "dispatch_id",
    "batch_id",
    "ticket",
    "role",
    "access",
    "zone",
    "write_paths",
    "allowed_paths",
    "branch",
    "worktree",
    "definition_of_done",
    "prohibited_changes",
    "verification_commands",
    "required_gates",
    "dependencies",
    "resolved_runtime",
    "resolved_provider_profile",
    "resolved_model",
    "resolved_effort",
    "resolved_transport",
    "coordinator_approval",
    "candidate_commit",
    "review_base",
    "review_scope",
    "risk_assessment_id",
    "purpose",
    "state",
    "created_at",
    "delta_review_of",
    "delta_review_axis",
    "context_package_id",
    "context_package_sha256",
    "context_package_summary",
    "worker_attestation_required",
    "communication_policy",
    "snapshot_commit",
    "report_staging_path",
    "allowed_tools",
    "context_budget",
    "transition",
    "transition_digest",
    "retry_idempotency_key",
    "retry_reason",
    "orchestration_policy",
    "liveness",
    "commit_plan",
    "commit_plan_divergence",
    "carried_items",
    "accepted_design",
    "rebase_target_commit",
    "runtime_access",
    "delta_review_scope",
}
# A code-review brief after an accepted fix-forward developer-retry records whether the coordinator
# scoped it to the new commits (``delta``) or escalated it to a full review (``full``), and why
# (issue #625). An escalation reason is one of a closed set.
DELTA_REVIEW_MODES = ("delta", "full")
DELTA_REVIEW_ESCALATIONS = (
    "new-risk-trigger",
    "file-outside-carried-items",
    "patch-id-mismatch",
    "dropped-commit",
    "no-new-commits",
)
# The carried-items brief section (issue #499) is one shared channel keyed by the kind of source
# that raised an item; a later kind adds its value here without changing the section's shape.
CARRIED_ITEM_SOURCES = (
    "coordinator-finding",
    "review-finding",
    "incomplete-item",
    "mutation-finding",
)
# The roles whose work brief may carry each kind. An incomplete item (issue #501) reaches the role
# a read-only report handed it to, or the same read-only stage again in a narrowed retry.
CARRIED_ITEM_BRIEF_ROLES = {
    "coordinator-finding": (*BATCH_WRITER_ROLES, "code-review"),
    "review-finding": (*BATCH_WRITER_ROLES, "code-review"),
    "incomplete-item": (
        "architect",
        *BATCH_WRITER_ROLES,
        "verification",
        "code-review",
        *REVIEW_AXIS_ROLES,
        PR_PREPARATION_ROLE,
        "qa",
    ),
    "mutation-finding": (*BATCH_WRITER_ROLES, "code-review"),
}
# One carried item as a brief hands it to a role.
CARRIED_ITEM_FIELDS = frozenset(
    {"item_id", "source", "summary", "files", "expected_evidence"}
)
# How a code-review report accounts for one carried item; only ``closed`` settles it as clean.
CARRIED_ITEM_STATUSES = ("closed", "open", "unverified")
CARRIED_ITEM_ACCOUNTING_FIELDS = frozenset({"item_id", "status", "evidence"})
# One coordinator finding as the batch records it, append-only and hash-checked.
CARRIED_ITEM_RECORD_FIELDS = CARRIED_ITEM_FIELDS | {
    "attached_at",
    "attached_by",
    "record_sha256",
}
# One entry of a developer brief's commit plan; ``covers`` names definition-of-done items 1..n.
COMMIT_PLAN_ENTRY_FIELDS = frozenset({"id", "summary", "expected_paths", "covers"})
# The commit_map entry shapes. A developer-retry under an approved rebase target (issue #504) also
# maps a rebased copy of a previous-candidate commit, which inherits that commit's plan entry, and
# a previous-candidate commit the rebase dropped, with the reason.
COMMIT_MAP_PLANNED_FIELDS = frozenset({"commit_sha", "plan_entry_id"})
COMMIT_MAP_REBASED_FIELDS = frozenset({"commit_sha", "rebased_from"})
COMMIT_MAP_DROPPED_FIELDS = frozenset({"rebased_from", "dropped"})
# One record of a developer report's dod_coverage: the covering commits, or why the item is open.
DOD_COVERED_FIELDS = frozenset({"dod_item", "commits"})
DOD_NOT_COVERED_FIELDS = frozenset({"dod_item", "not_covered"})
# The item needs no commit of its own: only its command is left, and QA runs it (#1715).
DOD_QA_COMMAND_FIELDS = frozenset({"dod_item", "qa_command"})
# One record of a developer-retry report's carried_item_closure (issue #503): the commits that
# close a carried item of the brief, or why it is not closed.
CARRIED_ITEM_CLOSED_FIELDS = frozenset({"item_id", "commits"})
CARRIED_ITEM_NOT_CLOSED_FIELDS = frozenset({"item_id", "not_closed"})
# The four fields of the transition-bound approval contract (issue #250) are all present or all absent.
POLICY_BRIEF_FIELDS = frozenset(
    {"transition", "transition_digest", "retry_idempotency_key", "orchestration_policy"}
)
DEFAULT_TEST_PATH_PATTERNS = ("tests/**", "**/tests/**", "**/test_*.py", "**/*_test.py")
REPORT_FIELDS = {
    "dispatch_id",
    "ticket",
    "role",
    "outcome",
    "output",
    "commit_sha",
    "changed_files",
    "checks_run",
    "risks",
    "blockers",
    "next_coordinator_action",
}
REPORT_OPTIONAL_FIELDS = {
    "risk_triggers",
    "review",
    "review_axis",
    "report_language",
    "commit_map",
    "dod_coverage",
    "divergence_justification",
    "lessons",
    "used_memory",
    "tooling_blocker",
    "resolver",
    "rebase_check",
    "incomplete_items",
    "carried_item_closure",
    "qa_stages",
    "commit_plan",
    "scope_extension",
    "context_seeds",
    "red_test",
    "root_cause",
    "prohibited_changes",
    "checked_items",
    "qa_artifact",
    "mutation",
    "pr_preparation",
}
# The facts of a mutation-qa report (ADR 0054): only ``qa run`` writes them.
MUTATION_REPORT_FIELDS = frozenset(
    {
        "mode",
        "policy_sha256",
        "tool",
        "reason",
        "completeness",
        "result",
        "score",
        "min_score",
        "report",
    }
)
REPORT_CHECK_REQUIRED_FIELDS = frozenset({"command", "result", "evidence"})
REPORT_CHECK_OPTIONAL_FIELDS = frozenset({"duration_seconds", "not_run_reason"})
REVIEW_FINDING_REQUIRED_FIELDS = frozenset({"severity", "summary", "evidence"})
REVIEW_FINDING_OPTIONAL_FIELDS = frozenset({"file", "line"})
CHECKED_ITEM_REQUIRED_FIELDS = frozenset({"title"})
CHECKED_ITEM_OPTIONAL_FIELDS = frozenset({"details", "status"})
CHECKED_ITEM_STATUSES = frozenset(
    {"met", "unmet", "unverified", "pass", "fail", "not_run", "info"}
)
QA_ARTIFACT_FIELDS = frozenset({"path", "sha256"})
# The diagnostician report fields (ADR 0052, section 2): the reproducing test the coordinator runs,
# and the root cause the confirm-cause decision confirms. Only a diagnostician report carries them.
RED_TEST_FIELDS = frozenset({"path", "test_id"})
ROOT_CAUSE_FIELDS = frozenset({"source", "statement", "node"})
ROOT_CAUSE_SOURCES = ("ticket-rca", "diagnosed")
# The result of `batch red-test`: only `red` lets the confirm-cause decision accept the report.
RED_TEST_RESULTS = ("red", "green", "not-runnable", "unavailable")
# Per-stage evidence of a clean-room QA run (issue #618): the preparation commands, then the gate, in
# one checkout. ``qa_stages`` is present only when the project declares ``qa_preparation``; a report
# without it is a verification-only run and keeps its earlier shape.
QA_STAGES_FIELDS = frozenset({"stages", "failed_stage", "code_checks_started"})
QA_STAGES_OPTIONAL_FIELDS = frozenset({"diagnosis"})
QA_STAGE_ENTRY_FIELDS = frozenset({"stage", "command", "result", "exit_code"})
QA_STAGE_ENTRY_OPTIONAL_FIELDS = frozenset(
    {"executed_command", "diagnostics", "domain", "duration_seconds"}
)
# The failure domains harness-runtime classifies the ending of a containerised QA command as
# (ADR 0022, section 3); a stage entry names one only when its exit code is not its own result.
QA_STAGE_DOMAINS = ("infrastructure", "tooling", "timeout", "cancelled", "unknown")
# ``environment-probe`` and ``project-file-check`` stages exist only after a failed preparation stage:
# they are the independent facts its diagnosis rests on.
QA_PRIMARY_STAGE_NAMES = ("preparation", "gate")
QA_STAGE_NAMES = ("preparation", "environment-probe", "project-file-check", "gate")
# Whether any gate (code-check) command started: the runner states ``not_started`` only because the
# gate stage was never reached; a reader that cannot confirm it must treat it as ``unknown``.
QA_CODE_CHECKS_STARTED = ("started", "not_started", "unknown")
QA_DIAGNOSIS_FIELDS = frozenset({"category", "signals", "basis"})
QA_DIAGNOSIS_CATEGORIES = ("infrastructure", "project-defect", "unknown")
# The result of a verification command the run never reached, so it is neither a pass nor a failure.
QA_NOT_RUN_RESULT = ReportCheckResult.NOT_RUN
REPORT_CHECK_RESULTS = frozenset(ReportCheckResult)
# One brief item a read-only role left undone (issue #501): what it was, why, and the role it can be
# handed to. ``tooling_blocker`` (the report field's shape) is optional per item: a tool, such as the
# safety classifier, kept the role from it.
INCOMPLETE_ITEM_FIELDS = frozenset({"brief_item", "reason", "target_role"})
INCOMPLETE_ITEM_OPTIONAL_FIELDS = frozenset({"tooling_blocker"})
# The roles an incomplete item of each read-only stage may target: the stage itself (a narrowed
# retry) or a later pipeline role. Verification is a target of no other stage: it runs only on a
# registered blocked developer candidate.
# No report hands an item to qa (#1234): `qa run` has no worker that could finish one, and the
# QA report is the clean-room runner's, never a role's.
INCOMPLETE_ITEM_TARGET_ROLES = {
    "architect": ("architect", "developer", "code-review"),
    "verification": ("verification", "code-review"),
    "code-review": ("code-review",),
    "review-standards": ("review-standards",),
    "review-spec": ("review-spec",),
    "review-unslop": ("review-unslop",),
    "pr-preparation": ("pr-preparation",),
}
RISK_ASSESSMENT_FIELDS = {
    "risk_assessment_id",
    "batch_id",
    "candidate_commit",
    "base_commit",
    "changed_files",
    "matched_triggers",
    "developer_triggers",
    "review_required",
    "review_scope",
    "created_at",
}
V2_CONTEXT_PACKAGE_FIELDS = {
    "context_package_id",
    "batch_id",
    "base_commit",
    "candidate_commit",
    "diff",
    "starting_files",
    "symbol_graph",
    "related_tests",
    "precedent_cards",
    "file_hashes",
    "size_bytes",
    "created_at",
    "role",
    "inclusion_reason",
    "estimated_tokens",
    "schema_version",
    "parser",
    "parser_provenance",
}
V3_CONTEXT_PACKAGE_FIELDS = V2_CONTEXT_PACKAGE_FIELDS | {
    "goal",
    "definition_of_done",
    "memory",
}
# Schema version 4 (issue #1314): a package names the token estimator version that computed its
# estimated_tokens. A version 3 record has no such field and reads as utf8-bytes-per-2-v1.
V4_CONTEXT_PACKAGE_FIELDS = V3_CONTEXT_PACKAGE_FIELDS | {"token_estimator_version"}
# Schema version 5 (issue #1417): `map_selection` records the files the task map left out and why,
# and a symbol graph node names its low-confidence references. A version 4 record has neither; the
# console reads its edge confidence as unknown.
CONTEXT_PACKAGE_FIELDS = V4_CONTEXT_PACKAGE_FIELDS | {"map_selection"}
# Schema version 1 (issue #274): before build_context_package delegated its graph/signatures to
# Repo Map, a package had no schema_version/parser/parser_provenance. Kept valid for one schema
# version so an already-persisted v1 record still reads back.
LEGACY_CONTEXT_PACKAGE_FIELDS = V2_CONTEXT_PACKAGE_FIELDS - {
    "schema_version",
    "parser",
    "parser_provenance",
}
# Pre-dates estimated_tokens entirely; kept for reading genuinely old ledger records.
LEGACY_CONTEXT_PACKAGE_FIELDS_NO_TOKENS = LEGACY_CONTEXT_PACKAGE_FIELDS - {
    "estimated_tokens"
}
CHECKPOINT_NO_CONTEXT_PACKAGE = "not applicable — no context package registered"
CHECKPOINT_INPUT_FIELDS = {
    "dispatch_id",
    "commit_sha",
    "changed_files",
    "remaining_definition_of_done",
    "passing_checks",
    "risks",
    "blockers",
    "context_package_id",
}
CHECKPOINT_FIELDS = CHECKPOINT_INPUT_FIELDS | {
    "checkpoint_id",
    "batch_id",
    "created_at",
}
# Fixed runtime-adapter termination vocabulary, not a project policy value -- a rate-limit signal
# always authorizes a continuation automatically, whatever project a batch belongs to.
RATE_LIMIT_TERMINATION_REASONS = {"rate_limit", "rate-limit", "429"}
PLANNED_TRIGGER_KINDS = {
    "context-limit",
    "tdd-cycles",
    "failure-log",
    "vertical-slice",
    "human-decision",
}
PLANNED_TRIGGER_THRESHOLD_KEY = {
    "context-limit": "context_limit",
    "tdd-cycles": "tdd_cycle_count",
    "failure-log": "failure_log_bytes",
}
DEFAULT_ADAPTIVE_CONTINUATION_POLICY = {
    "context_limit": 150_000,
    "tdd_cycle_count": 3,
    "failure_log_bytes": 20_000,
    "context_warn_ratio": 0.8,
}
DEFAULT_CONTEXT_PACKAGE_POLICY = {
    "max_tokens": 200_000,
    "context_window_tokens": 250_000,
    "reserved_prompt_tokens": 20_000,
    "symbol_graph_depth": 2,
    "max_related_tests": 25,
    "min_starting_files": 5,
    "max_starting_files": 30,
    "section_index_min_tokens": 20_000,
    "max_precedent_cards": 5,
    "precedent_cards_max_tokens": 10_000,
}
DEFAULT_EXECUTION_POLICY = {
    "worker_startup_timeout_seconds": 120,
    "dispatch_wait_timeout_seconds": 60,
    "dispatch_poll_interval_seconds": 5,
    "qa_lease_seconds": 1_800,
    "rate_limit_retry_seconds": 60,
    # The runtime supervisor stops a worker at this deadline (ADR 0022, section 3): the default
    # approval TTL, since an approval older than that would not authorise a new send either.
    "worker_execution_timeout_seconds": 14_400,
    "stop_grace_seconds": 30,
    # The runtime stops one containerised QA command at this deadline (ADR 0022, section 3).
    "qa_command_timeout_seconds": 3_600,
}
# The lifetime of a QA lease of the runtime store (ADR 0021, section 5): its owner renews it every
# third of it, and the runtime checks the owner's liveness only after it expired. The runtime
# grants at most a day. `execution_policy.qa_lease_seconds` keeps governing the file lane.
DEFAULT_LEASE_TTL_SECONDS = 300
MAX_LEASE_TTL_SECONDS = 86_400
DEFAULT_CONTINUATION_POLICY = {"max_continuations": 2, "max_rate_limit_resumes": 1}
DEFAULT_RETRY_POLICY = {"max_developer_retries": 1}
DEFAULT_PREFLIGHT_POLICY = {
    "require_estimates": True,
    "max_definition_of_done_items": 5,
    "max_dependencies": 3,
    "max_expected_files": 12,
    "max_expected_services": 1,
    "max_expected_changed_lines": 800,
    "max_expected_context_tokens": 80_000,
    "estimated_tokens_per_changed_line": 20,
    "estimated_tokens_per_file": 2_000,
}
DEFAULT_ATTENTION_POLICY = {
    "retry_queue_seconds": 3_600,
    "max_infrastructure_retries": 2,
    "stale_dispatch_seconds": DEFAULT_STALE_AFTER_SECONDS,
    "heartbeat_interval_seconds": DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
}
# Policy fields where zero is a meaningful "tolerate none"; every other numeric policy value is positive.
ZERO_ALLOWED_POLICY_FIELDS = {
    ("retry_policy", "max_developer_retries"),
    ("attention_policy", "max_infrastructure_retries"),
    ("context_package_policy", "max_precedent_cards"),
    ("context_package_policy", "precedent_cards_max_tokens"),
}
APPROVAL_CLOCK_SKEW_SECONDS = 300
# `approval_policy: auto` (issue #643): every approval the policy gives is one hashed, append-only
# record in `batch.auto_decisions`, with evidence fields fixed per kind.
AUTO_DECISION_KINDS = (
    "batch-approve",
    "dispatch",
    "continuation",
    "decision",
    "carry-over",
)
AUTO_DECISION_FIELDS = frozenset(
    {
        "sequence",
        "kind",
        "dispatch_id",
        "approved_by",
        "approved_at",
        "rationale",
        "evidence",
        "record_sha256",
    }
)
AUTO_EVIDENCE_FIELDS = {
    "batch-approve": frozenset(
        {"plan_sha256", "scope_preflight_status", "definition_of_done_items"}
    ),
    "dispatch": frozenset(
        {
            "transition_digest",
            "brief_sha256",
            "lifted_milestones",
            "route_preview",
            "reason_category",
            "report_sha256",
        }
    ),
    "continuation": frozenset(
        {"trigger", "checkpoint_id", "continuations_spent", "max_continuations"}
    ),
    "decision": frozenset(
        {
            "decision",
            "report_sha256",
            "route_preview",
            "reason_category",
            "basis",
            "accepted_risks",
            "commit_plan_sha256",
            "bug_ticket",
            "carried_item_ids",
        }
    ),
    "carry-over": frozenset({"report_sha256", "carried_item_ids"}),
}
# The closed list of conditions that halt the automatic path; nothing else stops it.
AUTO_STOP_REASONS = {
    "budget-exhausted": (
        "retry_policy.max_developer_retries",
        "continuation_policy.max_continuations",
        "continuation_policy.max_rate_limit_resumes",
        "attention_policy.max_infrastructure_retries",
        "tooling-retry-repeated",
        "narrowed-retry-repeated",
        "review-retry-repeated",
        "flow.max_visits",
    ),
    "integrity-failure": (
        "runtime-unavailable",
        "stale",
        "model-mismatch",
        "worktree-mismatch",
        "harness-snapshot-changed",
        "deterministic-gate-failed",
        "ledger-validation-failed",
        "operational-hold",
    ),
    "no-automatic-route": (
        "unknown-reason",
        "abandon-dead-end",
        "supersede-dead-end",
        "qa-environment-failure",
        "carried-items-not-closed",
        "verification-plan-failure",
        "review-late-findings",
        "review-deferred-evidence",
        "flow.human-approval",
        "flow.halted",
        "flow.blocked",
        "flow.retry-unsafe",
        "cause-confirmation-required",
    ),
}
AUTO_STOP_FIELDS = frozenset(
    {"category", "reason", "detected_at", "detected_by", "evidence", "record_sha256"}
)
AUTO_REPORT_FIELDS = frozenset(
    {
        "schema_version",
        "batch_id",
        "ticket",
        "branch",
        "outcome",
        "stop",
        "candidate_commit",
        "decisions",
        "accepted_risks",
        "findings",
        "retries",
        "budget",
        "commit_plan",
        "dod_coverage",
        "review",
        "qa",
        "unenforced_restrictions",
        "next_human_action",
        "recorded_at",
        "record_sha256",
    }
)
# Legacy 19-field auto_report written before project-role unenforced restrictions (#1170).
LEGACY_AUTO_REPORT_FIELDS = AUTO_REPORT_FIELDS - {"unenforced_restrictions"}
# Only a value the provider or runtime observed is context telemetry; a model's own claim never is.
CONTEXT_TELEMETRY_SOURCES = ("probe", "provider-usage", "runtime-adapter")
CONTEXT_PRESSURE_FIELDS = {
    "pressure_id",
    "dispatch_id",
    "observed_tokens",
    "context_limit",
    "warning_threshold",
    "level",
    "recorded_at",
    "source",
    "action_required",
    "required_worker_action",
    "record_sha256",
}
ATTENTION_EVENT_KINDS = {"raised", "resolved"}
ATTENTION_STATE_FIELDS = (
    "attention_reason",
    "attention_since",
    "last_safe_action",
    "recommended_human_action",
)
# Integration accounting (issue #532): the routes whose evidence may be linked to an integration
# record, the results a registered check may carry, and the shape of the ids and SHAs involved.
INTEGRATION_EVIDENCE_KINDS = ("ci", "local-qa", "resolver")
LOCAL_QA_CI_CONDITIONS = ("absent", "unavailable", "unusable")
INTEGRATION_EVIDENCE_RESULTS = tuple(IntegrationCheckResult)
INTEGRATION_RECORD_ID_PATTERN = re.compile(r"integration-[0-9a-f]{32}")
INTEGRATION_SHA_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
# The two sources of an integration record (``identity.source_kind``): the accepted publish of a
# ticket branch, or the head of an epic's ``integration/*`` branch and its pull request target
# (issue #1278). A record without the field is a publish record.
INTEGRATION_SOURCE_PUBLISH = "publish"
INTEGRATION_SOURCE_BRANCH = "integration-branch"
INTEGRATION_REFERENCE_MAX_CHARS = 2_048
# Issue #535: the ``verification`` marks only 'integration collect-ci' writes; a CI check linked by
# hand stays 'unverified' and never satisfies verification.
INTEGRATION_CI_COLLECTED = "collector-accepted"
INTEGRATION_CI_COLLECTED_FAILURE = "collector-failed"
MAX_CHECK_EVIDENCE_CHARS = 1_600
CONTINUATION_FACTS_FIELDS = {
    "dispatch_id",
    "remaining_definition_of_done",
    "risks",
    "dependencies",
}
TELEMETRY_FIELDS = {
    "dispatch_id",
    "session_kind",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "max_context_tokens",
    "tool_calls",
    "tool_output_bytes",
    "poll_turns",
    "restart_reason",
    "recorded_at",
}
TELEMETRY_SESSION_KINDS = ("worker", "coordinator")


SANDBOXES_REL = Path(".harness") / ".sandboxes"
SCRATCH_REL = SANDBOXES_REL / "scratch"
AGENT_INBOX_REL = SCRATCH_REL / "inbox"
REVIEW_CONTEXT_PREFIX = "review-context-"
# Coordinator state and tool sandboxes are runtime files: they never make a worktree dirty.
RUNTIME_PATH_PREFIXES = (f"{STATE_REL.as_posix()}/", f"{SANDBOXES_REL.as_posix()}/")
# Cyrillic in a brief means the coordinator leaked its own report language into an agent handoff.
NON_ENGLISH_BRIEF_PATTERN = re.compile(r"[\u0400-\u04FF\u0500-\u052F]")
