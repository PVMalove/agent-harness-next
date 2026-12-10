/* Shared pieces of the «Отчёты и публикация» screen over reports.snapshot: the report state, the
   evidence columns and cell words of the kernel's matrix (pipeline_kpi.py `evidence_matrix`), the
   Release Gate tones, and the mockup's status dot and pill. A column without a source shows
   «впереди», never a pass. */
import type { ReactNode } from "react";
import { StatusIcon } from "../ds";
import type { Tone } from "../ds";
import type { EvidenceCell, EvidenceRow, PublishEntry, ReportHead } from "../ws/ledger";
import type { DotTone } from "./view";

export type ReportState = "passed" | "attention" | "blocked";

/** The mockup's status of a report head: a blocker blocks, a risk asks for attention. */
export const reportState = (report: ReportHead): ReportState =>
  report.has_blockers || report.outcome === "blocked" || report.outcome === "failed"
    ? "blocked"
    : report.has_risks
      ? "attention"
      : "passed";

export function reportCounts(reports: readonly ReportHead[]): Record<"all" | ReportState, number> {
  const counts = { all: reports.length, passed: 0, attention: 0, blocked: 0 };
  for (const report of reports) counts[reportState(report)] += 1;
  return counts;
}

/** The matrix columns: the wire field of `EvidenceRow` and the mockup's header. */
export const EVIDENCE_COLUMNS: readonly [Exclude<keyof EvidenceRow, "batch_id" | "ticket">, string][] = [
  ["developer", "Dev"],
  ["review", "Rev"],
  ["qa", "QA"],
  ["qa_run", "QA run"],
  ["receipt", "Receipt"],
  ["publish", "Publish"],
];
/** The four artifacts a batch needs before its evidence counts as complete. */
export const BASE_EVIDENCE: readonly (keyof EvidenceRow)[] = ["developer", "review", "qa", "qa_run"];

export const CELL_TONE: Readonly<Record<EvidenceCell, DotTone>> = { present: "ok", stale: "warn", missing: "err", none: "idle" };
export const CELL_WORD: Readonly<Record<EvidenceCell, string>> = { present: "есть", stale: "устарело", missing: "нет", none: "впереди" };

/** The Release Gate tree check in words: the branch head equals the candidate, or not, or unknown. */
export const tree = (matches: boolean | null): [string, string] =>
  matches === null ? ["неизвестно", "blue"] : matches ? ["совпадает", "mint"] : ["расходится", "violet"];

/** The tone of a Release Gate verdict (kernel/publish_view.py `verdict`). */
export const VERDICT_TONE: Record<PublishEntry["verdict"], "mint" | "violet" | "blue"> = {
  ready: "mint",
  blocked: "violet",
  unknown: "blue",
};

/** The dot of a preflight or verdict tone word. */
export const DOT_OF: Readonly<Record<string, DotTone>> = { mint: "ok", violet: "err", blue: "idle", lavender: "warn" };

/** The StatusIcon tone of a mockup tone word. */
export const ICON_TONE: Readonly<Record<string, Tone>> = { mint: "ok", violet: "err", blue: "off", lavender: "warn" };

/** A status as a StatusIcon with its word beside it; the word is hidden from assistive technology
    because the icon already carries it. */
export function StatusWord({ tone, word, verdict }: { tone: string; word: string; verdict?: string }) {
  return (
    <span className="ds-status-line">
      <StatusIcon tone={ICON_TONE[tone] ?? "off"} label={word} />
      <span aria-hidden="true" data-verdict={verdict}>
        {word}
      </span>
    </span>
  );
}

/** The mockup's 7px dot; a live stage is the orange pulse line. Decorative: the word beside it
    says the state. */
export function Dot({ tone }: { tone: DotTone }) {
  if (tone === "live")
    return (
      <svg className="ds-rp-pulse-live" viewBox="0 0 24 14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
        <path d="M1 7h4.5l2.2-5 3.1 10 2.5-5H23" />
      </svg>
    );
  return <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />;
}

/** The mockup's pill: a dot and the status words. */
export function Pill({ tone, children, strong = false, verdict, id }: { tone: DotTone; children: ReactNode; strong?: boolean; verdict?: string; id?: string }) {
  return (
    <span className={strong ? "ds-rp-pill ds-rp-strong" : "ds-rp-pill"} data-tone={tone} data-verdict={verdict} id={id}>
      <Dot tone={tone} />
      {children}
    </span>
  );
}
