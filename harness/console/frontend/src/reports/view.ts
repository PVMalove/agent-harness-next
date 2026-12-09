/* Facts of the v4 «Отчёты и публикация» screen (docs/rfc/web-console-v4.md R8) over reports.snapshot:
   the row state of a stage, the batch chips, the QA lane of a ticket, the KPI strip and the tone of a
   chronology event. Every figure is the server's or a count of its lists; nothing is invented. The
   words are Russian catalog keys, translated by the caller's `t`. */
import type { Language } from "../i18n";
import type {
  BatchSummary,
  PublishEntry,
  QaRun,
  ReportHead,
  ReportsSnapshot,
  StageHead,
  TimelineEvent,
} from "../ws/ledger";
import { durationText, shortId, timestamp } from "./format";
import type { Translate } from "./format";
import { reportCounts, reportState } from "./ReportViews";

/** A status dot of the mockup; `live` is the orange pulse of a running stage. */
export type DotTone = "ok" | "warn" | "err" | "idle" | "live";

export type RowState = "passed" | "attention" | "blocked" | "working" | "waiting";
export const ROW_TONE: Readonly<Record<RowState, DotTone>> = {
  passed: "ok",
  attention: "warn",
  blocked: "err",
  working: "live",
  waiting: "idle",
};

const two = (value: number) => String(value).padStart(2, "0");

/** HH:MM of a ledger moment, UTC as the ledger records it; "—" without a zoned time. */
export const clockTime = (at: string) => {
  const date = timestamp(at);
  return date ? `${two(date.getUTCHours())}:${two(date.getUTCMinutes())}` : "—";
};

/** DD.MM HH:MM of a ledger moment in UTC, for a chronology that spans several days. */
export const dayTime = (at: string) => {
  const date = timestamp(at);
  return date ? `${two(date.getUTCDate())}.${two(date.getUTCMonth() + 1)} ${clockTime(at)}` : "—";
};

const ROLE_LABELS: Readonly<Record<string, string>> = {
  qa: "QA",
  developer: "Developer",
  review: "Review",
  "code-review": "Review",
  architect: "Architect",
};

/** The mockup's role caption: QA, Developer, Review, Architect; another role keeps its name. */
export const roleLabel = (role: string): string => ROLE_LABELS[role] ?? (role ? role[0]!.toUpperCase() + role.slice(1) : "—");

/** A batch id without its `batch-` prefix, eight characters at most. */
export const shortBatch = (id: string): string => (id ? shortId(id, "batch-") : "—");

/** The state of a stage row: its report's state, else running or waiting for a report. */
export function rowState(stage: StageHead, report: ReportHead | undefined): RowState {
  if (report) return reportState(report);
  return stage.state === "working" ? "working" : "waiting";
}

/** The status words of a stage row, as the mockup's pill says them. */
export function rowWords(stage: StageHead, report: ReportHead | undefined, t: Translate): string {
  const state = rowState(stage, report);
  if (state === "passed") return t("отчёт · ок");
  if (state === "attention") return t("отчёт · риск");
  if (state === "blocked") return report?.outcome === "failed" ? t("отчёт · ошибка") : t("отчёт · блокер");
  if (state === "working") return t("в работе");
  return t("{state} · отчёта нет", { state: stage.state || "?" });
}

/** The PR number of a receipt URL (`…/pull/1011` → `#1011`), else "PR". */
export const prNumber = (url: string): string => {
  const found = /(\d+)\/?$/.exec(url);
  return found ? `#${found[1]}` : "PR";
};

export interface BatchChip {
  batch_id: string;
  ticket: string;
  tone: DotTone;
  sub: string;
}

/** The mockup's batch chips under the stage list: the newest batches of the ledger, each with its
    reports and running stages, or its PR. */
export function batchChips(ledger: ReportsSnapshot, t: Translate, limit = 3): BatchChip[] {
  return ledger.batches.slice(0, limit).map((batch) => {
    const reports = ledger.reports.filter((report) => report.batch_id === batch.batch_id);
    const working = ledger.stages.filter((stage) => stage.batch_id === batch.batch_id && stage.state === "working");
    const blocked = reports.some((report) => reportState(report) === "blocked");
    const published = batch.pr_state === "found";
    const tone: DotTone = blocked ? "err" : working.length ? "warn" : published || batch.state === "completed" ? "ok" : "idle";
    const parts: string[] = [];
    if (published) parts.push(t("PR {number} ок", { number: prNumber(batch.pr_url) }));
    else {
      if (reports.length) parts.push(t("{count} отч", { count: reports.length }));
      if (working.length === 1 && !reports.length) parts.push(t("{role} раб", { role: roleLabel(working[0]!.role) }));
      else if (working.length) parts.push(t("{count} раб", { count: working.length }));
    }
    return { batch_id: batch.batch_id, ticket: batch.ticket || shortBatch(batch.batch_id), tone, sub: parts.join(" · ") || batch.state };
  });
}

export interface LaneStep {
  at: string;
  title: string;
  detail: string;
  failed: boolean;
}

/** The QA lane of a ticket: its failed qa-lane attempts and its QA gate runs in time order, and
    the newest run, whose log tail the lane shows. */
export function qaLane(ledger: ReportsSnapshot, ticket: string): { steps: LaneStep[]; run: QaRun | null } {
  const dispatches = new Set(ledger.stages.filter((stage) => stage.ticket === ticket).map((stage) => stage.dispatch_id));
  const attempts = ledger.qa_attempts
    .filter((attempt) => dispatches.has(attempt.dispatch_id))
    .map((attempt) => ({ at: attempt.failed_at, title: attempt.stage, detail: attempt.message, failed: true }));
  const runs = ledger.qa_runs.filter((run) => run.ticket === ticket);
  const runSteps = runs.map((run) => ({
    at: run.logged_at,
    title: "QA gate",
    detail: run.commands.map(([command, code]) => `${command} → ${code}`).join(" · "),
    failed: !(run.outcome === "pass" || run.outcome === "passed"),
  }));
  const steps = [...attempts, ...runSteps].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
  const run = [...runs].sort((a, b) => (a.logged_at < b.logged_at ? -1 : 1)).at(-1) ?? null;
  return { steps, run };
}

export interface KpiCard {
  id: string;
  label: string;
  corner: string;
  tone: DotTone | null;
  value: string;
  extra: string;
  sub: string;
}

const share = (part: number, total: number) => (total ? `${Math.round((100 * part) / total)}%` : "—");

/** The four KPI cards of the mockup: role reports, first-pass QA, evidence completeness and the
    Release Gate, from reports_kpi and the snapshot lists. */
export function kpiCards(ledger: ReportsSnapshot, t: Translate, language: Language): KpiCard[] {
  const kpi = ledger.reports_kpi;
  const counts = reportCounts(ledger.reports);
  const working = ledger.stages.filter((stage) => stage.state === "working" && stage.report === null).length;
  const qaPassed = kpi.qa_first_pass;
  const qaTotal = kpi.qa_tickets;
  const failedRuns = ledger.qa_runs.filter((run) => !(run.outcome === "pass" || run.outcome === "passed")).length;
  const attempts = ledger.qa_attempts.length + ledger.qa_runs.length;
  const complete = kpi.evidence_complete ?? 0;
  const reports = kpi.reports ?? 0;
  const stale = kpi.stale_evidence ?? 0;
  const blocked = ledger.publish.filter((entry) => entry.verdict === "blocked").length;
  const ready = ledger.publish.filter((entry) => entry.verdict === "ready").length;
  const prs = ledger.batches.filter((batch) => batch.pr_state === "found");
  const latency = `p50 ${durationText(kpi.latency_p50_seconds, language)} / p95 ${durationText(kpi.latency_p95_seconds, language)}`;
  return [
    {
      id: "reports-kpi-roles",
      label: t("Отчёты ролей"),
      corner: latency,
      tone: null,
      value: String(reports),
      extra: working ? t("+ {count} в работе", { count: working }) : "",
      sub: t("{ok} ок · {risk} риск · {blocked} блок", { ok: counts.passed, risk: counts.attention, blocked: counts.blocked }),
    },
    {
      id: "reports-kpi-qa",
      label: t("QA с первого раза"),
      corner: "",
      tone: qaPassed === null || qaTotal === null || qaTotal === 0 ? "idle" : qaPassed === qaTotal ? "ok" : "warn",
      value: qaPassed === null || qaTotal === null ? "—" : `${qaPassed} / ${qaTotal}`,
      extra: "",
      sub: t("попыток QA: {count} · {failed} сбой", { count: attempts, failed: ledger.qa_attempts.length + failedRuns }),
    },
    {
      id: "reports-kpi-evidence",
      label: t("Полнота Evidence"),
      corner: "",
      tone: reports === 0 ? "idle" : complete === reports && stale === 0 ? "ok" : "warn",
      value: `${complete} / ${reports}`,
      extra: "",
      sub: t("{share} · устарело {stale}", { share: share(complete, reports), stale }),
    },
    {
      id: "reports-kpi-gate",
      label: "Release Gate",
      corner: "",
      tone: blocked ? "err" : ready ? "ok" : "idle",
      value: blocked ? t("{count} блок", { count: blocked }) : t("{count} готово", { count: ready }),
      extra: "",
      sub:
        t("готово {ready} · PR: {count}", { ready, count: prs.length }) +
        (prs.length === 1 ? ` (${prs[0]!.ticket || prNumber(prs[0]!.pr_url)})` : ""),
    },
  ];
}

/** The tone of a chronology event: a report takes its report's state, a running dispatch is live,
    a coordinator decision asks for attention. */
export function eventTone(event: TimelineEvent, ledger: ReportsSnapshot, batchId: string): DotTone {
  if (event.kind === "report") {
    const report = ledger.reports.find((item) => item.batch_id === batchId && item.role === event.role && item.reported_at === event.at);
    return report ? ROW_TONE[reportState(report)] : "idle";
  }
  if (event.kind === "dispatch") {
    const stage = ledger.stages.find((item) => item.batch_id === batchId && item.role === event.role && item.started_at === event.at);
    return stage?.state === "working" ? "ok" : "idle";
  }
  if (event.kind === "decision") return "warn";
  return "idle";
}

/** The actor of a chronology event: its role, the coordinator for a decision, else the batch. */
export const eventActor = (event: TimelineEvent): string => event.role ?? (event.kind === "decision" ? "coordinator" : "batch");

/** Whether every event of a chronology falls on one UTC day: then the times omit the date. */
export const oneDay = (events: readonly TimelineEvent[]): boolean =>
  new Set(events.map((event) => event.at.slice(0, 10))).size <= 1;

/** The batches of the ledger without a publish entry: no review report, so no candidate yet. */
export const otherBatches = (ledger: ReportsSnapshot): BatchSummary[] =>
  ledger.batches.filter((batch) => !ledger.publish.some((entry) => entry.batch_id === batch.batch_id));

/** The text «Копировать чеклист» copies: the candidate, its verdict and every preflight row. */
export const checklistText = (entry: PublishEntry, verdict: string, rows: readonly { label: string; status: string; detail: string }[]): string =>
  [`Candidate ${entry.ticket || entry.batch_id} (${entry.candidate ?? "—"}) · ${verdict}`, ...rows.map((row) => `- ${row.label}: ${row.status} (${row.detail})`)].join("\n");
