/* Variant B raised report blocks for the Agent Activity «Сессия» tab.
   Every collapsible block uses the same <details className="ds-aa-fold"> + <summary> with one
   rotating chevron arrow. Raw report text stays collapsed whenever a structured report is loaded. */
import type { ReactNode } from "react";
import { Markdown } from "../help/Markdown";
import { useI18n } from "../i18n";
import type { ReportBody } from "../ws/ledger";
import {
  normalizeReportRole,
  parseArchitectReport,
  rawReportText,
} from "./reportModel";
import type { CommitPlanEntry, StatusDetail } from "./reportModel";

export function Fold({
  summary,
  meta,
  className = "",
  defaultOpen = false,
  children,
  ...rest
}: {
  summary: ReactNode;
  meta?: ReactNode;
  className?: string;
  defaultOpen?: boolean;
  children: ReactNode;
} & Record<string, unknown>) {
  return (
    <details className={`ds-aa-fold ${className}`.trim()} open={defaultOpen || undefined} {...rest}>
      <summary>
        <span className="ds-aa-fold-title">{summary}</span>
        {meta ? <span className="ds-aa-fold-meta">{meta}</span> : null}
        <span className="ds-aa-chev" aria-hidden="true">
          ▸
        </span>
      </summary>
      <div className="ds-aa-fold-body">{children}</div>
    </details>
  );
}

export function RawReportFold({ text }: { text: string }) {
  const { t } = useI18n();
  if (!text.trim()) return null;
  return (
    <Fold summary={t("Сырой текст отчёта")} className="ds-aa-raw-fold" data-raw-report="true">
      <div className="ds-aa-step-text">
        <Markdown text={text} breaks />
      </div>
    </Fold>
  );
}

export function StatusCard({ label, detail, kind }: { label: string; detail: StatusDetail; kind: "risks" | "blockers" }) {
  const { t } = useI18n();
  const present = detail.status === "present";
  const unknown = detail.status === "unknown";
  const dotClass = present ? (kind === "blockers" ? "ds-dot-err" : "ds-dot-warn") : unknown ? "" : "ds-dot-ok";
  const word = present ? t("есть") : unknown ? "—" : t("нет");
  return (
    <div className={`ds-aa-rcard ds-aa-status-card${present ? ` ds-aa-status-${kind}` : ""}`} data-status-card={kind} data-status={detail.status}>
      <div className="ds-aa-rcard-head">
        <b>{label}</b>
        <span className="ds-aa-status-pill">
          <i className={`ds-dot ${dotClass}`.trim()} />
          {word}
        </span>
      </div>
      {present && detail.details ? <p className="ds-aa-rcard-text">{detail.details}</p> : null}
    </div>
  );
}

export function CommitPlanCards({ entries }: { entries: readonly CommitPlanEntry[] }) {
  const { t } = useI18n();
  if (!entries.length) return null;
  return (
    <div className="ds-aa-rcard-list" data-commit-plan="true">
      <div className="ds-aa-rsection-label">{t("План коммитов")}</div>
      {entries.map((entry) => (
        <div className="ds-aa-rcard" key={entry.id} data-commit-plan-entry={entry.id}>
          <div className="ds-aa-rcard-head">
            <span className="ds-aa-mono ds-aa-rcard-id">{entry.id}</span>
            {entry.covers.length ? (
              <span className="ds-aa-rbadges">
                {entry.covers.map((item) => (
                  <span className="ds-aa-rbadge" key={item}>
                    DoD {item}
                  </span>
                ))}
              </span>
            ) : null}
          </div>
          {entry.summary ? <div className="ds-aa-rcard-text">{entry.summary}</div> : null}
          <Fold
            className="ds-aa-fold-inner"
            summary={t("Файлов: {count}", { count: entry.expectedPaths.length })}
            data-commit-plan-files={entry.id}
          >
            {entry.expectedPaths.length ? (
              <ul className="ds-aa-rpaths">
                {entry.expectedPaths.map((path) => (
                  <li key={path} title={path}>
                    <code>{path}</code>
                  </li>
                ))}
              </ul>
            ) : (
              <span className="ds-aa-meta">{t("Нет ожидаемых путей")}</span>
            )}
          </Fold>
        </div>
      ))}
    </div>
  );
}

export function ArchitectReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t, language } = useI18n();
  const model = parseArchitectReport(report, stepText);
  return (
    <div className="ds-aa-report" data-report-role="architect">
      <CommitPlanCards entries={model.commitPlan} />
      <div className="ds-aa-fold-list" data-arch-sections="true">
        {model.sections.map((section) => {
          const title = language === "en" ? section.titleEn : section.titleRu;
          const hasContent = Boolean(section.body) || section.items.length > 0;
          const meta =
            section.id === "risks"
              ? model.risks.status === "present"
                ? t("есть")
                : t("нет")
              : section.items.length > 0
                ? String(section.items.length)
                : !hasContent
                  ? "—"
                  : undefined;
          return (
            <Fold key={section.id} summary={title} meta={meta} data-arch-section={section.id}>
              {section.body ? (
                <div className="ds-aa-step-text">
                  <Markdown text={section.body} breaks />
                </div>
              ) : null}
              {section.items.length ? (
                <ul className="ds-aa-rlist">
                  {section.items.map((item, idx) => (
                    <li key={idx}>{item === "none" ? t("нет") : item}</li>
                  ))}
                </ul>
              ) : null}
              {!hasContent ? <span className="ds-aa-meta">{t("Нет данных в секции")}</span> : null}
            </Fold>
          );
        })}
      </div>
      <RawReportFold text={model.rawText} />
    </div>
  );
}

export function ReportBlock({
  role,
  purpose,
  report,
  stepText,
}: {
  role: string;
  purpose?: string | null;
  report: ReportBody | null;
  stepText: string;
}) {
  const normalized = normalizeReportRole(role, purpose);
  // Keep direct step text visible while reports.report is not loaded or returned not_found.
  if (!report) {
    return (
      <div className="ds-aa-report ds-aa-report-plain" data-report-role={normalized ?? role}>
        <div className="ds-aa-step-text">
          <Markdown text={stepText} breaks />
        </div>
      </div>
    );
  }
  if (normalized === "architect") {
    return <ArchitectReportBlock report={report} stepText={stepText} />;
  }
  return (
    <div className="ds-aa-report" data-report-role={normalized ?? role}>
      <RawReportFold text={rawReportText(report, stepText)} />
    </div>
  );
}
