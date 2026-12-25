/* The v4 «Ход работы» blocks over the live roster and the ledger snapshot (docs/rfc/web-console-v4.md
   R6): the session route with the orange pulse on the working stage, the batch timeline and the
   statistics. Counts come from the roster or the server's analytics; a figure without a source shows
   an explicit no-data state. */
import { Fragment, useState } from "react";
import { compactDuration, useI18n } from "../i18n";
import type { Language } from "../i18n";
import type { Analytics, Ledger, StageHead } from "../ws/ledger";
import type { HeldStep, RosterDispatch } from "../ws/steps";

export type SessionStatus = "running" | "blocked" | "awaiting" | "other";

/** The live dispatch states (`LIVE_DISPATCH_STATES`). */
const LIVE_STATES: ReadonlySet<string> = new Set(["dispatched", "working"]);
/** The closed batch states (`TERMINAL_BATCH_STATES`): nothing in such a batch waits for a decision. */
const CLOSED_BATCH_STATES: ReadonlySet<string> = new Set(["completed", "not-required", "abandoned", "deleting"]);

/** Whether the dispatch is a direct /fast-implement run (no coordinator batch). */
export const isFastImplement = (entry: { purpose?: string | null }): boolean => entry.purpose === "fast-implement";

/** Whether the dispatch is running now. */
export const isLive = (entry: RosterDispatch): boolean => LIVE_STATES.has(entry.state);

/** Decisions that accept a reported dispatch as completed. */
const ACCEPTED_DECISIONS: ReadonlySet<string> = new Set(["accept", "accept-conditional", "override-warning"]);

/** Whether a reported dispatch finished with an accepted decision (or in a completed batch). */
export const isCompletedDispatch = (entry: RosterDispatch): boolean =>
  entry.state === "reported" &&
  (ACCEPTED_DECISIONS.has(entry.decision ?? "") || entry.batch_state === "completed" || entry.batch_state === "not-required");

/** The mockup's status of one roster entry; a dispatch of a closed batch or one that already has
    a recorded coordinator decision waits for nothing (#1388). */
export function sessionStatus(entry: RosterDispatch): SessionStatus {
  if (CLOSED_BATCH_STATES.has(entry.batch_state)) return "other";
  if (entry.state === "failed" || entry.state === "blocked" || entry.batch_state === "blocked") return "blocked";
  if (isLive(entry)) return "running";
  if (entry.decision) return "other";
  if (entry.batch_state === "awaiting-approval" || entry.state === "reported" || entry.state === "approved") {
    return "awaiting";
  }
  return "other";
}

export const STATUS_TONE: Record<SessionStatus, string> = { running: "ok", blocked: "err", awaiting: "warn", other: "" };

/** The mockup's status icons and labels of a session; "other" keeps the state's own label. */
export const STATUS_ICON: Record<SessionStatus, string> = { running: "play", blocked: "blocked", awaiting: "awaiting", other: "completed" };
export const STATUS_LABEL: Record<Exclude<SessionStatus, "other">, string> = {
  running: "Выполняется",
  blocked: "Заблокировано",
  awaiting: "Ждёт решения",
};

/** The mockup's role names and icons; a role without one keeps its own name and the activity glyph. */
export const ROLE_NAMES: Record<string, string> = {
  architect: "Architect",
  diagnostician: "Diagnostician",
  developer: "Developer",
  "code-review": "Review",
  review: "Review",
  qa: "QA",
  verification: "Verification",
  publish: "Publisher",
};
export const ROLE_ICON: Record<string, string> = {
  architect: "architect",
  diagnostician: "diagnostician",
  developer: "developer",
  "code-review": "review",
  review: "review",
  qa: "qa",
  verification: "shield",
  publish: "upload",
};
/** The role label key of a roster dispatch: publish runs use `publish` (Publisher). */
export const dispatchRole = (entry: { role: string; purpose?: string | null }): string =>
  entry.purpose === "publish" ? "publish" : entry.role;
export const roleName = (role: string): string => ROLE_NAMES[role] ?? role;
export const roleIcon = (role: string): string => ROLE_ICON[role] ?? "activity";

export function statusCounts(dispatches: readonly RosterDispatch[]): Record<"all" | SessionStatus, number> {
  const counts = { all: dispatches.length, running: 0, blocked: 0, awaiting: 0, other: 0 };
  for (const entry of dispatches) counts[sessionStatus(entry)] += 1;
  return counts;
}

/** One batch of a task group: its consecutive roster rows. */
export type BatchGroup = {
  batch_id: string;
  batch_created_at: string;
  batch_state: string;
  /** Whether the coordinator accepts `batch mark-delete` for this batch (server-side rule). */
  batch_deletable: boolean;
  branch: string;
  dispatches: RosterDispatch[];
};
/** One task of the sessions panel: its consecutive batches. */
export type TaskGroup = { ticket: string; batches: BatchGroup[] };

/** The roster rows grouped by task and batch. The server already orders the roster (tickets by
    descending number, batches from newest to oldest, dispatches in pipeline order), so only
    consecutive rows are joined and nothing is sorted here. */
export function taskGroups(dispatches: readonly RosterDispatch[]): TaskGroup[] {
  const groups: TaskGroup[] = [];
  for (const entry of dispatches) {
    let group = groups.at(-1);
    if (!group || group.ticket !== entry.ticket) {
      group = { ticket: entry.ticket, batches: [] };
      groups.push(group);
    }
    let batch = group.batches.at(-1);
    const sameBatch =
      batch &&
      (isFastImplement(entry) && !entry.batch_id
        ? batch.dispatches.length === 1 && batch.dispatches[0]!.dispatch_id === entry.dispatch_id
        : batch.batch_id === entry.batch_id && !(batch.dispatches.length > 0 && isFastImplement(batch.dispatches[0]!)));
    if (!batch || !sameBatch) {
      batch = {
        batch_id: entry.batch_id,
        batch_created_at: entry.batch_created_at,
        batch_state: entry.batch_state,
        batch_deletable: isFastImplement(entry) ? false : entry.batch_deletable,
        branch: entry.branch,
        dispatches: [],
      };
      group.batches.push(batch);
    }
    batch.dispatches.push(entry);
  }
  return groups;
}

/** What the trash icon of a batch header marks for deletion: the batch with the dispatches the
    confirmation lists. Whether marking is allowed is the server's `batch_deletable`; the
    coordinator checks it again. */
export interface DeleteTarget {
  batch_id: string;
  enabled: boolean;
  dispatches: string[];
}

/** The batch target: enabled for a closed batch only; it lists every dispatch of the batch in the
    whole roster, never a filtered list of the panel. */
export function batchTarget(batch: BatchGroup, roster: readonly RosterDispatch[]): DeleteTarget {
  return {
    batch_id: batch.batch_id,
    enabled: batch.batch_deletable,
    dispatches: roster.filter((entry) => entry.batch_id === batch.batch_id).map((entry) => entry.dispatch_id),
  };
}

/** The rows the event and step lists hold before they say how many they leave out; the lists
    scroll in their block. */
export const EVENT_LIMIT = 50;

/** Whole minutes between an ISO time and `now`; null for an unknown time. */
export function ageMinutes(iso: string, now: number): number | null {
  const at = Date.parse(iso);
  return iso && !Number.isNaN(at) ? Math.max(0, Math.round((now - at) / 60000)) : null;
}

/** Whole minutes in the console's duration wording (`2 ч 7 мин`), `—` when unknown. */
export const formatMinutes = (minutes: number | null, language: Language): string =>
  minutes === null ? "—" : compactDuration(minutes * 60, language);

const BATCH_UUID = /^batch-([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** A batch UUID as `b` and its first eight hex digits (`b33a96be6`); an id of another form is kept.
    The TUI words it the same way. */
export const shortBatch = (batchId: string): string => batchId.replace(BATCH_UUID, (_whole, head: string) => `b${head}`);

/** An ISO time as the day, month and minute without the year (`04-12 08:39`), in the time's own
    zone like the TUI; "" when unreadable. */
export function shortMoment(iso: string): string {
  const found = /^\d{4}-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
  return found ? `${found[2]}-${found[1]} ${found[3]}:${found[4]}` : "";
}

/** The moment a session row shows: the start of a running dispatch, the end of another. */
export const sessionMoment = (entry: RosterDispatch): string =>
  shortMoment(isLive(entry) ? entry.started_at : entry.last_event_at || entry.started_at);

/** Whole minutes a dispatch ran: up to `now` while it runs, from its start to its latest state
    change once it ended (#1388); null when a time is unknown. */
export function ranMinutes(entry: RosterDispatch, now: number): number | null {
  if (isLive(entry)) return ageMinutes(entry.started_at, now);
  const end = Date.parse(entry.last_event_at);
  return Number.isNaN(end) ? null : ageMinutes(entry.started_at, end);
}


/** The runtime names of the console; another runtime keeps its own id. */
export const RUNTIME_NAMES: Readonly<Record<string, string>> = {
  claude: "Claude Code",
  codex: "Codex",
  antigravity: "Antigravity",
};
export const runtimeName = (runtime: string): string => RUNTIME_NAMES[runtime] ?? runtime;
/** Whether a runtime's log carries structure: Claude Code and Antigravity logs emit structured
    JSON events, a Codex log is a plain tail. null for an unknown runtime. */
export const runtimeSource = (runtime: string): "structured" | "plain" | null =>
  runtime === "claude" || runtime === "antigravity" ? "structured" : runtime === "codex" ? "plain" : null;

/** The one no-data token: a muted caption-size word, the reason in its tooltip. */
export function NoData({ why }: { why?: string }) {
  const { t } = useI18n();
  return (
    <span className="muted no-data" title={why ?? t("Недоступно в текущем снимке")}>
      {t("нет данных")}
    </span>
  );
}

/** The orange heartbeat trace of the working stage (the mockup's `pulse-orange-ico`). */
export function Pulse() {
  return (
    <svg className="ds-aa-pulse-live" viewBox="0 0 24 14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M1 7h4.5l2.2-5 3.1 10 2.5-5H23" />
    </svg>
  );
}

const BASE_ROUTE: [string, string[]][] = [
  ["Architect", ["architect"]],
  ["Developer", ["developer"]],
  ["Review", ["review", "code-review"]],
  ["QA", ["qa"]],
  ["Publish", ["developer"]],
];

/** Build the route stages for a batch: include Diagnostician and Verification only when present. */
function routeForBatch(batch: readonly RosterDispatch[]): [string, string[]][] {
  const hasDiagnostician = batch.some((entry) => entry.role === "diagnostician");
  const hasVerification = batch.some((entry) => entry.role === "verification");
  const steps: [string, string[]][] = [];
  if (hasDiagnostician) steps.push(["Diagnostician", ["diagnostician"]]);
  for (const stage of BASE_ROUTE) {
    steps.push(stage);
    if (stage[0] === "QA" && hasVerification) {
      steps.push(["Verification", ["verification"]]);
    }
  }
  return steps;
}

/** A roster dispatch belongs to a route stage by role; publish is a developer dispatch with
    purpose `publish`, and the Developer stage never counts it. */
function onStage(name: string, roles: string[], entry: RosterDispatch): boolean {
  if (!roles.includes(entry.role)) return false;
  if (name === "Publish") return entry.purpose === "publish";
  return entry.purpose !== "publish";
}

type StageState = "pending" | "done" | "current";

export interface RetryLoop {
  from: string;
  count: number;
}

/** Detect developer retries after a later stage (Review, QA, Publish) from chronological batch order. */
export function developerRetries(batch: readonly RosterDispatch[]): { devRuns: number; loops: RetryLoop[] } {
  const ordered = batch
    .map((entry, index) => ({ entry, index, at: Date.parse(entry.started_at || entry.last_event_at) }))
    .sort((a, b) => {
      const aOk = !Number.isNaN(a.at);
      const bOk = !Number.isNaN(b.at);
      if (aOk && bOk && a.at !== b.at) return a.at - b.at;
      return a.index - b.index;
    })
    .map(({ entry }) => entry);
  const route = routeForBatch(batch);
  const stageOf = (entry: RosterDispatch): string | null => {
    for (const [name, roles] of route) {
      if (onStage(name, roles, entry)) return name;
    }
    return null;
  };
  let devRuns = 0;
  let lastAfterDev: string | null = null;
  const counts = new Map<string, number>();
  for (const entry of ordered) {
    const stage = stageOf(entry);
    if (!stage) continue;
    if (stage === "Developer") {
      if (devRuns > 0 && lastAfterDev) {
        counts.set(lastAfterDev, (counts.get(lastAfterDev) ?? 0) + 1);
      }
      devRuns += 1;
      lastAfterDev = null;
    } else if (stage === "Review" || stage === "QA" || stage === "Publish") {
      if (devRuns > 0) lastAfterDev = stage;
    }
  }
  const loops = [...counts.entries()].map(([from, count]) => ({ from, count }));
  return { devRuns, loops };
}

/** The route of the selected session's batch: Architect › Developer › Review › QA › Publish › PR in
    one raised row (the mockup's animation 3); the stage of the shown session is raised. The working stage carries the orange pulse; when no
    stage works and the session waits for a decision, its stage carries the warning radar. The
    state of each stage is its tooltip and stays for assistive technology. */
export function SessionRoute({
  session,
  dispatches,
  prState,
  prUrl = "",
}: {
  session: RosterDispatch;
  dispatches: readonly RosterDispatch[];
  prState: string | null;
  prUrl?: string;
}) {
  const { t, state: stateText } = useI18n();
  const batch = dispatches.filter((entry) => entry.batch_id === session.batch_id);
  const route = routeForBatch(batch);
  const retries = developerRetries(batch);
  const retryFrom = new Set(retries.loops.map((loop) => loop.from));
  const steps = route.map(([name, roles]) => {
    const entry = batch.filter((item) => onStage(name, roles, item)).at(-1);
    const state: StageState = !entry ? "pending" : sessionStatus(entry) === "running" ? "current" : "done";
    return { name, state, entry, self: onStage(name, roles, session), label: entry ? stateText(entry.state) : t("Не начат") };
  });
  // Only a PR the tracker found passes the stage; a missing one is not open, an unknown one unchecked.
  const prFound = prState === "found";
  const prLabel = prFound
    ? prUrl
      ? t("Открыт · {url}", { url: prUrl })
      : t("Открыт")
    : prState === "missing"
      ? t("Не открыт")
      : t("Не начат");
  steps.push({ name: "PR", state: prFound ? "done" : "pending", entry: undefined, self: false, label: prLabel });
  // No stage works and the session waits: its own stage is the current one, in the warning tone.
  const waiting = !steps.some((step) => step.state === "current") && sessionStatus(session) === "awaiting";
  const shown = steps.map((step) => ({
    ...step,
    warn: waiting && step.entry?.dispatch_id === session.dispatch_id,
    state: waiting && step.entry?.dispatch_id === session.dispatch_id ? ("current" as StageState) : step.state,
  }));
  const devRetryCount = Math.max(0, retries.devRuns - 1);
  return (
    <div className="ds-aa-route-wrap">
      <div className="ds-aa-route" id="work-route" role="list" aria-label={t("Маршрут сессии")}>
        {shown.map((step, index) => {
          const next = shown[index + 1];
          const hasBackArrow = step.name === "Developer" && retryFrom.size > 0;
          const chevrons = !next
            ? null
            : next.state === "current"
              ? `ds-aa-chevs ds-aa-chevs-active${next.warn ? " ds-aa-chevs-warn" : ""}`
              : step.state === "done" && next.state === "done"
                ? "ds-aa-chevs ds-aa-chevs-done"
                : "ds-aa-chevs";
          const isPrLink = step.name === "PR" && prFound && Boolean(prUrl);
          const nodeClass = `ds-aa-node ds-aa-node-${step.state}${step.warn ? " ds-aa-node-warn" : ""}${step.self ? " ds-aa-node-self" : ""}${isPrLink ? " ds-aa-node-link" : ""}`;
          const nodeBody = (
            <>
              {step.state === "current" && !step.warn ? (
                <Pulse />
              ) : (
                <span className="ds-aa-radar" aria-hidden="true">
                  {step.warn ? <span className="ds-aa-wave-live" /> : null}
                  <span className="ds-aa-core" />
                </span>
              )}
              <span>{step.name}</span>
              {step.name === "Developer" && devRetryCount > 0 ? (
                <span className="ds-aa-retry-badge" data-retries={devRetryCount} title={t("Повторы разработчика: {count}", { count: devRetryCount })}>
                  ↺{devRetryCount}
                </span>
              ) : null}
              <span className="ds-sr"> · {step.label}</span>
            </>
          );
          return (
            <Fragment key={step.name}>
              {isPrLink ? (
                <a
                  role="listitem"
                  className={nodeClass}
                  href={prUrl}
                  target="_blank"
                  rel="noreferrer"
                  data-step={step.name}
                  data-state={step.state}
                  title={step.label}
                >
                  {nodeBody}
                </a>
              ) : (
                <span
                  role="listitem"
                  className={nodeClass}
                  aria-current={step.self ? "step" : undefined}
                  data-step={step.name}
                  data-state={step.state}
                  title={step.label}
                >
                  {nodeBody}
                </span>
              )}
              {chevrons ? (
                <span className={`${chevrons}${hasBackArrow ? " ds-aa-chevs-retry" : ""}`} aria-hidden="true">
                  <span className="ds-aa-chev-row">
                    <i>›</i>
                    <i>›</i>
                    <i>›</i>
                  </span>
                  {hasBackArrow ? (
                    <span className="ds-aa-chev-back" data-retry-back="true">
                      <i>‹</i>
                      <i>‹</i>
                      <i>‹</i>
                    </span>
                  ) : null}
                </span>
              ) : null}
            </Fragment>
          );
        })}
      </div>
      {retries.loops.length > 0 ? (
        <div className="ds-aa-retry-row" data-retry-loops="true" role="status">
          {retries.loops.map((loop) => (
            <span className="ds-aa-retry-chip" key={loop.from} data-retry-from={loop.from}>
              <span className="ds-aa-retry-arrows" aria-hidden="true">‹‹‹</span>
              <span>
                {loop.from} → Developer · {t("повтор")} ×{loop.count}
              </span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

interface Segment {
  role: string;
  from: number;
  to: number;
  tone: "done" | "active" | "wait" | "block";
}

/** The ledger states that wait for a start or a decision (the mockup's «ожидание»). */
const WAITING = new Set(["approved", "awaiting_approval", "queued"]);
/** A live stage whose worker has not sent a heartbeat for this long is shown as silent. */
const SILENT_MINUTES = 15;

export interface TimelineRow {
  batch: string;
  ticket: string;
  /** Minutes from the batch's first stage to its last end (or now). */
  total: number;
  segments: Segment[];
  /** Minutes since the last recorded event or heartbeat; null when none is known. */
  last: number | null;
  silent: boolean;
}

/** The timeline rows of the ledger stages, one row per batch, minutes from its first stage. */
export function timelineRows(stages: readonly StageHead[], now: number): TimelineRow[] {
  const byBatch = new Map<string, StageHead[]>();
  for (const stage of stages) {
    if (!stage.started_at) continue;
    byBatch.set(stage.batch_id, [...(byBatch.get(stage.batch_id) ?? []), stage]);
  }
  return [...byBatch.entries()].map(([batch, items]) => {
    const start = Math.min(...items.map((item) => Date.parse(item.started_at)));
    const segments = items.map((item): Segment => {
      const open = item.state === "working" || item.state === "dispatched";
      const end = open ? now : Date.parse(item.at) || now;
      const from = Math.round((Date.parse(item.started_at) - start) / 60000);
      return {
        role: item.role,
        from,
        to: Math.max(from + 1, Math.round((end - start) / 60000)),
        tone: open ? "active" : item.state === "failed" || item.state === "blocked" ? "block" : WAITING.has(item.state) ? "wait" : "done",
      };
    });
    const times = items.flatMap((item) => [Date.parse(item.at), Date.parse(item.heartbeat_at)]).filter((time) => !Number.isNaN(time));
    const last = times.length ? Math.max(0, Math.round((now - Math.max(...times)) / 60000)) : null;
    const live = items.filter((item) => item.state === "working" || item.state === "dispatched");
    const silent = live.some((item) => {
      const beat = Date.parse(item.heartbeat_at || item.started_at);
      return !Number.isNaN(beat) && now - beat > SILENT_MINUTES * 60000;
    });
    return { batch, ticket: items[0]!.ticket, total: Math.max(...segments.map((segment) => segment.to)), segments, last, silent };
  });
}

const AXIS_STEPS = [5, 10, 15, 30, 60, 120, 240, 480, 720, 1440, 2880, 10080];

/** The time axis of the timeline: a tick step from 5 minutes to a week so that at most six steps
    cover the longest row, and its labels in minutes or hours. */
export function timelineAxis(longest: number, language: Language): { span: number; ticks: { at: number; label: string }[] } {
  const step = AXIS_STEPS.find((candidate) => longest / candidate <= 6) ?? AXIS_STEPS.at(-1)!;
  const span = Math.max(step, Math.ceil(longest / step) * step);
  const [minute, hour] = language === "ru" ? ["м", "ч"] : ["m", "h"];
  const ticks = [];
  for (let at = 0; at <= span; at += step) ticks.push({ at, label: step < 60 ? `${at}${minute}` : `${at / 60}${hour}` });
  return { span, ticks };
}

const LEGEND: [Segment["tone"], string][] = [
  ["done", "готово"],
  ["active", "активно"],
  ["wait", "ожидание"],
  ["block", "блок"],
];

/** The batches of the ledger on one time axis; the task filter beside the title keeps one ticket's
    batches, and the axis then spans only them (#1388). */
export function ActivityTimeline({ ledger, now }: { ledger: Ledger | null; now: number }) {
  const { t, language } = useI18n();
  const [ticket, setTicket] = useState("");
  const all = ledger ? timelineRows(ledger.stages, now) : [];
  // Newest ticket first, as the task filter of the overview.
  const tickets = [...new Set(all.map((row) => row.ticket).filter(Boolean))].sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
  const rows = ticket ? all.filter((row) => row.ticket === ticket) : all;
  const axis = timelineAxis(Math.max(1, ...rows.map((row) => row.total)), language);
  const max = axis.span;
  const last = (row: TimelineRow) => (row.last === null ? "—" : `${row.silent ? `${t("тишина")} ` : ""}${formatMinutes(row.last, language)}`);
  return (
    <section className="ds-panel ds-aa-island ds-aa-timeline" id="work-timeline">
      <div className="ds-aa-island-head">
        <div className="ds-aa-title-row">
          <h2 className="ds-aa-h">{t("Таймлайн batch")}</h2>
          <select className="ds-aa-select ds-aa-select-auto" aria-label={t("Выбрать задачу")} value={ticket} onChange={(event) => setTicket(event.target.value)}>
            <option value="">{t("Все задачи")}</option>
            {tickets.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </div>
        <span className="ds-aa-meta">{t("прошлое и текущий шаг · без внутренних рассуждений")}</span>
      </div>
      {rows.length === 0 ? (
        <div className="ds-aa-empty">{ledger ? t("Этапов с временем начала нет") : t("Снимок оркестрации ещё не получен")}</div>
      ) : (
        <div className="ds-aa-gantt" tabIndex={0} role="region" aria-label={t("Таймлайн")} data-scroll="list">
          <div className="ds-aa-gantt-axis">
            <span>{t("Задача")}</span>
            <div className="ds-aa-gantt-ticks">
              {axis.ticks.map((tick) => (
                <span key={tick.at} style={{ left: `${(tick.at / max) * 100}%` }}>
                  {tick.label}
                </span>
              ))}
            </div>
            <span>{t("последнее")}</span>
          </div>
          {rows.map((row) => (
            <div className="ds-aa-gantt-row" key={row.batch} data-batch={row.batch}>
              <div className="ds-aa-gantt-name">
                <b>{row.ticket || row.batch}</b>
                <small>
                  {formatMinutes(row.total, language)} · {shortBatch(row.batch)}
                </small>
              </div>
              <div className="ds-aa-gantt-track">
                {row.segments.map((segment, index) => (
                  <div
                    key={index}
                    className={`ds-aa-seg ds-aa-seg-${segment.tone}`}
                    data-tone={segment.tone}
                    style={{ left: `${(segment.from / max) * 100}%`, width: `${((segment.to - segment.from) / max) * 100}%` }}
                    title={`${roleName(segment.role)} · ${segment.from}–${segment.to} ${t("мин")}`}
                  >
                    <span>{roleName(segment.role)}</span>
                  </div>
                ))}
              </div>
              <div className={`ds-aa-gantt-last${row.silent ? " ds-aa-silent" : ""}`} title={last(row)}>
                {last(row)}
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="ds-aa-legend">
        {LEGEND.map(([tone, label]) => (
          <span key={tone}>
            <i className={`ds-aa-sw ds-aa-seg-${tone}`} />
            {t(label)}
          </span>
        ))}
      </div>
    </section>
  );
}

const record = (figure: unknown): Record<string, number> =>
  figure && typeof figure === "object" && !Array.isArray(figure) ? (figure as Record<string, number>) : {};

/** A bar of `value` in `max`, at least 3% when not zero. */
function Bar({ value, max, tone = "" }: { value: number; max: number; tone?: string }) {
  const pct = max > 0 ? Math.round((value / max) * 100) : 0;
  return (
    <span className="ds-aa-bar">
      <i className={tone ? `ds-aa-bar-${tone}` : undefined} style={{ width: `${value ? Math.max(3, pct) : 0}%` }} />
    </span>
  );
}

function Rows({ values, tone, name = (key) => key }: { values: Record<string, number>; tone?: string; name?: (key: string) => string }) {
  const { t } = useI18n();
  const entries = Object.entries(values);
  if (!entries.length) return <p className="ds-aa-note">{t("Событий за час нет")}</p>;
  const max = Math.max(...entries.map(([, value]) => value));
  return (
    <div className="ds-aa-bars">
      {entries.map(([label, value]) => (
        <div className="ds-aa-bar-row" key={label}>
          <span>{name(label)}</span>
          <Bar value={value} max={max} tone={tone} />
          <b>{value}</b>
        </div>
      ))}
    </div>
  );
}

const HOUR_MS = 3600000;
const RATE_BINS = 12;

/** The observed step feed of the last hour: events per minute in 5-minute bins and counts by type. */
export function eventFigures(steps: readonly HeldStep[], now: number): { rate: number[]; types: Record<string, number>; total: number } {
  const rate = new Array<number>(RATE_BINS).fill(0);
  const types: Record<string, number> = {};
  let total = 0;
  for (const { step } of steps) {
    const at = Date.parse(step.observed_at);
    if (Number.isNaN(at) || at > now || now - at >= HOUR_MS) continue;
    const bin = RATE_BINS - 1 - Math.floor((now - at) / (HOUR_MS / RATE_BINS));
    rate[bin] = (rate[bin] ?? 0) + 1;
    const type = step.origin === "agent" ? "agent" : step.event;
    types[type] = (types[type] ?? 0) + 1;
    total += 1;
  }
  const perMinute = HOUR_MS / RATE_BINS / 60000;
  return { rate: rate.map((count) => Math.round((count / perMinute) * 10) / 10), types, total };
}

const EVENT_TYPES: Record<string, string> = {
  agent: "шаги агента",
  "batch.transition": "переходы batch",
  "dispatch.transition": "переходы dispatch",
  "gate.decision": "решения гейтов",
  "qa.run": "QA-прогоны",
  "qa.attempt": "попытки QA",
};

/** The mockup's events-per-minute line over the last hour; a flat chart when nothing was seen. */
function RateChart({ rate }: { rate: readonly number[] }) {
  const { t, language } = useI18n();
  const W = 580;
  const H = 158;
  const L = 28;
  const R = 12;
  const T = 14;
  const B = 24;
  const max = Math.max(1, ...rate);
  const x = (i: number) => L + (i * (W - L - R)) / Math.max(1, rate.length - 1);
  const y = (v: number) => T + ((max - v) / max) * (H - T - B);
  const points = rate.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const peak = Math.max(...rate);
  return (
    <svg className="ds-aa-rate" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t("События в минуту за последний час")}>
      {[0, max / 2, max].map((v) => (
        <g key={v}>
          <line x1={L} y1={y(v)} x2={W - R} y2={y(v)} className="ds-aa-rate-grid" />
          <text x={L - 6} y={y(v) + 3} textAnchor="end" className="ds-aa-rate-axis">
            {Math.round(v * 10) / 10}
          </text>
        </g>
      ))}
      {[0, 15, 30, 45, 60].map((m) => (
        <text key={m} x={L + (m / 60) * (W - L - R)} y={H - 6} textAnchor={m === 0 ? "start" : m === 60 ? "end" : "middle"} className="ds-aa-rate-axis">
          {`${m}${language === "ru" ? "м" : "m"}`}
        </text>
      ))}
      <polygon points={`${L},${H - B} ${points} ${W - R},${H - B}`} className="ds-aa-rate-area" />
      <polyline points={points} className="ds-aa-rate-line" />
      {rate.map((v, i) => (
        <circle key={i} cx={x(i)} cy={y(v)} r={v === peak && peak > 0 ? 4 : 2.6} className={v === peak && peak > 0 ? "ds-aa-rate-peak" : "ds-aa-rate-dot"} />
      ))}
    </svg>
  );
}

const minutesOf = (seconds: number | undefined) => (seconds === undefined ? 0 : Math.round(seconds / 60));
const sum = (values: Record<string, number>) => Object.values(values).reduce((total, value) => total + value, 0);

/** «Статистика»: four figures over the roster, the step feed and the ledger analytics, the events
    per minute and by type, the age of each role's open stage against its p50/p95, and the load and
    retries by role. A figure without a source says so. */
export function ActivityStats({
  analytics,
  steps = [],
  dispatches = [],
  now = Date.now(),
}: {
  analytics: Analytics | null;
  steps?: readonly HeldStep[];
  dispatches?: readonly RosterDispatch[];
  now?: number;
}) {
  const { t, language } = useI18n();
  // Why a role ran again: the reports that sent work back, by the role that sent it, and failed QA attempts.
  const returns = record(analytics?.quality.returns_by_role);
  const failedQa = typeof analytics?.quality.qa_attempts_failed === "number" ? analytics.quality.qa_attempts_failed : 0;
  const reasons = [
    ...Object.entries(returns).map(([role, count]) => t("возврат от {role} · {count}", { role: roleName(role), count })),
    ...(failedQa ? [t("упавшие попытки QA · {count}", { count: failedQa })] : []),
  ];
  const events = eventFigures(steps, now);
  const typeRows = Object.fromEntries(Object.entries(events.types).map(([type, count]) => [t(EVENT_TYPES[type] ?? type), count]));
  const counts = statusCounts(dispatches);
  const open = record(analytics?.runtime.open_age_by_role);
  const p50 = record(analytics?.flow.stage_p50_by_role);
  const p95 = record(analytics?.flow.stage_p95_by_role);
  const current = record(analytics?.flow.current_by_role);
  const rework = record(analytics?.quality.rework_by_role);
  const roles = [...new Set([...Object.keys(open), ...Object.keys(p50)])];
  const span = Math.max(1, ...roles.flatMap((role) => [minutesOf(open[role]), minutesOf(p95[role])]));
  const loadRoles = [...new Set([...Object.keys(current), ...Object.keys(rework)])];
  const loadMax = Math.max(1, ...Object.values(current));
  const cycle50 = typeof analytics?.flow.cycle_p50_seconds === "number" ? analytics.flow.cycle_p50_seconds : null;
  const cycle95 = typeof analytics?.flow.cycle_p95_seconds === "number" ? analytics.flow.cycle_p95_seconds : null;
  const runtimes = new Map<string, number>();
  for (const entry of dispatches) if (entry.runtime) runtimes.set(entry.runtime, (runtimes.get(entry.runtime) ?? 0) + 1);
  const silent = dispatches.filter((entry) => entry.silent);
  const peak = Math.max(...events.rate);
  return (
    <div className="ds-aa-dash" id="work-stats" tabIndex={0} role="region" aria-label={t("Статистика")} data-scroll="list">
      <div className="ds-aa-kpis">
        <div className="ds-aa-kpi">
          <div className="ds-aa-kpi-top">
            <span>{t("События за час")}</span>
            <i className={`ds-dot${events.total ? " ds-dot-ok" : ""}`} />
          </div>
          <div className="ds-aa-kpi-row">
            <b>{events.total}</b>
            <small>{t("ср. {rate} / мин", { rate: Math.round((events.total / 60) * 10) / 10 })}</small>
          </div>
        </div>
        <div className="ds-aa-kpi">
          <div className="ds-aa-kpi-top">
            <span>{t("Активные сессии")}</span>
            <small>{t("{shown} из {total}", { shown: counts.running, total: counts.all })}</small>
          </div>
          <div className="ds-aa-kpi-row">
            <b>{counts.running}</b>
            <small>{t("{awaiting} ждёт · {blocked} блок", { awaiting: counts.awaiting, blocked: counts.blocked })}</small>
          </div>
        </div>
        <div className="ds-aa-kpi">
          <div className="ds-aa-kpi-top">
            <span>{t("Цикл batch (p50)")}</span>
            <small>{t("все batch")}</small>
          </div>
          <div className="ds-aa-kpi-row">
            <b>{cycle50 === null ? "—" : formatMinutes(minutesOf(cycle50), language)}</b>
            <small>{cycle95 === null ? t("нет batch с PR") : `p95 · ${formatMinutes(minutesOf(cycle95), language)}`}</small>
          </div>
        </div>
        <div className="ds-aa-kpi">
          <div className="ds-aa-kpi-top">
            <span>{t("Повторы (Retry)")}</span>
            <i className={`ds-dot${sum(rework) ? " ds-dot-warn" : ""}`} />
          </div>
          <div className="ds-aa-kpi-row">
            <b>{analytics ? sum(rework) : "—"}</b>
            <small>{Object.entries(rework).map(([role, value]) => `${roleName(role)} ${value}`).join(" · ")}</small>
          </div>
        </div>
      </div>
      <div className="ds-aa-dash-row ds-aa-dash-r1">
        <section className="ds-panel ds-aa-island" id="work-rate">
          <div className="ds-aa-island-head">
            <h3 className="ds-aa-h">{t("События в минуту")}</h3>
            <span className="ds-aa-meta">{t("пик {peak}/м · 60 мин", { peak })}</span>
          </div>
          <RateChart rate={events.rate} />
          <span className="ds-aa-note">{t("Шаги наблюдаются с открытия страницы; события до этого не учитываются.")}</span>
        </section>
        <section className="ds-panel ds-aa-island" id="work-event-types">
          <div className="ds-aa-island-head">
            <h3 className="ds-aa-h">{t("Типы событий")}</h3>
            <span className="ds-aa-meta">{t("{count} за час", { count: events.total })}</span>
          </div>
          <Rows values={typeRows} />
          <div className="ds-aa-mini">
            {[...runtimes.entries()].map(([runtime, count]) => (
              <div className="ds-aa-mini-cell" key={runtime}>
                <span>{runtimeName(runtime)}</span>
                <b>{t("{count} сессий", { count })}</b>
              </div>
            ))}
            <div className="ds-aa-mini-cell">
              <span>{t("Тишина >15м")}</span>
              <b className={silent.length ? "ds-aa-warn-text" : undefined}>{silent.length ? silent.map((entry) => roleName(entry.role)).join(", ") : "0"}</b>
            </div>
          </div>
        </section>
      </div>
      <div className="ds-aa-dash-row ds-aa-dash-r2">
        <section className="ds-panel ds-aa-island" id="work-age">
          <div className="ds-aa-island-head">
            <h3 className="ds-aa-h">{t("Возраст шага vs p50 / p95")}</h3>
            <span className="ds-aa-meta">{t("● сейчас · │ p50 · ▬ p95")}</span>
          </div>
          {roles.length === 0 ? (
            <p className="ds-aa-note">{t("Открытых этапов нет.")}</p>
          ) : (
            <div className="ds-aa-bullets">
              {roles.map((role) => {
                const now50 = minutesOf(p50[role]);
                const cur = minutesOf(open[role]);
                const late = open[role] !== undefined && p50[role] !== undefined && cur > now50;
                return (
                  <div className="ds-aa-bullet" key={role} data-role={role}>
                    <div className="ds-aa-bullet-head">
                      <b>{roleName(role)}</b>
                      <span>
                        {t("сейчас")} <b className={late ? "ds-aa-warn-text" : "ds-aa-ok-text"}>{open[role] === undefined ? "—" : `${cur}м`}</b> · p50{" "}
                        {p50[role] === undefined ? "—" : `${now50}м`} · p95 {p95[role] === undefined ? "—" : `${minutesOf(p95[role])}м`}
                      </span>
                    </div>
                    <div className="ds-aa-bullet-track">
                      {p95[role] === undefined ? null : <i className="ds-aa-bullet-p95" style={{ width: `${(minutesOf(p95[role]) / span) * 100}%` }} />}
                      {p50[role] === undefined ? null : <i className="ds-aa-bullet-p50" style={{ left: `${(now50 / span) * 100}%` }} />}
                      {open[role] === undefined ? null : (
                        <i className={`ds-aa-bullet-cur ${late ? "ds-aa-bullet-warn" : "ds-aa-bullet-ok"}`} style={{ left: `${(cur / span) * 100}%` }} />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
        <section className="ds-panel ds-aa-island" id="work-load">
          <div className="ds-aa-island-head">
            <h3 className="ds-aa-h">{t("Загрузка и Retry по ролям")}</h3>
            <span className="ds-aa-meta">{t("активные / повторы")}</span>
          </div>
          {!analytics ? (
            <p className="ds-aa-note">{t("Снимок оркестрации ещё не получен")}</p>
          ) : loadRoles.length === 0 ? (
            <p className="ds-aa-note">{t("Активных этапов и повторов нет")}</p>
          ) : (
            <div className="ds-aa-bars">
              {loadRoles.map((role) => (
                <div className="ds-aa-bar-row ds-aa-load-row" key={role} data-role={role}>
                  <b>{roleName(role)}</b>
                  <Bar value={current[role] ?? 0} max={loadMax} tone={current[role] ? "ok" : ""} />
                  <span>
                    <b>{current[role] ?? 0}</b> {t("акт")} · <b className={rework[role] ? "ds-aa-warn-text" : undefined}>{rework[role] ?? 0}</b> ret
                  </span>
                </div>
              ))}
            </div>
          )}
          {analytics ? (
            <span className="ds-aa-note ds-aa-note-rule" id="work-retry-reasons">
              {t("Причины повтора")}: {reasons.length ? reasons.join(" · ") : t("возвратов нет")}
            </span>
          ) : null}
        </section>
      </div>
    </div>
  );
}
