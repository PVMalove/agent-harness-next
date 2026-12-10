/* The Reports and Orchestration snapshots. ws-schema.json types the paged snapshot text as a
   string, so the shapes follow harness/console/kernel/reports.py (`ledger_payload`,
   `timeline_payload`) and kernel/pipeline_kpi.py (`to_payload`) by hand, as ws/screens.ts does
   for Diagnostics. The parsers only check shapes: every KPI and analytics figure is the
   server's and is never recomputed here. A report body is untrusted text. */

import { isBatchHistory, type BatchHistory } from "../orchestration/progress";

/* Shape checks, as in ws/screens.ts; ws/views.ts shares them. */
export type Check = (value: unknown) => boolean;
export const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
export const count: Check = (value) => Number.isSafeInteger(value) && (value as number) >= 0;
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

export interface BatchSummary {
  batch_id: string;
  ticket: string;
  state: string;
  created_at: string;
  branch: string;
  pr_created_at: string;
  pr_url: string;
  pr_state: string;
  /** The tracker title of the ticket, "" while unknown; absent in a payload of an older server. */
  title?: string;
  /** When the batch first entered a finished state, "" while it is open or the audit records none;
      absent in a payload of an older server. */
  completed_at?: string;
}

export interface ReportHead {
  dispatch_id: string;
  batch_id: string;
  ticket: string;
  role: string;
  outcome: string;
  reported_at: string;
  /** Whether the body records a risk, and a blocker. */
  has_risks: boolean;
  has_blockers: boolean;
}

export interface StageHead {
  dispatch_id: string;
  batch_id: string;
  ticket: string;
  role: string;
  state: string;
  at: string;
  /** The dispatch id of the stage's report, or null while none is recorded. */
  report: string | null;
  /** When the dispatch was created and its worker last sent a heartbeat; "" when unknown. */
  started_at: string;
  heartbeat_at: string;
}

export interface QaRun {
  artifact: string;
  logged_at: string;
  dispatch_id: string | null;
  ticket: string;
  outcome: string;
  commands: [string, number][];
  tail: string[];
  total_lines: number;
}

export interface QaAttempt {
  dispatch_id: string;
  stage: string;
  failed_at: string;
  message: string;
}

export interface Ledger {
  version: 2;
  batches: BatchSummary[];
  reports: ReportHead[];
  stages: StageHead[];
  qa_runs: QaRun[];
  qa_attempts: QaAttempt[];
  unavailable: string | null;
  dispatches: Record<string, { role?: string }>;
}

export type Figures = Record<string, number | null>;

export interface ReportRef {
  dispatch_id: string;
  outcome: string;
  has_blockers: boolean;
}

/** One batch of the read-only publication view (kernel/publish_view.py); unread facts are null. */
export interface PublishEntry {
  batch_id: string;
  ticket: string;
  state: string;
  branch: string;
  candidate: string | null;
  target: string | null;
  integration_ref: string | null;
  /** The local remote-tracking ref of the branch: as old as the last fetch. */
  head: string | null;
  head_matches: boolean | null;
  target_in_history: boolean | null;
  refusals: string[];
  review: ReportRef | null;
  qa: ReportRef | null;
  pr_url: string;
  pr_state: string;
  /** The console's Release Gate reading of these facts (kernel/publish_view.py `verdict`). */
  verdict: "ready" | "blocked" | "unknown";
}

/** A cell of the evidence matrix: "none" is a column without a source. */
export type EvidenceCell = "present" | "stale" | "missing" | "none";

/** One batch of the evidence matrix the kernel builds (pipeline_kpi.py `evidence_matrix`). */
export interface EvidenceRow {
  batch_id: string;
  ticket: string;
  developer: EvidenceCell;
  review: EvidenceCell;
  qa: EvidenceCell;
  qa_run: EvidenceCell;
  receipt: EvidenceCell;
  publish: EvidenceCell;
}

export interface ReportsSnapshot extends Ledger {
  reports_kpi: Figures;
  publish: PublishEntry[];
  evidence: EvidenceRow[];
}

/** A count, a duration, a list of counts or of durations (null: no data) or a map of counts. */
export type Figure = number | null | (number | null)[] | Record<string, number>;
export type AnalyticsSection = "flow" | "quality" | "runtime" | "gates";
export type Analytics = Record<AnalyticsSection, Record<string, Figure>>;

export interface LockState {
  lock: Record<string, unknown> | null;
  error: string | null;
}

/** The state of a dispatch container as the ledger tells it, never runtime liveness. */
export type ContainerState = "running" | "not-created" | "stopped" | "unknown";
export const CONTAINER_STATES: readonly ContainerState[] = ["running", "not-created", "stopped", "unknown"];

export interface DispatchContainer {
  dispatch_id: string;
  batch_id: string;
  ticket: string;
  role: string;
  kind: "worker" | "qa";
  engine: string;
  image: string;
  stage_state: string;
  state: ContainerState;
}

export interface ContainerSnapshot {
  containers: DispatchContainer[];
  counts: Partial<Record<ContainerState, number>>;
}

export interface OrchestrationSnapshot {
  ledger: ReportsSnapshot;
  lock: LockState;
  kpi: Figures;
  analytics: Analytics;
  /** The dispatch containers of the ledger; null from a server older than the field. */
  containers: ContainerSnapshot | null;
  /** Every batch from `batch list` with the coordinator's role progress. */
  history: BatchHistory;
}

export interface TimelineEvent {
  at: string;
  kind: string;
  text: string;
  role: string | null;
}

export interface BatchTimeline {
  batch: BatchSummary;
  role_flow: string[];
  events: TimelineEvent[];
}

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

const event = exact({ at: string, kind: string, text: string, role: nullable(string) });
const timeline = exact({ batch, role_flow: list(string), events: list(event) });

/** The reports.snapshot payload (the ledger with the Reports KPIs), or null for another shape. */
export function parseReports(value: unknown): ReportsSnapshot | null {
  return reportsSnapshot(value) ? (value as ReportsSnapshot) : null;
}

/** The orchestration.snapshot payload, or null for any other shape. */
export function parseOrchestration(value: unknown): OrchestrationSnapshot | null {
  if (!isObject(value)) return null;
  const { containers: found, ...rest } = value;
  if (!orchestration(rest) || (found !== undefined && !containers(found))) return null;
  return { ...(rest as unknown as Omit<OrchestrationSnapshot, "containers">), containers: (found as ContainerSnapshot | undefined) ?? null };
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
export interface DispatchBrief {
  dispatch_id: string;
  batch_id: string;
  ticket: string;
  role: string;
  access: string;
  purpose: string;
  branch: string;
  created_at: string;
  /** The definition of done. */
  objective: string[];
  write_paths: string[];
  allowed_paths: string[];
  review_scope: string[];
  prohibited_changes: string[];
  verification_commands: string[];
  required_gates: string[];
}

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
