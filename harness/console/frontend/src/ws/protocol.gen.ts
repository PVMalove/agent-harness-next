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
export type DispatchId1 = string;
export type Id8 = string | number | null;
export type Type8 = "reports.brief";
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
export type Required = boolean;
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
export type Title = string;
export type TypedConfirmation = string | null;
export type Force = boolean;
export type Id9 = string | number | null;
export type Type9 = "configuration.snapshot";
export type Version = string | null;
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
  | AdvisorCancelReply;
export type Code = string;
export type JobId = string | null;
export type Message1 = string;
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
export type Text1 = string;
export type Type12 = "home.problems";
export type V6 = 1;
export type Id13 = string | number | null;
export type CommandId1 = string;
export type Cursor = number;
export type Done1 = boolean;
export type Error = string | null;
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
export type Commands = CommandDescriptor[];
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
export type Kind1 = "source";
export type Ok11 = true;
export type Source1 = {
  [k: string]: JsonValue;
} | null;
export type Type17 = "orchestration.subscribe";
export type V11 = 1;
export type Cursor2 = string;
export type Events = JsonValue[];
export type Id19 = string | number | null;
export type Kind2 = "events";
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
export type Text2 = string;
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
  | "skill_profiles.snapshot";
export type V13 = 1;
export type Adapters = AdapterPayload[] | null;
export type AgeSeconds2 = number;
export type Cached2 = boolean;
export type CgroupDriver = string | null;
export type CgroupVersion = string | null;
export type Engine = string;
export type Images = number | null;
export type ImagesProblem = string | null;
export type InfoProblem = string | null;
export type Rootless = boolean | null;
export type Selinux = boolean | null;
export type Version1 = string | null;
export type Volumes = number | null;
export type VolumesProblem = string | null;
export type Drift = string;
export type DriftFiles = number | null;
export type Id21 = string | number | null;
export type Integrations = IntegrationPayload[] | null;
export type Cli = boolean | null;
export type Detail = string;
export type Kind3 = "runtime" | "tracker";
export type Name = string;
export type Status1 = "current" | "outdated" | "missing" | "unknown";
export type Ok14 = true;
export type PackageVersion = string;
export type Reason1 = string;
export type Revision = number | null;
export type State = "online" | "offline";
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
export type Generation = string | null;
export type Reason2 = string;
export type Schema = number | null;
export type StartCommand = string;
export type Type20 = "harness.overview";
export type Batches = number;
export type Dispatches = number;
export type Reports = number;
export type Tickets = number;
export type Unavailable = string | null;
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
export type State1 = "ok" | "warn" | "err";
export type Title1 = string;
export type Requirements = FeatureRequirement[];
export type File1 = "project.json" | "orchestration.json";
export type Path2 = string[];
export type Present = boolean;
export type Value = string | null;
export type Settings = FeatureSetting[];
export type Kind4 =
  "capabilities" | "hook" | "agent" | "project.json" | "orchestration.json" | "harness.lock" | "runtime";
export type Path3 = string;
export type Sources = FeatureSource[];
export type State2 = "working" | "partial" | "not_working" | "disabled";
export type StateReason = string;
export type Enabled = boolean;
export type File2 = "project.json" | "orchestration.json";
/**
 * @minItems 1
 */
export type Path4 = [string, ...string[]];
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
export type Text3 = string;
export type Type22 =
  | "reports.report"
  | "reports.brief"
  | "reports.timeline"
  | "update_harness.diff"
  | "batch.commits"
  | "context_package.map";
export type V16 = 1;
export type Done4 = boolean;
export type Id25 = string | number | null;
export type Next3 = number;
export type Ok17 = true;
export type Text4 = string;
export type Type23 = "snapshot.page";
export type V17 = 1;
export type Error1 = string | null;
export type Id26 = string | number | null;
export type Lock = {
  [k: string]: JsonValue;
} | null;
export type Ok18 = true;
export type Type24 = "orchestration.lock";
export type V18 = 1;
export type Id27 = string | number | null;
export type Ok19 = true;
export type DispatchId2 = string;
export type LastStepAgeSeconds = number | null;
export type Message2 = string;
export type More = boolean;
export type Offset = number;
export type Reason3 =
  ("no_log" | "log_missing" | "log_unreadable" | "log_outside_storage" | "log_unrecognised" | "qa_on_host") | null;
export type Reset = boolean;
export type Source2 = "structured" | "plain" | "stages" | "none";
export type State3 = "connected" | "waiting" | "unavailable";
export type Kind5 = string;
export type Text5 = string;
export type Steps = WorkerStep[];
export type Structure1 = "available" | "unavailable";
export type Type25 = "worker.steps" | "worker.subscribe";
export type V19 = 1;
export type AccessMode = string;
export type DispatchId3 = string;
export type Effort = string;
export type FailureError = string;
export type FailureKind = string;
export type Model = string;
export type Name2 = "Checkout" | "Git metadata" | "Ledger / inbox" | "Self-report";
export type State4 = "ok" | "fail" | "skipped";
export type Readiness = ReadinessCheck[];
export type Role1 = string;
export type Runtime = string;
export type RuntimeSessionId = string;
export type SnapshotCommit = string;
export type Worktree = string;
export type Id28 = string | number | null;
export type Ok20 = true;
export type Type26 = "worker.context";
export type V20 = 1;
export type BatchCreatedAt = string;
export type BatchDeletable = boolean;
export type BatchId1 = string;
export type BatchState = string;
export type Branch = string;
export type Commits = number | null;
export type DispatchId4 = string;
export type ContainerId = string;
export type Deadline = string;
export type Engine1 = string;
export type ExitCode = number | null;
export type Image = string;
export type Kind6 = string;
export type ObservedAt1 = string;
export type OomKilled = boolean | null;
export type State5 = string;
export type StderrTail = string[];
export type StoppedBy = string;
export type Teardown = string;
export type LastEventAt = string;
export type CheckpointCount = number;
export type CheckpointId = string;
export type CommitSha = string;
export type CreatedAt = string;
export type Checkpoints = ObservedCheckpoint[];
export type HeartbeatAt = string;
export type Match = boolean;
export type ReportedAt = string;
export type ReportedModel = string;
export type StreamReason = "in_process";
export type Purpose = string;
export type Role2 = string;
export type Runtime1 = string;
export type Silent = boolean;
export type StartedAt = string;
export type State6 = string;
export type Ticket = string;
export type Dispatches1 = RosterDispatch[];
export type Id29 = string | number | null;
export type Kind7 = "roster";
export type Ok21 = true;
export type Orchestration1 = "available" | "unavailable";
export type Reset1 = boolean;
export type Type27 = "steps.subscribe";
export type V21 = 1;
export type Id30 = string | number | null;
export type Kind8 = "steps";
export type Ok22 = true;
export type ApprovedBy = string | null;
export type BatchId2 = string | null;
export type Category1 = string | null;
export type Decision = string | null;
export type DispatchId5 = string | null;
export type Event =
  | "batch.transition"
  | "dispatch.transition"
  | "gate.decision"
  | "qa.run"
  | "qa.attempt"
  | "auto.decision"
  | "auto.stop";
export type FromState = string | null;
export type Message3 = string;
export type NextRole = string | null;
export type ObservedAt2 = string;
export type Origin1 = "orchestration";
export type Outcome2 = string | null;
export type Role3 = string | null;
export type Seq = number;
export type Stage = string | null;
export type Ticket1 = string | null;
export type ToState = string | null;
export type Steps1 = (AgentStep | OrchestrationStep)[];
export type Type28 = "steps.subscribe";
export type V22 = 1;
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
  | BatchCommitsRequest
  | ContextMapRequest
  | AdvisorCheckRequest
  | AdvisorAskRequest
  | AdvisorCancelRequest
  | SnapshotPageRequest
  | WorkerStepsRequest
  | WorkerSubscribeRequest
  | WorkerContextRequest
  | StepsSubscribeRequest;
export type Force1 = boolean;
export type Id31 = string | number | null;
export type Online = boolean;
export type Type29 = "home.snapshot";
export type Id32 = string | number | null;
export type Offset1 = number;
export type SnapshotId2 = number;
export type Type30 = "home.problems";
export type Client = string;
export type CommandId2 = string;
export type Confirmation = string | null;
export type Confirmed = boolean;
export type Id33 = string | number | null;
export type PlanDigest = string | null;
export type Type31 = "job.start";
export type Cursor3 = number;
export type Id34 = string | number | null;
export type JobId1 = string;
export type Type32 = "job.get";
export type Cursor4 = number;
export type Id35 = string | number | null;
export type JobId2 = string;
export type Type33 = "job.subscribe";
export type Confirmed1 = boolean;
export type Id36 = string | number | null;
export type JobId3 = string;
export type Type34 = "job.cancel";
export type Id37 = string | number | null;
export type Type35 = "job.list";
export type Id38 = string | number | null;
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
export type Type36 = "job.catalog";
export type Id39 = string | number | null;
export type Type37 = "decisions.snapshot";
export type Cursor5 = string | null;
export type Id40 = string | number | null;
export type Type38 = "orchestration.subscribe";
export type Force2 = boolean;
export type Id41 = string | number | null;
export type Online1 = boolean;
export type Type39 = "reports.snapshot";
export type DispatchId6 = string;
export type Id42 = string | number | null;
export type Type40 = "reports.report";
export type BatchId3 = string;
export type Id43 = string | number | null;
export type Type41 = "reports.timeline";
export type Force3 = boolean;
export type Id44 = string | number | null;
export type Type42 = "orchestration.snapshot";
export type Id45 = string | number | null;
export type Type43 = "orchestration.lock";
export type Batch1 = string;
export type Force4 = boolean;
export type Id46 = string | number | null;
/**
 * @maxItems 32
 */
export type Skip = string[];
export type Type44 = "recovery.snapshot";
export type Batch2 = string;
export type Id47 = string | number | null;
export type Role4 = string;
export type Runtime2 = string;
export type Type45 = "container_route.snapshot";
export type Batch3 = string;
export type Force5 = boolean;
export type Id48 = string | number | null;
/**
 * @maxItems 32
 */
export type Skip1 = string[];
export type Type46 = "recovery.view";
export type Batch4 = string;
export type Id49 = string | number | null;
export type Role5 = string;
export type Runtime3 = string;
export type Type47 = "container_route.view";
export type Force6 = boolean;
export type Id50 = string | number | null;
export type Type48 = "task_board.specs";
export type Force7 = boolean;
export type Id51 = string | number | null;
export type Spec = string;
export type Type49 = "task_board.snapshot";
export type Force8 = boolean;
export type Id52 = string | number | null;
export type Online2 = boolean;
export type Type50 = "diagnostics.snapshot";
export type Force9 = boolean;
export type Id53 = string | number | null;
export type Type51 = "harness.snapshot";
export type Force10 = boolean;
export type Id54 = string | number | null;
export type Type52 = "harness.overview";
export type Force11 = boolean;
export type Id55 = string | number | null;
export type Type53 = "features.snapshot";
export type Force12 = boolean;
export type Id56 = string | number | null;
export type Type54 = "harness.maintenance";
export type Force13 = boolean;
export type Id57 = string | number | null;
export type Type55 = "repo_map.snapshot";
export type Force14 = boolean;
export type Id58 = string | number | null;
export type Type56 = "open_project.snapshot";
export type Id59 = string | number | null;
export type Language = "ru" | "en";
export type Type57 = "help.snapshot";
export type Force15 = boolean;
export type Id60 = string | number | null;
export type Type58 = "update_harness.snapshot";
export type Force16 = boolean;
export type Id61 = string | number | null;
export type Path5 = string;
export type Type59 = "update_harness.diff";
export type Force17 = boolean;
export type Id62 = string | number | null;
export type Type60 = "fmea.snapshot";
export type Force18 = boolean;
export type Id63 = string | number | null;
export type Type61 = "skill_profiles.snapshot";
export type Batch5 = string;
export type DispatchId7 = string;
export type Id64 = string | number | null;
export type Type62 = "context_package.map";
export type Id65 = string | number | null;
export type Offset2 = number;
export type SnapshotId3 = number;
export type Type63 = "snapshot.page";
export type DispatchId8 = string;
export type Id66 = string | number | null;
export type Offset3 = number;
export type Type64 = "worker.steps";
export type DispatchId9 = string;
export type Id67 = string | number | null;
export type Offset4 = number;
export type Type65 = "worker.subscribe";
export type DispatchId10 = string;
export type Id68 = string | number | null;
export type Type66 = "worker.context";
export type Id69 = string | number | null;
export type Type67 = "steps.subscribe";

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
  title: Title;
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
  required: Required;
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
  code: Code;
  job_id?: JobId;
  message: Message1;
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
  text: Text1;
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
  error: Error;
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
  commands: Commands;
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
  kind: Kind1;
  ok: Ok11;
  source: Source1;
  type: Type17;
  v: V11;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationEventsReply".
 */
export interface OrchestrationEventsReply {
  cursor: Cursor2;
  events: Events;
  id: Id19;
  kind: Kind2;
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
  text: Text2;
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
  engine: Engine;
  images: Images;
  images_problem: ImagesProblem;
  info_problem: InfoProblem;
  rootless: Rootless;
  selinux: Selinux;
  version: Version1;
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
  kind: Kind3;
  name: Name;
  status: Status1;
}
/**
 * Whether the project's runtime answered an empty `state.read` (2 s, never started), with its
 * store revision, or why it did not.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RuntimeStatusPayload".
 */
export interface RuntimeStatusPayload {
  reason: Reason1;
  revision: Revision;
  state: State;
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
 * comes from a bounded `state.validate` of the running runtime. Unread facts are null and
 * `reason` says why.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StorePayload".
 */
export interface StorePayload {
  audit_records: AuditRecords;
  authority: Authority;
  cutover_at: CutoverAt;
  generation: Generation;
  reason: Reason2;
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
  batches: Batches;
  dispatches: Dispatches;
  reports: Reports;
  tickets: Tickets;
  unavailable: Unavailable;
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
  state: State2;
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
  state: State1;
  title: Title1;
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
  path: Path2;
  present: Present;
  value: Value;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureSource".
 */
export interface FeatureSource {
  kind: Kind4;
  path: Path3;
}
/**
 * The boolean configuration key that switches the feature, its current value and the
 * kernel's forecast: the state and requirements of the feature once the key is flipped.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeatureToggle".
 */
export interface FeatureToggle {
  enabled: Enabled;
  file: File2;
  path: Path4;
  requirements_after: RequirementsAfter;
  state_after: StateAfter;
}
/**
 * The first page of a report body, a dispatch brief, a batch chronology, an update diff,
 * the commits of a batch or the repo map of a Context Package as JSON text.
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
  text: Text3;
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
  text: Text4;
  type: Type23;
  v: V17;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationLockReply".
 */
export interface OrchestrationLockReply {
  error: Error1;
  id: Id26;
  lock: Lock;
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
  dispatch_id: DispatchId2;
  last_step_age_seconds: LastStepAgeSeconds;
  message: Message2;
  more: More;
  offset: Offset;
  reason: Reason3;
  reset: Reset;
  source: Source2;
  state: State3;
  steps: Steps;
  structure: Structure1;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStep".
 */
export interface WorkerStep {
  kind: Kind5;
  text: Text5;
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
  dispatch_id: DispatchId3;
  effort: Effort;
  failure_error: FailureError;
  failure_kind: FailureKind;
  model: Model;
  readiness: Readiness;
  role: Role1;
  runtime: Runtime;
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
  state: State4;
}
/**
 * The dispatches the live step list knows; `reset` drops the steps the client holds.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsRosterReply".
 */
export interface StepsRosterReply {
  dispatches: Dispatches1;
  id: Id29;
  kind: Kind7;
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
  batch_id: BatchId1;
  batch_state: BatchState;
  branch: Branch;
  commits: Commits;
  dispatch_id: DispatchId4;
  execution: ExecutionSummary | null;
  last_event_at: LastEventAt;
  observation: InProcessObservation | null;
  purpose: Purpose;
  role: Role2;
  runtime: Runtime1;
  silent: Silent;
  started_at: StartedAt;
  state: State6;
  ticket: Ticket;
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
  engine: Engine1;
  exit_code: ExitCode;
  image: Image;
  kind: Kind6;
  observed_at: ObservedAt1;
  oom_killed: OomKilled;
  state: State5;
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
  heartbeat_at: HeartbeatAt;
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
  created_at: CreatedAt;
}
/**
 * The model an in-process worker reported for itself.
 *
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ObservedSelfReport".
 */
export interface ObservedSelfReport {
  match: Match;
  reported_at: ReportedAt;
  reported_model: ReportedModel;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsReply".
 */
export interface StepsReply {
  id: Id30;
  kind: Kind8;
  ok: Ok22;
  steps: Steps1;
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
  batch_id: BatchId2;
  category: Category1;
  decision: Decision;
  dispatch_id: DispatchId5;
  event: Event;
  from_state: FromState;
  message: Message3;
  next_role: NextRole;
  observed_at: ObservedAt2;
  origin: Origin1;
  outcome: Outcome2;
  role: Role3;
  seq: Seq;
  stage: Stage;
  ticket: Ticket1;
  to_state: ToState;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeSnapshotRequest".
 */
export interface HomeSnapshotRequest {
  force?: Force1;
  id?: Id31;
  online?: Online;
  type: Type29;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HomeProblemsRequest".
 */
export interface HomeProblemsRequest {
  id?: Id32;
  offset: Offset1;
  snapshot_id: SnapshotId2;
  type: Type30;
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
  id?: Id33;
  plan_digest?: PlanDigest;
  type: Type31;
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
  cursor?: Cursor3;
  id?: Id34;
  job_id: JobId1;
  type: Type32;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobSubscribeRequest".
 */
export interface JobSubscribeRequest {
  cursor?: Cursor4;
  id?: Id35;
  job_id: JobId2;
  type: Type33;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobCancelRequest".
 */
export interface JobCancelRequest {
  confirmed?: Confirmed1;
  id?: Id36;
  job_id: JobId3;
  type: Type34;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobListRequest".
 */
export interface JobListRequest {
  id?: Id37;
  type: Type35;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "JobCatalogRequest".
 */
export interface JobCatalogRequest {
  id?: Id38;
  section: Section1;
  type: Type36;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DecisionsSnapshotRequest".
 */
export interface DecisionsSnapshotRequest {
  id?: Id39;
  type: Type37;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSubscribeRequest".
 */
export interface OrchestrationSubscribeRequest {
  cursor?: Cursor5;
  id?: Id40;
  type: Type38;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReportsSnapshotRequest".
 */
export interface ReportsSnapshotRequest {
  force?: Force2;
  id?: Id41;
  online?: Online1;
  type: Type39;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ReportRequest".
 */
export interface ReportRequest {
  dispatch_id: DispatchId6;
  id?: Id42;
  type: Type40;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TimelineRequest".
 */
export interface TimelineRequest {
  batch_id: BatchId3;
  id?: Id43;
  type: Type41;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationSnapshotRequest".
 */
export interface OrchestrationSnapshotRequest {
  force?: Force3;
  id?: Id44;
  type: Type42;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OrchestrationLockRequest".
 */
export interface OrchestrationLockRequest {
  id?: Id45;
  type: Type43;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RecoverySnapshotRequest".
 */
export interface RecoverySnapshotRequest {
  batch?: Batch1;
  force?: Force4;
  id?: Id46;
  skip?: Skip;
  type: Type44;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContainerRouteSnapshotRequest".
 */
export interface ContainerRouteSnapshotRequest {
  batch?: Batch2;
  id?: Id47;
  role?: Role4;
  runtime?: Runtime2;
  type: Type45;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RecoveryViewRequest".
 */
export interface RecoveryViewRequest {
  batch?: Batch3;
  force?: Force5;
  id?: Id48;
  skip?: Skip1;
  type: Type46;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "ContainerRouteViewRequest".
 */
export interface ContainerRouteViewRequest {
  batch?: Batch4;
  id?: Id49;
  role?: Role5;
  runtime?: Runtime3;
  type: Type47;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TaskBoardSpecsRequest".
 */
export interface TaskBoardSpecsRequest {
  force?: Force6;
  id?: Id50;
  type: Type48;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "TaskBoardSnapshotRequest".
 */
export interface TaskBoardSnapshotRequest {
  force?: Force7;
  id?: Id51;
  spec: Spec;
  type: Type49;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "DiagnosticsSnapshotRequest".
 */
export interface DiagnosticsSnapshotRequest {
  force?: Force8;
  id?: Id52;
  online?: Online2;
  type: Type50;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessSnapshotRequest".
 */
export interface HarnessSnapshotRequest {
  force?: Force9;
  id?: Id53;
  type: Type51;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessOverviewRequest".
 */
export interface HarnessOverviewRequest {
  force?: Force10;
  id?: Id54;
  type: Type52;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FeaturesSnapshotRequest".
 */
export interface FeaturesSnapshotRequest {
  force?: Force11;
  id?: Id55;
  type: Type53;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HarnessMaintenanceRequest".
 */
export interface HarnessMaintenanceRequest {
  force?: Force12;
  id?: Id56;
  type: Type54;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "RepoMapSnapshotRequest".
 */
export interface RepoMapSnapshotRequest {
  force?: Force13;
  id?: Id57;
  type: Type55;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "OpenProjectSnapshotRequest".
 */
export interface OpenProjectSnapshotRequest {
  force?: Force14;
  id?: Id58;
  type: Type56;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "HelpSnapshotRequest".
 */
export interface HelpSnapshotRequest {
  id?: Id59;
  language: Language;
  type: Type57;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "UpdateHarnessSnapshotRequest".
 */
export interface UpdateHarnessSnapshotRequest {
  force?: Force15;
  id?: Id60;
  type: Type58;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "UpdateHarnessDiffRequest".
 */
export interface UpdateHarnessDiffRequest {
  force?: Force16;
  id?: Id61;
  path: Path5;
  type: Type59;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "FmeaSnapshotRequest".
 */
export interface FmeaSnapshotRequest {
  force?: Force17;
  id?: Id62;
  type: Type60;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "SkillProfilesSnapshotRequest".
 */
export interface SkillProfilesSnapshotRequest {
  force?: Force18;
  id?: Id63;
  type: Type61;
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
  dispatch_id?: DispatchId7;
  id?: Id64;
  type: Type62;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "SnapshotPageRequest".
 */
export interface SnapshotPageRequest {
  id?: Id65;
  offset: Offset2;
  snapshot_id: SnapshotId3;
  type: Type63;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerStepsRequest".
 */
export interface WorkerStepsRequest {
  dispatch_id: DispatchId8;
  id?: Id66;
  offset: Offset3;
  type: Type64;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerSubscribeRequest".
 */
export interface WorkerSubscribeRequest {
  dispatch_id: DispatchId9;
  id?: Id67;
  offset?: Offset4;
  type: Type65;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "WorkerContextRequest".
 */
export interface WorkerContextRequest {
  dispatch_id: DispatchId10;
  id?: Id68;
  type: Type66;
}
/**
 * This interface was referenced by `ConsoleWebSocketProtocol`'s JSON-Schema
 * via the `definition` "StepsSubscribeRequest".
 */
export interface StepsSubscribeRequest {
  id?: Id69;
  type: Type67;
}
