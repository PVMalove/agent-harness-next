/* The small v4 blocks of the Orchestration mockup: the status dot and the orange pulse of a live
   step, the status pill, a KPI card of the compact strip, a key-value grid and the island (a
   design-system panel with a compact head). Classes start with ds-orch-. */
import type { ReactNode, Ref, UIEventHandler } from "react";
import type { DotTone } from "./model";

export function Dot({ tone, label }: { tone: DotTone; label?: string }) {
  return label ? (
    <i className={`ds-dot ds-orch-dot-${tone}`} role="img" aria-label={label} title={label} />
  ) : (
    <i className={`ds-dot ds-orch-dot-${tone}`} aria-hidden="true" />
  );
}

/** The orange heartbeat trace of a step at work (mockup `pulse-orange-ico`). */
export function Pulse() {
  return (
    <svg className="ds-orch-pulse-live" viewBox="0 0 24 14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M1 7h4.5l2.2-5 3.1 10 2.5-5H23" />
    </svg>
  );
}

export function Pill({ tone, live = false, children, className }: { tone: DotTone; live?: boolean; children: ReactNode; className?: string }) {
  return (
    <span className={className ? `ds-orch-pill ${className}` : "ds-orch-pill"} data-tone={tone}>
      {live ? <Pulse /> : <Dot tone={tone} />}
      {children}
    </span>
  );
}

export interface KpiCard {
  label: ReactNode;
  /** The mark at the top right: a pulse, a dot or a quiet mono note. */
  mark?: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  /** A long word value (`sandbox`, `refused`) in the smaller figure size. */
  small?: boolean;
  tone?: DotTone;
}

export function KpiStrip({ id, label, cards }: { id?: string; label: string; cards: readonly KpiCard[] }) {
  return (
    <section className="ds-orch-kpis" id={id} aria-label={label}>
      {cards.map((card, index) => (
        <div className="ds-orch-kpi" key={index}>
          <div className="ds-orch-kpi-top">
            <span>{card.label}</span>
            {card.mark}
          </div>
          <div className="ds-orch-kpi-row">
            <b className={`ds-orch-kpi-value${card.small ? " ds-orch-kpi-word" : ""}`} data-tone={card.tone}>
              {card.value}
            </b>
            {card.sub !== undefined && <span className="ds-orch-kpi-sub" title={typeof card.sub === "string" ? card.sub : undefined}>{card.sub}</span>}
          </div>
        </div>
      ))}
    </section>
  );
}

export function KvGrid({ items, cols = 2, className }: { items: readonly (readonly [ReactNode, ReactNode, string?])[]; cols?: 2 | 3 | 4; className?: string }) {
  return (
    <dl className={`ds-orch-kv ds-orch-kv-${cols}${className ? ` ${className}` : ""}`}>
      {items.map(([term, value, title], index) => (
        <div className="ds-orch-kv-cell" key={index}>
          <dt>{term}</dt>
          <dd title={title}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A mockup island: a design-system panel with a compact head (title, then a meta or controls on
    the right) and a body laid out by the caller. */
export function Island({
  title,
  head,
  meta,
  id,
  className,
  children,
}: {
  title: ReactNode;
  /** Controls beside the title (a legend, a filter). */
  head?: ReactNode;
  meta?: ReactNode;
  id?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`ds-panel ds-orch-island${className ? ` ${className}` : ""}`} id={id}>
      <div className="ds-orch-island-head">
        <div className="ds-orch-island-title">
          <h2 className="ds-orch-h">{title}</h2>
          {head}
        </div>
        {meta !== undefined && meta !== null && <div className="ds-orch-island-meta">{meta}</div>}
      </div>
      {children}
    </section>
  );
}

/** A list that may scroll by design (console-fit.spec.ts): a focusable region with `data-scroll`. */
export function ScrollList({
  label,
  id,
  className,
  ref,
  onScroll,
  children,
}: {
  label: string;
  id?: string;
  className?: string;
  ref?: Ref<HTMLDivElement>;
  onScroll?: UIEventHandler<HTMLDivElement>;
  children: ReactNode;
}) {
  return (
    <div
      className={`ds-orch-scroll${className ? ` ${className}` : ""}`}
      id={id}
      ref={ref}
      onScroll={onScroll}
      data-scroll="list"
      role="region"
      tabIndex={0}
      aria-label={label}
    >
      {children}
    </div>
  );
}
