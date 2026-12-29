/* Generated from harness/console/backend/api/ws-schema.json by scripts/gen-protocol.mjs.
   Do not edit: run `npm run gen:protocol` in harness/console/frontend. */

export type Path = string;
export type Problem = string | null;
export type Status = "current" | "outdated" | "missing";
export type Option = string;
export type Tradeoff = string;
/**
 * @maxItems 4
 */
export type Comparison =
  | []
  | [AdviceComparison]
  | [AdviceComparison, AdviceComparison]
  | [AdviceComparison, AdviceComparison, AdviceComparison]
  | [AdviceComparison, AdviceComparison, AdviceComparison, AdviceComparison];
export type Impact = string;
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JsonValue".
 */
export type JsonValue = unknown;
export type Why = string;
export type Id = string | number | null;
export type Ok = true;
export type Outcome = "advice";
export type Type = "advisor.ask";
export type V = 1;
export type File = "project.json" | "orchestration.json";
export type Id1 = string | number;
/**
 * @minItems 1
 * @maxItems 8
 */
export type Path1 =
  | [string]
  | [string, string]
  | [string, string, string]
  | [string, string, string, string]
  | [string, string, string, string, string]
  | [string, string, string, string, string, string]
  | [string, string, string, string, string, string, string]
  | [string, string, string, string, string, string, string, string];
export type Provider = "codex" | "claude" | "gemini";
export type Type1 = "advisor.ask";
export type Cancelled = boolean;
export type Id2 = string | number | null;
export type Ok1 = true;
export type Type2 = "advisor.cancel";
export type V1 = 1;
export type Id3 = string | number | null;
export type RequestId = string | number;
export type Type3 = "advisor.cancel";
export type Id4 = string | number | null;
export type Ok2 = true;
export type Authorized = boolean | null;
export type Found = boolean;
export type Message = string;
export type Provider1 = string;
export type Ready = boolean;
export type VersionSupported = boolean | null;
export type Type4 = "advisor.check";
export type V2 = 1;
export type Id5 = string | number | null;
export type Provider2 = "codex" | "claude" | "gemini";
export type Type5 = "advisor.check";
export type Cause = "refused" | "invalid" | "timeout" | "cancelled";
export type Id6 = string | number | null;
export type Ok3 = true;
export type Outcome1 = "fallback";
export type Reason = string;
export type Type6 = "advisor.ask";
export type V3 = 1;
export type BatchId = string;
export type DispatchId = string;
export type Kind = string;
export type ObservedAt = string;
export type Origin = "agent";
export type Role = string;
export type Source = "structured" | "plain" | "stages";
export type Structure = "available" | "unavailable";
export type Text = string;
export type Batch = string;
export type Id7 = string | number | null;
export type Type7 = "batch.commits";
export type BatchId1 = string;
export type Branch = string;
export type CompletedAt = string;
export type CreatedAt = string;
export type PrCreatedAt = string;
export type PrState = string;
export type PrUrl = string;
export type State = string;
export type Ticket = string;
export type Title = string;
export type At = string;
export type Kind1 = string;
export type Role1 = string | null;
export type Text1 = string;
export type Events = LedgerTimelineEvent[];
export type RoleFlow = string[];
export type DispatchId1 = string;
export type Id8 = string | number | null;
export type Type8 = "reports.brief";
export type BaseCommit = string;
export type CheckedAt = string;
export type Commit = string;
export type Result = "red" | "green" | "not-runnable" | "unavailable";
export type BatchId2 = string;
export type Hotfix = boolean;
export type CandidateSha = string;
export type Selection = "full" | "ticket-impact" | "ticket-diff";
export type TargetSha = string;
export type Required = "full" | "ticket-impact" | "ticket-diff";
export type QaScope = string;
export type Commit1 = string;
export type QaDispatchId = string;
export type Result1 = "green" | "failed" | "pending" | "not-selected";
export type TestId = string | null;
export type ReleaseGate = "not-applicable" | "waiting" | "awaiting-pair" | "pair-recorded";
export type Stage = string;
export type Stages = string[];
export type Target = string;
export type Batches = BugfixBatch[];
export type Unavailable = string;
export type Available = boolean;
export type CommandId = string;
export type ConfirmationReason = string | null;
export type Fields = CoordinatorInput[] | null;
export type Choices = string[] | null;
export type Default = string | null;
export type Dest = string;
export type Flag = string;
export type Help = string;
export type Repeatable = boolean;
export type Required1 = boolean;
export type TakesValue = boolean;
export type Inputs = string[];
export type NeedsConfirmation = boolean;
export type PlanRequired = boolean;
export type ReadOnly = boolean;
export type Reversibility =
  | "reversible"
  | "deletes-local-data"
  | "terminal-coordinator-action"
  | "external-change"
  | "overwrites-managed-files"
  | "downloads-files";
export type ReversibilityLabel = string;
export type Section =
  | "harness"
  | "diagnostics"
  | "repo-map"
  | "setup"
  | "configuration"
  | "memory"
  | "decisions"
  | "recovery"
  | "update"
  | "agent-activity";
export type Title1 = string;
export type TypedConfirmation = string | null;
export type Force = boolean;
export type Id9 = string | number | null;
export type Type9 = "configuration.snapshot";
export type Version = string | null;
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ConsolePagedPayload".
 */
export type ConsolePagedPayload =
  | ContextMapPayload
  | LedgerPayload
  | ReportsSnapshotPayload
  | OrchestrationSnapshotPayload
  | BatchTimelinePayload
  | DispatchBriefPayload
  | RepoMapPayload
  | RepoMapFactsPayload;
export type BaseCommit1 = string | null;
export type BatchId3 = string | null;
export type MapTokens = number;
export type MemoryMaxTokens = number | null;
export type MemoryTokens = number;
export type PackageMaxTokens = number | null;
export type RepoMapMaxTokens = number | null;
export type RepoMapTokens = number | null;
export type SymbolGraphDepth = number | null;
export type CandidateCommit = string | null;
export type ContextPackageId = string | null;
export type CreatedAt1 = string | null;
export type DegradationReason = string | null;
export type DispatchId2 = string | null;
export type High = number;
export type Low = number;
export type Medium = number;
export type Unknown = number;
export type Path2 = string;
export type Reason1 = "budget" | "unreachable" | "no-path";
export type Excluded = ContextMapExcludedEntry[];
export type Both = number;
export type BuiltAt = string | null;
export type Commit2 = string;
export type Files = number;
export type GeneralOnly = number;
export type GeneralOnlyPaths = string[];
export type PathsTruncated = boolean;
export type TaskOnly = number;
export type TaskOnlyPaths = string[];
export type Tier = string;
export type Tokens = number;
export type Diagnostic = string | null;
export type Pointers = ContextMapMemoryPointer[];
export type Status1 = string | null;
export type Path3 = string;
export type Confidence = "high" | "medium" | "low" | "unknown";
export type Edge = "imports" | "imported_by" | "references" | "referenced_by";
export type Kind2 = "import" | "unique-name-ref" | "ambiguous-name-ref" | "name-ref";
export type Path4 = string;
export type Outside = ContextMapOutsideEntry[];
export type OutsideTruncated = boolean;
export type Parser = string | null;
export type RelatedTests = string[];
export type Role2 = string | null;
export type Changed = number;
export type Memory = number;
export type Neighbour = number;
export type Other = number;
export type Preflight = number;
export type Required2 = number;
export type BudgetExcluded = number | null;
export type ExcludedTruncated = boolean;
export type Included = number | null;
export type NoPath = number | null;
export type PolicyAllowed = number | null;
export type PolicyExcluded = number | null;
export type RepoMapFiles = number | null;
export type Unreachable = number | null;
export type Path5 = string;
export type Reason2 = string | null;
export type Seed = ("changed" | "required" | "preflight" | "neighbour" | "other") | null;
export type UtilityScore = number | null;
export type Files1 = ContextMapFile[];
export type Step = number;
export type Steps = ContextMapStep[];
export type Tier1 = string | null;
export type Batches1 = LedgerBatchSummary[];
export type Role3 = string;
export type DispatchId3 = string;
export type FailedAt = string;
export type Message1 = string;
export type Stage1 = string;
export type QaAttempts = LedgerQaAttempt[];
export type Artifact = string;
export type Commands = [unknown, unknown][];
export type DispatchId4 = string | null;
export type LoggedAt = string;
export type Outcome2 = string;
export type Tail = string[];
export type Ticket1 = string;
export type TotalLines = number;
export type QaRuns = LedgerQaRun[];
export type BatchId4 = string;
export type DispatchId5 = string;
export type HasBlockers = boolean;
export type HasRisks = boolean;
export type Outcome3 = string;
export type ReportedAt = string;
export type Role4 = string;
export type Ticket2 = string;
export type Reports = LedgerReportHead[];
export type At1 = string;
export type BatchId5 = string;
export type DispatchId6 = string;
export type HeartbeatAt = string;
export type Report = string | null;
export type Role5 = string;
export type StartedAt = string;
export type State1 = string;
export type Ticket3 = string;
export type Stages1 = LedgerStageHead[];
export type Unavailable1 = string | null;
export type Version1 = 2;
export type Batches2 = LedgerBatchSummary[];
export type BatchId6 = string;
export type Developer = "present" | "stale" | "missing" | "none";
export type Publish = "present" | "stale" | "missing" | "none";
export type Qa = "present" | "stale" | "missing" | "none";
export type QaRun = "present" | "stale" | "missing" | "none";
export type Receipt = "present" | "stale" | "missing" | "none";
export type Review = "present" | "stale" | "missing" | "none";
export type Ticket4 = string;
export type Evidence = LedgerEvidenceRow[];
export type BatchId7 = string;
export type Branch1 = string;
export type Candidate = string | null;
export type Head = string | null;
export type HeadMatches = boolean | null;
export type IntegrationRef = string | null;
export type PrState1 = string;
export type PrUrl1 = string;
export type DispatchId7 = string;
export type HasBlockers1 = boolean;
export type Outcome4 = string;
export type Refusals = string[];
export type State2 = string;
export type Target1 = string | null;
export type TargetInHistory = boolean | null;
export type Ticket5 = string;
export type Verdict = "ready" | "blocked" | "unknown";
export type Publish1 = LedgerPublishEntry[];
export type QaAttempts1 = LedgerQaAttempt[];
export type QaRuns1 = LedgerQaRun[];
export type Reports1 = LedgerReportHead[];
export type Stages2 = LedgerStageHead[];
export type Unavailable2 = string | null;
export type Version2 = 2;
export type BatchId8 = string;
export type DispatchId8 = string;
export type Engine = string;
export type Image = string;
export type Kind3 = "worker" | "qa";
export type Role6 = string;
export type StageState = string;
export type State3 = "running" | "not-created" | "stopped" | "unknown";
export type Ticket6 = string;
export type Containers = LedgerDispatchContainer[];
export type BatchId9 = string;
export type Branch2 = string;
export type CreatedAt2 = string;
export type Dispatches2 = number;
export type NextAction = string;
export type OpenDispatches = number;
export type Attempts = number;
export type Role7 = string;
export type Status2 = string;
export type Progress = LedgerProgressSegment[];
export type State4 = string;
export type Terminal = boolean;
export type Ticket7 = string;
export type Batches3 = LedgerHistoryBatch[];
export type Unavailable3 = string;
export type Error = string | null;
export type Lock = {
  [k: string]: JsonValue;
} | null;
export type Access = string;
export type AllowedPaths = string[];
export type BatchId10 = string;
export type Branch3 = string;
export type CreatedAt3 = string;
export type DispatchId9 = string;
export type Objective = string[];
export type ProhibitedChanges = string[];
export type Purpose = string;
export type RequiredGates = string[];
export type ReviewScope = string[];
export type Role8 = string;
export type Ticket8 = string;
export type VerificationCommands = string[];
export type WritePaths = string[];
export type Commit3 = string;
export type DegradationReason1 = string;
export type Code = string;
export type Path6 = string;
export type Diagnostics = RepoMapDiagnosticEntry[];
export type Confidence1 = string;
export type Kind4 = string;
export type Source1 = string;
export type Target2 = string;
export type Edges = RepoMapEdgeEntry[];
export type EstimatedTokens = number;
export type ParserStatus = string;
export type Path7 = string;
export type Signatures = string[];
export type Files2 = RepoMapFileEntry[];
export type Parser1 = string;
export type SchemaVersion = 1;
export type Tier2 = "minimal" | "full";
export type TokenEstimatorVersion = string;
export type Docs = number;
export type Excluded1 = number | null;
export type Source2 = number;
export type Tests = number;
export type DerivedCommit = string | null;
export type BudgetExcluded1 = number | null;
export type BuiltAt1 = string | null;
export type PolicyAllowed1 = number | null;
export type PolicyExcluded1 = number | null;
export type Head1 = string | null;
export type Active = boolean;
export type Path8 = string;
export type SourceHash = string;
export type SourceType = string;
export type Status3 = string;
export type Title2 = string;
export type Documents = RepoMapMemoryDocument[];
export type Enabled = boolean;
export type Inactive = string;
export type Indexed = number | null;
export type MaxTokens = number | null;
export type Problem1 = string;
export type SourceTypes = string[];
export type TopK = number | null;
export type Grammars = string[];
export type Pair = string | null;
export type Problem2 = string | null;
export type Registry = string;
export type Source3 = string | null;
export type SymbolKinds = {
  [k: string]: ("function" | "method" | "class" | "struct" | "interface" | "other")[] | undefined;
} | null;
export type Editable = boolean;
export type Reason3 = string;
export type Tier3 = string;
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ConsoleReply".
 */
export type ConsoleReply =
  | ErrorReply
  | HomeSnapshotReply
  | HomeProblemsReply
  | JobListReply
  | JobCatalogReply
  | JobReply
  | DecisionsSnapshotReply
  | OrchestrationSourceReply
  | OrchestrationEventsReply
  | ScreenSnapshotReply
  | HarnessOverviewReply
  | FeaturesSnapshotReply
  | PagedReply
  | SnapshotPageReply
  | OrchestrationLockReply
  | WorkerStepsReply
  | WorkerContextReply
  | StepsRosterReply
  | StepsReply
  | AdvisorCheckReply
  | AdvisorAdviceReply
  | AdvisorFallbackReply
  | AdvisorCancelReply
  | LogsStateReply
  | LogsEntriesReply
  | LogsControlReply;
export type Code1 = string;
export type JobId = string | null;
export type Message2 = string;
export type Id10 = string | number | null;
export type Ok4 = false;
export type Type10 = string | null;
export type V4 = 1;
export type EventsPerMinute = number;
export type EventsTotalWindow = number;
export type LastEventAgeSeconds = number | null;
export type EventsPerMinute1 = number;
export type FailuresInWindow = number;
export type LastEventAgeSeconds1 = number | null;
export type LastFailureAgeSeconds = number | null;
export type LastSuccessAgeSeconds = number | null;
export type Link = "decision" | "typed" | "write" | "launch" | "audit" | "receipts";
export type Links = LinkActivityPayload[];
export type WindowSeconds = number;
export type AgeSeconds = number;
export type Cached = boolean;
export type Id11 = string | number | null;
export type Ok5 = true;
export type ProblemsSnapshotId = number | null;
export type Type11 = "home.snapshot";
export type V5 = 1;
export type Done = boolean;
export type Id12 = string | number | null;
export type Next = number;
export type Ok6 = true;
export type Text2 = string;
export type Type12 = "home.problems";
export type V6 = 1;
export type Id13 = string | number | null;
export type CommandId1 = string;
export type Cursor = number;
export type Done1 = boolean;
export type Error1 = string | null;
export type Id14 = string;
export type Mutating = boolean;
export type Phase = "running" | "completed" | "failed" | "cancelled";
export type Returncode = number | null;
export type Truncated = boolean;
export type Jobs = JobSummary[];
export type Ok7 = true;
export type Type13 = "job.list";
export type V7 = 1;
export type CancelReason = string;
export type Commands1 = CommandDescriptor[];
export type Id15 = string | number | null;
export type Ok8 = true;
export type Type14 = "job.catalog";
export type V8 = 1;
export type Id16 = string | number | null;
export type Ok9 = true;
export type Type15 = "job.start" | "job.get" | "job.subscribe" | "job.cancel";
export type V9 = 1;
export type Id17 = string | number | null;
export type Ok10 = true;
export type Type16 = "decisions.snapshot";
export type V10 = 1;
export type Cursor1 = string | null;
export type Id18 = string | number | null;
export type Kind5 = "source";
export type Ok11 = true;
export type Source4 = {
  [k: string]: JsonValue;
} | null;
export type Type17 = "orchestration.subscribe";
export type V11 = 1;
export type Cursor2 = string;
export type Events1 = JsonValue[];
export type Id19 = string | number | null;
export type Kind6 = "events";
export type Ok12 = true;
export type Type18 = "orchestration.subscribe";
export type V12 = 1;
export type AgeSeconds1 = number;
export type Cached1 = boolean;
export type Done2 = boolean;
export type Id20 = string | number | null;
export type Next1 = number;
export type Ok13 = true;
export type SnapshotId = number;
export type Text3 = string;
export type Type19 =
  | "reports.snapshot"
  | "orchestration.snapshot"
  | "recovery.snapshot"
  | "container_route.snapshot"
  | "recovery.view"
  | "container_route.view"
  | "task_board.specs"
  | "task_board.snapshot"
  | "diagnostics.snapshot"
  | "harness.snapshot"
  | "harness.maintenance"
  | "repo_map.snapshot"
  | "open_project.snapshot"
  | "help.snapshot"
  | "update_harness.snapshot"
  | "configuration.snapshot"
  | "fmea.snapshot"
  | "skill_profiles.snapshot"
  | "review_benchmark.snapshot";
export type V13 = 1;
export type Adapters = AdapterPayload[] | null;
export type AgeSeconds2 = number;
export type Cached2 = boolean;
export type CgroupDriver = string | null;
export type CgroupVersion = string | null;
export type Engine1 = string;
export type Images = number | null;
export type ImagesProblem = string | null;
export type InfoProblem = string | null;
export type Rootless = boolean | null;
export type Selinux = boolean | null;
export type Version3 = string | null;
export type Volumes = number | null;
export type VolumesProblem = string | null;
export type Drift = string;
export type DriftFiles = number | null;
export type Id21 = string | number | null;
export type Integrations = IntegrationPayload[] | null;
export type Cli = boolean | null;
export type Detail = string;
export type Kind7 = "runtime" | "tracker";
export type Name = string;
export type Status4 = "current" | "outdated" | "missing" | "unknown";
export type Ok14 = true;
export type PackageVersion = string;
export type Reason4 = string;
export type Revision = number | null;
export type State5 = "online" | "offline";
export type Capabilities = string[];
export type Installed = boolean;
export type InstalledVersion = string;
export type ManagedFiles = number;
export type Orchestration = boolean;
export type Skills = number;
export type UpdatedAt = string;
export type AuditRecords = number | null;
export type Authority = "file-ledger" | "runtime-store" | "none";
export type CutoverAt = string | null;
export type DbSchema = number | null;
export type Generation = string | null;
export type Reason5 = string;
export type Schema = number | null;
export type StartCommand = string;
export type Type20 = "harness.overview";
export type Batches4 = number;
export type Dispatches3 = number;
export type Reports2 = number;
export type Tickets = number;
export type Unavailable4 = string | null;
export type V14 = 1;
export type AgeSeconds3 = number;
export type Cached3 = boolean;
export type Category =
  "execution" | "roles" | "hooks" | "context" | "process" | "publication" | "capabilities" | "platform";
export type DependsOn = string[];
export type Description = string;
export type Id22 = string;
export type Name1 = string;
export type OffEffect = string;
export type RequiredBy = string[];
export type Detail1 = string;
export type State6 = "ok" | "warn" | "err";
export type Title3 = string;
export type Requirements = FeatureRequirement[];
export type File1 = "project.json" | "orchestration.json";
export type Path9 = string[];
export type Present = boolean;
export type Value = string | null;
export type Settings = FeatureSetting[];
export type Kind8 =
  "capabilities" | "hook" | "agent" | "project.json" | "orchestration.json" | "harness.lock" | "runtime";
export type Path10 = string;
export type Sources = FeatureSource[];
export type State7 = "working" | "partial" | "not_working" | "disabled";
export type StateReason = string;
export type Enabled1 = boolean;
export type File2 = "project.json" | "orchestration.json";
/**
 * @minItems 1
 */
export type Path11 = [string, ...string[]];
export type RequirementsAfter = FeatureRequirement[];
export type StateAfter = "working" | "partial" | "not_working" | "disabled";
export type Features = FeaturePayload[];
export type Id23 = string | number | null;
export type Ok15 = true;
export type TransactionPending = boolean;
export type Type21 = "features.snapshot";
export type V15 = 1;
export type Done3 = boolean;
export type Id24 = string | number | null;
export type Next2 = number;
export type Ok16 = true;
export type SnapshotId1 = number;
export type Text4 = string;
export type Type22 =
  | "reports.report"
  | "reports.brief"
  | "reports.timeline"
  | "update_harness.diff"
  | "batch.commits"
  | "context_package.map"
  | "review_benchmark.findings"
  | "review_benchmark.compare";
export type V16 = 1;
export type Done4 = boolean;
export type Id25 = string | number | null;
export type Next3 = number;
export type Ok17 = true;
export type Text5 = string;
export type Type23 = "snapshot.page";
export type V17 = 1;
export type Error2 = string | null;
export type Id26 = string | number | null;
export type Lock1 = {
  [k: string]: JsonValue;
} | null;
export type Ok18 = true;
export type Type24 = "orchestration.lock";
export type V18 = 1;
export type Id27 = string | number | null;
export type Ok19 = true;
export type DispatchId10 = string;
export type LastStepAgeSeconds = number | null;
export type Message3 = string;
export type More = boolean;
export type Offset = number;
export type Reason6 =
  ("no_log" | "log_missing" | "log_unreadable" | "log_outside_storage" | "log_unrecognised" | "qa_on_host") | null;
export type Reset = boolean;
export type Source5 = "structured" | "plain" | "stages" | "none";
export type State8 = "connected" | "waiting" | "unavailable";
export type Kind9 = string;
export type Text6 = string;
export type Steps1 = WorkerStep[];
export type Structure1 = "available" | "unavailable";
export type Type25 = "worker.steps" | "worker.subscribe";
export type V19 = 1;
export type AccessMode = string;
export type DispatchId11 = string;
export type Effort = string;
export type FailureError = string;
export type FailureKind = string;
export type Model = string;
export type Name2 = "Checkout" | "Git metadata" | "Ledger / inbox" | "Self-report";
export type State9 = "ok" | "fail" | "skipped";
export type Readiness = ReadinessCheck[];
export type Role9 = string;
export type Runtime1 = string;
export type RuntimeSessionId = string;
export type SnapshotCommit = string;
export type Worktree = string;
export type Id28 = string | number | null;
export type Ok20 = true;
export type Type26 = "worker.context";
export type V20 = 1;
export type BatchCreatedAt = string;
export type BatchDeletable = boolean;
export type BatchId11 = string;
export type BatchState = string;
export type Branch4 = string;
export type Commits = number | null;
export type Decision = string | null;
export type DispatchId12 = string;
export type ContainerId = string;
export type Deadline = string;
export type Engine2 = string;
export type ExitCode = number | null;
export type Image1 = string;
export type Kind10 = string;
export type ObservedAt1 = string;
export type OomKilled = boolean | null;
export type State10 = string;
export type StderrTail = string[];
export type StoppedBy = string;
export type Teardown = string;
export type LastEventAt = string;
export type CheckpointCount = number;
export type CheckpointId = string;
export type CommitSha = string;
export type CreatedAt4 = string;
export type Checkpoints = ObservedCheckpoint[];
export type HeartbeatAt1 = string;
export type Match = boolean;
export type ReportedAt1 = string;
export type ReportedModel = string;
export type StreamReason = "in_process";
export type Purpose1 = string;
export type Role10 = string;
export type Runtime2 = string;
export type Silent = boolean;
export type StartedAt1 = string;
export type State11 = string;
export type Ticket9 = string;
export type Dispatches4 = RosterDispatch[];
export type Id29 = string | number | null;
export type Kind11 = "roster";
export type Ok21 = true;
export type Orchestration1 = "available" | "unavailable";
export type Reset1 = boolean;
export type Type27 = "steps.subscribe";
export type V21 = 1;
export type Id30 = string | number | null;
export type Kind12 = "steps";
export type Ok22 = true;
export type ApprovedBy = string | null;
export type BatchId12 = string | null;
export type Category1 = string | null;
export type Decision1 = string | null;
export type DispatchId13 = string | null;
export type Event =
  | "batch.transition"
  | "dispatch.transition"
  | "gate.decision"
  | "qa.run"
  | "qa.attempt"
  | "auto.decision"
  | "auto.stop";
export type FromState = string | null;
export type Message4 = string;
export type NextRole = string | null;
export type ObservedAt2 = string;
export type Origin1 = "orchestration";
export type Outcome5 = string | null;
export type Role11 = string | null;
export type Seq = number;
export type Stage2 = string | null;
export type Ticket10 = string | null;
export type ToState = string | null;
export type Steps2 = (AgentStep | OrchestrationStep)[];
export type Type28 = "steps.subscribe";
export type V22 = 1;
export type Cursor3 = number;
export type Id31 = string | number | null;
export type Kind13 = "state";
export type Ok23 = true;
export type Paused = boolean;
export type RuntimeReason = string | null;
export type RuntimeSource = "available" | "unavailable";
export type Type29 = "logs.subscribe";
export type V23 = 1;
export type Cursor4 = number;
export type Dropped = number;
export type BatchId13 = string | null;
export type CorrelationId = string | null;
export type DispatchId14 = string | null;
export type EpicId = string | null;
export type Level = "Verbose" | "Debug" | "Information" | "Warning" | "Error" | "Fatal";
export type Message5 = string;
export type SagaId = string | null;
export type Seq1 = number;
export type Source6 = "console" | "runtime";
export type SourceContext = string;
export type StepId = string | null;
export type Ticket11 = string | null;
export type Timestamp = string;
export type Entries = LogEntryPayload[];
export type Id32 = string | number | null;
export type Kind14 = "entries";
export type Ok24 = true;
export type Type30 = "logs.subscribe";
export type V24 = 1;
export type Id33 = string | number | null;
export type Ok25 = true;
export type Paused1 = boolean;
export type Type31 = "logs.pause" | "logs.resume";
export type V25 = 1;
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ConsoleRequest".
 */
export type ConsoleRequest =
  | HomeSnapshotRequest
  | HomeProblemsRequest
  | JobStartRequest
  | JobGetRequest
  | JobSubscribeRequest
  | JobCancelRequest
  | JobListRequest
  | JobCatalogRequest
  | DecisionsSnapshotRequest
  | OrchestrationSubscribeRequest
  | ReportsSnapshotRequest
  | ReportRequest
  | BriefRequest
  | TimelineRequest
  | OrchestrationSnapshotRequest
  | OrchestrationLockRequest
  | RecoverySnapshotRequest
  | ContainerRouteSnapshotRequest
  | RecoveryViewRequest
  | ContainerRouteViewRequest
  | TaskBoardSpecsRequest
  | TaskBoardSnapshotRequest
  | DiagnosticsSnapshotRequest
  | HarnessSnapshotRequest
  | HarnessOverviewRequest
  | FeaturesSnapshotRequest
  | HarnessMaintenanceRequest
  | RepoMapSnapshotRequest
  | OpenProjectSnapshotRequest
  | HelpSnapshotRequest
  | UpdateHarnessSnapshotRequest
  | UpdateHarnessDiffRequest
  | ConfigurationSnapshotRequest
  | FmeaSnapshotRequest
  | SkillProfilesSnapshotRequest
  | ReviewBenchmarkSnapshotRequest
  | ReviewBenchmarkFindingsRequest
  | ReviewBenchmarkCompareRequest
  | BatchCommitsRequest
  | ContextMapRequest
  | AdvisorCheckRequest
  | AdvisorAskRequest
  | AdvisorCancelRequest
  | SnapshotPageRequest
  | WorkerStepsRequest
  | WorkerSubscribeRequest
  | WorkerContextRequest
  | StepsSubscribeRequest
  | LogsSubscribeRequest
  | LogsPauseRequest
  | LogsResumeRequest;
export type Force1 = boolean;
export type Id34 = string | number | null;
export type Online = boolean;
export type Type32 = "home.snapshot";
export type Id35 = string | number | null;
export type Offset1 = number;
export type SnapshotId2 = number;
export type Type33 = "home.problems";
export type Client = string;
export type CommandId2 = string;
export type Confirmation = string | null;
export type Confirmed = boolean;
export type Id36 = string | number | null;
export type PlanDigest = string | null;
export type Type34 = "job.start";
export type Cursor5 = number;
export type Id37 = string | number | null;
export type JobId1 = string;
export type Type35 = "job.get";
export type Cursor6 = number;
export type Id38 = string | number | null;
export type JobId2 = string;
export type Type36 = "job.subscribe";
export type Confirmed1 = boolean;
export type Id39 = string | number | null;
export type JobId3 = string;
export type Type37 = "job.cancel";
export type Id40 = string | number | null;
export type Type38 = "job.list";
export type Id41 = string | number | null;
export type Section1 =
  | "harness"
  | "diagnostics"
  | "repo-map"
  | "setup"
  | "configuration"
  | "memory"
  | "decisions"
  | "recovery"
  | "update"
  | "agent-activity";
export type Type39 = "job.catalog";
export type Id42 = string | number | null;
export type Type40 = "decisions.snapshot";
export type Cursor7 = string | null;
export type Id43 = string | number | null;
export type Type41 = "orchestration.subscribe";
export type Force2 = boolean;
export type Id44 = string | number | null;
export type Online1 = boolean;
export type Type42 = "reports.snapshot";
export type DispatchId15 = string;
export type Id45 = string | number | null;
export type Type43 = "reports.report";
export type BatchId14 = string;
export type Id46 = string | number | null;
export type Type44 = "reports.timeline";
export type Force3 = boolean;
export type Id47 = string | number | null;
export type Type45 = "orchestration.snapshot";
export type Id48 = string | number | null;
export type Type46 = "orchestration.lock";
export type Batch1 = string;
export type Force4 = boolean;
export type Id49 = string | number | null;
/**
 * @maxItems 32
 */
export type Skip = string[];
export type Type47 = "recovery.snapshot";
export type Batch2 = string;
export type Id50 = string | number | null;
export type Role12 = string;
export type Runtime3 = string;
export type Type48 = "container_route.snapshot";
export type Batch3 = string;
export type Force5 = boolean;
export type Id51 = string | number | null;
/**
 * @maxItems 32
 */
export type Skip1 = string[];
export type Type49 = "recovery.view";
export type Batch4 = string;
export type Id52 = string | number | null;
export type Role13 = string;
export type Runtime4 = string;
export type Type50 = "container_route.view";
export type Force6 = boolean;
export type Id53 = string | number | null;
export type Type51 = "task_board.specs";
export type Force7 = boolean;
export type Id54 = string | number | null;
export type Spec = string;
export type Type52 = "task_board.snapshot";
export type Force8 = boolean;
export type Id55 = string | number | null;
export type Online2 = boolean;
export type Type53 = "diagnostics.snapshot";
export type Force9 = boolean;
export type Id56 = string | number | null;
export type Type54 = "harness.snapshot";
export type Force10 = boolean;
export type Id57 = string | number | null;
export type Type55 = "harness.overview";
export type Force11 = boolean;
export type Id58 = string | number | null;
export type Type56 = "features.snapshot";
export type Force12 = boolean;
export type Id59 = string | number | null;
export type Type57 = "harness.maintenance";
export type Force13 = boolean;
export type Id60 = string | number | null;
export type Type58 = "repo_map.snapshot";
export type Force14 = boolean;
export type Id61 = string | number | null;
export type Type59 = "open_project.snapshot";
export type Id62 = string | number | null;
export type Language = "ru" | "en";
export type Type60 = "help.snapshot";
export type Force15 = boolean;
export type Id63 = string | number | null;
export type Type61 = "update_harness.snapshot";
export type Force16 = boolean;
export type Id64 = string | number | null;
export type Path12 = string;
export type Type62 = "update_harness.diff";
export type Force17 = boolean;
export type Id65 = string | number | null;
export type Type63 = "fmea.snapshot";
export type Force18 = boolean;
export type Id66 = string | number | null;
export type Type64 = "skill_profiles.snapshot";
export type Force19 = boolean;
export type Id67 = string | number | null;
export type Type65 = "review_benchmark.snapshot";
export type Id68 = string | number | null;
export type Run = string;
export type Type66 = "review_benchmark.findings";
export type Baseline = string;
export type Id69 = string | number | null;
export type Type67 = "review_benchmark.compare";
export type Variant = string;
export type Batch5 = string;
export type DispatchId16 = string;
export type Id70 = string | number | null;
export type Type68 = "context_package.map";
export type Id71 = string | number | null;
export type Offset2 = number;
export type SnapshotId3 = number;
export type Type69 = "snapshot.page";
export type DispatchId17 = string;
export type Id72 = string | number | null;
export type Offset3 = number;
export type Type70 = "worker.steps";
export type DispatchId18 = string;
export type Id73 = string | number | null;
export type Offset4 = number;
export type Type71 = "worker.subscribe";
export type DispatchId19 = string;
export type Id74 = string | number | null;
export type Type72 = "worker.context";
export type Id75 = string | number | null;
export type Type73 = "steps.subscribe";
export type Backlog = number;
export type BatchId15 = string | null;
export type CorrelationId1 = string | null;
export type Cursor8 = number | null;
export type DispatchId20 = string | null;
export type EpicId1 = string | null;
export type Id76 = string | number;
export type Level1 = ("Verbose" | "Debug" | "Information" | "Warning" | "Error" | "Fatal") | null;
export type SagaId1 = string | null;
export type Search = string | null;
export type Source7 = ("console" | "runtime") | null;
export type SourceContext1 = string | null;
export type StepId1 = string | null;
export type Ticket12 = string | null;
export type Type74 = "logs.subscribe";
export type Id77 = string | number | null;
export type RequestId1 = string | number;
export type Type75 = "logs.pause";
export type Id78 = string | number | null;
export type RequestId2 = string | number;
export type Type76 = "logs.resume";

/**
 * Text frames on /ws: one request object per frame, replies by id.
 */
export interface ConsoleWebSocketProtocol {
  [k: string]: unknown | undefined;
}
/**
 * One runtime adapter file of the installed capabilities.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdapterPayload".
 */
export interface AdapterPayload {
  path: Path;
  problem: Problem;
  status: Status;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdviceComparison".
 */
export interface AdviceComparison {
  option: Option;
  tradeoff: Tradeoff;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvicePayload".
 */
export interface AdvicePayload {
  comparison: Comparison;
  impact: Impact;
  value: JsonValue;
  why: Why;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorAdviceReply".
 */
export interface AdvisorAdviceReply {
  advice: AdvicePayload;
  id: Id;
  ok: Ok;
  outcome: Outcome;
  type: Type;
  v: V;
}
/**
 * Asks for advice about one parameter; only the file and path travel, never a value.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorAskRequest".
 */
export interface AdvisorAskRequest {
  file: File;
  id: Id1;
  path: Path1;
  provider: Provider;
  type: Type1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorCancelReply".
 */
export interface AdvisorCancelReply {
  cancelled: Cancelled;
  id: Id2;
  ok: Ok1;
  type: Type2;
  v: V1;
}
/**
 * Cancels an `advisor.ask` of the same connection.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorCancelRequest".
 */
export interface AdvisorCancelRequest {
  id?: Id3;
  request_id: RequestId;
  type: Type3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorCheckReply".
 */
export interface AdvisorCheckReply {
  id: Id4;
  ok: Ok2;
  status: CliStatusPayload;
  type: Type4;
  v: V2;
}
/**
 * What the CLI check learned; null for a stage it did not reach.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "CliStatusPayload".
 */
export interface CliStatusPayload {
  authorized: Authorized;
  found: Found;
  message: Message;
  provider: Provider1;
  ready: Ready;
  version_supported: VersionSupported;
}
/**
 * Checks CLI presence, version and login; never invokes a model.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorCheckRequest".
 */
export interface AdvisorCheckRequest {
  id?: Id5;
  provider: Provider2;
  type: Type5;
}
/**
 * No advice: the ordinary hints are shown and the draft does not change.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AdvisorFallbackReply".
 */
export interface AdvisorFallbackReply {
  cause: Cause;
  id: Id6;
  ok: Ok3;
  outcome: Outcome1;
  reason: Reason;
  type: Type6;
  v: V3;
}
/**
 * A visible worker step: kind and text only, never thinking, tool inputs or raw JSON.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "AgentStep".
 */
export interface AgentStep {
  batch_id: BatchId;
  dispatch_id: DispatchId;
  kind: Kind;
  observed_at: ObservedAt;
  origin: Origin;
  role: Role;
  source: Source;
  structure: Structure;
  text: Text;
}
/**
 * The commits of one batch; read on every request, so no `force`.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BatchCommitsRequest".
 */
export interface BatchCommitsRequest {
  batch: Batch;
  id?: Id7;
  type: Type7;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BatchTimelinePayload".
 */
export interface BatchTimelinePayload {
  batch: LedgerBatchSummary;
  events: Events;
  role_flow: RoleFlow;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerBatchSummary".
 */
export interface LedgerBatchSummary {
  batch_id: BatchId1;
  branch: Branch;
  completed_at?: CompletedAt;
  created_at: CreatedAt;
  pr_created_at: PrCreatedAt;
  pr_state: PrState;
  pr_url: PrUrl;
  state: State;
  ticket: Ticket;
  title?: Title;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerTimelineEvent".
 */
export interface LedgerTimelineEvent {
  at: At;
  kind: Kind1;
  role: Role1;
  text: Text1;
}
/**
 * The allowlisted brief of one dispatch, read from the cached ledger; no `force`.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BriefRequest".
 */
export interface BriefRequest {
  dispatch_id: DispatchId1;
  id?: Id8;
  type: Type8;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixBaseRedTest".
 */
export interface BugfixBaseRedTest {
  base_commit: BaseCommit;
  checked_at: CheckedAt;
  commit: Commit;
  result: Result;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixBatch".
 */
export interface BugfixBatch {
  batch_id: BatchId2;
  hotfix: Hotfix;
  pair: BugfixPair;
  qa_scope: QaScope;
  red_test: BugfixRedTest;
  release_gate: ReleaseGate;
  stage: Stage;
  stages: Stages;
  target: Target;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixPair".
 */
export interface BugfixPair {
  recorded: BugfixRecordedPair | null;
  required: Required;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixRecordedPair".
 */
export interface BugfixRecordedPair {
  candidate_sha: CandidateSha;
  selection: Selection;
  target_sha: TargetSha;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixRedTest".
 */
export interface BugfixRedTest {
  base: BugfixBaseRedTest | null;
  candidate: BugfixCandidateRedTest | null;
  test_id: TestId;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixCandidateRedTest".
 */
export interface BugfixCandidateRedTest {
  commit: Commit1;
  qa_dispatch_id: QaDispatchId;
  result: Result1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "BugfixBatches".
 */
export interface BugfixBatches {
  batches: Batches;
  unavailable: Unavailable;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "CommandDescriptor".
 */
export interface CommandDescriptor {
  available: Available;
  command_id: CommandId;
  confirmation_reason: ConfirmationReason;
  fields?: Fields;
  inputs: Inputs;
  needs_confirmation: NeedsConfirmation;
  plan_required: PlanRequired;
  read_only: ReadOnly;
  reversibility: Reversibility;
  reversibility_label: ReversibilityLabel;
  section: Section;
  title: Title1;
  typed_confirmation: TypedConfirmation;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "CoordinatorInput".
 */
export interface CoordinatorInput {
  choices: Choices;
  default: Default;
  dest: Dest;
  flag: Flag;
  help: Help;
  repeatable: Repeatable;
  required: Required1;
  takes_value: TakesValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ConfigurationSnapshotRequest".
 */
export interface ConfigurationSnapshotRequest {
  force?: Force;
  id?: Id9;
  type: Type9;
  version?: Version;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapPayload".
 */
export interface ContextMapPayload {
  base_commit: BaseCommit1;
  batch_id: BatchId3;
  budgets: ContextMapBudgets;
  candidate_commit: CandidateCommit;
  context_package_id: ContextPackageId;
  created_at: CreatedAt1;
  degradation_reason: DegradationReason;
  dispatch_id: DispatchId2;
  edge_confidence: ContextMapEdgeConfidenceCounts;
  excluded: Excluded;
  general: ContextMapGeneralComparison | null;
  memory: ContextMapMemory;
  outside: Outside;
  outside_truncated: OutsideTruncated;
  parser: Parser;
  related_tests: RelatedTests;
  role: Role2;
  schema_version: JsonValue;
  seeds: ContextMapSeeds;
  selection: ContextMapSelection | null;
  steps: Steps;
  tier: Tier1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapBudgets".
 */
export interface ContextMapBudgets {
  map_tokens: MapTokens;
  memory_max_tokens: MemoryMaxTokens;
  memory_tokens: MemoryTokens;
  package_bytes: JsonValue;
  package_max_tokens: PackageMaxTokens;
  package_tokens: JsonValue;
  repo_map_max_tokens: RepoMapMaxTokens;
  repo_map_tokens: RepoMapTokens;
  symbol_graph_depth: SymbolGraphDepth;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapEdgeConfidenceCounts".
 */
export interface ContextMapEdgeConfidenceCounts {
  high: High;
  low: Low;
  medium: Medium;
  unknown: Unknown;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapExcludedEntry".
 */
export interface ContextMapExcludedEntry {
  path: Path2;
  reason: Reason1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapGeneralComparison".
 */
export interface ContextMapGeneralComparison {
  both: Both;
  built_at: BuiltAt;
  commit: Commit2;
  files: Files;
  general_only: GeneralOnly;
  general_only_paths: GeneralOnlyPaths;
  paths_truncated: PathsTruncated;
  task_only: TaskOnly;
  task_only_paths: TaskOnlyPaths;
  tier: Tier;
  tokens: Tokens;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapMemory".
 */
export interface ContextMapMemory {
  diagnostic: Diagnostic;
  pointers: Pointers;
  status: Status1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapMemoryPointer".
 */
export interface ContextMapMemoryPointer {
  inclusion_reason: JsonValue;
  path: JsonValue;
  source_type: JsonValue;
  title: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapOutsideEntry".
 */
export interface ContextMapOutsideEntry {
  path: Path3;
  via: ContextMapGraphVia;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapGraphVia".
 */
export interface ContextMapGraphVia {
  confidence: Confidence;
  edge: Edge;
  kind: Kind2;
  path: Path4;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapSeeds".
 */
export interface ContextMapSeeds {
  changed?: Changed;
  memory?: Memory;
  neighbour?: Neighbour;
  other?: Other;
  preflight?: Preflight;
  required?: Required2;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapSelection".
 */
export interface ContextMapSelection {
  budget_excluded: BudgetExcluded;
  excluded_truncated: ExcludedTruncated;
  included: Included;
  no_path: NoPath;
  policy_allowed: PolicyAllowed;
  policy_excluded: PolicyExcluded;
  repo_map_files: RepoMapFiles;
  unreachable: Unreachable;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapStep".
 */
export interface ContextMapStep {
  files: Files1;
  step: Step;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapFile".
 */
export interface ContextMapFile {
  path: Path5;
  reason: Reason2;
  seed: Seed;
  utility_score?: UtilityScore;
  via: ContextMapGraphVia | null;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerPayload".
 */
export interface LedgerPayload {
  batches: Batches1;
  dispatches: Dispatches;
  qa_attempts: QaAttempts;
  qa_runs: QaRuns;
  reports: Reports;
  stages: Stages1;
  unavailable: Unavailable1;
  version: Version1;
}
export interface Dispatches {
  [k: string]: LedgerDispatchRole | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerDispatchRole".
 */
export interface LedgerDispatchRole {
  role?: Role3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerQaAttempt".
 */
export interface LedgerQaAttempt {
  dispatch_id: DispatchId3;
  failed_at: FailedAt;
  message: Message1;
  stage: Stage1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerQaRun".
 */
export interface LedgerQaRun {
  artifact: Artifact;
  commands: Commands;
  dispatch_id: DispatchId4;
  logged_at: LoggedAt;
  outcome: Outcome2;
  tail: Tail;
  ticket: Ticket1;
  total_lines: TotalLines;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerReportHead".
 */
export interface LedgerReportHead {
  batch_id: BatchId4;
  dispatch_id: DispatchId5;
  has_blockers: HasBlockers;
  has_risks: HasRisks;
  outcome: Outcome3;
  reported_at: ReportedAt;
  role: Role4;
  ticket: Ticket2;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerStageHead".
 */
export interface LedgerStageHead {
  at: At1;
  batch_id: BatchId5;
  dispatch_id: DispatchId6;
  heartbeat_at: HeartbeatAt;
  report: Report;
  role: Role5;
  started_at: StartedAt;
  state: State1;
  ticket: Ticket3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReportsSnapshotPayload".
 */
export interface ReportsSnapshotPayload {
  batches: Batches2;
  dispatches: Dispatches1;
  evidence: Evidence;
  publish: Publish1;
  qa_attempts: QaAttempts1;
  qa_runs: QaRuns1;
  reports: Reports1;
  reports_kpi: ReportsKpi;
  stages: Stages2;
  unavailable: Unavailable2;
  version: Version2;
}
export interface Dispatches1 {
  [k: string]: LedgerDispatchRole | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerEvidenceRow".
 */
export interface LedgerEvidenceRow {
  batch_id: BatchId6;
  developer: Developer;
  publish: Publish;
  qa: Qa;
  qa_run: QaRun;
  receipt: Receipt;
  review: Review;
  ticket: Ticket4;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerPublishEntry".
 */
export interface LedgerPublishEntry {
  batch_id: BatchId7;
  branch: Branch1;
  candidate: Candidate;
  head: Head;
  head_matches: HeadMatches;
  integration_ref: IntegrationRef;
  pr_state: PrState1;
  pr_url: PrUrl1;
  qa: LedgerReportRef | null;
  refusals: Refusals;
  review: LedgerReportRef | null;
  state: State2;
  target: Target1;
  target_in_history: TargetInHistory;
  ticket: Ticket5;
  verdict: Verdict;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerReportRef".
 */
export interface LedgerReportRef {
  dispatch_id: DispatchId7;
  has_blockers: HasBlockers1;
  outcome: Outcome4;
}
export interface ReportsKpi {
  [k: string]: (number | null) | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSnapshotPayload".
 */
export interface OrchestrationSnapshotPayload {
  analytics: LedgerAnalyticsPayload;
  bugfix: BugfixBatches;
  containers: LedgerContainerSnapshot | null;
  history: LedgerBatchHistory;
  kpi: Kpi;
  ledger: ReportsSnapshotPayload;
  lock: LedgerLockState;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerAnalyticsPayload".
 */
export interface LedgerAnalyticsPayload {
  flow: Flow;
  gates: Gates;
  quality: Quality;
  runtime: Runtime;
}
export interface Flow {
  [k: string]:
    | (
        | number
        | (number | null)[]
        | {
            [k: string]: number | undefined;
          }
        | null
      )
    | undefined;
}
export interface Gates {
  [k: string]:
    | (
        | number
        | (number | null)[]
        | {
            [k: string]: number | undefined;
          }
        | null
      )
    | undefined;
}
export interface Quality {
  [k: string]:
    | (
        | number
        | (number | null)[]
        | {
            [k: string]: number | undefined;
          }
        | null
      )
    | undefined;
}
export interface Runtime {
  [k: string]:
    | (
        | number
        | (number | null)[]
        | {
            [k: string]: number | undefined;
          }
        | null
      )
    | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerContainerSnapshot".
 */
export interface LedgerContainerSnapshot {
  containers: Containers;
  counts: Counts;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerDispatchContainer".
 */
export interface LedgerDispatchContainer {
  batch_id: BatchId8;
  dispatch_id: DispatchId8;
  engine: Engine;
  image: Image;
  kind: Kind3;
  role: Role6;
  stage_state: StageState;
  state: State3;
  ticket: Ticket6;
}
export interface Counts {
  [k: string]: number | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerBatchHistory".
 */
export interface LedgerBatchHistory {
  batches: Batches3;
  unavailable: Unavailable3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerHistoryBatch".
 */
export interface LedgerHistoryBatch {
  batch_id: BatchId9;
  branch: Branch2;
  created_at: CreatedAt2;
  dispatches: Dispatches2;
  next_action: NextAction;
  open_dispatches: OpenDispatches;
  progress: Progress;
  state: State4;
  terminal: Terminal;
  ticket: Ticket7;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerProgressSegment".
 */
export interface LedgerProgressSegment {
  attempts: Attempts;
  role: Role7;
  status: Status2;
}
export interface Kpi {
  [k: string]: (number | null) | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LedgerLockState".
 */
export interface LedgerLockState {
  error: Error;
  lock: Lock;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DispatchBriefPayload".
 */
export interface DispatchBriefPayload {
  access: Access;
  allowed_paths: AllowedPaths;
  batch_id: BatchId10;
  branch: Branch3;
  created_at: CreatedAt3;
  dispatch_id: DispatchId9;
  objective: Objective;
  prohibited_changes: ProhibitedChanges;
  purpose: Purpose;
  required_gates: RequiredGates;
  review_scope: ReviewScope;
  role: Role8;
  ticket: Ticket8;
  verification_commands: VerificationCommands;
  write_paths: WritePaths;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapPayload".
 */
export interface RepoMapPayload {
  commit: Commit3;
  degradation_reason: DegradationReason1;
  diagnostics: Diagnostics;
  edges: Edges;
  estimated_tokens: EstimatedTokens;
  files: Files2;
  parser: Parser1;
  parser_provenance: ParserProvenance;
  schema_version: SchemaVersion;
  tier: Tier2;
  token_estimator_version: TokenEstimatorVersion;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapDiagnosticEntry".
 */
export interface RepoMapDiagnosticEntry {
  code: Code;
  path: Path6;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapEdgeEntry".
 */
export interface RepoMapEdgeEntry {
  confidence: Confidence1;
  kind: Kind4;
  source: Source1;
  target: Target2;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapFileEntry".
 */
export interface RepoMapFileEntry {
  parser_status?: ParserStatus;
  path: Path7;
  signatures?: Signatures;
}
export interface ParserProvenance {
  [k: string]: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapFactsPayload".
 */
export interface RepoMapFactsPayload {
  coverage: RepoMapCoverageInfo | null;
  derived_commit: DerivedCommit;
  general: GeneralMapFactsPayload | null;
  head: Head1;
  language_files: LanguageFiles;
  map: RepoMapPayload | null;
  memory: RepoMapMemoryInfo;
  parsers: RepoMapParsersInfo | null;
  stale_map: RepoMapPayload | null;
  symbol_kinds: SymbolKinds;
  tier: RepoMapTierInfo;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapCoverageInfo".
 */
export interface RepoMapCoverageInfo {
  docs: Docs;
  excluded: Excluded1;
  source: Source2;
  tests: Tests;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "GeneralMapFactsPayload".
 */
export interface GeneralMapFactsPayload {
  budget_excluded: BudgetExcluded1;
  built_at: BuiltAt1;
  policy_allowed: PolicyAllowed1;
  policy_excluded: PolicyExcluded1;
}
export interface LanguageFiles {
  [k: string]: number | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapMemoryInfo".
 */
export interface RepoMapMemoryInfo {
  active: Active;
  by_source: BySource;
  documents: Documents;
  enabled: Enabled;
  inactive: Inactive;
  indexed: Indexed;
  max_tokens: MaxTokens;
  problem: Problem1;
  source_types: SourceTypes;
  top_k: TopK;
}
export interface BySource {
  [k: string]: number | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapMemoryDocument".
 */
export interface RepoMapMemoryDocument {
  path: Path8;
  source_hash: SourceHash;
  source_type: SourceType;
  status: Status3;
  title: Title2;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapParsersInfo".
 */
export interface RepoMapParsersInfo {
  grammars: Grammars;
  pair: Pair;
  problem: Problem2;
  registry: Registry;
  source: Source3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapTierInfo".
 */
export interface RepoMapTierInfo {
  editable: Editable;
  reason: Reason3;
  tier: Tier3;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ErrorReply".
 */
export interface ErrorReply {
  error: ErrorBody;
  id: Id10;
  ok: Ok4;
  type: Type10;
  v: V4;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ErrorBody".
 */
export interface ErrorBody {
  code: Code1;
  job_id?: JobId;
  message: Message2;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeSnapshotReply".
 */
export interface HomeSnapshotReply {
  activity?: HomeActivityPayload | null;
  age_seconds: AgeSeconds;
  cached: Cached;
  id: Id11;
  ok: Ok5;
  problems_snapshot_id?: ProblemsSnapshotId;
  snapshot: Snapshot;
  type: Type11;
  v: V5;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeActivityPayload".
 */
export interface HomeActivityPayload {
  events_per_minute: EventsPerMinute;
  events_total_window: EventsTotalWindow;
  last_event_age_seconds: LastEventAgeSeconds;
  links: Links;
  window_seconds: WindowSeconds;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LinkActivityPayload".
 */
export interface LinkActivityPayload {
  events_per_minute: EventsPerMinute1;
  failures_in_window: FailuresInWindow;
  last_event_age_seconds: LastEventAgeSeconds1;
  last_failure_age_seconds: LastFailureAgeSeconds;
  last_success_age_seconds: LastSuccessAgeSeconds;
  link: Link;
}
export interface Snapshot {
  [k: string]: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeProblemsReply".
 */
export interface HomeProblemsReply {
  done: Done;
  id: Id12;
  next: Next;
  ok: Ok6;
  text: Text2;
  type: Type12;
  v: V6;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobListReply".
 */
export interface JobListReply {
  id: Id13;
  jobs: Jobs;
  ok: Ok7;
  type: Type13;
  v: V7;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobSummary".
 */
export interface JobSummary {
  command_id: CommandId1;
  cursor: Cursor;
  done: Done1;
  error: Error1;
  id: Id14;
  mutating: Mutating;
  phase: Phase;
  returncode: Returncode;
  truncated: Truncated;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobCatalogReply".
 */
export interface JobCatalogReply {
  cancel_reason: CancelReason;
  commands: Commands1;
  id: Id15;
  ok: Ok8;
  type: Type14;
  v: V8;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobReply".
 */
export interface JobReply {
  id: Id16;
  job: Job;
  ok: Ok9;
  type: Type15;
  v: V9;
}
export interface Job {
  [k: string]: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DecisionsSnapshotReply".
 */
export interface DecisionsSnapshotReply {
  id: Id17;
  ok: Ok10;
  snapshot: Snapshot1;
  type: Type16;
  v: V10;
}
export interface Snapshot1 {
  [k: string]: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSourceReply".
 */
export interface OrchestrationSourceReply {
  cursor: Cursor1;
  id: Id18;
  kind: Kind5;
  ok: Ok11;
  source: Source4;
  type: Type17;
  v: V11;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationEventsReply".
 */
export interface OrchestrationEventsReply {
  cursor: Cursor2;
  events: Events1;
  id: Id19;
  kind: Kind6;
  ok: Ok12;
  type: Type18;
  v: V12;
}
/**
 * The first page of a screen snapshot's JSON text; `snapshot.page` reads the rest.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ScreenSnapshotReply".
 */
export interface ScreenSnapshotReply {
  age_seconds: AgeSeconds1;
  cached: Cached1;
  done: Done2;
  id: Id20;
  next: Next1;
  ok: Ok13;
  snapshot_id: SnapshotId;
  text: Text3;
  type: Type19;
  v: V13;
}
/**
 * The Harness state, the package version, the drift state and file count, the state store,
 * the runtime adapters (null: unreadable), the Claude Code, Codex and tracker adapters and the
 * runtime status (null: not collected), the container engine inventory (null: not collected) and
 * the pipeline usage.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessOverviewReply".
 */
export interface HarnessOverviewReply {
  adapters: Adapters;
  age_seconds: AgeSeconds2;
  cached: Cached2;
  containers: ContainersPayload | null;
  drift: Drift;
  drift_files: DriftFiles;
  id: Id21;
  integrations?: Integrations;
  ok: Ok14;
  package_version: PackageVersion;
  runtime?: RuntimeStatusPayload | null;
  state: HarnessStatePayload;
  store: StorePayload | null;
  type: Type20;
  usage: PipelineUsage;
  v: V14;
}
/**
 * The read-only inventory of the configured container engine; a fact a probe could not
 * give is null with the probe's reason beside it.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContainersPayload".
 */
export interface ContainersPayload {
  cgroup_driver: CgroupDriver;
  cgroup_version: CgroupVersion;
  engine: Engine1;
  images: Images;
  images_problem: ImagesProblem;
  info_problem: InfoProblem;
  rootless: Rootless;
  selinux: Selinux;
  version: Version3;
  volumes: Volumes;
  volumes_problem: VolumesProblem;
}
/**
 * One adapter of the Harness page: Claude Code or Codex (`runtime`: adapter files of the
 * installed capabilities, CLI on PATH) or the project tracker (`tracker`: CLI on PATH, null for
 * local work); nothing is checked online.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "IntegrationPayload".
 */
export interface IntegrationPayload {
  cli: Cli;
  detail: Detail;
  kind: Kind7;
  name: Name;
  status: Status4;
}
/**
 * Whether the project's runtime answered an empty `state.read` (2 s, never started), with its
 * store revision, or why it did not.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RuntimeStatusPayload".
 */
export interface RuntimeStatusPayload {
  reason: Reason4;
  revision: Revision;
  state: State5;
}
/**
 * What is installed in the project, read from `.harness/harness.lock`.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessStatePayload".
 */
export interface HarnessStatePayload {
  capabilities: Capabilities;
  installed: Installed;
  installed_version: InstalledVersion;
  managed_files: ManagedFiles;
  orchestration: Orchestration;
  skills: Skills;
  updated_at: UpdatedAt;
}
/**
 * The state authority read without the ledger lock; in the runtime-store epoch the audit count
 * comes from a bounded `state.validate` of the running runtime, `schema` is the `ledger.json`
 * pointer format version and `db_schema` is the SQLite `PRAGMA user_version` of `runtime.db`.
 * Unread facts are null and `reason` says why.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StorePayload".
 */
export interface StorePayload {
  audit_records: AuditRecords;
  authority: Authority;
  cutover_at: CutoverAt;
  db_schema?: DbSchema;
  generation: Generation;
  reason: Reason5;
  schema: Schema;
  start_command: StartCommand;
}
/**
 * Pipeline usage counted from the ledger; with `unavailable` every count is 0.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "PipelineUsage".
 */
export interface PipelineUsage {
  batches: Batches4;
  dispatches: Dispatches3;
  reports: Reports2;
  tickets: Tickets;
  unavailable: Unavailable4;
}
/**
 * The Harness feature registry of Diagnostics, the SHA-256 digests of the configuration
 * files it was read from (empty: missing file) and whether a configuration write is pending.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeaturesSnapshotReply".
 */
export interface FeaturesSnapshotReply {
  age_seconds: AgeSeconds3;
  cached: Cached3;
  config_digests: ConfigDigests;
  features: Features;
  id: Id23;
  ok: Ok15;
  transaction_pending: TransactionPending;
  type: Type21;
  v: V15;
}
export interface ConfigDigests {
  [k: string]: string | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeaturePayload".
 */
export interface FeaturePayload {
  category: Category;
  depends_on: DependsOn;
  description: Description;
  id: Id22;
  name: Name1;
  off_effect: OffEffect;
  required_by: RequiredBy;
  requirements: Requirements;
  settings: Settings;
  sources: Sources;
  state: State7;
  state_reason: StateReason;
  toggle: FeatureToggle | null;
}
/**
 * One readiness requirement: a Russian title, its level and the paths or values behind it.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureRequirement".
 */
export interface FeatureRequirement {
  detail: Detail1;
  state: State6;
  title: Title3;
}
/**
 * One configuration key the feature reads: its masked value as compact JSON clipped to 120
 * characters, or the default text (null: none) when the key is absent.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureSetting".
 */
export interface FeatureSetting {
  file: File1;
  path: Path9;
  present: Present;
  value: Value;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureSource".
 */
export interface FeatureSource {
  kind: Kind8;
  path: Path10;
}
/**
 * The boolean configuration key that switches the feature, its current value and the
 * kernel's forecast: the state and requirements of the feature once the key is flipped.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureToggle".
 */
export interface FeatureToggle {
  enabled: Enabled1;
  file: File2;
  path: Path11;
  requirements_after: RequirementsAfter;
  state_after: StateAfter;
}
/**
 * The first page of a report body, a dispatch brief, a batch chronology, an update diff,
 * the commits of a batch, the repo map of a Context Package, or the findings or the comparison
 * of Review benchmark runs as JSON text.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "PagedReply".
 */
export interface PagedReply {
  done: Done3;
  id: Id24;
  next: Next2;
  ok: Ok16;
  snapshot_id: SnapshotId1;
  text: Text4;
  type: Type22;
  v: V16;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "SnapshotPageReply".
 */
export interface SnapshotPageReply {
  done: Done4;
  id: Id25;
  next: Next3;
  ok: Ok17;
  text: Text5;
  type: Type23;
  v: V17;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationLockReply".
 */
export interface OrchestrationLockReply {
  error: Error2;
  id: Id26;
  lock: Lock1;
  ok: Ok18;
  type: Type24;
  v: V18;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStepsReply".
 */
export interface WorkerStepsReply {
  id: Id27;
  ok: Ok19;
  page: WorkerStepsPage;
  type: Type25;
  v: V19;
}
/**
 * Allowlisted worker steps from a log byte offset; never thinking, tool inputs or raw JSON.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStepsPage".
 */
export interface WorkerStepsPage {
  dispatch_id: DispatchId10;
  last_step_age_seconds: LastStepAgeSeconds;
  message: Message3;
  more: More;
  offset: Offset;
  reason: Reason6;
  reset: Reset;
  source: Source5;
  state: State8;
  steps: Steps1;
  structure: Structure1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStep".
 */
export interface WorkerStep {
  kind: Kind9;
  text: Text6;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerContextReply".
 */
export interface WorkerContextReply {
  context: WorkerContextView;
  id: Id28;
  ok: Ok20;
  type: Type26;
  v: V20;
}
/**
 * The launch facts and environment checks of one dispatch, the «Доступы» tab (#1388); ""
 * for a fact the ledger does not record. The worktree is its directory name, never a path;
 * `failure_error` is redacted.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerContextView".
 */
export interface WorkerContextView {
  access_mode: AccessMode;
  dispatch_id: DispatchId11;
  effort: Effort;
  failure_error: FailureError;
  failure_kind: FailureKind;
  model: Model;
  readiness: Readiness;
  role: Role9;
  runtime: Runtime1;
  runtime_session_id: RuntimeSessionId;
  snapshot_commit: SnapshotCommit;
  worktree: Worktree;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReadinessCheck".
 */
export interface ReadinessCheck {
  name: Name2;
  state: State9;
}
/**
 * The dispatches the live step list knows; `reset` drops the steps the client holds.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsRosterReply".
 */
export interface StepsRosterReply {
  dispatches: Dispatches4;
  id: Id29;
  kind: Kind11;
  ok: Ok21;
  orchestration: Orchestration1;
  reset: Reset1;
  type: Type27;
  v: V21;
}
/**
 * A dispatch of the journal view; its timing is "" until read, `last_event_at` of a
 * dispatch that is not live is when it ended, and `silent` is true for a live dispatch only.
 * The observation is set for an in-process dispatch only (null otherwise).
 * `purpose` is `work` or `publish` once its record was read; `execution` is set for a
 * dispatch whose execution the runtime supervises. `batch_created_at` is when the batch was
 * created ("" until the journal view carries it); the roster lists tasks by descending ticket
 * number and the batches of one task from newest to oldest. `batch_deletable` is true when the
 * coordinator accepts `batch mark-delete` for the batch; a dispatch marked for deletion is not
 * listed. `runtime` is the `resolved_runtime` of the dispatch record ("" until read).
 * `commits` is the number of commits the dispatch authored on the batch branch, as
 * `batch.commits` counts them; null until counted or when the batch cannot be read.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RosterDispatch".
 */
export interface RosterDispatch {
  batch_created_at: BatchCreatedAt;
  batch_deletable: BatchDeletable;
  batch_id: BatchId11;
  batch_state: BatchState;
  branch: Branch4;
  commits: Commits;
  decision?: Decision;
  dispatch_id: DispatchId12;
  execution: ExecutionSummary | null;
  last_event_at: LastEventAt;
  observation: InProcessObservation | null;
  purpose: Purpose1;
  role: Role10;
  runtime: Runtime2;
  silent: Silent;
  started_at: StartedAt1;
  state: State11;
  ticket: Ticket9;
}
/**
 * What the runtime observes of a supervised execution, a process or a container; a field
 * the runtime did not report is "" or null. `stderr_tail` is redacted.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ExecutionSummary".
 */
export interface ExecutionSummary {
  container_id: ContainerId;
  deadline: Deadline;
  engine: Engine2;
  exit_code: ExitCode;
  image: Image1;
  kind: Kind10;
  observed_at: ObservedAt1;
  oom_killed: OomKilled;
  state: State10;
  stderr_tail: StderrTail;
  stopped_by: StoppedBy;
  teardown: Teardown;
}
/**
 * The ledger facts of an in-process worker, which has no step stream; `checkpoints` holds
 * the newest of the `checkpoint_count` it recorded.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "InProcessObservation".
 */
export interface InProcessObservation {
  checkpoint_count: CheckpointCount;
  checkpoints: Checkpoints;
  heartbeat_at: HeartbeatAt1;
  self_report: ObservedSelfReport | null;
  stream_reason: StreamReason;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ObservedCheckpoint".
 */
export interface ObservedCheckpoint {
  checkpoint_id: CheckpointId;
  commit_sha: CommitSha;
  created_at: CreatedAt4;
}
/**
 * The model an in-process worker reported for itself.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ObservedSelfReport".
 */
export interface ObservedSelfReport {
  match: Match;
  reported_at: ReportedAt1;
  reported_model: ReportedModel;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsReply".
 */
export interface StepsReply {
  id: Id30;
  kind: Kind12;
  ok: Ok22;
  steps: Steps2;
  type: Type28;
  v: V22;
}
/**
 * An orchestration event with the allowlisted fields its text needs.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationStep".
 */
export interface OrchestrationStep {
  approved_by: ApprovedBy;
  batch_id: BatchId12;
  category: Category1;
  decision: Decision1;
  dispatch_id: DispatchId13;
  event: Event;
  from_state: FromState;
  message: Message4;
  next_role: NextRole;
  observed_at: ObservedAt2;
  origin: Origin1;
  outcome: Outcome5;
  role: Role11;
  seq: Seq;
  stage: Stage2;
  ticket: Ticket10;
  to_state: ToState;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsStateReply".
 */
export interface LogsStateReply {
  cursor: Cursor3;
  id: Id31;
  kind: Kind13;
  ok: Ok23;
  paused: Paused;
  runtime_reason: RuntimeReason;
  runtime_source: RuntimeSource;
  type: Type29;
  v: V23;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsEntriesReply".
 */
export interface LogsEntriesReply {
  cursor: Cursor4;
  dropped: Dropped;
  entries: Entries;
  id: Id32;
  kind: Kind14;
  ok: Ok24;
  type: Type30;
  v: V24;
}
/**
 * One redacted structured log entry from the console server or ``harness-runtime``.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogEntryPayload".
 */
export interface LogEntryPayload {
  batch_id: BatchId13;
  correlation_id: CorrelationId;
  dispatch_id: DispatchId14;
  epic_id: EpicId;
  level: Level;
  message: Message5;
  properties: Properties;
  saga_id: SagaId;
  seq: Seq1;
  source: Source6;
  source_context: SourceContext;
  step_id: StepId;
  ticket: Ticket11;
  timestamp: Timestamp;
}
export interface Properties {
  [k: string]: (string | number | boolean | null) | undefined;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsControlReply".
 */
export interface LogsControlReply {
  id: Id33;
  ok: Ok25;
  paused: Paused1;
  type: Type31;
  v: V25;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeSnapshotRequest".
 */
export interface HomeSnapshotRequest {
  force?: Force1;
  id?: Id34;
  online?: Online;
  type: Type32;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeProblemsRequest".
 */
export interface HomeProblemsRequest {
  id?: Id35;
  offset: Offset1;
  snapshot_id: SnapshotId2;
  type: Type33;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobStartRequest".
 */
export interface JobStartRequest {
  client?: Client;
  command_id: CommandId2;
  confirmation?: Confirmation;
  confirmed?: Confirmed;
  id?: Id36;
  plan_digest?: PlanDigest;
  type: Type34;
  values?: Values;
}
export interface Values {
  [k: string]: JsonValue;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobGetRequest".
 */
export interface JobGetRequest {
  cursor?: Cursor5;
  id?: Id37;
  job_id: JobId1;
  type: Type35;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobSubscribeRequest".
 */
export interface JobSubscribeRequest {
  cursor?: Cursor6;
  id?: Id38;
  job_id: JobId2;
  type: Type36;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobCancelRequest".
 */
export interface JobCancelRequest {
  confirmed?: Confirmed1;
  id?: Id39;
  job_id: JobId3;
  type: Type37;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobListRequest".
 */
export interface JobListRequest {
  id?: Id40;
  type: Type38;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobCatalogRequest".
 */
export interface JobCatalogRequest {
  id?: Id41;
  section: Section1;
  type: Type39;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DecisionsSnapshotRequest".
 */
export interface DecisionsSnapshotRequest {
  id?: Id42;
  type: Type40;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSubscribeRequest".
 */
export interface OrchestrationSubscribeRequest {
  cursor?: Cursor7;
  id?: Id43;
  type: Type41;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReportsSnapshotRequest".
 */
export interface ReportsSnapshotRequest {
  force?: Force2;
  id?: Id44;
  online?: Online1;
  type: Type42;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReportRequest".
 */
export interface ReportRequest {
  dispatch_id: DispatchId15;
  id?: Id45;
  type: Type43;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TimelineRequest".
 */
export interface TimelineRequest {
  batch_id: BatchId14;
  id?: Id46;
  type: Type44;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSnapshotRequest".
 */
export interface OrchestrationSnapshotRequest {
  force?: Force3;
  id?: Id47;
  type: Type45;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationLockRequest".
 */
export interface OrchestrationLockRequest {
  id?: Id48;
  type: Type46;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RecoverySnapshotRequest".
 */
export interface RecoverySnapshotRequest {
  batch?: Batch1;
  force?: Force4;
  id?: Id49;
  skip?: Skip;
  type: Type47;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContainerRouteSnapshotRequest".
 */
export interface ContainerRouteSnapshotRequest {
  batch?: Batch2;
  id?: Id50;
  role?: Role12;
  runtime?: Runtime3;
  type: Type48;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RecoveryViewRequest".
 */
export interface RecoveryViewRequest {
  batch?: Batch3;
  force?: Force5;
  id?: Id51;
  skip?: Skip1;
  type: Type49;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContainerRouteViewRequest".
 */
export interface ContainerRouteViewRequest {
  batch?: Batch4;
  id?: Id52;
  role?: Role13;
  runtime?: Runtime4;
  type: Type50;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TaskBoardSpecsRequest".
 */
export interface TaskBoardSpecsRequest {
  force?: Force6;
  id?: Id53;
  type: Type51;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TaskBoardSnapshotRequest".
 */
export interface TaskBoardSnapshotRequest {
  force?: Force7;
  id?: Id54;
  spec: Spec;
  type: Type52;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DiagnosticsSnapshotRequest".
 */
export interface DiagnosticsSnapshotRequest {
  force?: Force8;
  id?: Id55;
  online?: Online2;
  type: Type53;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessSnapshotRequest".
 */
export interface HarnessSnapshotRequest {
  force?: Force9;
  id?: Id56;
  type: Type54;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessOverviewRequest".
 */
export interface HarnessOverviewRequest {
  force?: Force10;
  id?: Id57;
  type: Type55;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeaturesSnapshotRequest".
 */
export interface FeaturesSnapshotRequest {
  force?: Force11;
  id?: Id58;
  type: Type56;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessMaintenanceRequest".
 */
export interface HarnessMaintenanceRequest {
  force?: Force12;
  id?: Id59;
  type: Type57;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapSnapshotRequest".
 */
export interface RepoMapSnapshotRequest {
  force?: Force13;
  id?: Id60;
  type: Type58;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OpenProjectSnapshotRequest".
 */
export interface OpenProjectSnapshotRequest {
  force?: Force14;
  id?: Id61;
  type: Type59;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HelpSnapshotRequest".
 */
export interface HelpSnapshotRequest {
  id?: Id62;
  language: Language;
  type: Type60;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "UpdateHarnessSnapshotRequest".
 */
export interface UpdateHarnessSnapshotRequest {
  force?: Force15;
  id?: Id63;
  type: Type61;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "UpdateHarnessDiffRequest".
 */
export interface UpdateHarnessDiffRequest {
  force?: Force16;
  id?: Id64;
  path: Path12;
  type: Type62;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FmeaSnapshotRequest".
 */
export interface FmeaSnapshotRequest {
  force?: Force17;
  id?: Id65;
  type: Type63;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "SkillProfilesSnapshotRequest".
 */
export interface SkillProfilesSnapshotRequest {
  force?: Force18;
  id?: Id66;
  type: Type64;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReviewBenchmarkSnapshotRequest".
 */
export interface ReviewBenchmarkSnapshotRequest {
  force?: Force19;
  id?: Id67;
  type: Type65;
}
/**
 * The unique findings of one run; read on every request, so no `force`.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReviewBenchmarkFindingsRequest".
 */
export interface ReviewBenchmarkFindingsRequest {
  id?: Id68;
  run: Run;
  type: Type66;
}
/**
 * The `variant` run against the `baseline` run; different corpora are refused in the reply.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReviewBenchmarkCompareRequest".
 */
export interface ReviewBenchmarkCompareRequest {
  baseline: Baseline;
  id?: Id69;
  type: Type67;
  variant: Variant;
}
/**
 * The repo map of a Context Package of `batch`: the one of `dispatch_id`, or the newest
 * package of the batch when `dispatch_id` is empty or absent.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContextMapRequest".
 */
export interface ContextMapRequest {
  batch: Batch5;
  dispatch_id?: DispatchId16;
  id?: Id70;
  type: Type68;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "SnapshotPageRequest".
 */
export interface SnapshotPageRequest {
  id?: Id71;
  offset: Offset2;
  snapshot_id: SnapshotId3;
  type: Type69;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStepsRequest".
 */
export interface WorkerStepsRequest {
  dispatch_id: DispatchId17;
  id?: Id72;
  offset: Offset3;
  type: Type70;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerSubscribeRequest".
 */
export interface WorkerSubscribeRequest {
  dispatch_id: DispatchId18;
  id?: Id73;
  offset?: Offset4;
  type: Type71;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerContextRequest".
 */
export interface WorkerContextRequest {
  dispatch_id: DispatchId19;
  id?: Id74;
  type: Type72;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsSubscribeRequest".
 */
export interface StepsSubscribeRequest {
  id?: Id75;
  type: Type73;
}
/**
 * Subscribe to the structured console and runtime log stream with server-side filtering.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsSubscribeRequest".
 */
export interface LogsSubscribeRequest {
  backlog?: Backlog;
  batch_id?: BatchId15;
  correlation_id?: CorrelationId1;
  cursor?: Cursor8;
  dispatch_id?: DispatchId20;
  epic_id?: EpicId1;
  id: Id76;
  level?: Level1;
  saga_id?: SagaId1;
  search?: Search;
  source?: Source7;
  source_context?: SourceContext1;
  step_id?: StepId1;
  ticket?: Ticket12;
  type: Type74;
}
/**
 * Pause delivery for an active ``logs.subscribe`` stream on the same connection.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsPauseRequest".
 */
export interface LogsPauseRequest {
  id?: Id77;
  request_id: RequestId1;
  type: Type75;
}
/**
 * Resume delivery for an active ``logs.subscribe`` stream on the same connection.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "LogsResumeRequest".
 */
export interface LogsResumeRequest {
  id?: Id78;
  request_id: RequestId2;
  type: Type76;
}
