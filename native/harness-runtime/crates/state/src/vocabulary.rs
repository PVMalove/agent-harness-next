//! The vocabularies and field sets of the file ledger that the import checks. `tests/orchestration/
//! test_runtime_store_canonical.py` fails when a list differs from its Python source in
//! `harness/orchestration/core/constants.py` and the modules that name it.

pub const BATCH_STATES: [&str; 10] = [
    "planned",
    "awaiting-approval",
    "active",
    "blocked",
    "failed",
    "completed",
    "not-required",
    "abandoned",
    "paused",
    "deleting",
];

pub const DISPATCH_STATES: [&str; 12] = [
    "proposed",
    "approved",
    "dispatched",
    "working",
    "blocked",
    "failed",
    "reported",
    "checkpointed",
    "rate_limited",
    "abandoned",
    "cancelled",
    "deleting",
];

/// `OPEN_DISPATCH_STATUSES`: the dispatch statuses that hold a batch open (ADR 0048, invariant
/// I2). A batch never moves to a state of `CLOSED_BATCH_STATES` while one of its dispatches keeps
/// one of them; `blocked` and `failed` do not hold a batch open.
pub const OPEN_DISPATCH_STATUSES: [&str; 6] = [
    "proposed",
    "approved",
    "dispatched",
    "working",
    "checkpointed",
    "rate_limited",
];

/// `TERMINAL_BATCH_STATES`: the closed states of a batch (ADR 0048, invariant I2).
pub const CLOSED_BATCH_STATES: [&str; 4] = ["completed", "not-required", "abandoned", "deleting"];

/// `DELETABLE_BATCH_STATES`: the only states a batch moves to `deleting` from (ADR 0048).
pub const DELETABLE_BATCH_STATES: [&str; 3] = ["completed", "not-required", "abandoned"];

/// `BATCH_WRITER_ROLES`: the roles a batch names as its `writer_role`.
pub const BATCH_WRITER_ROLES: [&str; 4] = [
    "developer",
    "database-migrations",
    "messaging-integration",
    "frontend-developer",
];

/// The values of the registry field `pipeline.role`: the names of the shipped role manifests.
pub const PIPELINE_ROLES: [&str; 16] = [
    "architect",
    "code-review",
    "conflict-resolver",
    "database-migrations",
    "developer",
    "diagnostician",
    "frontend-developer",
    "messaging-integration",
    "mutation-qa",
    "pr-preparation",
    "qa",
    "rebaser",
    "review-spec",
    "review-standards",
    "review-unslop",
    "verification",
];

/// `REQUIRED_GATES`: the gates a batch plan names in `required_gates`.
pub const REQUIRED_GATES: [&str; 4] = ["none", "review", "qa", "mutation-qa"];

/// `CARRIED_ITEM_SOURCES`: the kinds of source that raise a carried item.
pub const CARRIED_ITEM_SOURCES: [&str; 4] = [
    "coordinator-finding",
    "review-finding",
    "incomplete-item",
    "mutation-finding",
];

/// `BATCH_KINDS`: the kinds a batch names as its `kind` (ADR 0052, section 1). A batch without
/// `kind` is an ordinary batch.
pub const BATCH_KINDS: [&str; 1] = ["bugfix"];

/// `BugfixStage`: the stages of a bugfix batch, in their order (ADR 0052, section 1). A hotfix
/// target passes every stage; another target stops before `release-gate` (`bugfix::stages`).
pub const BUGFIX_STAGES: [&str; 8] = [
    "diagnose",
    "confirm-cause",
    "developer",
    "code-review",
    "changelog",
    "qa",
    "publish",
    "release-gate",
];

/// `BUGFIX_REWIND_STAGES`: the only stages a bugfix batch moves back to.
pub const BUGFIX_REWIND_STAGES: [&str; 3] = ["diagnose", "developer", "qa"];

/// `BUGFIX_QA_SCOPES`: the QA scopes of a bugfix batch.
pub const BUGFIX_QA_SCOPES: [&str; 2] = ["ticket-impact", "full"];

/// `BUGFIX_TARGET_PREFIXES`: the branch prefixes a bugfix target starts with.
pub const BUGFIX_TARGET_PREFIXES: [&str; 2] = ["integration/", "release/"];

/// `BUGFIX_STAGE_MOVES`: the moves of a bugfix stage.
pub const BUGFIX_STAGE_MOVES: [&str; 2] = ["advance", "rewind"];

/// `BUGFIX_FIELDS`: the fields of the `bugfix` object of a batch and its plan, sorted.
pub const BUGFIX_FIELDS: [&str; 2] = ["qa_scope", "target"];

/// `BUGFIX_ADVANCE_FIELDS`: the fields of `decision.bugfix_stage` for an advance, sorted.
pub const BUGFIX_ADVANCE_FIELDS: [&str; 3] = ["from_stage", "move", "to_stage"];

/// `BUGFIX_REWIND_FIELDS`: the fields of `decision.bugfix_stage` for a rewind, sorted.
pub const BUGFIX_REWIND_FIELDS: [&str; 6] = [
    "approved_at",
    "approved_by",
    "from_stage",
    "move",
    "reason",
    "to_stage",
];

/// `EXTENSION_FIELDS` of `core/scope.py`: the fields of one `scope_extensions` entry (issue
/// #1330, ADR 0045), sorted.
pub const EXTENSION_FIELDS: [&str; 7] = [
    "approved_at",
    "approved_by",
    "approver",
    "dispatch_id",
    "extended_at",
    "paths",
    "reason",
];

/// `RecoveryRoute`.
pub const RECOVERY_ROUTES: [&str; 19] = [
    "developer-retry",
    "same-candidate-rerun",
    "verification",
    "architect-retry",
    "abandon",
    "report-completion",
    "carry-over",
    "tooling-retry",
    "bypass-rerun",
    "narrowed-retry",
    "fix-forward",
    "rebase-fix-forward",
    "rebase",
    "supersede",
    "environmental-restart",
    "rewind",
    "accept-conditional",
    "scope-extension",
    "diagnose-retry",
];

/// `RetryReason`.
pub const RETRY_REASONS: [&str; 9] = [
    "verification-infrastructure",
    "transport",
    "context-pressure",
    "tooling",
    "block-bypass",
    "code",
    "requirements",
    "candidate-change",
    "unknown",
];

/// `CONTEXT_TELEMETRY_SOURCES`.
pub const CONTEXT_TELEMETRY_SOURCES: [&str; 3] = ["probe", "provider-usage", "runtime-adapter"];

/// `CONTEXT_PRESSURE_FIELDS`, sorted.
pub const CONTEXT_PRESSURE_FIELDS: [&str; 11] = [
    "action_required",
    "context_limit",
    "dispatch_id",
    "level",
    "observed_tokens",
    "pressure_id",
    "record_sha256",
    "recorded_at",
    "required_worker_action",
    "source",
    "warning_threshold",
];

/// `CARRIED_ITEM_RECORD_FIELDS`, sorted.
pub const CARRIED_ITEM_RECORD_FIELDS: [&str; 8] = [
    "attached_at",
    "attached_by",
    "expected_evidence",
    "files",
    "item_id",
    "record_sha256",
    "source",
    "summary",
];

/// `ATTENTION_REASONS`.
pub const ATTENTION_REASONS: [&str; 7] = [
    "operational-hold",
    "unknown-reason",
    "infrastructure-retry-repeated",
    "tooling-retry-repeated",
    "retry-queued-too-long",
    "stale-evidence",
    "stale-dispatch",
];

/// `ATTENTION_STATE_FIELDS`.
pub const ATTENTION_STATE_FIELDS: [&str; 4] = [
    "attention_reason",
    "attention_since",
    "last_safe_action",
    "recommended_human_action",
];

/// `ATTENTION_EVENT_KINDS`, sorted.
pub const ATTENTION_EVENT_KINDS: [&str; 2] = ["raised", "resolved"];

/// `AUTO_DECISION_KINDS`.
pub const AUTO_DECISION_KINDS: [&str; 5] = [
    "batch-approve",
    "dispatch",
    "continuation",
    "decision",
    "carry-over",
];

/// `AUTO_DECISION_FIELDS`, sorted.
pub const AUTO_DECISION_FIELDS: [&str; 8] = [
    "approved_at",
    "approved_by",
    "dispatch_id",
    "evidence",
    "kind",
    "rationale",
    "record_sha256",
    "sequence",
];

/// `AUTO_EVIDENCE_FIELDS` of the kind `batch-approve`, sorted.
pub const AUTO_EVIDENCE_BATCH_APPROVE: [&str; 3] = [
    "definition_of_done_items",
    "plan_sha256",
    "scope_preflight_status",
];

/// `AUTO_EVIDENCE_FIELDS` of the kind `dispatch`, sorted.
pub const AUTO_EVIDENCE_DISPATCH: [&str; 6] = [
    "brief_sha256",
    "lifted_milestones",
    "reason_category",
    "report_sha256",
    "route_preview",
    "transition_digest",
];

/// `AUTO_EVIDENCE_FIELDS` of the kind `continuation`, sorted.
pub const AUTO_EVIDENCE_CONTINUATION: [&str; 4] = [
    "checkpoint_id",
    "continuations_spent",
    "max_continuations",
    "trigger",
];

/// `AUTO_EVIDENCE_FIELDS` of the kind `decision`, sorted.
pub const AUTO_EVIDENCE_DECISION: [&str; 9] = [
    "accepted_risks",
    "basis",
    "bug_ticket",
    "carried_item_ids",
    "commit_plan_sha256",
    "decision",
    "reason_category",
    "report_sha256",
    "route_preview",
];

/// `AUTO_EVIDENCE_FIELDS` of the kind `carry-over`, sorted.
pub const AUTO_EVIDENCE_CARRY_OVER: [&str; 2] = ["carried_item_ids", "report_sha256"];

/// `AUTO_STOP_REASONS` of the category `budget-exhausted`.
pub const AUTO_STOP_BUDGET_EXHAUSTED: [&str; 8] = [
    "retry_policy.max_developer_retries",
    "continuation_policy.max_continuations",
    "continuation_policy.max_rate_limit_resumes",
    "attention_policy.max_infrastructure_retries",
    "tooling-retry-repeated",
    "narrowed-retry-repeated",
    "review-retry-repeated",
    "flow.max_visits",
];

/// `AUTO_STOP_REASONS` of the category `integrity-failure`.
pub const AUTO_STOP_INTEGRITY_FAILURE: [&str; 8] = [
    "runtime-unavailable",
    "stale",
    "model-mismatch",
    "worktree-mismatch",
    "harness-snapshot-changed",
    "deterministic-gate-failed",
    "ledger-validation-failed",
    "operational-hold",
];

/// `AUTO_STOP_REASONS` of the category `no-automatic-route`.
pub const AUTO_STOP_NO_AUTOMATIC_ROUTE: [&str; 13] = [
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
];

/// `AUTO_STOP_FIELDS`, sorted.
pub const AUTO_STOP_FIELDS: [&str; 6] = [
    "category",
    "detected_at",
    "detected_by",
    "evidence",
    "reason",
    "record_sha256",
];

/// `AUTO_REPORT_FIELDS`, sorted.
pub const AUTO_REPORT_FIELDS: [&str; 20] = [
    "accepted_risks",
    "batch_id",
    "branch",
    "budget",
    "candidate_commit",
    "commit_plan",
    "decisions",
    "dod_coverage",
    "findings",
    "next_human_action",
    "outcome",
    "qa",
    "record_sha256",
    "recorded_at",
    "retries",
    "review",
    "schema_version",
    "stop",
    "ticket",
    "unenforced_restrictions",
];

/// `EVENT_FIELDS` of a recovery event, sorted.
pub const RECOVERY_EVENT_FIELDS: [&str; 13] = [
    "approved_at",
    "approved_by",
    "before_state",
    "dispatch_id",
    "evidence",
    "kind",
    "next_action",
    "note",
    "record_sha256",
    "sequence",
    "snapshot_commit",
    "state",
    "transition_digest",
];

/// `FIELDS` of a startup evidence point, sorted.
pub const STARTUP_EVIDENCE_FIELDS: [&str; 7] = [
    "brief_sha256",
    "commit_sha",
    "dispatch_id",
    "record_sha256",
    "recorded_at",
    "scope_sha256",
    "worktree",
];

/// The keys of the `preserved_progress` evidence of a rewind, sorted.
pub const PRESERVED_PROGRESS_FIELDS: [&str; 7] = [
    "checkout",
    "files",
    "head_commit",
    "index_sha256",
    "snapshot_commit",
    "source_dispatch_id",
    "worktree_sha256",
];

/// `PLAN_FIELDS`: the fields a batch record and its immutable plan share.
pub const PLAN_FIELDS: [&str; 20] = [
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
];

/// The fields of `PLAN_FIELDS` that a plan written before the explicit scope, the scope
/// preflight, the runtime pin and the communication policy did not have: `LEGACY_PLAN_FIELDS` is
/// `PLAN_FIELDS` without them.
pub const PLAN_FIELDS_BEFORE_PIN: [&str; 4] = [
    "allowed_paths",
    "scope_preflight",
    "harness_runtime_sha256",
    "communication_policy",
];

/// `APPROVAL_POLICIES` of `harness/orchestration/contract.py`, sorted.
pub const APPROVAL_POLICIES: [&str; 5] =
    ["auto", "auto_pilot", "low_risk", "manual_all", "milestone"];

/// `AUTOPILOT_PROFILES` of `harness/orchestration/contract.py`.
pub const AUTOPILOT_PROFILES: [&str; 3] = ["dev", "stage", "prod"];

/// `AUTOPILOT_ON_TICKET_FAILURE` of `harness/orchestration/contract.py`.
pub const AUTOPILOT_ON_TICKET_FAILURE: [&str; 3] = ["stop", "defer", "skip"];

/// `AUTOPILOT_FINAL_PR_MODES` of `harness/orchestration/contract.py`.
pub const AUTOPILOT_FINAL_PR_MODES: [&str; 2] = ["draft", "ready"];

/// `AUTOPILOT_POLICY_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const AUTOPILOT_POLICY_FIELDS: [&str; 8] = [
    "auto_accept_risk_triggers",
    "budget_ceiling",
    "final_pr_mode",
    "max_fix_chain_steps",
    "on_ticket_failure",
    "platform_breaker",
    "profile",
    "veto_breaker_threshold",
];

/// `AUTOPILOT_PLATFORM_BREAKER_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const AUTOPILOT_PLATFORM_BREAKER_FIELDS: [&str; 3] =
    ["enabled", "failure_threshold", "window_seconds"];

/// `AUTOPILOT_BUDGET_CEILING_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const AUTOPILOT_BUDGET_CEILING_FIELDS: [&str; 3] =
    ["max_tickets", "max_total_dispatches", "max_wall_seconds"];

/// `CODE_REVIEW_REQUIRED_RISK_TRIGGERS` of `harness/orchestration/contract.py`, sorted.
pub const CODE_REVIEW_REQUIRED_RISK_TRIGGERS: [&str; 10] = [
    "api-public-contract",
    "authorization-security",
    "concurrency-retry",
    "data-migration",
    "message-schema-routing",
    "outbox",
    "queues",
    "retry-dlq",
    "schema-change",
    "transactions",
];

/// `LOGGING_LEVELS` of `harness/orchestration/contract.py`.
pub const LOGGING_LEVELS: [&str; 6] = [
    "Verbose",
    "Debug",
    "Information",
    "Warning",
    "Error",
    "Fatal",
];

/// `LOGGING_ENRICH_FIELDS` of `harness/orchestration/contract.py`.
pub const LOGGING_ENRICH_FIELDS: [&str; 7] = [
    "saga_id",
    "step_id",
    "epic_id",
    "batch_id",
    "dispatch_id",
    "ticket",
    "correlation_id",
];

/// `LOGGING_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const LOGGING_FIELDS: [&str; 5] = [
    "enrich",
    "minimum_level",
    "redact_secrets",
    "redirect_in_tui",
    "write_to",
];

/// `LOGGING_MINIMUM_LEVEL_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const LOGGING_MINIMUM_LEVEL_FIELDS: [&str; 2] = ["default", "override"];

/// `LOGGING_WRITE_TO_SINKS` of `harness/orchestration/contract.py`.
pub const LOGGING_WRITE_TO_SINKS: [&str; 2] = ["file", "sqlite"];

/// `LOGGING_FILE_SINK_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const LOGGING_FILE_SINK_FIELDS: [&str; 4] =
    ["enabled", "max_age", "max_size", "retained_files"];

/// `LOGGING_SQLITE_SINK_FIELDS` of `harness/orchestration/contract.py`, sorted.
pub const LOGGING_SQLITE_SINK_FIELDS: [&str; 3] = ["enabled", "max_rows", "retention_days"];
