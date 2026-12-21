/* The readings of orchestration.snapshot that the v4 Orchestration tabs share (docs/rfc/web-console-v4.md
   R7): stage and batch states, ages, the batch a page opens first and the role-progress segments.
   Every figure is the server's; these helpers only sort, count and word the served lists. */
import type { BatchSummary, BugfixBatch, OrchestrationSnapshot, StageHead } from "../ws/ledger";
import type { HistoryBatch } from "./progress";
import { liveSteps } from "./format";

export const ACTIVE = new Set(["working", "dispatched", "approved"]);
export const ATTENTION = new Set(["failed", "blocked", "auto_stop"]);

/** A pinpoint dot of the 5% colour; `live` is the orange pulse of the one active step. */
export type DotTone = "ok" | "warn" | "err" | "idle" | "live";

export const ageSeconds = (iso: string, now: number): number | null => {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : Math.max(0, (now - at) / 1000);
};
/** How long a finished batch took, from creation to completion; null while it is open or the
    server gives no completion time. */
export const batchDurationSeconds = (batch: BatchSummary): number | null => {
  const end = Date.parse(batch.completed_at ?? "");
  return Number.isNaN(end) ? null : ageSeconds(batch.created_at, end);
};
const stageTime = (stage: StageHead): string => stage.at || stage.started_at;
export const newestFirst = (a: string, b: string) => (a < b ? 1 : a > b ? -1 : 0);

/** The stages of one batch, newest first. */
export const batchStages = (data: OrchestrationSnapshot, batchId: string): StageHead[] =>
  data.ledger.stages.filter((stage) => stage.batch_id === batchId).sort((a, b) => newestFirst(stageTime(a), stageTime(b)));

export function orchCounts(data: OrchestrationSnapshot) {
  const stages = data.ledger.stages;
  return {
    batches: data.ledger.batches.length,
    dispatches: stages.length,
    active: stages.filter((stage) => ACTIVE.has(stage.state)).length,
    attention: stages.filter((stage) => ATTENTION.has(stage.state)).length,
  };
}

export interface BatchStatus {
  tone: DotTone;
  /** A role is at work: the pill carries the orange pulse instead of a dot. */
  live: boolean;
  /** «ждёт гейта» after a report with no next stage, otherwise the batch state word. */
  gate: boolean;
}

/** The status of a batch the way the pipeline cards show it: attention, live work, a coordinator
    gate after a report, or a closed batch. */
export function batchStatus(data: OrchestrationSnapshot, batchId: string, state: string): BatchStatus {
  if (ATTENTION.has(state)) return { tone: "err", live: false, gate: false };
  if (state !== "active") return { tone: "idle", live: false, gate: false };
  const step = liveSteps(data.ledger).find((item) => item.batch === batchId);
  if (step?.kind === "gate") return { tone: "warn", live: false, gate: true };
  if (step?.kind === "role") return { tone: "ok", live: true, gate: false };
  return { tone: "ok", live: false, gate: false };
}

/** The bugfix view of a batch, or null for an ordinary batch. */
export const bugfixOf = (data: OrchestrationSnapshot, batchId: string): BugfixBatch | null =>
  data.bugfix.batches.find((item) => item.batch_id === batchId) ?? null;

/** The batch the tabs open first: the newest unfinished batch of `batch list`, else the newest. */
export function firstBatch(data: OrchestrationSnapshot | null): string {
  if (!data) return "";
  const batches = data.history.batches;
  return (batches.find((batch) => !batch.terminal) ?? batches[0])?.batch_id ?? data.ledger.batches[0]?.batch_id ?? "";
}

/** The segment classes of a coordinator progress status (`orchestration/progress.ts`): done,
    at work (the orange of the live step), waiting for a decision, stopped, or not reached. */
export function segClass(status: string): string {
  const tone =
    status === "done" ? "done" : status === "running" ? "live" : status === "awaiting-decision" ? "wait" : status === "rejected" || status === "blocked" || status === "cancelled" ? "err" : "";
  return tone ? `ds-orch-seg ds-orch-seg-${tone}` : "ds-orch-seg";
}

/** The retried roles of a history batch («developer ×2»), or how many roles finished. */
export function attemptsText(batch: HistoryBatch): string {
  const retried = batch.progress.filter((segment) => segment.attempts > 1).map((segment) => `${segment.role} ×${segment.attempts}`);
  if (retried.length) return retried.join(", ");
  const done = batch.progress.filter((segment) => segment.status === "done").length;
  return `${done}/${batch.progress.length}`;
}

type Counts = Record<string, number>;
/** A map-of-counts figure of the analytics, or an empty map. */
export const countsOf = (figure: unknown): Counts =>
  figure && typeof figure === "object" && !Array.isArray(figure) ? (figure as Counts) : {};
export const numberOf = (figure: unknown): number | null => (typeof figure === "number" ? figure : null);
export const sum = (values: Counts) => Object.values(values).reduce((total, value) => total + value, 0);
