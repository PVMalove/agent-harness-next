/* The site demo's console server stand-in: a WebSocket that answers the console protocol in the
   page from the synthetic fixtures of tests/web/fixtures. Nothing leaves the page: no network, no
   file is read, and every command or write is refused with a code the console already shows. */
import type { SocketLike } from "../ws/client";
import type { LogEntryPayload } from "../ws/logs";
import HOME from "../../../../../tests/web/fixtures/home-snapshot.json";
import OVERVIEW from "../../../../../tests/web/fixtures/harness-overview.json";
import FEATURES from "../../../../../tests/web/fixtures/features-snapshot.json";
import MAINTENANCE from "../../../../../tests/web/fixtures/harness-maintenance.json";
import REPO_MAP from "../../../../../tests/web/fixtures/repo-map.json";
import HELP_RU from "../../../../../tests/web/fixtures/help-ru.json";
import HELP_EN from "../../../../../tests/web/fixtures/help-en.json";
import CONFIGURATION from "../../../../../tests/web/fixtures/configuration.json";
import DIAGNOSTICS from "../../../../../tests/web/fixtures/diagnostics-report-57.json";
import UPDATE from "../../../../../tests/web/fixtures/update-harness.json";
import UPDATE_DIFF from "../../../../../tests/web/fixtures/update-harness-diff.json";
import OPEN_PROJECT from "../../../../../tests/web/fixtures/open-project.json";
import REPORTS from "../../../../../tests/web/fixtures/reports.json";
import REPORT from "../../../../../tests/web/fixtures/reports-report.json";
import BRIEF from "../../../../../tests/web/fixtures/reports-brief.json";
import TIMELINE from "../../../../../tests/web/fixtures/reports-timeline.json";
import ORCHESTRATION from "../../../../../tests/web/fixtures/orch-snapshot.json";
import CONTAINER_ROUTE from "../../../../../tests/web/fixtures/container-route.json";
import RECOVERY from "../../../../../tests/web/fixtures/recovery.json";
import FMEA from "../../../../../tests/web/fixtures/fmea-snapshot.json";
import BENCHMARK_RUNS from "../../../../../tests/web/fixtures/review-benchmark-runs.json";
import BENCHMARK_COMPARE from "../../../../../tests/web/fixtures/review-benchmark-compare.json";
import BENCHMARK_FINDINGS from "../../../../../tests/web/fixtures/review-benchmark-findings.json";
import BATCH_COMMITS from "../../../../../tests/web/fixtures/batch-commits.json";
import CONTEXT_MAP from "../../../../../tests/web/fixtures/context-map.json";
import SKILL_PROFILES from "../../../../../tests/web/fixtures/skill-profiles.json";
import BOARD_SPECS from "../../../../../tests/web/fixtures/task-board-specs.json";
import BOARD from "../../../../../tests/web/fixtures/task-board.json";
import FEED from "../../../../../tests/web/fixtures/live-steps.json";
import DECISIONS from "../../../../../tests/web/fixtures/decisions.json";
import HARNESS_CATALOG from "../../../../../tests/web/fixtures/job-catalog.json";
import UPDATE_CATALOG from "../../../../../tests/web/fixtures/update-catalog.json";
import SETUP_CATALOG from "../../../../../tests/web/fixtures/setup-catalog.json";
import CONFIGURATION_CATALOG from "../../../../../tests/web/fixtures/configuration-catalog.json";
import RECOVERY_CATALOG from "../../../../../tests/web/fixtures/recovery-catalog.json";

type Body = Record<string, unknown>;

/** The board without the fixture's markup-injection ticket (a test of escaping, not demo data);
    the column, KPI and spec counters follow the tickets that stay. */
const BOARD_TICKETS = BOARD.tickets.filter((ticket) => ticket.id !== "#516");
const DEMO_BOARD = {
  ...BOARD,
  tickets: BOARD_TICKETS,
  columns: BOARD.columns.map((column) => ({
    ...column,
    count: BOARD_TICKETS.filter((ticket) => ticket.column === column.id).length,
  })),
  kpis: {
    ...BOARD.kpis,
    open: BOARD_TICKETS.filter((ticket) => !ticket.closed).length,
    total: BOARD_TICKETS.length,
    with_open_blockers: BOARD_TICKETS.filter((ticket) => !ticket.closed && ticket.open_blockers > 0).length,
  },
};
const DEMO_SPECS = {
  ...BOARD_SPECS,
  specs: BOARD_SPECS.specs.map((spec) =>
    spec.id === BOARD.spec.id ? { ...spec, tickets_open: DEMO_BOARD.kpis.open, tickets_total: DEMO_BOARD.kpis.total } : spec,
  ),
};

/** Paged snapshots with cache facts, by request type. */
const PAGED: Readonly<Record<string, unknown>> = {
  "diagnostics.snapshot": DIAGNOSTICS,
  "harness.maintenance": MAINTENANCE,
  "repo_map.snapshot": REPO_MAP,
  "update_harness.snapshot": UPDATE,
  "open_project.snapshot": OPEN_PROJECT,
  "reports.snapshot": REPORTS,
  "orchestration.snapshot": ORCHESTRATION,
  "container_route.view": CONTAINER_ROUTE,
  "recovery.view": RECOVERY,
  "fmea.snapshot": FMEA,
  "skill_profiles.snapshot": SKILL_PROFILES,
  "review_benchmark.snapshot": BENCHMARK_RUNS,
  "task_board.specs": DEMO_SPECS,
  "task_board.snapshot": DEMO_BOARD,
};

/** Paged snapshots the server sends without cache facts. */
const UNCACHED: Readonly<Record<string, unknown>> = {
  "reports.report": REPORT,
  "reports.brief": BRIEF,
  "reports.timeline": TIMELINE,
  "update_harness.diff": UPDATE_DIFF,
  "batch.commits": BATCH_COMMITS,
  "context_package.map": CONTEXT_MAP,
  "review_benchmark.compare": BENCHMARK_COMPARE,
  "review_benchmark.findings": BENCHMARK_FINDINGS,
};

const VERSION_ID = "20261116T101500Z-0123456789ab";
const SETTINGS: Body = {
  ...CONFIGURATION,
  versions: [
    {
      id: VERSION_ID,
      created_at: "2026-11-16T10:15:00+00:00",
      description: "перед QA",
      files: ["project.json"],
      package_version: "2.1.0",
      problem: "",
    },
  ],
};

/** The contour counters of Home: a quiet window with typed reads and audit records. */
const ACTIVITY = {
  window_seconds: 300,
  events_per_minute: 1.4,
  links: ["decision", "typed", "write", "launch", "audit", "receipts"].map((link) => ({
    link,
    events_per_minute: link === "typed" ? 1.2 : link === "audit" ? 1.4 : link === "write" ? 0.2 : 0,
    last_event_age_seconds: link === "typed" || link === "audit" ? 4.4 : link === "write" ? 200 : null,
    failures_in_window: 0,
    last_failure_age_seconds: null,
    last_success_age_seconds: null,
  })),
  last_event_age_seconds: 4.4,
  events_total_window: 7,
};

/** The catalog commands of every console section; a section asks for its own. */
const COMMANDS: readonly Body[] = [
  HARNESS_CATALOG,
  UPDATE_CATALOG,
  SETUP_CATALOG,
  CONFIGURATION_CATALOG,
  RECOVERY_CATALOG,
  DECISIONS,
].flatMap((catalog) => catalog.commands as Body[]);
const CANCEL_REASON = HARNESS_CATALOG.cancel_reason;

/** «Ход работы»: the shown session's steps and its launch facts. */
const WORKER_STEPS = [
  { kind: "output", text: "Смотрю тесты сервера" },
  { kind: "tool", text: "Read" },
  { kind: "tool-result", text: "line 1\nline 2" },
  { kind: "result", text: "Тесты сервера прошли" },
];
const WORKER_PAGE = {
  source: "structured",
  structure: "available",
  state: "connected",
  reason: null,
  message: "",
  reset: false,
  more: false,
  last_step_age_seconds: 1,
};
const WORKER_CONTEXT = {
  role: "developer",
  runtime: "claude",
  model: "claude-opus-5-5",
  effort: "high",
  access_mode: "container",
  runtime_session_id: "sess-1",
  snapshot_commit: "0123456789ab",
  worktree: "issue-885-x",
  failure_kind: "",
  failure_error: "",
  readiness: [{ name: "Checkout", state: "ok" }],
};

/** «Логи»: two QA Sagas of the runtime, one finished and one stopped at the checks, between two
    console events. The step and event names are those of harness-runtime. */
const LOG_START = Date.parse("2026-11-08T12:00:00Z");
const sagaLogs = (sagaId: string, batch: Body, offset: number, steps: readonly [string, string][]): Body[] =>
  steps.map(([step, event], index) => ({
    offset: offset + index * 9,
    level: event === "step_failed" ? "Warning" : "Debug",
    source: "runtime",
    source_context: "harness.runtime.saga.step",
    message: `saga step ${event.replace("step_", "")}`,
    correlation_id: `corr-${sagaId}`,
    saga_id: sagaId,
    step_id: `${sagaId}:qa:${step}`,
    ...batch,
    properties: { event: `saga.${event}`, contour: "qa_run", step_name: step, attempt: 1 },
  }));
const consoleLog = (offset: number, level: string, message: string): Body => ({
  offset,
  level,
  source: "console",
  source_context: "harness.console.backend.server",
  message,
  properties: {},
});
const LOG_ENTRIES: readonly LogEntryPayload[] = [
  consoleLog(0, "Information", "console server started"),
  ...sagaLogs("qa-886-1", { batch_id: "b-886", dispatch_id: "d-old", ticket: "#886" }, 5, [
    ["build_bundle", "step_started"],
    ["build_bundle", "step_completed"],
    ["prepare_env", "step_started"],
    ["prepare_env", "step_completed"],
    ["run_stages", "step_started"],
    ["run_stages", "step_completed"],
    ["collect_evidence", "step_started"],
    ["collect_evidence", "step_completed"],
    ["cleanup", "step_started"],
    ["cleanup", "step_completed"],
  ]),
  ...sagaLogs("qa-887-1", { batch_id: "b-887", dispatch_id: "d-qa", ticket: "#887" }, 120, [
    ["build_bundle", "step_started"],
    ["build_bundle", "step_completed"],
    ["prepare_env", "step_started"],
    ["prepare_env", "step_completed"],
    ["run_stages", "step_started"],
    ["run_stages", "step_failed"],
  ]),
  consoleLog(180, "Information", "websocket client connected"),
].map(({ offset, ...entry }, index) => ({
  seq: index + 1,
  timestamp: new Date(LOG_START + Number(offset) * 1000).toISOString(),
  correlation_id: null,
  saga_id: null,
  step_id: null,
  epic_id: null,
  batch_id: null,
  dispatch_id: null,
  ticket: null,
  ...entry,
})) as LogEntryPayload[];

const DEMO_REFUSAL = "Демонстрация: команды не выполняются.";

const paged = (value: unknown, cached: boolean): Body => {
  const text = JSON.stringify(value);
  const page: Body = { snapshot_id: 1, text, next: text.length, done: true };
  return cached ? { ...page, cached: true, age_seconds: 3 } : page;
};

const refuse = (code: string): Body => ({ ok: false, error: { code, message: DEMO_REFUSAL } });

/** The replies to one request, without the envelope (`v`, `id`, `type`, `ok: true`). A request the
    demo does not serve gets a refusal, so the client never waits for a reply. */
export function answer(request: Body): Body[] {
  const type = String(request.type);
  if (type === "home.snapshot") return [{ cached: true, age_seconds: 3, snapshot: HOME, activity: ACTIVITY }];
  if (type === "orchestration.subscribe") return [{ kind: "events", cursor: "demo-0", events: [] }];
  if (type === "harness.overview") return [{ cached: true, age_seconds: 3, ...OVERVIEW }];
  if (type === "features.snapshot") return [{ ...FEATURES }];
  if (type === "help.snapshot") return [paged(request.language === "en" ? HELP_EN : HELP_RU, true)];
  if (type === "configuration.snapshot") {
    const version = request.version ? { version: { id: VERSION_ID, error: "", files: SETTINGS.files } } : {};
    return [paged({ ...SETTINGS, ...version }, true)];
  }
  if (type in PAGED) return [paged(PAGED[type], true)];
  if (type in UNCACHED) return [paged(UNCACHED[type], false)];
  if (type === "steps.subscribe") return [{ ...FEED.roster }, { ...FEED.steps }];
  if (type === "logs.subscribe") {
    const cursor = LOG_ENTRIES.length;
    return [
      { kind: "state", cursor, paused: false, runtime_source: "available", runtime_reason: null },
      { kind: "entries", cursor, dropped: 0, entries: LOG_ENTRIES },
    ];
  }
  if (type === "logs.pause" || type === "logs.resume") return [{ paused: type === "logs.pause" }];
  if (type === "worker.steps") {
    const offset = Number(request.offset) || 0;
    const steps = offset === 0 ? WORKER_STEPS : [];
    return [{ page: { ...WORKER_PAGE, dispatch_id: request.dispatch_id, offset: offset + steps.length, steps } }];
  }
  if (type === "worker.context") return [{ context: { ...WORKER_CONTEXT, dispatch_id: request.dispatch_id } }];
  if (type === "decisions.snapshot") return [{ snapshot: DECISIONS.snapshot }];
  if (type === "job.catalog") {
    return [{ commands: COMMANDS.filter((command) => command.section === request.section), cancel_reason: CANCEL_REASON }];
  }
  if (type === "job.list") return [{ jobs: [] }];
  // Commands and writes never run here: the console shows these refusals as it shows the server's.
  if (type === "job.start") return [refuse("unavailable_command")];
  if (type === "job.cancel") return [refuse("not_running")];
  if (type === "job.subscribe") return [refuse("unknown_job")];
  return [refuse("unavailable")];
}

/** Delay of a reply, so the screens show their loading state for a moment as with a server. */
const REPLY_DELAY_MS = 40;

/** The WebSocket of the demo: opens at once and answers every request with `answer`. */
export class DemoSocket extends EventTarget implements SocketLike {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readyState = DemoSocket.CONNECTING;
  readonly protocol = "";
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: unknown) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(readonly url: string) {
    super();
    setTimeout(() => {
      if (this.readyState !== DemoSocket.CONNECTING) return;
      this.readyState = DemoSocket.OPEN;
      this.fire(new Event("open"), this.onopen);
    }, 0);
  }

  send(data: string): void {
    if (this.readyState !== DemoSocket.OPEN) return;
    let request: Body;
    try {
      request = JSON.parse(data) as Body;
    } catch {
      return;
    }
    for (const reply of answer(request)) {
      const frame = JSON.stringify({ v: 1, id: request.id, type: request.type, ok: true, ...reply });
      setTimeout(() => {
        if (this.readyState === DemoSocket.OPEN) this.fire(new MessageEvent("message", { data: frame }), this.onmessage);
      }, REPLY_DELAY_MS);
    }
  }

  close(): void {
    if (this.readyState === DemoSocket.CLOSED) return;
    this.readyState = DemoSocket.CLOSED;
    setTimeout(() => this.fire(new Event("close"), this.onclose), 0);
  }

  private fire<E extends Event>(event: E, handler: ((event: E) => void) | null): void {
    this.dispatchEvent(event);
    handler?.(event);
  }
}
