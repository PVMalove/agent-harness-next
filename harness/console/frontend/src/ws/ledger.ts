/* The Reports and Orchestration snapshots. Types are generated from
   harness/console/backend/api/payload_schemas.py via ws-schema.json into ./protocol.gen.ts.
   The parsers only check shapes: every KPI and analytics figure is the server's and is never
   recomputed here. A report body is untrusted text. */

import { isBatchHistory } from "../orchestration/progress";
import type {
  BatchTimelinePayload,
  BugfixBatch as BugfixBatchPayload,
  BugfixBatches,
  DispatchBriefPayload,
  LedgerAnalyticsPayload,
  LedgerBatchSummary,
  LedgerContainerSnapshot,
  LedgerDispatchContainer,
  LedgerEvidenceRow,
  LedgerLockState,
  LedgerPayload,
  LedgerPublishEntry,
  LedgerQaAttempt,
  LedgerQaRun,
  LedgerReportHead,
  LedgerReportRef,
  LedgerStageHead,
  LedgerTimelineEvent,
  OrchestrationSnapshotPayload,
  ReportsSnapshotPayload,
} from "./protocol.gen";

/* Shape checks, as in ws/screens.ts; ws/views.ts and ws/repoMap.ts share them. */
export type Check = (value: unknown) => boolean;
export const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
export const count = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0;
export const string: Check = (value) => typeof value === "string";
export const flag: Check = (value) => typeof value === "boolean";
export const nullable =
  (check: Check): Check =>
  (value) =>
    value === null || check(value);
export const list =
  (check: Check): Check =>
  (value) =>
    Array.isArray(value) && value.every(check);
/** Exactly the keys of `schema`, each valid: the server's decoders refuse any other key too. */
export const exact =
  (schema: Record<string, Check>): Check =>
  (value) =>
    isObject(value) &&
    Object.keys(value).length === Object.keys(schema).length &&
    Object.entries(schema).every(([key, check]) => Object.hasOwn(value, key) && check(value[key]));

export type BatchSummary = LedgerBatchSummary;
export type ReportHead = LedgerReportHead;
export type StageHead = LedgerStageHead;
export type QaRun = Omit<LedgerQaRun, "commands"> & { commands: [string, number][] };
export type QaAttempt = LedgerQaAttempt;
export type Ledger = Omit<LedgerPayload, "qa_runs"> & { qa_runs: QaRun[] };
export type Figures = ReportsSnapshotPayload["reports_kpi"];
export type ReportRef = LedgerReportRef;
/** One batch of the read-only publication view (kernel/publish_view.py); unread facts are null. */
export type PublishEntry = LedgerPublishEntry;
/** A cell of the evidence matrix: "none" is a column without a source. */
export type EvidenceCell = LedgerEvidenceRow["developer"];
/** One batch of the evidence matrix the kernel builds (pipeline_kpi.py `evidence_matrix`). */
export type EvidenceRow = LedgerEvidenceRow;
export type ReportsSnapshot = Omit<ReportsSnapshotPayload, "qa_runs"> & { qa_runs: QaRun[] };
/** A count, a duration, a list of counts or of durations (null: no data) or a map of counts. */
export type Figure = Exclude<LedgerAnalyticsPayload["flow"][string], undefined>;
export type AnalyticsSection = keyof LedgerAnalyticsPayload;
export type Analytics = LedgerAnalyticsPayload;
export type LockState = LedgerLockState;
/** The state of a dispatch container as the ledger tells it, never runtime liveness. */
export type ContainerState = LedgerDispatchContainer["state"];
export const CONTAINER_STATES: readonly ContainerState[] = ["running", "not-created", "stopped", "unknown"];
export type DispatchContainer = LedgerDispatchContainer;
export type ContainerSnapshot = LedgerContainerSnapshot;
export type OrchestrationSnapshot = Omit<OrchestrationSnapshotPayload, "ledger"> & { ledger: ReportsSnapshot };
/** The console view of one bugfix batch (backend/infrastructure/bugfix_facts.py). */
export type BugfixBatch = BugfixBatchPayload;
export type TimelineEvent = LedgerTimelineEvent;
export type BatchTimeline = BatchTimelinePayload;
/** A completion report body: any JSON object; its fields are read defensively. */
export type ReportBody = Record<string, unknown>;

export const KPI_KEYS = [
  "wip",
  "oldest_wip_seconds",
  "awaiting_approval",
  "oldest_approval_seconds",
  "blocked",
  "stale",
  "rework",
  "qa_first_pass",
  "qa_tickets",
  "cycle_p50_seconds",
  "cycle_p95_seconds",
  "throughput_7d",
  "failed",
  "unknown",
  "batches",
  "rework_batches",
  "flow_efficiency_pct",
] as const;
export const REPORTS_KPI_KEYS = [
  "reports",
  "evidence_complete",
  "latency_p50_seconds",
  "latency_p95_seconds",
  "qa_first_pass",
  "qa_tickets",
  "attention",
  "blocked",
  "stale_evidence",
] as const;
export const ANALYTICS_SECTIONS: readonly AnalyticsSection[] = ["flow", "quality", "runtime", "gates"];

const figures =
  (keys: readonly string[]): Check =>
  (value) =>
    exact(Object.fromEntries(keys.map((key) => [key, nullable(count)])))(value);

const BATCH = {
  batch_id: string,
  ticket: string,
  state: string,
  created_at: string,
  branch: string,
  pr_created_at: string,
  pr_url: string,
  pr_state: string,
};
// `title` and `completed_at` are additive: a batch carries them from the current server and lacks
// them from an older one.
const batch: Check = (value) =>
  isObject(value) &&
  exact({
    ...BATCH,
    ...(Object.hasOwn(value, "title") ? { title: string } : {}),
    ...(Object.hasOwn(value, "completed_at") ? { completed_at: string } : {}),
  })(value);
const reportHead = exact({
  dispatch_id: string,
  batch_id: string,
  ticket: string,
  role: string,
  outcome: string,
  reported_at: string,
  has_risks: flag,
  has_blockers: flag,
});
const stage = exact({
  dispatch_id: string,
  batch_id: string,
  ticket: string,
  role: string,
  state: string,
  at: string,
  report: nullable(string),
  started_at: string,
  heartbeat_at: string,
});
const command: Check = (value) =>
  Array.isArray(value) && value.length === 2 && string(value[0]) && Number.isSafeInteger(value[1]);
const qaRun = exact({
  artifact: string,
  logged_at: string,
  dispatch_id: nullable(string),
  ticket: string,
  outcome: string,
  commands: list(command),
  tail: list(string),
  total_lines: count,
});
const qaAttempt = exact({ dispatch_id: string, stage: string, failed_at: string, message: string });
const dispatches: Check = (value) =>
  isObject(value) &&
  Object.values(value).every(
    (record) => isObject(record) && Object.entries(record).every(([key, role]) => key === "role" && string(role)),
  );
const ledgerFields = {
  version: (value: unknown) => value === 2,
  batches: list(batch),
  reports: list(reportHead),
  stages: list(stage),
  qa_runs: list(qaRun),
  qa_attempts: list(qaAttempt),
  unavailable: nullable(string),
  dispatches,
};
const reportRef = exact({ dispatch_id: string, outcome: string, has_blockers: flag });
const publishEntry = exact({
  batch_id: string,
  ticket: string,
  state: string,
  branch: string,
  candidate: nullable(string),
  target: nullable(string),
  integration_ref: nullable(string),
  head: nullable(string),
  head_matches: nullable(flag),
  target_in_history: nullable(flag),
  refusals: list(string),
  review: nullable(reportRef),
  qa: nullable(reportRef),
  pr_url: string,
  pr_state: string,
  verdict: (value) => value === "ready" || value === "blocked" || value === "unknown",
});
const cell: Check = (value) => value === "present" || value === "stale" || value === "missing" || value === "none";
const evidenceRow = exact({
  batch_id: string,
  ticket: string,
  developer: cell,
  review: cell,
  qa: cell,
  qa_run: cell,
  receipt: cell,
  publish: cell,
});
const reportsSnapshot = exact({
  ...ledgerFields,
  reports_kpi: figures(REPORTS_KPI_KEYS),
  publish: list(publishEntry),
  evidence: list(evidenceRow),
});

const figure: Check = (value) =>
  value === null ||
  count(value) ||
  list(nullable(count))(value) ||
  (isObject(value) && Object.values(value).every(count));
const section: Check = (value) => isObject(value) && Object.values(value).every(figure);
const analytics = exact(Object.fromEntries(ANALYTICS_SECTIONS.map((name) => [name, section])));
const lock = exact({ lock: nullable(isObject), error: nullable(string) });
const orchestration = exact({
  ledger: reportsSnapshot,
  lock,
  kpi: figures(KPI_KEYS),
  analytics,
  history: isBatchHistory,
});
const containerState: Check = (value) => CONTAINER_STATES.includes(value as ContainerState);
const container = exact({
  dispatch_id: string,
  batch_id: string,
  ticket: string,
  role: string,
  kind: (value) => value === "worker" || value === "qa",
  engine: string,
  image: string,
  stage_state: string,
  state: containerState,
});
const containers = exact({
  containers: list(container),
  counts: (value) => isObject(value) && Object.entries(value).every(([key, n]) => containerState(key) && count(n)),
});

const oneOf =
  (...values: readonly string[]): Check =>
  (value) =>
    values.includes(value as string);
const selection = oneOf("full", "ticket-impact", "ticket-diff");
const bugfixBatch = exact({
  batch_id: string,
  stage: string,
  stages: list(string),
  target: string,
  hotfix: flag,
  qa_scope: string,
  red_test: exact({
    test_id: nullable(string),
    base: nullable(
      exact({
        result: oneOf("red", "green", "not-runnable", "unavailable"),
        commit: string,
        base_commit: string,
        checked_at: string,
      }),
    ),
    candidate: nullable(
      exact({ result: oneOf("green", "failed", "pending", "not-selected"), commit: string, qa_dispatch_id: string }),
    ),
  }),
  pair: exact({
    required: selection,
    recorded: nullable(exact({ candidate_sha: string, target_sha: string, selection })),
  }),
  release_gate: oneOf("not-applicable", "waiting", "awaiting-pair", "pair-recorded"),
});
const bugfixBatches = exact({ batches: list(bugfixBatch), unavailable: string });
const NO_BUGFIX: BugfixBatches = { batches: [], unavailable: "" };

const event = exact({ at: string, kind: string, text: string, role: nullable(string) });
const timeline = exact({ batch, role_flow: list(string), events: list(event) });

/** The reports.snapshot payload (the ledger with the Reports KPIs), or null for another shape. */
export function parseReports(value: unknown): ReportsSnapshot | null {
  return reportsSnapshot(value) ? (value as ReportsSnapshot) : null;
}

/** The orchestration.snapshot payload, or null for any other shape. */
export function parseOrchestration(value: unknown): OrchestrationSnapshot | null {
  if (!isObject(value)) return null;
  const { containers: found, bugfix, ...rest } = value;
  if (!orchestration(rest) || (found !== undefined && !containers(found))) return null;
  if (bugfix !== undefined && !bugfixBatches(bugfix)) return null;
  return {
    ...(rest as unknown as Omit<OrchestrationSnapshot, "containers" | "bugfix">),
    containers: (found as ContainerSnapshot | undefined) ?? null,
    bugfix: (bugfix as BugfixBatches | undefined) ?? NO_BUGFIX,
  };
}

/** The reports.timeline payload, or null for any other shape. */
export function parseTimeline(value: unknown): BatchTimeline | null {
  return timeline(value) ? (value as unknown as BatchTimeline) : null;
}

/** The reports.report payload: any JSON object. */
export function parseReport(value: unknown): ReportBody | null {
  return isObject(value) ? value : null;
}

/** The brief of one dispatch (kernel/dispatch_brief.py `brief_payload`): the allowlisted fields of
    its immutable record, every string with recognizable secrets masked. Its text is untrusted. */
export type DispatchBrief = DispatchBriefPayload;

const texts = list(string);
const dispatchBrief = exact({
  dispatch_id: string,
  batch_id: string,
  ticket: string,
  role: string,
  access: string,
  purpose: string,
  branch: string,
  created_at: string,
  objective: texts,
  write_paths: texts,
  allowed_paths: texts,
  review_scope: texts,
  prohibited_changes: texts,
  verification_commands: texts,
  required_gates: texts,
});

/** The reports.brief payload, or null for any other shape. */
export function parseBrief(value: unknown): DispatchBrief | null {
  return dispatchBrief(value) ? (value as unknown as DispatchBrief) : null;
}
