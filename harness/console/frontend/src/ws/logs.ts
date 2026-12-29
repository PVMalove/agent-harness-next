/* Structured log stream helpers for `logs.subscribe`, `logs.pause` and `logs.resume`.
   Pure data parsing, client-side filtering, ANSI-free copy text, stage strip projection
   (explicitly returning `known: false` when no stage events exist) and Saga tree grouping. */
import { shortDispatch } from "../dispatchId";
import type { LogEntryPayload, LogsControlReply } from "./protocol.gen";

export type { LogEntryPayload };
export type LogLevel = LogEntryPayload["level"];
export type LogSource = LogEntryPayload["source"];
export type StageStatus = "ok" | "running" | "error" | "warn" | "unknown";

export const LOG_LEVELS: readonly LogLevel[] = [
  "Verbose",
  "Debug",
  "Information",
  "Warning",
  "Error",
  "Fatal",
];

export const DEFAULT_LOG_BACKLOG = 500;
export const MAX_LOG_ENTRIES = 2000;

export interface LogLevelMeta {
  glyph: string;
  short: string;
  tone: "muted" | "info" | "warn" | "err";
  bold: boolean;
}

export const LOG_LEVEL_META: Readonly<Record<LogLevel, LogLevelMeta>> = {
  Verbose: { glyph: "·", short: "VRB", tone: "muted", bold: false },
  Debug: { glyph: "D", short: "DBG", tone: "muted", bold: false },
  Information: { glyph: "i", short: "INF", tone: "info", bold: false },
  Warning: { glyph: "⚠", short: "WRN", tone: "warn", bold: false },
  Error: { glyph: "✖", short: "ERR", tone: "err", bold: true },
  Fatal: { glyph: "‼", short: "FTL", tone: "err", bold: true },
};

const LEVEL_RANK: Readonly<Record<LogLevel, number>> = {
  Verbose: 5,
  Debug: 10,
  Information: 20,
  Warning: 30,
  Error: 40,
  Fatal: 50,
};

const ROLE_SET = new Set(["architect", "developer", "code-review", "qa", "publish", "verification"]);

const STATUS_RANK: Readonly<Record<StageStatus, number>> = {
  unknown: 0,
  ok: 1,
  running: 2,
  warn: 3,
  error: 4,
};

const ANSI_ESCAPE = /\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))/g;

export type LogsEvent =
  | {
      type: "state";
      cursor: number;
      paused: boolean;
      runtimeSource: "available" | "unavailable";
      runtimeReason: string | null;
    }
  | { type: "entries"; cursor: number; dropped: number; entries: LogEntryPayload[] }
  | { type: "control"; paused: boolean }
  | { type: "logs-error"; code: string; message: string };

export interface LogsState {
  entries: LogEntryPayload[];
  cursor: number | null;
  paused: boolean;
  dropped: number;
  runtimeSource: "available" | "unavailable" | null;
  runtimeReason: string | null;
  subscribed: boolean;
}

export const EMPTY_LOGS: LogsState = {
  entries: [],
  cursor: null,
  paused: false,
  dropped: 0,
  runtimeSource: null,
  runtimeReason: null,
  subscribed: false,
};

export interface LogFilter {
  level: LogLevel | null;
  source: LogSource | null;
  sourceContext: string;
  sagaId: string;
  epicId: string;
  batchId: string;
  dispatchId: string;
  ticket: string;
  correlationId: string;
  search: string;
}

export const EMPTY_LOG_FILTER: LogFilter = {
  level: null,
  source: null,
  sourceContext: "",
  sagaId: "",
  epicId: "",
  batchId: "",
  dispatchId: "",
  ticket: "",
  correlationId: "",
  search: "",
};

export interface StageItem {
  stage: string;
  status: StageStatus;
  count: number;
  lastTimestamp: string | null;
}

export interface StageStrip {
  known: boolean;
  stages: StageItem[];
  reason: string | null;
}

export interface SagaNode {
  sagaId: string;
  /** The operational contour of the Saga (`qa_run`, `ticket_batch`), when its events name it. */
  contour: string | null;
  count: number;
  status: StageStatus;
  batchId: string | null;
  epicId: string | null;
  ticket: string | null;
  lastTimestamp: string | null;
  steps: string[];
}

export interface LogScope {
  batchId?: string | null;
  sagaId?: string | null;
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

const isOptionalString = (value: unknown): value is string | null =>
  value === null || typeof value === "string";

const isLogLevel = (value: unknown): value is LogLevel =>
  typeof value === "string" && (LOG_LEVELS as readonly string[]).includes(value);

const isLogSource = (value: unknown): value is LogSource =>
  value === "console" || value === "runtime";

export function stripAnsi(text: string): string {
  return text.replace(ANSI_ESCAPE, "");
}

const DIGEST = /[0-9a-f]{20,}/gi;

/** An id for a narrow column: a dispatch UUID as the other screens word it, a long digest by its
    ends (`aabbccdd…9a43`). A readable id is kept. */
export const shortId = (id: string): string =>
  shortDispatch(stripAnsi(id)).replace(DIGEST, (digest) => `${digest.slice(0, 8)}…${digest.slice(-4)}`);

/** A logger name by its owner and its last two parts: `console…api.websocket`. */
export function shortSource(source: string): string {
  const parts = stripAnsi(source).replace(/^harness\./, "").split(".");
  return parts.length > 3 ? `${parts[0]}…${parts.slice(-2).join(".")}` : parts.join(".");
}

export function normalizeRoleKey(role: string | null): string | null {
  if (!role) return null;
  const trimmed = role.trim();
  if (!trimmed) return null;
  const mapped = trimmed === "review" ? "code-review" : trimmed;
  return ROLE_SET.has(mapped) ? mapped : null;
}

export function entryRole(entry: LogEntryPayload): string | null {
  const raw = entry.properties.role;
  return typeof raw === "string" && raw.trim() ? stripAnsi(raw.trim()) : null;
}

export function extractException(entry: LogEntryPayload): string | null {
  for (const key of ["exception", "@x", "traceback"] as const) {
    const raw = entry.properties[key];
    if (typeof raw === "string" && raw.trim()) return stripAnsi(raw.trim());
  }
  const marker = "Traceback (most recent call last):";
  const index = entry.message.indexOf(marker);
  if (index !== -1) return stripAnsi(entry.message.slice(index).trim());
  return null;
}

export function compactLogTime(timestamp: string): string {
  const clean = stripAnsi(timestamp).trim();
  const splitAt = clean.indexOf("T");
  if (splitAt !== -1) {
    const timePart = clean.slice(splitAt + 1).replace(/Z$/, "").split("+")[0] ?? "";
    return timePart.slice(0, 8);
  }
  return clean.slice(0, 19);
}

export function plainLogLine(entry: LogEntryPayload): string {
  const meta = LOG_LEVEL_META[entry.level];
  const parts: string[] = [];
  const time = compactLogTime(entry.timestamp);
  if (time) parts.push(time);
  parts.push(`${meta.glyph} ${meta.short}`);
  const role = entryRole(entry);
  if (role) parts.push(role);
  const src = stripAnsi(entry.source_context || entry.source).trim();
  if (src) parts.push(src);
  const message = stripAnsi(entry.message).replace(/\r?\n/g, " ").trim();
  if (message) parts.push(message);
  if (entry.correlation_id) parts.push(`corr=${stripAnsi(entry.correlation_id)}`);
  return stripAnsi(parts.join(" "));
}

export function parseLogEntry(value: unknown): LogEntryPayload | null {
  if (!isObject(value)) return null;
  if (
    typeof value.seq !== "number" ||
    !Number.isFinite(value.seq) ||
    typeof value.timestamp !== "string" ||
    !isLogLevel(value.level) ||
    typeof value.source_context !== "string" ||
    typeof value.message !== "string" ||
    !isLogSource(value.source) ||
    !isOptionalString(value.correlation_id) ||
    !isOptionalString(value.saga_id) ||
    !isOptionalString(value.step_id) ||
    !isOptionalString(value.epic_id) ||
    !isOptionalString(value.batch_id) ||
    !isOptionalString(value.dispatch_id) ||
    !isOptionalString(value.ticket) ||
    !isObject(value.properties)
  ) {
    return null;
  }
  const properties: LogEntryPayload["properties"] = {};
  for (const [key, propValue] of Object.entries(value.properties)) {
    if (
      propValue === null ||
      propValue === undefined ||
      typeof propValue === "string" ||
      typeof propValue === "number" ||
      typeof propValue === "boolean"
    ) {
      properties[key] = propValue;
    } else {
      properties[key] = String(propValue);
    }
  }
  return {
    seq: value.seq,
    timestamp: value.timestamp,
    level: value.level,
    source_context: value.source_context,
    message: value.message,
    source: value.source,
    correlation_id: value.correlation_id,
    saga_id: value.saga_id,
    step_id: value.step_id,
    epic_id: value.epic_id,
    batch_id: value.batch_id,
    dispatch_id: value.dispatch_id,
    ticket: value.ticket,
    properties,
  };
}

export function parseLogsReply(reply: Record<string, unknown>): LogsEvent | null {
  if (reply.kind === "state") {
    if (
      typeof reply.cursor !== "number" ||
      typeof reply.paused !== "boolean" ||
      (reply.runtime_source !== "available" && reply.runtime_source !== "unavailable") ||
      !isOptionalString(reply.runtime_reason)
    ) {
      return null;
    }
    return {
      type: "state",
      cursor: reply.cursor,
      paused: reply.paused,
      runtimeSource: reply.runtime_source,
      runtimeReason: reply.runtime_reason,
    };
  }
  if (reply.kind === "entries") {
    if (
      typeof reply.cursor !== "number" ||
      typeof reply.dropped !== "number" ||
      !Array.isArray(reply.entries)
    ) {
      return null;
    }
    const entries: LogEntryPayload[] = [];
    for (const raw of reply.entries) {
      const parsed = parseLogEntry(raw);
      if (!parsed) return null;
      entries.push(parsed);
    }
    return {
      type: "entries",
      cursor: reply.cursor,
      dropped: reply.dropped,
      entries,
    };
  }
  return null;
}

export function parseLogsControlReply(reply: Record<string, unknown>): LogsEvent | null {
  const control = reply as Partial<LogsControlReply>;
  if (typeof control.paused !== "boolean") return null;
  return { type: "control", paused: control.paused };
}

export function reduceLogs(state: LogsState, event: LogsEvent): LogsState {
  if (event.type === "state") {
    return {
      ...state,
      cursor: event.cursor,
      paused: event.paused,
      runtimeSource: event.runtimeSource,
      runtimeReason: event.runtimeReason,
      subscribed: true,
    };
  }
  if (event.type === "control") {
    return { ...state, paused: event.paused };
  }
  if (event.type === "entries") {
    const seen = new Set(state.entries.map((entry) => entry.seq));
    const fresh = event.entries.filter((entry) => {
      if (seen.has(entry.seq)) return false;
      seen.add(entry.seq);
      return true;
    });
    const combined = fresh.length > 0 ? [...state.entries, ...fresh].slice(-MAX_LOG_ENTRIES) : state.entries;
    return {
      ...state,
      entries: combined,
      cursor: event.cursor,
      dropped: state.dropped + Math.max(0, event.dropped),
      subscribed: true,
    };
  }
  return state;
}

export function filterLogs(entries: readonly LogEntryPayload[], filter: LogFilter): LogEntryPayload[] {
  const minRank = filter.level ? LEVEL_RANK[filter.level] : 0;
  const sourceContext = filter.sourceContext.trim().toLowerCase();
  const sagaId = filter.sagaId.trim();
  const epicId = filter.epicId.trim();
  const batchId = filter.batchId.trim();
  const dispatchId = filter.dispatchId.trim();
  const ticket = filter.ticket.trim();
  const correlationId = filter.correlationId.trim();
  const search = filter.search.trim().toLowerCase();

  return entries.filter((entry) => {
    if (filter.level && LEVEL_RANK[entry.level] < minRank) return false;
    if (filter.source && entry.source !== filter.source) return false;
    if (sourceContext && !entry.source_context.toLowerCase().includes(sourceContext)) return false;
    if (sagaId && entry.saga_id !== sagaId) return false;
    if (epicId && entry.epic_id !== epicId) return false;
    if (batchId && entry.batch_id !== batchId) return false;
    if (dispatchId && entry.dispatch_id !== dispatchId) return false;
    if (ticket && entry.ticket !== ticket) return false;
    if (correlationId && entry.correlation_id !== correlationId) return false;
    if (search) {
      const hitInFields =
        entry.message.toLowerCase().includes(search) ||
        entry.source_context.toLowerCase().includes(search) ||
        (entry.correlation_id?.toLowerCase().includes(search) ?? false) ||
        (entry.saga_id?.toLowerCase().includes(search) ?? false) ||
        (entry.step_id?.toLowerCase().includes(search) ?? false) ||
        (entry.epic_id?.toLowerCase().includes(search) ?? false) ||
        (entry.batch_id?.toLowerCase().includes(search) ?? false) ||
        (entry.dispatch_id?.toLowerCase().includes(search) ?? false) ||
        (entry.ticket?.toLowerCase().includes(search) ?? false);
      if (hitInFields) return true;
      for (const value of Object.values(entry.properties)) {
        if (value !== null && value !== undefined && String(value).toLowerCase().includes(search)) {
          return true;
        }
      }
      return false;
    }
    return true;
  });
}

/** How many entries are at least as severe as `level`: the rows its filter leaves. */
export const countAtLeast = (entries: readonly LogEntryPayload[], level: LogLevel): number =>
  entries.filter((entry) => LEVEL_RANK[entry.level] >= LEVEL_RANK[level]).length;

/** The console and runtime sources arrive in turns; the list reads them on one time axis. */
export const orderLogs = (entries: readonly LogEntryPayload[]): LogEntryPayload[] =>
  [...entries].sort((a, b) => (a.timestamp < b.timestamp ? -1 : a.timestamp > b.timestamp ? 1 : a.seq - b.seq));

/** Runtime events carry a dispatch or a correlation id but no batch. The ledger knows the batch and
    the ticket of a dispatch, and events with one correlation id belong to one dispatch. */
export function attributeBatches(
  entries: readonly LogEntryPayload[],
  stages: readonly { dispatch_id: string; batch_id: string; ticket: string }[],
): LogEntryPayload[] {
  const byDispatch = new Map(stages.map((stage) => [stage.dispatch_id, stage]));
  const byCorrelation = new Map<string, (typeof stages)[number]>();
  for (const entry of entries) {
    const stage = entry.dispatch_id ? byDispatch.get(entry.dispatch_id) : undefined;
    if (stage && entry.correlation_id) byCorrelation.set(entry.correlation_id, stage);
  }
  return entries.map((entry) => {
    if (entry.batch_id) return entry;
    const stage =
      (entry.dispatch_id ? byDispatch.get(entry.dispatch_id) : undefined) ??
      (entry.correlation_id ? byCorrelation.get(entry.correlation_id) : undefined);
    return stage ? { ...entry, batch_id: stage.batch_id, ticket: entry.ticket ?? stage.ticket } : entry;
  });
}

function matchesScope(entry: LogEntryPayload, scope?: LogScope): boolean {
  if (scope?.batchId && entry.batch_id !== scope.batchId) return false;
  if (scope?.sagaId && entry.saga_id !== scope.sagaId) return false;
  return true;
}

/** The short name of the step an entry belongs to: `build_bundle`, not `<saga id>:qa:build_bundle`. */
export function stageName(entry: LogEntryPayload): string | null {
  const name = entry.properties.step_name;
  if (typeof name === "string" && name.trim()) return stripAnsi(name.trim());
  const step = entry.step_id?.trim();
  if (step) {
    const prefix = `${entry.saga_id ?? ""}:`;
    return stripAnsi(prefix.length > 1 && step.startsWith(prefix) ? step.slice(prefix.length) : step);
  }
  for (const key of ["stage", "stage_name", "phase"] as const) {
    const raw = entry.properties[key];
    if (typeof raw === "string" && raw.trim()) return stripAnsi(raw.trim());
  }
  return null;
}

/** The Saga events of harness-runtime (native/harness-runtime/crates/state/src/saga.rs). A step
    that is only pending has not run, so its status stays unknown. */
const SAGA_EVENT_STATUS: Readonly<Record<string, StageStatus>> = {
  "saga.step_started": "running",
  "saga.step_running": "running",
  "saga.step_retry_forward": "running",
  "saga.step_completed": "ok",
  "saga.pivot_completed": "ok",
  "saga.step_failed": "error",
  "saga.compensation_started": "warn",
  "saga.compensation_completed": "warn",
};

function deriveStatus(entry: LogEntryPayload): StageStatus {
  const event = entry.properties.event;
  const known = typeof event === "string" ? SAGA_EVENT_STATUS[event] : undefined;
  if (known) return known;
  for (const key of ["status", "outcome", "state"] as const) {
    const raw = entry.properties[key];
    if (typeof raw === "string") {
      const value = raw.trim().toLowerCase();
      if (["error", "fail", "failed", "fatal", "blocked", "aborted"].includes(value)) return "error";
      if (["warn", "warning", "degraded"].includes(value)) return "warn";
      if (["running", "started", "working", "in_progress", "active"].includes(value)) return "running";
      if (["ok", "done", "completed", "complete", "passed", "succeeded", "success"].includes(value)) return "ok";
    }
  }
  if (entry.level === "Error" || entry.level === "Fatal") return "error";
  if (entry.level === "Warning") return "warn";
  return "unknown";
}

function worstStatus(current: StageStatus, next: StageStatus): StageStatus {
  return STATUS_RANK[next] > STATUS_RANK[current] ? next : current;
}

/** The current status of each step: its last event that says one. `entries` are in time order. */
class StepStatuses {
  private readonly steps = new Map<string, StageStatus>();

  add(entry: LogEntryPayload, status: StageStatus): void {
    const step = `${entry.saga_id ?? ""}\n${entry.step_id ?? stageName(entry) ?? ""}`;
    if (status !== "unknown" || !this.steps.has(step)) this.steps.set(step, status);
  }

  worst(): StageStatus {
    return [...this.steps.values()].reduce(worstStatus, "unknown");
  }
}

export function buildStageStrip(entries: readonly LogEntryPayload[], scope?: LogScope): StageStrip {
  const buckets = new Map<string, { item: StageItem; steps: StepStatuses }>();
  for (const entry of entries) {
    if (!matchesScope(entry, scope)) continue;
    const stage = stageName(entry);
    if (!stage) continue;
    let bucket = buckets.get(stage);
    if (!bucket) {
      bucket = { item: { stage, status: "unknown", count: 0, lastTimestamp: null }, steps: new StepStatuses() };
      buckets.set(stage, bucket);
    }
    bucket.steps.add(entry, deriveStatus(entry));
    bucket.item.count += 1;
    if (entry.timestamp) bucket.item.lastTimestamp = entry.timestamp;
  }
  if (buckets.size === 0) {
    return { known: false, stages: [], reason: "no_stage_events" };
  }
  const stages = [...buckets.values()].map(({ item, steps }) => ({ ...item, status: steps.worst() }));
  return { known: true, stages, reason: null };
}

/** The Sagas of the buffer, the latest first. */
export function buildSagaTree(entries: readonly LogEntryPayload[], scope?: LogScope): SagaNode[] {
  const grouped = new Map<string, { node: SagaNode; steps: StepStatuses }>();
  for (const entry of entries) {
    if (!matchesScope(entry, scope)) continue;
    if (!entry.saga_id || !entry.saga_id.trim()) continue;
    const sagaId = stripAnsi(entry.saga_id.trim());
    let group = grouped.get(sagaId);
    if (!group) {
      group = {
        node: { sagaId, contour: null, count: 0, status: "unknown", batchId: null, epicId: null, ticket: null, lastTimestamp: null, steps: [] },
        steps: new StepStatuses(),
      };
      grouped.set(sagaId, group);
    }
    const { node, steps } = group;
    steps.add(entry, deriveStatus(entry));
    node.count += 1;
    if (entry.timestamp) node.lastTimestamp = entry.timestamp;
    const stage = stageName(entry);
    if (stage && !node.steps.includes(stage)) node.steps.push(stage);
    const contour = entry.properties.contour;
    if (typeof contour === "string") node.contour ??= stripAnsi(contour);
    node.batchId ??= entry.batch_id;
    node.epicId ??= entry.epic_id;
    node.ticket ??= entry.ticket;
  }
  return [...grouped.values()]
    .map(({ node, steps }) => ({ ...node, status: steps.worst() }))
    .sort((a, b) => (b.lastTimestamp ?? "").localeCompare(a.lastTimestamp ?? "") || a.sagaId.localeCompare(b.sagaId));
}
