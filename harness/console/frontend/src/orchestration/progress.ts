/* The batch history of the orchestration.snapshot: every batch from `batch list` with the
   coordinator's role progress (harness/console/kernel/batch_history.py `History.to_payload`).
   The statuses are the coordinator's enums; nothing here derives them from the ledger. The
   shape checks are local so that ws/ledger.ts can import this module without a cycle. */

export type ProgressStatus =
  | "done"
  | "running"
  | "awaiting-decision"
  | "rejected"
  | "blocked"
  | "cancelled"
  | "waiting";

export interface ProgressSegment {
  role: string;
  status: string;
  attempts: number;
}

export interface HistoryBatch {
  batch_id: string;
  ticket: string;
  branch: string;
  state: string;
  created_at: string;
  terminal: boolean;
  dispatches: number;
  open_dispatches: number;
  next_action: string;
  progress: ProgressSegment[];
}

export interface BatchHistory {
  batches: HistoryBatch[];
  /** The core's text when `batch list` could not be read, otherwise empty. */
  unavailable: string;
}

type Check = (value: unknown) => boolean;
const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const count: Check = (value) => Number.isSafeInteger(value) && (value as number) >= 0;
const string: Check = (value) => typeof value === "string";
const flag: Check = (value) => typeof value === "boolean";
const list =
  (check: Check): Check =>
  (value) =>
    Array.isArray(value) && value.every(check);
const exact =
  (schema: Record<string, Check>): Check =>
  (value) =>
    isObject(value) &&
    Object.keys(value).length === Object.keys(schema).length &&
    Object.entries(schema).every(([key, check]) => Object.hasOwn(value, key) && check(value[key]));

const segment = exact({ role: string, status: string, attempts: count });
const historyBatch = exact({
  batch_id: string,
  ticket: string,
  branch: string,
  state: string,
  created_at: string,
  terminal: flag,
  dispatches: count,
  open_dispatches: count,
  next_action: string,
  progress: list(segment),
});

/** Whether `value` is the history payload of the orchestration snapshot. */
export const isBatchHistory: Check = exact({ batches: list(historyBatch), unavailable: string });

/** The Russian word of each status for a segment's title; the catalog translates it. */
export const PROGRESS_WORDS: Readonly<Record<string, string>> = {
  done: "готово",
  running: "выполняется",
  "awaiting-decision": "ждёт решения",
  rejected: "отклонено",
  blocked: "заблокировано",
  cancelled: "отменено",
  waiting: "ожидает",
};

/** The mini-step class of a status: the card's existing `done` and `current` looks. */
export const progressClass = (status: string): "done" | "current" | "" =>
  status === "done" ? "done" : status === "running" || status === "awaiting-decision" ? "current" : "";
