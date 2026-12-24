/* Variant B raised report blocks for the Agent Activity «Сессия» tab.
   Every collapsible block uses the same <details className="ds-aa-fold"> + <summary> with one
   rotating chevron arrow. Raw report text stays collapsed whenever a structured report is loaded. */
import { useState } from "react";
import type { ReactNode } from "react";
import { Markdown } from "../help/Markdown";
import { useI18n } from "../i18n";
import type { BatchCommits } from "../ws/batchCommits";
import type { ReportBody } from "../ws/ledger";
import type { RosterDispatch } from "../ws/steps";
import type { WorkerStepItem } from "../ws/worker";
import {
  normalizeReportRole,
  parseArchitectReport,
  parseDeveloperReport,
  parseDiagnosticianReport,
  parsePublishReport,
  parseQaReport,
  parseReviewReport,
  parseVerificationReport,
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

export function DeveloperReportBlock({
  report,
  commits = null,
  session = null,
  stepText = "",
}: {
  report: ReportBody | null;
  commits?: BatchCommits | null;
  session?: Pick<RosterDispatch, "dispatch_id"> | null;
  stepText?: string;
}) {
  const { t } = useI18n();
  const model = parseDeveloperReport(report, commits, session, stepText);
  return (
    <div className="ds-aa-report" data-report-role="developer">
      <div className="ds-aa-rkpi-row" data-dev-kpis="true">
        <div className="ds-aa-rkpi">
          <span>{t("Исход")}</span>
          <b>{model.outcome || "—"}</b>
        </div>
        <div className="ds-aa-rkpi">
          <span>{t("Коммиты")}</span>
          <b>{model.commitCount}</b>
        </div>
        <div className="ds-aa-rkpi">
          <span>{t("Файлы")}</span>
          <b>{model.fileCount}</b>
        </div>
        {model.addedLines !== null || model.deletedLines !== null ? (
          <div className="ds-aa-rkpi">
            <span>{t("Дельта")}</span>
            <b className="ds-aa-delta">
              <span className="ds-aa-add">+{model.addedLines ?? 0}</span>
              <span className="ds-aa-del">−{model.deletedLines ?? 0}</span>
            </b>
          </div>
        ) : null}
        <div className="ds-aa-rkpi">
          <span>{t("Проверки")}</span>
          <b>
            {model.checksPassed}/{model.checksTotal}
          </b>
        </div>
      </div>

      {model.commits.length ? (
        <div className="ds-aa-fold-list" data-dev-commits="true">
          {model.commits.map((commit, idx) => (
            <Fold
              key={`${commit.sha}-${idx}`}
              data-dev-commit={commit.sha}
              summary={
                <span className="ds-aa-rcommit-head">
                  <span className="ds-aa-sha">{commit.sha.slice(0, 8)}</span>
                  <span className="ds-aa-subj">{commit.subject || "—"}</span>
                </span>
              }
              meta={t("Файлов: {count}", { count: commit.files.length })}
            >
              {commit.files.length ? (
                <div className="ds-aa-gfiles">
                  {commit.files.map((file) => (
                    <div className="ds-aa-gfile" key={file.path} data-status={file.status}>
                      <span className={`ds-aa-gst ds-aa-gst-${file.status === "?" ? "U" : file.status}`}>{file.status}</span>
                      <span className="ds-aa-path" title={file.path}>
                        {file.shortPath}
                      </span>
                      {file.added !== null || file.deleted !== null ? (
                        <span className="ds-aa-delta">
                          <span className="ds-aa-add">+{file.added ?? 0}</span>
                          <span className="ds-aa-del">−{file.deleted ?? 0}</span>
                        </span>
                      ) : (
                        <span className="ds-aa-delta">—</span>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <span className="ds-aa-meta">{t("Нет ожидаемых путей")}</span>
              )}
            </Fold>
          ))}
        </div>
      ) : (
        <span className="ds-aa-meta">{t("Нет коммитов")}</span>
      )}

      <div className="ds-aa-status-grid">
        <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
        <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
      </div>
      <RawReportFold text={model.rawText} />
    </div>
  );
}

export function ReviewReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t, language } = useI18n();
  const model = parseReviewReport(report, stepText);
  const conclusionLabel = language === "en" ? "Conclusion" : "Вывод";
  return (
    <div className="ds-aa-report" data-report-role="code-review">
      <div className="ds-aa-rcard" data-review-findings="true">
        <div className="ds-aa-rcard-head">
          <b>{t("Находки")}</b>
          <span className="ds-aa-fold-meta">{model.findings.length}</span>
        </div>
        {model.findings.length ? (
          <div className="ds-aa-findings">
            {model.findings.map((finding, idx) => (
              <div
                className="ds-aa-finding"
                key={idx}
                data-severity={finding.severity}
                data-axis={finding.axis}
                title={finding.evidence || finding.summary}
              >
                <span className={`ds-aa-fsev ds-aa-fsev-${finding.severity}`}>{finding.severity}</span>
                <span className="ds-aa-rbadge">{finding.axis}</span>
                {finding.location ? <code className="ds-aa-floc">{finding.location}</code> : null}
                <span className="ds-aa-ftext">{finding.summary}</span>
              </div>
            ))}
          </div>
        ) : (
          <span className="ds-aa-meta">{t("Нет находок")}</span>
        )}
      </div>

      <Fold
        summary={conclusionLabel}
        meta={model.recommendation || undefined}
        data-review-conclusion="true"
      >
        {model.recommendation ? (
          <div className="ds-aa-rcard-head">
            <span className="ds-aa-meta">{t("Рекомендация")}</span>
            <span className="ds-aa-rbadge">{model.recommendation}</span>
          </div>
        ) : null}
        {model.axes.length ? (
          <div className="ds-aa-rbadges">
            {model.axes.map((axis) => (
              <span className="ds-aa-rbadge" key={axis.axis} title={axis.summary || undefined}>
                {axis.axis}: {axis.verdict || "—"}
              </span>
            ))}
          </div>
        ) : null}
        {model.nextAction ? (
          <div className="ds-aa-rcard-text">
            <b>{t("Следующий шаг")}:</b> <code>{model.nextAction}</code>
          </div>
        ) : null}
        <div className="ds-aa-status-grid">
          <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
          <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
        </div>
        {model.conclusionMarkdown ? (
          <div className="ds-aa-step-text">
            <Markdown text={model.conclusionMarkdown} breaks />
          </div>
        ) : null}
      </Fold>

      <RawReportFold text={model.rawText} />
    </div>
  );
}

type QaFilter = "all" | "fail" | "skip";

export function QaReportBlock({
  report,
  steps = [],
  stepText = "",
}: {
  report: ReportBody | null;
  steps?: readonly WorkerStepItem[];
  stepText?: string;
}) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<QaFilter>("all");
  const model = parseQaReport(report, steps, stepText);
  const total = model.stages.length || 1;
  const shown = model.stages.filter((stage) => filter === "all" || stage.status === filter);
  return (
    <div className="ds-aa-report" data-report-role="qa">
      <div className="ds-aa-rcard" data-qa-summary="true">
        <div className="ds-aa-rcard-head">
          <b>{t("Стадии QA")}</b>
          <div className="ds-aa-rbadges" data-qa-counts="true">
            <span className="ds-aa-rbadge ds-aa-tone-ok" data-qa-count="pass">
              pass {model.passed}
            </span>
            <span className="ds-aa-rbadge ds-aa-tone-err" data-qa-count="fail">
              fail {model.failed}
            </span>
            <span className="ds-aa-rbadge" data-qa-count="skip">
              skip {model.skipped}
            </span>
          </div>
        </div>
        <div className="ds-aa-qa-bar" role="img" aria-label={`pass ${model.passed}, fail ${model.failed}, skip ${model.skipped}`}>
          {model.passed ? <i className="ds-aa-qa-seg-ok" style={{ width: `${(model.passed / total) * 100}%` }} /> : null}
          {model.failed ? <i className="ds-aa-qa-seg-err" style={{ width: `${(model.failed / total) * 100}%` }} /> : null}
          {model.skipped ? <i className="ds-aa-qa-seg-skip" style={{ width: `${(model.skipped / total) * 100}%` }} /> : null}
        </div>
        <div className="ds-aa-qa-tools">
          <div className="ds-aa-scope" role="group" aria-label={t("Стадии QA")} data-qa-filter="true">
            {(
              [
                ["all", t("Все")],
                ["fail", t("Сбой")],
                ["skip", t("Пропущено")],
              ] as const
            ).map(([id, label]) => (
              <button key={id} type="button" aria-pressed={filter === id} data-qa-filter-btn={id} onClick={() => setFilter(id)}>
                {label}
              </button>
            ))}
          </div>
          {model.artifactSha256 ? (
            <a
              className="ds-aa-rbadge ds-aa-mono ds-aa-qa-artifact"
              href="#/reports"
              title={`sha256:${model.artifactSha256}`}
              data-qa-artifact={model.artifactSha256}
            >
              sha256:{model.artifactSha256.slice(0, 12)}
            </a>
          ) : null}
        </div>
      </div>

      {shown.length ? (
        <div className="ds-aa-fold-list" data-qa-stages="true">
          {shown.map((stage) => {
            const meta = [
              stage.status,
              stage.exitCode !== null ? `exit ${stage.exitCode}` : "",
              stage.durationSeconds !== null ? `${stage.durationSeconds}s` : "",
            ]
              .filter(Boolean)
              .join(" · ");
            return (
              <Fold
                key={stage.id}
                data-qa-stage={stage.name}
                data-qa-status={stage.status}
                summary={
                  <span className="ds-aa-rcommit-head">
                    <i className={`ds-dot ${stage.status === "pass" ? "ds-dot-ok" : stage.status === "fail" ? "ds-dot-err" : ""}`.trim()} />
                    <span>{stage.name}</span>
                  </span>
                }
                meta={meta}
              >
                {stage.details ? (
                  <pre className="ds-aa-stderr">{stage.details}</pre>
                ) : (
                  <span className="ds-aa-meta">{t("Нет данных в секции")}</span>
                )}
              </Fold>
            );
          })}
        </div>
      ) : (
        <span className="ds-aa-meta">{t("Нет стадий QA")}</span>
      )}

      <div className="ds-aa-status-grid">
        <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
        <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
      </div>
      <RawReportFold text={model.rawText} />
    </div>
  );
}

export function DiagnosticianReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t } = useI18n();
  const model = parseDiagnosticianReport(report, stepText);
  return (
    <div className="ds-aa-report" data-report-role="diagnostician">
      {model.rootCause ? (
        <div className="ds-aa-rcard" data-diag-root-cause="true">
          <div className="ds-aa-rcard-head">
            <b>{t("Первопричина")}</b>
            <span className="ds-aa-rbadges">
              {model.rootCause.source ? <span className="ds-aa-rbadge">{model.rootCause.source}</span> : null}
              {model.rootCause.node ? <span className="ds-aa-rbadge ds-aa-mono">{model.rootCause.node}</span> : null}
            </span>
          </div>
          {model.rootCause.statement ? <p className="ds-aa-rcard-text">{model.rootCause.statement}</p> : null}
        </div>
      ) : null}
      {model.redTest ? (
        <div className="ds-aa-rcard" data-diag-red-test="true">
          <div className="ds-aa-rcard-head">
            <b>{t("Красный тест")}</b>
          </div>
          <div className="ds-aa-rcard-text ds-aa-mono">
            {model.redTest.path ? <div title={model.redTest.path}>{model.redTest.path}</div> : null}
            {model.redTest.testId ? <div>{model.redTest.testId}</div> : null}
          </div>
        </div>
      ) : null}
      <CommitPlanCards entries={model.commitPlan} />
      <div className="ds-aa-status-grid">
        <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
        <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
      </div>
      <RawReportFold text={model.rawText} />
    </div>
  );
}

export function VerificationReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t } = useI18n();
  const model = parseVerificationReport(report, stepText);
  return (
    <div className="ds-aa-report" data-report-role="verification">
      <div className="ds-aa-rkpi-row">
        <div className="ds-aa-rkpi">
          <span>{t("Закреплённый коммит")}</span>
          <b className="ds-aa-mono" title={model.commitSha || undefined}>
            {model.commitSha ? model.commitSha.slice(0, 8) : "—"}
          </b>
        </div>
        <div className="ds-aa-rkpi">
          <span>{t("Проверки")}</span>
          <b>
            {model.passed}/{model.checks.length}
          </b>
        </div>
      </div>
      {model.checks.length ? (
        <div className="ds-aa-fold-list" data-verification-checks="true">
          {model.checks.map((check, idx) => (
            <Fold
              key={`${check.command}-${idx}`}
              summary={check.command}
              meta={check.result}
            >
              {check.evidence ? <pre className="ds-aa-stderr">{check.evidence}</pre> : <span className="ds-aa-meta">{t("Нет данных в секции")}</span>}
            </Fold>
          ))}
        </div>
      ) : (
        <span className="ds-aa-meta">{t("Нет проверок")}</span>
      )}
      <div className="ds-aa-status-grid">
        <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
        <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
      </div>
      <RawReportFold text={model.rawText} />
    </div>
  );
}

export function PublishReportBlock({
  report,
  branch = "",
  prState = null,
  prUrl = "",
  stepText = "",
}: {
  report: ReportBody | null;
  branch?: string;
  prState?: string | null;
  prUrl?: string;
  stepText?: string;
}) {
  const { t } = useI18n();
  const model = parsePublishReport(report, { branch, prState, prUrl }, stepText);
  const prFound = model.prState === "found" && Boolean(model.prUrl);
  const checksPassed = model.checks.filter((c) => c.result === "pass").length;
  return (
    <div className="ds-aa-report" data-report-role="publish">
      <div className="ds-aa-rkpi-row">
        <div className="ds-aa-rkpi">
          <span>{t("Опубликованный коммит")}</span>
          <b className="ds-aa-mono" title={model.commitSha || undefined}>
            {model.commitSha ? model.commitSha.slice(0, 8) : "—"}
          </b>
        </div>
        <div className="ds-aa-rkpi">
          <span>{t("Ветка")}</span>
          <b className="ds-aa-mono">{model.branch || "—"}</b>
        </div>
        <div className="ds-aa-rkpi">
          <span>{t("Проверки")}</span>
          <b>
            {checksPassed}/{model.checks.length}
          </b>
        </div>
        {prFound ? (
          <div className="ds-aa-rkpi">
            <span>Pull Request</span>
            <b>
              <a href={model.prUrl} target="_blank" rel="noreferrer" data-publish-pr="true">
                {model.prUrl}
              </a>
            </b>
          </div>
        ) : null}
      </div>
      <Fold summary={t("Файлов: {count}", { count: model.changedFiles.length })} data-publish-files="true">
        {model.changedFiles.length ? (
          <ul className="ds-aa-rpaths">
            {model.changedFiles.map((path) => (
              <li key={path} title={path}>
                <code>{path}</code>
              </li>
            ))}
          </ul>
        ) : (
          <span className="ds-aa-meta">{t("Нет ожидаемых путей")}</span>
        )}
      </Fold>
      <div className="ds-aa-status-grid">
        <StatusCard label={t("Риски")} detail={model.risks} kind="risks" />
        <StatusCard label={t("Блокеры")} detail={model.blockers} kind="blockers" />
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
  commits = null,
  session = null,
  steps = [],
  prState = null,
  prUrl = "",
}: {
  role: string;
  purpose?: string | null;
  report: ReportBody | null;
  stepText: string;
  commits?: BatchCommits | null;
  session?: Pick<RosterDispatch, "dispatch_id" | "branch"> | null;
  steps?: readonly WorkerStepItem[];
  prState?: string | null;
  prUrl?: string;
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
  if (normalized === "developer") {
    return <DeveloperReportBlock report={report} commits={commits} session={session} stepText={stepText} />;
  }
  if (normalized === "code-review") {
    return <ReviewReportBlock report={report} stepText={stepText} />;
  }
  if (normalized === "qa") {
    return <QaReportBlock report={report} steps={steps} stepText={stepText} />;
  }
  if (normalized === "diagnostician") {
    return <DiagnosticianReportBlock report={report} stepText={stepText} />;
  }
  if (normalized === "verification") {
    return <VerificationReportBlock report={report} stepText={stepText} />;
  }
  if (normalized === "publish") {
    return <PublishReportBlock report={report} branch={session?.branch} prState={prState} prUrl={prUrl} stepText={stepText} />;
  }
  return (
    <div className="ds-aa-report" data-report-role={normalized ?? role}>
      <RawReportFold text={rawReportText(report, stepText)} />
    </div>
  );
}
