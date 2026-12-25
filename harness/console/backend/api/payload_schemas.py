"""Pydantic v2 schemas for paged WebSocket snapshot payloads.

Exported into ``ws-schema.json`` alongside the envelope types in ``schemas.py`` so
``harness/console/frontend/scripts/gen-protocol.mjs`` generates the canonical TypeScript types
for ``src/ws/contextMap.ts``, ``src/ws/ledger.ts``, and ``src/ws/repoMap.ts``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


# Pydantic's synthesized model signatures carry Any; waived only on schema model classes.
class _StrictPayload(BaseModel):  # type: ignore[explicit-any]
    model_config = ConfigDict(extra="forbid")


# -- context_package.map payload (kernel/context_map.py) -------------------------------------------

ContextMapSeedSource = Literal[
    "changed", "required", "preflight", "neighbour", "other", "memory"
]
ContextMapFileSeed = Literal["changed", "required", "preflight", "neighbour", "other"]
ContextMapGraphEdge = Literal["imports", "imported_by", "references", "referenced_by"]
ContextMapEdgeKind = Literal[
    "import", "unique-name-ref", "ambiguous-name-ref", "name-ref"
]
ContextMapEdgeConfidence = Literal["high", "medium", "low", "unknown"]
ContextMapExclusionReason = Literal["budget", "unreachable", "no-path"]


class ContextMapGraphVia(_StrictPayload):  # type: ignore[explicit-any]
    path: str
    edge: ContextMapGraphEdge
    kind: ContextMapEdgeKind
    confidence: ContextMapEdgeConfidence


class ContextMapSelection(_StrictPayload):  # type: ignore[explicit-any]
    policy_allowed: Annotated[int, Field(ge=0)] | None
    policy_excluded: Annotated[int, Field(ge=0)] | None
    repo_map_files: Annotated[int, Field(ge=0)] | None
    included: Annotated[int, Field(ge=0)] | None
    budget_excluded: Annotated[int, Field(ge=0)] | None
    unreachable: Annotated[int, Field(ge=0)] | None
    no_path: Annotated[int, Field(ge=0)] | None
    excluded_truncated: bool


class ContextMapGeneralComparison(_StrictPayload):  # type: ignore[explicit-any]
    commit: str
    tier: str
    built_at: str | None
    files: Annotated[int, Field(ge=0)]
    tokens: Annotated[int, Field(ge=0)]
    both: Annotated[int, Field(ge=0)]
    task_only: Annotated[int, Field(ge=0)]
    general_only: Annotated[int, Field(ge=0)]
    task_only_paths: list[str]
    general_only_paths: list[str]
    paths_truncated: bool


class ContextMapFile(_StrictPayload):  # type: ignore[explicit-any]
    path: str
    seed: ContextMapFileSeed | None
    reason: str | None
    via: ContextMapGraphVia | None
    utility_score: Annotated[int, Field(ge=1, le=10)] | None = None


class ContextMapStep(_StrictPayload):  # type: ignore[explicit-any]
    step: int
    files: list[ContextMapFile]


class ContextMapMemoryPointer(_StrictPayload):  # type: ignore[explicit-any]
    path: JsonValue
    source_type: JsonValue
    title: JsonValue
    inclusion_reason: JsonValue


class ContextMapOutsideEntry(_StrictPayload):  # type: ignore[explicit-any]
    path: str
    via: ContextMapGraphVia


class ContextMapExcludedEntry(_StrictPayload):  # type: ignore[explicit-any]
    path: str
    reason: ContextMapExclusionReason


class ContextMapEdgeConfidenceCounts(_StrictPayload):  # type: ignore[explicit-any]
    high: Annotated[int, Field(ge=0)]
    medium: Annotated[int, Field(ge=0)]
    low: Annotated[int, Field(ge=0)]
    unknown: Annotated[int, Field(ge=0)]


class ContextMapSeeds(_StrictPayload):  # type: ignore[explicit-any]
    changed: Annotated[int, Field(ge=0)] = 0
    required: Annotated[int, Field(ge=0)] = 0
    preflight: Annotated[int, Field(ge=0)] = 0
    neighbour: Annotated[int, Field(ge=0)] = 0
    other: Annotated[int, Field(ge=0)] = 0
    memory: Annotated[int, Field(ge=0)] = 0


class ContextMapMemory(_StrictPayload):  # type: ignore[explicit-any]
    status: str | None
    diagnostic: str | None
    pointers: list[ContextMapMemoryPointer]


class ContextMapBudgets(_StrictPayload):  # type: ignore[explicit-any]
    repo_map_max_tokens: Annotated[int, Field(ge=0)] | None
    repo_map_tokens: Annotated[int, Field(ge=0)] | None
    package_max_tokens: Annotated[int, Field(ge=0)] | None
    map_tokens: Annotated[int, Field(ge=0)]
    memory_tokens: Annotated[int, Field(ge=0)]
    package_tokens: JsonValue
    package_bytes: JsonValue
    symbol_graph_depth: Annotated[int, Field(ge=0)] | None
    memory_max_tokens: Annotated[int, Field(ge=0)] | None


class ContextMapPayload(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str | None
    dispatch_id: str | None
    role: str | None
    context_package_id: str | None
    base_commit: str | None
    candidate_commit: str | None
    created_at: str | None
    schema_version: JsonValue
    tier: str | None
    parser: str | None
    degradation_reason: str | None
    seeds: ContextMapSeeds
    steps: list[ContextMapStep]
    outside: list[ContextMapOutsideEntry]
    outside_truncated: bool
    edge_confidence: ContextMapEdgeConfidenceCounts
    selection: ContextMapSelection | None
    excluded: list[ContextMapExcludedEntry]
    general: ContextMapGeneralComparison | None
    related_tests: list[str]
    memory: ContextMapMemory
    budgets: ContextMapBudgets


# -- reports.snapshot / orchestration.snapshot / reports.timeline / reports.brief ------------------


class LedgerBatchSummary(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str
    ticket: str
    state: str
    created_at: str
    branch: str
    pr_created_at: str
    pr_url: str
    pr_state: str
    title: str = ""
    completed_at: str = ""


class LedgerReportHead(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    outcome: str
    reported_at: str
    has_risks: bool
    has_blockers: bool


class LedgerStageHead(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    state: str
    at: str
    report: str | None
    started_at: str
    heartbeat_at: str


class LedgerQaRun(_StrictPayload):  # type: ignore[explicit-any]
    artifact: str
    logged_at: str
    dispatch_id: str | None
    ticket: str
    outcome: str
    commands: list[tuple[str, int]]
    tail: list[str]
    total_lines: Annotated[int, Field(ge=0)]


class LedgerQaAttempt(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    stage: str
    failed_at: str
    message: str


class LedgerDispatchRole(_StrictPayload):  # type: ignore[explicit-any]
    role: str = ""


class LedgerPayload(_StrictPayload):  # type: ignore[explicit-any]
    version: Literal[2]
    batches: list[LedgerBatchSummary]
    reports: list[LedgerReportHead]
    stages: list[LedgerStageHead]
    qa_runs: list[LedgerQaRun]
    qa_attempts: list[LedgerQaAttempt]
    unavailable: str | None
    dispatches: dict[str, LedgerDispatchRole]


class LedgerReportRef(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    outcome: str
    has_blockers: bool


PublishVerdict = Literal["ready", "blocked", "unknown"]
EvidenceCellState = Literal["present", "stale", "missing", "none"]


class LedgerPublishEntry(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str
    ticket: str
    state: str
    branch: str
    candidate: str | None
    target: str | None
    integration_ref: str | None
    head: str | None
    head_matches: bool | None
    target_in_history: bool | None
    refusals: list[str]
    review: LedgerReportRef | None
    qa: LedgerReportRef | None
    pr_url: str
    pr_state: str
    verdict: PublishVerdict


class LedgerEvidenceRow(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str
    ticket: str
    developer: EvidenceCellState
    review: EvidenceCellState
    qa: EvidenceCellState
    qa_run: EvidenceCellState
    receipt: EvidenceCellState
    publish: EvidenceCellState


class ReportsSnapshotPayload(LedgerPayload):  # type: ignore[explicit-any]
    reports_kpi: dict[str, int | None]
    publish: list[LedgerPublishEntry]
    evidence: list[LedgerEvidenceRow]


LedgerFigure = int | None | list[int | None] | dict[str, int]
LedgerContainerState = Literal["running", "not-created", "stopped", "unknown"]


class LedgerAnalyticsPayload(_StrictPayload):  # type: ignore[explicit-any]
    flow: dict[str, LedgerFigure]
    quality: dict[str, LedgerFigure]
    runtime: dict[str, LedgerFigure]
    gates: dict[str, LedgerFigure]


class LedgerLockState(_StrictPayload):  # type: ignore[explicit-any]
    lock: dict[str, JsonValue] | None
    error: str | None


class LedgerDispatchContainer(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    kind: Literal["worker", "qa"]
    engine: str
    image: str
    stage_state: str
    state: LedgerContainerState


class LedgerContainerSnapshot(_StrictPayload):  # type: ignore[explicit-any]
    containers: list[LedgerDispatchContainer]
    counts: dict[str, Annotated[int, Field(ge=0)]]


class LedgerProgressSegment(_StrictPayload):  # type: ignore[explicit-any]
    role: str
    status: str
    attempts: Annotated[int, Field(ge=0)]


class LedgerHistoryBatch(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str
    ticket: str
    branch: str
    state: str
    created_at: str
    terminal: bool
    dispatches: Annotated[int, Field(ge=0)]
    open_dispatches: Annotated[int, Field(ge=0)]
    next_action: str
    progress: list[LedgerProgressSegment]


class LedgerBatchHistory(_StrictPayload):  # type: ignore[explicit-any]
    batches: list[LedgerHistoryBatch]
    unavailable: str


BugfixBaseRedTestResult = Literal["red", "green", "not-runnable", "unavailable"]
BugfixCandidateRedTestResult = Literal["green", "failed", "pending", "not-selected"]
BugfixPairSelection = Literal["full", "ticket-impact", "ticket-diff"]
BugfixReleaseGate = Literal[
    "not-applicable", "waiting", "awaiting-pair", "pair-recorded"
]


class BugfixBaseRedTest(_StrictPayload):  # type: ignore[explicit-any]
    result: BugfixBaseRedTestResult
    commit: str
    base_commit: str
    checked_at: str


class BugfixCandidateRedTest(_StrictPayload):  # type: ignore[explicit-any]
    result: BugfixCandidateRedTestResult
    commit: str
    qa_dispatch_id: str


class BugfixRedTest(_StrictPayload):  # type: ignore[explicit-any]
    test_id: str | None
    base: BugfixBaseRedTest | None
    candidate: BugfixCandidateRedTest | None


class BugfixRecordedPair(_StrictPayload):  # type: ignore[explicit-any]
    candidate_sha: str
    target_sha: str
    selection: BugfixPairSelection


class BugfixPair(_StrictPayload):  # type: ignore[explicit-any]
    required: BugfixPairSelection
    recorded: BugfixRecordedPair | None


class BugfixBatch(_StrictPayload):  # type: ignore[explicit-any]
    batch_id: str
    stage: str
    stages: list[str]
    target: str
    hotfix: bool
    qa_scope: str
    red_test: BugfixRedTest
    pair: BugfixPair
    release_gate: BugfixReleaseGate


class BugfixBatches(_StrictPayload):  # type: ignore[explicit-any]
    batches: list[BugfixBatch]
    unavailable: str


class OrchestrationSnapshotPayload(_StrictPayload):  # type: ignore[explicit-any]
    ledger: ReportsSnapshotPayload
    lock: LedgerLockState
    kpi: dict[str, int | None]
    analytics: LedgerAnalyticsPayload
    containers: LedgerContainerSnapshot | None
    history: LedgerBatchHistory
    bugfix: BugfixBatches


class LedgerTimelineEvent(_StrictPayload):  # type: ignore[explicit-any]
    at: str
    kind: str
    text: str
    role: str | None


class BatchTimelinePayload(_StrictPayload):  # type: ignore[explicit-any]
    batch: LedgerBatchSummary
    role_flow: list[str]
    events: list[LedgerTimelineEvent]


class DispatchBriefPayload(_StrictPayload):  # type: ignore[explicit-any]
    dispatch_id: str
    batch_id: str
    ticket: str
    role: str
    access: str
    purpose: str
    branch: str
    created_at: str
    objective: list[str]
    write_paths: list[str]
    allowed_paths: list[str]
    review_scope: list[str]
    prohibited_changes: list[str]
    verification_commands: list[str]
    required_gates: list[str]


# -- repo_map.snapshot payload (kernel/repo_map_coverage.py & repo_map_facts.py) -------------------

RepoMapSymbolKind = Literal[
    "function", "method", "class", "struct", "interface", "other"
]


class RepoMapFileEntry(_StrictPayload):  # type: ignore[explicit-any]
    path: str
    signatures: list[str] = Field(default_factory=list)
    parser_status: str = ""


class RepoMapEdgeEntry(_StrictPayload):  # type: ignore[explicit-any]
    source: str
    target: str
    kind: str
    confidence: str


class RepoMapDiagnosticEntry(_StrictPayload):  # type: ignore[explicit-any]
    code: str
    path: str


class RepoMapPayload(_StrictPayload):  # type: ignore[explicit-any]
    schema_version: Literal[1]
    commit: str
    tier: Literal["minimal", "full"]
    parser: str
    degradation_reason: str
    estimated_tokens: Annotated[int, Field(ge=0)]
    token_estimator_version: str
    parser_provenance: dict[str, JsonValue]
    files: list[RepoMapFileEntry]
    edges: list[RepoMapEdgeEntry]
    diagnostics: list[RepoMapDiagnosticEntry]


class GeneralMapFactsPayload(_StrictPayload):  # type: ignore[explicit-any]
    built_at: str | None
    policy_allowed: Annotated[int, Field(ge=0)] | None
    budget_excluded: Annotated[int, Field(ge=0)] | None
    policy_excluded: Annotated[int, Field(ge=0)] | None


class RepoMapMemoryDocument(_StrictPayload):  # type: ignore[explicit-any]
    source_type: str
    title: str
    status: str
    path: str
    source_hash: str


class RepoMapTierInfo(_StrictPayload):  # type: ignore[explicit-any]
    tier: str
    editable: bool
    reason: str


class RepoMapMemoryInfo(_StrictPayload):  # type: ignore[explicit-any]
    enabled: bool
    active: bool
    source_types: list[str]
    indexed: Annotated[int, Field(ge=0)] | None
    problem: str
    inactive: str
    top_k: Annotated[int, Field(ge=0)] | None
    max_tokens: Annotated[int, Field(ge=0)] | None
    documents: list[RepoMapMemoryDocument]
    by_source: dict[str, Annotated[int, Field(ge=0)]]


class RepoMapParsersInfo(_StrictPayload):  # type: ignore[explicit-any]
    registry: str
    pair: str | None
    source: str | None
    grammars: list[str]
    problem: str | None


class RepoMapCoverageInfo(_StrictPayload):  # type: ignore[explicit-any]
    source: Annotated[int, Field(ge=0)]
    docs: Annotated[int, Field(ge=0)]
    tests: Annotated[int, Field(ge=0)]
    excluded: Annotated[int, Field(ge=0)] | None


class RepoMapFactsPayload(_StrictPayload):  # type: ignore[explicit-any]
    head: str | None
    map: RepoMapPayload | None
    stale_map: RepoMapPayload | None
    tier: RepoMapTierInfo
    memory: RepoMapMemoryInfo
    parsers: RepoMapParsersInfo | None
    language_files: dict[str, Annotated[int, Field(ge=0)]]
    symbol_kinds: dict[str, list[RepoMapSymbolKind]] | None
    coverage: RepoMapCoverageInfo | None
    derived_commit: str | None
    general: GeneralMapFactsPayload | None


ConsolePagedPayload = (
    ContextMapPayload
    | LedgerPayload
    | ReportsSnapshotPayload
    | OrchestrationSnapshotPayload
    | BatchTimelinePayload
    | DispatchBriefPayload
    | RepoMapPayload
    | RepoMapFactsPayload
)
