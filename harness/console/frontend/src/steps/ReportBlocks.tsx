/* Variant B raised report blocks for the Agent Activity «Сессия» tab.
   Every collapsible block uses the same <details className="ds-aa-fold"> + <summary> with one
   rotating chevron arrow. Structured reports omit raw report text dumps. */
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
} from "./reportModel";
import type { CheckItem, CommitPlanEntry, StatusDetail } from "./reportModel";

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

function statusDotClass(detail: StatusDetail, kind: "risks" | "blockers"): string {
  if (detail.status === "present") return kind === "blockers" ? "ds-dot-err" : "ds-dot-warn";
  if (detail.status === "unknown") return "";
  return "ds-dot-ok";
}

function statusWord(detail: StatusDetail, t: (key: string) => string): string {
  if (detail.status === "present") return t("есть");
  if (detail.status === "unknown") return "—";
  return t("нет");
}

/** Compact inline chip when none/unknown; full surface card only when details are present. */
export function StatusCard({ label, detail, kind }: { label: string; detail: StatusDetail; kind: "risks" | "blockers" }) {
  const { t } = useI18n();
  const present = detail.status === "present";
  const dotClass = statusDotClass(detail, kind);
  const word = statusWord(detail, t);
  if (!present) {
    return (
      <span className="ds-aa-status-chip" data-status-card={kind} data-status={detail.status}>
        <i className={`ds-dot ${dotClass}`.trim()} />
        <span className="ds-aa-status-chip-label">{label}:</span>
        <b>{word}</b>
      </span>
    );
  }
  return (
    <div className={`ds-aa-rcard ds-aa-status-card ds-aa-status-${kind}`} data-status-card={kind} data-status={detail.status}>
      <div className="ds-aa-rcard-head">
        <b>{label}</b>
        <span className="ds-aa-status-pill">
          <i className={`ds-dot ${dotClass}`.trim()} />
          {word}
        </span>
      </div>
      {detail.details ? <p className="ds-aa-rcard-text">{detail.details}</p> : null}
    </div>
  );
}

function StatusStrip({ risks, blockers }: { risks: StatusDetail; blockers: StatusDetail }) {
  const { t } = useI18n();
  const hasDetails = risks.status === "present" || blockers.status === "present";
  return (
    <div className={hasDetails ? "ds-aa-status-stack" : "ds-aa-status-strip"}>
      <StatusCard label={t("Риски")} detail={risks} kind="risks" />
      <StatusCard label={t("Блокеры")} detail={blockers} kind="blockers" />
    </div>
  );
}

function CheckList({ checks, dataAttr }: { checks: readonly CheckItem[]; dataAttr?: string }) {
  const { t } = useI18n();
  if (!checks.length) return <span className="ds-aa-meta">{t("Нет проверок")}</span>;
  return (
    <div className="ds-aa-fold-list ds-aa-check-list" {...(dataAttr ? { [dataAttr]: "true" } : {})}>
      {checks.map((check, idx) => {
        const dot = check.result === "pass" ? "ds-dot-ok" : check.result === "fail" ? "ds-dot-err" : "";
        const meta = [
          check.result,
          check.exitCode !== null ? `exit ${check.exitCode}` : "",
          check.durationSeconds !== null ? `${check.durationSeconds}s` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        if (!check.evidence) {
          return (
            <div className="ds-aa-check-row" key={`${check.command}-${idx}`}>
              <i className={`ds-dot ${dot}`.trim()} />
              <code className="ds-aa-check-cmd">{check.command}</code>
              <span className="ds-aa-fold-meta">{meta}</span>
            </div>
          );
        }
        return (
          <Fold
            key={`${check.command}-${idx}`}
            className={check.result === "fail" ? "ds-aa-fold-err" : undefined}
            summary={
              <span className="ds-aa-rcommit-head">
                <i className={`ds-dot ${dot}`.trim()} />
                <code className="ds-aa-check-cmd">{check.command}</code>
              </span>
            }
            meta={meta}
          >
            <pre className="ds-aa-stderr">{check.evidence}</pre>
          </Fold>
        );
      })}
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
      <StatusStrip risks={model.risks} blockers={model.blockers} />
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
            <Fold
              key={section.id}
              className={!hasContent ? "ds-aa-fold-muted" : undefined}
              summary={title}
              meta={meta}
              data-arch-section={section.id}
            >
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
          <b className={model.outcome === "completed" ? "ds-aa-tone-ok" : model.outcome === "failed" ? "ds-aa-tone-err" : undefined}>
            {model.outcome || "—"}
          </b>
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

      <StatusStrip risks={model.risks} blockers={model.blockers} />

      {model.commits.length ? (
        <div className="ds-aa-fold-list" data-dev-commits="true">
          <div className="ds-aa-rsection-label">{t("Коммиты")}</div>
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

      {model.checks.length ? (
        <div className="ds-aa-rcard-list">
          <div className="ds-aa-rsection-label">{t("Проверки")}</div>
          <CheckList checks={model.checks} dataAttr="data-dev-checks" />
        </div>
      ) : null}
    </div>
  );
}

function verdictTone(verdict: string): string {
  const value = verdict.toLowerCase();
  if (["accept", "clean", "none", "pass", "passed", "ok"].includes(value)) return "ds-aa-tone-ok";
  if (["retry", "warn", "warning"].includes(value)) return "ds-aa-tone-warn";
  if (["blocker", "fail", "failed", "reject", "error"].includes(value)) return "ds-aa-tone-err";
  return "";
}

export function ReviewReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t, language } = useI18n();
  const model = parseReviewReport(report, stepText);
  const conclusionLabel = language === "en" ? "Conclusion" : "Вывод";
  const criteriaLabel = language === "en" ? "DoD criteria" : "Критерии DoD";
  const metCount = model.criteria.filter((c) => c.status === "met").length;
  return (
    <div className="ds-aa-report" data-report-role="code-review">
      <div className="ds-aa-rkpi-row" data-review-summary="true">
        {model.recommendation ? (
          <div className="ds-aa-rkpi">
            <span>{t("Рекомендация")}</span>
            <b className={verdictTone(model.recommendation)}>{model.recommendation}</b>
          </div>
        ) : null}
        {model.axes.map((axis) => (
          <div className="ds-aa-rkpi" key={axis.axis} title={axis.summary || undefined}>
            <span>{axis.axis}</span>
            <b className={verdictTone(axis.verdict)}>{axis.verdict || "—"}</b>
          </div>
        ))}
        <div className="ds-aa-rkpi">
          <span>{t("Находки")}</span>
          <b>{model.findings.length}</b>
        </div>
      </div>

      <StatusStrip risks={model.risks} blockers={model.blockers} />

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
              >
                <div className="ds-aa-finding-head">
                  <span className={`ds-aa-fsev ds-aa-fsev-${finding.severity}`}>{finding.severity}</span>
                  <span className="ds-aa-rbadge">{finding.axis}</span>
                  {finding.location ? (
                    <code className="ds-aa-floc" title={finding.location}>
                      {finding.shortLocation || finding.location}
                    </code>
                  ) : null}
                </div>
                <p className="ds-aa-ftext">{finding.summary}</p>
              </div>
            ))}
          </div>
        ) : (
          <span className="ds-aa-meta">{t("Нет находок")}</span>
        )}
      </div>

      {model.criteria.length ? (
        <Fold
          summary={criteriaLabel}
          meta={`${metCount}/${model.criteria.length}`}
          data-review-criteria="true"
        >
          <ul className="ds-aa-criteria">
            {model.criteria.map((item, idx) => (
              <li key={idx} className="ds-aa-criterion" data-criterion-status={item.status}>
                <i className={`ds-dot ${item.status === "met" ? "ds-dot-ok" : item.status === "unmet" ? "ds-dot-err" : ""}`.trim()} />
                <span className="ds-aa-criterion-text">{item.criterion}</span>
                <span className="ds-aa-fold-meta">{item.status}</span>
              </li>
            ))}
          </ul>
        </Fold>
      ) : null}

      {model.nextAction ? (
        <div className="ds-aa-rnext">
          <span className="ds-aa-rnext-label">{t("Следующий шаг")}:</span>
          <span className="ds-aa-rnext-text">{model.nextAction}</span>
        </div>
      ) : null}

      {model.conclusionMarkdown ? (
        <Fold
          summary={conclusionLabel}
          meta={model.recommendation || undefined}
          data-review-conclusion="true"
        >
          <div className="ds-aa-step-text">
            <Markdown text={model.conclusionMarkdown} breaks />
          </div>
        </Fold>
      ) : null}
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

      <StatusStrip risks={model.risks} blockers={model.blockers} />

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
                className={stage.status === "fail" ? "ds-aa-fold-err" : undefined}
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
    </div>
  );
}

export function DiagnosticianReportBlock({ report, stepText = "" }: { report: ReportBody | null; stepText?: string }) {
  const { t } = useI18n();
  const model = parseDiagnosticianReport(report, stepText);
  return (
    <div className="ds-aa-report" data-report-role="diagnostician">
      <StatusStrip risks={model.risks} blockers={model.blockers} />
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
        {model.failed ? (
          <div className="ds-aa-rkpi">
            <span>fail</span>
            <b className="ds-aa-tone-err">{model.failed}</b>
          </div>
        ) : null}
      </div>
      <StatusStrip risks={model.risks} blockers={model.blockers} />
      <CheckList checks={model.checks} dataAttr="data-verification-checks" />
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
      <StatusStrip risks={model.risks} blockers={model.blockers} />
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
      {model.checks.length ? <CheckList checks={model.checks} dataAttr="data-publish-checks" /> : null}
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
    <div className="ds-aa-report ds-aa-report-plain" data-report-role={normalized ?? role}>
      <div className="ds-aa-step-text">
        <Markdown text={stepText} breaks />
      </div>
    </div>
  );
}
