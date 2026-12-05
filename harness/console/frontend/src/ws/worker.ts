/* The tabs of the selected session (#1388): its worker steps page by page (`worker.steps`) and its
   launch facts (`worker.context`). Reads, never authority: one read of each kind at a time, and a
   newer read of a kind supersedes the older one. */

export interface WorkerStepItem {
  kind: string;
  text: string;
}

export interface WorkerPage {
  dispatch_id: string;
  source: string;
  structure: string;
  state: string;
  reason: string | null;
  message: string;
  /** The log byte offset the next page starts from. */
  offset: number;
  reset: boolean;
  more: boolean;
  last_step_age_seconds: number | null;
  steps: WorkerStepItem[];
}

export interface ReadinessCheck {
  name: string;
  state: "ok" | "fail" | "skipped";
}

export interface WorkerContext {
  dispatch_id: string;
  role: string;
  runtime: string;
  model: string;
  effort: string;
  access_mode: string;
  runtime_session_id: string;
  snapshot_commit: string;
  worktree: string;
  failure_kind: string;
  failure_error: string;
  readiness: ReadinessCheck[];
}

export type WorkerRequest = "worker.steps" | "worker.context";

export type WorkerEvent =
  | { type: "worker-page"; page: WorkerPage }
  | { type: "worker-context"; context: WorkerContext }
  | { type: "worker-error"; request: WorkerRequest; dispatchId: string; code: string; message: string };

const object = (v: unknown): v is Record<string, unknown> => v !== null && typeof v === "object" && !Array.isArray(v);
const string = (v: unknown): v is string => typeof v === "string";
const offset = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0;

export function parseWorkerPage(value: unknown): WorkerPage | null {
  if (
    !object(value) ||
    !string(value.dispatch_id) ||
    !string(value.source) ||
    !string(value.structure) ||
    !string(value.state) ||
    !(value.reason === null || string(value.reason)) ||
    !string(value.message) ||
    !offset(value.offset) ||
    typeof value.reset !== "boolean" ||
    typeof value.more !== "boolean" ||
    !(value.last_step_age_seconds === null || offset(value.last_step_age_seconds)) ||
    !Array.isArray(value.steps) ||
    !value.steps.every((step) => object(step) && string(step.kind) && string(step.text))
  ) {
    return null;
  }
  return value as unknown as WorkerPage;
}

const CONTEXT_FIELDS = [
  "dispatch_id",
  "role",
  "runtime",
  "model",
  "effort",
  "access_mode",
  "runtime_session_id",
  "snapshot_commit",
  "worktree",
  "failure_kind",
  "failure_error",
] as const;
const CHECK_STATES = new Set(["ok", "fail", "skipped"]);

export function parseWorkerContext(value: unknown): WorkerContext | null {
  if (
    !object(value) ||
    !CONTEXT_FIELDS.every((field) => string(value[field])) ||
    !Array.isArray(value.readiness) ||
    !value.readiness.every((check) => object(check) && string(check.name) && CHECK_STATES.has(String(check.state)))
  ) {
    return null;
  }
  return value as unknown as WorkerContext;
}

/** The reads of the session tabs over one connection; a reconnect drops the reads it held. */
export function workerReader(
  send: (body: Record<string, unknown>) => string | null,
  settle: (id: string) => void,
  emit: (event: WorkerEvent) => void,
) {
  const held = new Map<WorkerRequest, { id: string; dispatchId: string }>();
  const drop = (request: WorkerRequest) => {
    const read = held.get(request);
    if (read) settle(read.id);
    held.delete(request);
  };
  const ask = (request: WorkerRequest, dispatchId: string, body: Record<string, unknown>): boolean => {
    drop(request);
    const id = send({ type: request, dispatch_id: dispatchId, ...body });
    if (id === null) return false;
    held.set(request, { id, dispatchId });
    return true;
  };
  return {
    reset() {
      drop("worker.steps");
      drop("worker.context");
    },
    steps: (dispatchId: string, from: number): boolean => ask("worker.steps", dispatchId, { offset: from }),
    context: (dispatchId: string): boolean => ask("worker.context", dispatchId, {}),
    reply(reply: Record<string, unknown>): boolean {
      const request = ([...held.entries()].find(([, read]) => read.id === reply.id) ?? [null])[0];
      if (request === null) return false;
      const { dispatchId } = held.get(request)!;
      drop(request);
      const failed = (code: string, message = "") => emit({ type: "worker-error", request, dispatchId, code, message });
      if (reply.type !== request) failed("invalid");
      else if (reply.ok !== true) {
        const error = object(reply.error) ? reply.error : {};
        failed(string(error.code) ? error.code : "unknown", string(error.message) ? error.message : "");
      } else if (request === "worker.steps") {
        const page = parseWorkerPage(reply.page);
        if (page) emit({ type: "worker-page", page });
        else failed("invalid");
      } else {
        const context = parseWorkerContext(reply.context);
        if (context) emit({ type: "worker-context", context });
        else failed("invalid");
      }
      return true;
    },
  };
}
