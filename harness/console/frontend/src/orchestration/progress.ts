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

/** The Russian word of each bugfix stage (ADR 0052); the catalog translates it. */
export const BUGFIX_STAGE_LABELS: Readonly<Record<string, string>> = {
  diagnose: "диагностика",
  "confirm-cause": "подтверждение причины",
  developer: "исправление",
  "code-review": "code review",
  changelog: "changelog",
  qa: "QA",
  publish: "публикация",
  "release-gate": "release gate",
};

export interface BugfixSegment {
  stage: string;
  status: ProgressStatus;
}

/** The stage segments of a bugfix batch from the server's stage, stage list and the batch state:
    the stages before the current one are done. A completed batch is all done; an abandoned,
    not-required or deleting batch cancels the current and later stages; a blocked or failed batch
    blocks the current stage; otherwise the current stage runs and the rest wait. */
export function bugfixSegments(view: { stage: string; stages: readonly string[] }, state: string): BugfixSegment[] {
  const at = view.stages.indexOf(view.stage);
  const closed = state === "abandoned" || state === "not-required" || state === "deleting";
  const current: ProgressStatus = state === "blocked" || state === "failed" ? "blocked" : closed ? "cancelled" : "running";
  return view.stages.map((stage, index) => ({
    stage,
    status: state === "completed" || index < at ? "done" : index === at ? current : closed ? "cancelled" : "waiting",
  }));
}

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
