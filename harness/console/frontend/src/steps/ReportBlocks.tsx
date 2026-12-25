/* Role-tailored structured report blocks rendered at the bottom of the «Сессия» timeline.
   Follows one consistent visual system across all roles (Architect, Developer, QA, Code Review,
   Diagnostician, Verification, Publish):
   - No raw report text anywhere in the UI.
   - No regex parsing of free text and no invented values.
   - Top OPEN card «Вывод» with verdict + role-specific badges, next action, and status flags.
   - Hairline-separated rows (.ds-aa-ln) inside unified collapsible <details className="ds-aa-fold">
     blocks with summary on the left and count/status on the right.
   - Blockers, errors, blocker findings, and failed checks open immediately.
   - Distinct display for "нет данных" (missing/null) vs "нет замечаний" / "нет" (explicit empty). */
import { useState } from "react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import type { BatchCommits } from "../ws/batchCommits";
import type { ReportBody } from "../ws/ledger";
import type { RosterDispatch } from "../ws/steps";
import { formatDurationSeconds, parseUnifiedReport, relativeToWorktree, shortRelativePath, sumCheckDurations } from "./reportModel";
import type {
  CarriedClosureItem,
  CheckItem,
  CheckedItem,
  CommitPlanEntry,
  DeveloperCommitEntry,
  DodCoverageItem,
  ReviewFindingItem,
  StatusDetail,
  UnifiedReportModel,
} from "./reportModel";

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
        <span className="ds-aa-chev" aria-hidden="true">
          ▸
        </span>
        <span className="ds-aa-fold-title">{summary}</span>
        {meta ? <span className="ds-aa-fold-meta">{meta}</span> : null}
      </summary>
      <div className="ds-aa-fold-body">{children}</div>
    </details>
  );
}

function verdictBadgeClass(verdict: string): string {
  const v = verdict.toLowerCase();
  if (["accept", "completed", "clean", "none", "pass"].includes(v)) return "ds-aa-vbadge ds-aa-vbadge-ok";
  if (["retry", "warning", "warn"].includes(v)) return "ds-aa-vbadge ds-aa-vbadge-warn";
  if (["failed", "blocked", "blocker", "fail", "reject"].includes(v)) return "ds-aa-vbadge ds-aa-vbadge-err";
  return "ds-aa-vbadge";
}

function verdictSymbol(verdict: string): string {
  const v = verdict.toLowerCase();
  if (["accept", "completed", "clean", "pass"].includes(v)) return "✓ ";
  if (["failed", "blocked", "blocker", "fail"].includes(v)) return "✕ ";
  return "";
}

function statusDotClass(detail: StatusDetail, kind: "risks" | "blockers" | "prohibited"): string {
  if (detail.status === "missing") return "";
  if (detail.status === "none") return "ds-dot-ok";
  return kind === "risks" ? "ds-dot-warn" : "ds-dot-err";
}

function statusInlineLabel(detail: StatusDetail, t: (key: string) => string): string {
  if (detail.status === "missing") return t("нет данных");
  if (detail.status === "none") return t("нет");
  return t("есть");
}

function StatusRow({
  risks,
  blockers,
  prohibitedChanges,
  extraFlags,
}: {
  risks?: StatusDetail;
  blockers: StatusDetail;
  prohibitedChanges?: StatusDetail;
  extraFlags?: ReactNode;
}) {
  const { t } = useI18n();
  const entries: { key: "risks" | "blockers" | "prohibited"; label: string; detail: StatusDetail }[] = [];
  if (risks) entries.push({ key: "risks", label: t("Риски"), detail: risks });
  entries.push({ key: "blockers", label: t("Блокеры"), detail: blockers });
  if (prohibitedChanges) entries.push({ key: "prohibited", label: t("Запрещённые изменения"), detail: prohibitedChanges });
  const present = entries.filter((item) => item.detail.status === "present");
  return (
    <div className="ds-aa-rstatus-wrap">
      <div className="ds-aa-rstatus-line">
        {entries.map(({ key, label, detail }) => (
          <span className="ds-aa-rstatus-item" key={key} data-status-field={key} data-status={detail.status}>
            <span className="ds-aa-rstatus-label">{label}</span>
            <i className={`ds-dot ${statusDotClass(detail, key)}`.trim()} aria-hidden="true" />
            <span className={detail.status === "missing" ? "ds-aa-meta" : "ds-aa-rstatus-val"}>{statusInlineLabel(detail, t)}</span>
          </span>
        ))}
        {extraFlags}
      </div>
      {present.length > 0 ? (
        <div className="ds-aa-rstatus-details">
          {present.map(({ key, label, detail }) => (
            <Fold
              key={key}
              summary={label}
              meta={t("есть")}
              className={`ds-aa-status-open ${key === "risks" ? "ds-aa-status-risks" : "ds-aa-status-blockers"}`}
              data-status-expanded={key}
            >
              <p className="ds-aa-rcard-text">{detail.details || t("нет данных")}</p>
            </Fold>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function CommitPlanFold({ entries, worktree, defaultOpen = false }: { entries: readonly CommitPlanEntry[]; worktree: string; defaultOpen?: boolean }) {
  const { t } = useI18n();
  if (!entries.length) {
    return (
      <Fold summary={t("План коммитов")} meta={t("нет данных")} data-commit-plan="true">
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      </Fold>
    );
  }
  return (
    <Fold summary={t("План коммитов")} meta={t("{count} шагов", { count: entries.length })} defaultOpen={defaultOpen} data-commit-plan="true">
      <div className="ds-aa-rlns">
        {entries.map((entry) => {
          const firstPath = entry.expectedPaths[0] ? shortRelativePath(relativeToWorktree(entry.expectedPaths[0], worktree)) : "";
          const moreCount = entry.expectedPaths.length > 1 ? ` +${entry.expectedPaths.length - 1}` : "";
          const rowTitle = `${entry.id}${entry.summary ? ` · ${entry.summary}` : ""}`;
          return (
            <details className="ds-aa-rln-fold" key={entry.id} data-commit-plan-entry={entry.id}>
              <summary className="ds-aa-rln">
                <span className="ds-aa-chev" aria-hidden="true">
                  ▸
                </span>
                <span className="ds-aa-rln-main" title={rowTitle}>
                  {rowTitle}
                </span>
                <em className="ds-aa-rln-meta ds-aa-mono">{firstPath ? `${firstPath}${moreCount}` : t("нет данных")}</em>
              </summary>
              <div className="ds-aa-rln-body">
                {entry.covers.length ? (
                  <div className="ds-aa-rbadges">
                    {entry.covers.map((item) => (
                      <span className="ds-aa-rbadge" key={item}>
                        DoD {item}
                      </span>
                    ))}
                  </div>
                ) : null}
                {entry.expectedPaths.length ? (
                  <ul className="ds-aa-rpaths">
                    {entry.expectedPaths.map((path) => (
                      <li key={path} title={path}>
                        <code>{relativeToWorktree(path, worktree)}</code>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="ds-aa-meta">{t("нет данных")}</span>
                )}
              </div>
            </details>
          );
        })}
      </div>
    </Fold>
  );
}

function sumCommitDelta(files: readonly DeveloperCommitEntry["files"][number][]): { added: number; deleted: number; hasDelta: boolean } {
  let added = 0;
  let deleted = 0;
  let hasDelta = false;
  for (const file of files) {
    if (file.added !== null) {
      added += file.added;
      hasDelta = true;
    }
    if (file.deleted !== null) {
      deleted += file.deleted;
      hasDelta = true;
    }
  }
  return { added, deleted, hasDelta };
}

function DeveloperCommitsFold({ commits, worktree, defaultOpen = false }: { commits: readonly DeveloperCommitEntry[] | null; worktree: string; defaultOpen?: boolean }) {
  const { t } = useI18n();
  let meta = t("нет данных");
  if (commits !== null) {
    const allFiles = commits.flatMap((c) => c.files);
    const uniqueFiles = new Set(allFiles.map((f) => f.path)).size;
    const total = sumCommitDelta(allFiles);
    const parts = [String(commits.length)];
    if (uniqueFiles > 0) parts.push(t("{files} файлов", { files: uniqueFiles }));
    if (total.hasDelta) parts.push(`+${total.added} −${total.deleted}`);
    meta = parts.join(" · ");
  }
  return (
    <Fold summary={t("Коммиты")} meta={meta} defaultOpen={defaultOpen && Boolean(commits?.length)} data-report-section="commits">
      {commits === null ? (
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      ) : commits.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="empty">
          {t("Нет коммитов")}
        </span>
      ) : (
        <div className="ds-aa-rlns">
          {commits.map((commit, idx) => {
            const delta = sumCommitDelta(commit.files);
            return (
              <details className="ds-aa-rln-fold" key={`${commit.sha || "c"}-${idx}`} data-dev-commit={commit.sha || `idx-${idx}`}>
                <summary className="ds-aa-rln">
                  <span className="ds-aa-chev" aria-hidden="true">
                    ▸
                  </span>
                  <span className="ds-aa-rln-main" title={commit.subject || undefined}>
                    {commit.subject || (commit.sha ? commit.sha.slice(0, 7) : t("Коммит"))}
                  </span>
                  <em className="ds-aa-rln-meta ds-aa-mono">
                    <span className="ds-aa-rln-count">{t("Файлов: {count}", { count: commit.files.length })}</span>
                    {delta.hasDelta ? (
                      <span className="ds-aa-delta">
                        <span className="ds-aa-add">+{delta.added}</span>
                        <span className="ds-aa-del">−{delta.deleted}</span>
                      </span>
                    ) : null}
                    {commit.sha ? <code>{commit.sha.slice(0, 7)}</code> : null}
                  </em>
                </summary>
                <div className="ds-aa-rln-body">
                  {commit.files.length ? (
                    <div className="ds-aa-gfiles">
                      {commit.files.map((file) => {
                        const rel = relativeToWorktree(file.path, worktree);
                        return (
                          <div className="ds-aa-gfile" key={file.path} data-status={file.status}>
                            <span className={`ds-aa-gst ds-aa-gst-${file.status === "?" ? "U" : file.status}`}>{file.status}</span>
                            <span className="ds-aa-path" title={file.path}>
                              {rel}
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
                        );
                      })}
                    </div>
                  ) : (
                    <span className="ds-aa-meta">{t("нет данных")}</span>
                  )}
                </div>
              </details>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

function DodCoverageFold({ items, label }: { items: readonly DodCoverageItem[] | null; label: string }) {
  const { t } = useI18n();
  const meta =
    items === null
      ? t("нет данных")
      : `${items.filter((i) => i.commits.length > 0).length}/${items.length}`;
  return (
    <Fold summary={label} meta={meta} data-report-section="dod">
      {items === null ? (
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      ) : items.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="empty">
          {t("0 пунктов")}
        </span>
      ) : (
        <div className="ds-aa-rlns">
          {items.map((item, idx) => {
            const covered = item.commits.length > 0;
            return (
              <div className="ds-aa-rln" key={`${item.dodItem}-${idx}`}>
                <span className="ds-aa-rln-main">DoD {item.dodItem}</span>
                <em className={`ds-aa-rln-meta ${covered ? "ds-aa-rln-good" : "ds-aa-rln-bad"}`}>
                  {covered ? item.commits.map((c) => c.slice(0, 7)).join(", ") : item.notCovered || t("не указана")}
                </em>
              </div>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

function CarriedClosuresFold({ items }: { items: readonly CarriedClosureItem[] | null }) {
  const { t } = useI18n();
  if (items === null) return null;
  return (
    <Fold
      summary={t("Исправления после возврата")}
      meta={String(items.length)}
      data-report-section="carried-closures"
    >
      {items.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="no-issues">
          {t("нет замечаний")}
        </span>
      ) : (
        <div className="ds-aa-rlns">
          {items.map((item, idx) => {
            const closed = item.commits.length > 0;
            return (
              <div className="ds-aa-rln" key={`${item.itemId}-${idx}`}>
                <span className="ds-aa-rln-main">{item.itemId}</span>
                <em className={`ds-aa-rln-meta ${closed ? "ds-aa-rln-good" : "ds-aa-rln-warn"}`}>
                  {closed ? t("исправлено") : item.notClosed || t("не указана")}
                </em>
              </div>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

function checksMetaSummary(checks: readonly CheckItem[] | null, t: (key: string, vars?: Record<string, string | number>) => string): string {
  if (checks === null) return t("нет данных");
  if (checks.length === 0) return t("0 проверок");
  const passed = checks.filter((c) => c.result === "pass").length;
  const failed = checks.filter((c) => c.result === "fail").length;
  const notRun = checks.filter((c) => c.result === "not_run").length;
  const parts: string[] = [];
  if (passed > 0) parts.push(t("{count} пройдено", { count: passed }));
  if (failed > 0) parts.push(t("{count} сбой", { count: failed }));
  if (notRun > 0) parts.push(t("{count} не запускалась", { count: notRun }));
  return parts.join(" · ") || String(checks.length);
}

function CheckProgressBar({ checks }: { checks: readonly CheckItem[] }) {
  if (checks.length === 0) return null;
  const passed = checks.filter((c) => c.result === "pass").length;
  const failed = checks.filter((c) => c.result === "fail").length;
  const notRun = checks.length - passed - failed;
  const total = checks.length;
  return (
    <div
      className="ds-aa-qa-bar"
      role="img"
      aria-label={`${passed} / ${total}`}
      data-checks-bar="true"
    >
      {passed > 0 ? <i className="ds-aa-qa-seg-ok" style={{ width: `${(passed / total) * 100}%` }} /> : null}
      {failed > 0 ? <i className="ds-aa-qa-seg-err" style={{ width: `${(failed / total) * 100}%` }} /> : null}
      {notRun > 0 ? <i className="ds-aa-qa-seg-skip" style={{ width: `${(notRun / total) * 100}%` }} /> : null}
    </div>
  );
}

function TermOutput({ text, check }: { text: string; check: CheckItem }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const lines = text.split("\n");
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <div className="ds-aa-term" data-term-output="true">
      <div className="ds-aa-term-head">
        <span className="ds-aa-term-meta">
          {check.stage ? <span className="ds-aa-rbadge">{check.stage}</span> : null}
          {check.exitCode !== null ? <span>exit {check.exitCode}</span> : null}
          <span>{t("{count} строк", { count: lines.length })}</span>
        </span>
        <button type="button" className="ds-aa-term-copy" onClick={copy}>
          {copied ? "✓" : t("Копировать")}
        </button>
      </div>
      <pre className="ds-aa-term-body">{text}</pre>
    </div>
  );
}

function CheckLine({ check, worktree, autoOpenFailed = false }: { check: CheckItem; worktree: string; autoOpenFailed?: boolean }) {
  const { t } = useI18n();
  const displayCmd = relativeToWorktree(check.command, worktree);
  const symbol = check.result === "pass" ? "✓" : check.result === "fail" ? "✕" : "";
  const statusCls = check.result === "pass" ? "ds-aa-rln-good" : check.result === "fail" ? "ds-aa-rln-bad" : "";
  const shortInlineEvidence =
    check.evidence && !check.evidence.includes("\n") && check.evidence.length <= 72 ? check.evidence : "";
  const hasStructuredMeta = check.exitCode !== null || check.durationSeconds !== null || check.result === "not_run";
  const metaParts = [
    symbol,
    check.exitCode !== null ? `exit ${check.exitCode}` : "",
    check.durationSeconds !== null ? formatDurationSeconds(check.durationSeconds) : "",
    check.result === "not_run" ? t("не запускалась") : "",
  ].filter(Boolean);
  const right = metaParts.join(" · ") || check.result;
  const needsFold = check.result === "fail" || (Boolean(check.evidence) && !shortInlineEvidence) || (check.result === "not_run" && Boolean(check.notRunReason));
  const inlineNote = shortInlineEvidence && (!hasStructuredMeta || check.durationSeconds === null) ? (
    <span className="ds-aa-rln-ev" title={check.evidence}>
      {shortInlineEvidence}
    </span>
  ) : null;
  const stageBadge = check.stage ? <span className="ds-aa-rbadge ds-aa-rbadge-inline">{check.stage}</span> : null;
  if (!needsFold) {
    return (
      <div className="ds-aa-rln" data-check-result={check.result}>
        {stageBadge}
        <span className="ds-aa-rln-main ds-aa-mono" title={check.command}>
          {displayCmd}
        </span>
        <em className={`ds-aa-rln-meta ${statusCls}`}>
          {inlineNote}
          <span>{right}</span>
        </em>
      </div>
    );
  }
  return (
    <details className="ds-aa-rln-fold" open={(autoOpenFailed && check.result === "fail") || undefined} data-check-result={check.result}>
      <summary className="ds-aa-rln">
        <span className="ds-aa-chev" aria-hidden="true">
          ▸
        </span>
        {stageBadge}
        <span className="ds-aa-rln-main ds-aa-mono" title={check.command}>
          {displayCmd}
        </span>
        <em className={`ds-aa-rln-meta ${statusCls}`}>
          {inlineNote}
          <span>{right}</span>
        </em>
      </summary>
      <div className="ds-aa-rln-body">
        {check.result === "not_run" ? (
          <div className="ds-aa-check-reason">
            <span className="ds-aa-rstatus-label">{t("Причина")}:</span> <span>{check.notRunReason || t("не указана")}</span>
          </div>
        ) : null}
        {check.evidence && check.evidence !== check.notRunReason ? <TermOutput text={check.evidence} check={check} /> : null}
      </div>
    </details>
  );
}

function ChecksFold({
  checks,
  worktree,
  title,
  dataSection = "checks",
}: {
  checks: readonly CheckItem[] | null;
  worktree: string;
  title?: string;
  dataSection?: string;
}) {
  const { t } = useI18n();
  const hasFail = checks?.some((c) => c.result === "fail") ?? false;
  const duration = sumCheckDurations(checks);
  const summaryMeta = checksMetaSummary(checks, t);
  const meta = duration !== null && checks && checks.length > 0 ? `${summaryMeta} · ${formatDurationSeconds(duration)}` : summaryMeta;
  return (
    <Fold
      summary={title ?? t("Проверки")}
      meta={meta}
      className={hasFail ? "ds-aa-fold-err" : ""}
      data-report-section={dataSection}
    >
      {checks === null ? (
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      ) : checks.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="empty">
          {t("Проверки не запускались.")}
        </span>
      ) : (
        <>
          <CheckProgressBar checks={checks} />
          <div className="ds-aa-rlns">
            {checks.map((check, idx) => (
              <CheckLine key={`${check.command}-${idx}`} check={check} worktree={worktree} />
            ))}
          </div>
        </>
      )}
    </Fold>
  );
}

function checkedMetaSummary(items: readonly CheckedItem[] | null, t: (key: string, vars?: Record<string, string | number>) => string): string {
  if (items === null) return t("нет данных");
  if (items.length === 0) return t("0 пунктов");
  const met = items.filter((i) => i.status === "met" || i.status === "pass").length;
  const hasStatus = items.some((i) => Boolean(i.status));
  return hasStatus ? `${met} из ${items.length}` : t("{count} пунктов", { count: items.length });
}

function CheckedItemsFold({ items, title }: { items: readonly CheckedItem[] | null; title?: string }) {
  const { t } = useI18n();
  const hasUnmet = items?.some((item) => item.status === "unmet" || item.status === "fail") ?? false;
  return (
    <Fold
      summary={title ?? t("Что проверено")}
      meta={checkedMetaSummary(items, t)}
      className={hasUnmet ? "ds-aa-fold-err" : ""}
      data-report-section="checked"
    >
      {items === null ? (
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      ) : items.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="empty">
          {t("Список проверенных пунктов пуст.")}
        </span>
      ) : (
        <div className="ds-aa-rlns">
          {items.map((item, idx) => {
            const isFailed = item.status === "unmet" || item.status === "fail";
            const isMet = item.status === "met" || item.status === "pass";
            const mark = isMet ? "✓" : isFailed ? "✕" : item.status || "";
            const cls = isMet ? "ds-aa-rln-good" : isFailed ? "ds-aa-rln-bad" : "";
            return (
              <details className="ds-aa-rln-fold" key={`${item.title}-${idx}`} data-checked-status={item.status || "none"}>
                <summary className="ds-aa-rln">
                  <span className="ds-aa-chev" aria-hidden="true">
                    ▸
                  </span>
                  <span className="ds-aa-rln-main ds-aa-checked-title" title={item.title}>
                    {item.title}
                  </span>
                  {mark ? <em className={`ds-aa-rln-meta ${cls}`}>{mark}</em> : null}
                </summary>
                <div className="ds-aa-rln-body">
                  {item.unverifiedReason ? (
                    <div className="ds-aa-check-reason">
                      <span className="ds-aa-rstatus-label">{t("Причина")}:</span> <span>{item.unverifiedReason}</span>
                    </div>
                  ) : null}
                  {item.details ? <p className="ds-aa-ftext">{item.details}</p> : <span className="ds-aa-meta">{t("нет данных")}</span>}
                </div>
              </details>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

function findingsMetaSummary(findings: readonly ReviewFindingItem[] | null, t: (key: string) => string): string {
  if (findings === null) return t("нет данных");
  if (findings.length === 0) return t("нет замечаний");
  const blockers = findings.filter((f) => f.severity === "blocker").length;
  const warnings = findings.filter((f) => f.severity === "warning").length;
  const infos = findings.filter((f) => f.severity === "info").length;
  const labels: string[] = [];
  if (blockers) labels.push(blockers > 1 ? `${blockers} blocker` : "blocker");
  if (warnings) labels.push(warnings > 1 ? `${warnings} warning` : "warning");
  if (infos) labels.push("info");
  return `${findings.length} · ${labels.join(", ")}`;
}

function FindingsFold({ findings, worktree }: { findings: readonly ReviewFindingItem[] | null; worktree: string }) {
  const { t } = useI18n();
  const hasBlocker = findings?.some((f) => f.severity === "blocker") ?? false;
  return (
    <Fold
      summary={t("Находки")}
      meta={findingsMetaSummary(findings, t)}
      className={hasBlocker ? "ds-aa-fold-err" : ""}
      data-report-section="findings"
    >
      {findings === null ? (
        <span className="ds-aa-meta" data-empty-kind="no-data">
          {t("нет данных")}
        </span>
      ) : findings.length === 0 ? (
        <span className="ds-aa-meta" data-empty-kind="no-issues">
          {t("нет замечаний")}
        </span>
      ) : (
        <div className="ds-aa-findings">
          {findings.map((finding, idx) => {
            const relFile = finding.file ? relativeToWorktree(finding.file, worktree) : "";
            const fullLoc = relFile ? (finding.line !== null ? `${relFile}:${finding.line}` : relFile) : "";
            return (
              <div className="ds-aa-finding" key={idx} data-severity={finding.severity} data-axis={finding.axis}>
                <div className="ds-aa-finding-head">
                  <span className={`ds-aa-fsev ds-aa-fsev-${finding.severity}`}>{finding.severity}</span>
                  <span className="ds-aa-rbadge">{finding.axis}</span>
                  {fullLoc ? (
                    <code className="ds-aa-floc" title={finding.file + (finding.line !== null ? `:${finding.line}` : "")}>
                      {fullLoc}
                    </code>
                  ) : null}
                </div>
                <p className="ds-aa-ftext">{finding.summary}</p>
                {finding.evidence && finding.evidence !== finding.summary ? (
                  <p className="ds-aa-fevidence">{finding.evidence}</p>
                ) : null}
              </div>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

function SummaryCard({
  model,
  badges,
  extraFlags,
  hideRisks = false,
  children,
}: {
  model: UnifiedReportModel;
  badges: ReactNode;
  extraFlags?: ReactNode;
  hideRisks?: boolean;
  children?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <section className="ds-aa-rcard ds-aa-report-summary" aria-label={t("Вывод")} data-report-section="summary">
      <div className="ds-aa-rcard-head">
        <b>{t("Вывод")}</b>
        {model.qaArtifact ? (
          <a className="ds-aa-rbadge ds-aa-mono ds-aa-qa-artifact" href="#/reports" title={model.qaArtifact.path} data-qa-artifact={model.qaArtifact.sha256}>
            sha256:{model.qaArtifact.sha256.slice(0, 12)}
          </a>
        ) : null}
        {model.prUrl ? (
          <a className="ds-aa-rbadge ds-aa-qa-artifact" href={model.prUrl} target="_blank" rel="noreferrer" data-publish-pr="true">
            PR
          </a>
        ) : null}
      </div>
      <div className="ds-aa-rbadges" data-report-badges="true">
        {badges}
      </div>
      <div className="ds-aa-rnext" data-report-next="true">
        <span className="ds-aa-rnext-label">{t("Следующий шаг")}:</span>{" "}
        <span className={model.nextAction ? "ds-aa-rnext-text" : "ds-aa-meta"}>{model.nextAction || t("нет данных")}</span>
      </div>
      <StatusRow
        risks={hideRisks ? undefined : model.risks}
        blockers={model.blockers}
        prohibitedChanges={model.prohibitedChanges}
        extraFlags={extraFlags}
      />
      {children}
    </section>
  );
}

function ArchitectView({ model, worktree }: { model: UnifiedReportModel; worktree: string }) {
  const { t } = useI18n();
  const riskBadge =
    model.risks.status === "missing"
      ? t("нет данных")
      : model.risks.status === "none"
        ? "0"
        : "1";
  return (
    <>
      <SummaryCard
        model={model}
        hideRisks
        badges={
          <>
            <span className={verdictBadgeClass(model.verdict)} data-report-verdict={model.verdict || "missing"}>
              {model.verdict ? `${verdictSymbol(model.verdict)}${model.verdict}` : t("нет данных")}
            </span>
            <span className="ds-aa-rbadge" data-report-badge="plan-commits">
              {t("коммитов в плане: {count}", { count: model.commitPlan.length })}
            </span>
            {model.dod ? (
              <span className="ds-aa-rbadge" data-report-badge="dod">
                {t("критериев DoD: {count}", { count: model.dod.total })}
              </span>
            ) : null}
            <span className="ds-aa-rbadge" data-report-badge="risks">
              {t("рисков: {value}", { value: riskBadge })}
            </span>
          </>
        }
      />
      <CommitPlanFold entries={model.commitPlan} worktree={worktree} />
      <CheckedItemsFold items={model.checkedItems} title={t("Критерии готовности (DoD)")} />
      <Fold summary={t("Границы изменений")} meta="allowed / prohibited" data-report-section="boundaries">
        <div className="ds-aa-rlns">
          <div className="ds-aa-rln">
            <span className="ds-aa-rln-main">{t("Расширение scope")}</span>
            <em className="ds-aa-rln-meta ds-aa-mono">
              {model.scopeExtensionPaths === null
                ? t("нет данных")
                : model.scopeExtensionPaths.length === 0
                  ? t("нет")
                  : model.scopeExtensionPaths.join(", ")}
            </em>
          </div>
          <div className="ds-aa-rln">
            <span className="ds-aa-rln-main">{t("Запрещённые изменения")}</span>
            <em className={`ds-aa-rln-meta ${model.prohibitedChanges.status === "present" ? "ds-aa-rln-bad" : ""}`}>
              {model.prohibitedChanges.status === "missing"
                ? t("нет данных")
                : model.prohibitedChanges.status === "none"
                  ? t("нет")
                  : model.prohibitedChanges.details || t("есть")}
            </em>
          </div>
        </div>
      </Fold>
      <Fold
        summary={t("Риски")}
        meta={model.risks.status === "missing" ? t("нет данных") : model.risks.status === "none" ? t("нет") : "1"}
        data-report-section="risks"
      >
        <span className={model.risks.status === "present" ? "ds-aa-ftext" : "ds-aa-meta"}>
          {model.risks.status === "missing"
            ? t("нет данных")
            : model.risks.status === "none"
              ? t("нет замечаний")
              : model.risks.details}
        </span>
      </Fold>
      <ChecksFold checks={model.checks} worktree={worktree} />
    </>
  );
}

function DeveloperView({ model, worktree }: { model: UnifiedReportModel; worktree: string }) {
  const { t } = useI18n();
  const deviationFlag = (
    <span className="ds-aa-rstatus-item" data-status-field="deviation">
      <span className="ds-aa-rstatus-label">{t("Отклонения от плана")}</span>
      <i className={`ds-dot ${model.divergenceJustification ? "ds-dot-warn" : ""}`.trim()} aria-hidden="true" />
      <span className={model.divergenceJustification ? "ds-aa-rstatus-val" : "ds-aa-meta"}>
        {model.divergenceJustification ? "1" : t("нет данных")}
      </span>
    </span>
  );
  return (
    <>
      <SummaryCard
        model={model}
        extraFlags={deviationFlag}
        badges={
          <>
            <span className={verdictBadgeClass(model.verdict)} data-report-verdict={model.verdict || "missing"}>
              {model.verdict ? `${verdictSymbol(model.verdict)}${model.verdict}` : t("нет данных")}
            </span>
            {model.scope ? (
              <>
                <span className="ds-aa-rbadge" data-report-badge="commits">
                  {t("коммитов: {count}", { count: model.scope.commits ?? 0 })}
                </span>
                <span className="ds-aa-rbadge" data-report-badge="files">
                  {t("файлов: {count}", { count: model.scope.files })}
                </span>
              </>
            ) : null}
            <span className="ds-aa-rbadge" data-report-badge="dod">
              DoD: {model.dod ? `${model.dod.done}/${model.dod.total}` : t("нет данных")}
            </span>
          </>
        }
      />
      <DeveloperCommitsFold commits={model.developerCommits} worktree={worktree} />
      <ChecksFold checks={model.checks} worktree={worktree} title={t("Локальные проверки")} />
      <DodCoverageFold items={model.dodCoverage} label={t("Критерии готовности (DoD)")} />
      {model.divergenceJustification ? (
        <Fold summary={t("Отклонения от плана")} meta="1" data-report-section="deviation">
          <p className="ds-aa-ftext">{model.divergenceJustification}</p>
        </Fold>
      ) : null}
      <CarriedClosuresFold items={model.carriedClosures} />
    </>
  );
}

function QaView({ model, worktree }: { model: UnifiedReportModel; worktree: string }) {
  const { t } = useI18n();
  const failed = model.checks ? model.checks.filter((c) => c.result === "fail") : null;
  const passed = model.checks ? model.checks.filter((c) => c.result === "pass") : null;
  const notRun = model.checks ? model.checks.filter((c) => c.result === "not_run") : null;
  const failedDur = sumCheckDurations(failed);
  const passedDur = sumCheckDurations(passed);
  const passedMeta =
    passed === null
      ? t("нет данных")
      : passedDur !== null
        ? `${passed.length} · ${formatDurationSeconds(passedDur)}`
        : String(passed.length);
  const failedMeta =
    failed && failedDur !== null ? `${failed.length} · ${formatDurationSeconds(failedDur)}` : String(failed?.length ?? 0);
  return (
    <>
      <SummaryCard
        model={model}
        badges={
          <>
            <span className={verdictBadgeClass(model.verdict)} data-report-verdict={model.verdict || "missing"}>
              {model.verdict ? `${verdictSymbol(model.verdict)}${model.verdict}` : t("нет данных")}
            </span>
            <span className="ds-aa-rbadge" data-report-badge="checks-total">
              {t("проверок: {value}", { value: model.checks === null ? t("нет данных") : String(model.checks.length) })}
            </span>
            {model.totalDurationSeconds !== null ? (
              <span className="ds-aa-rbadge" data-report-badge="duration">
                {t("время: {value}", { value: formatDurationSeconds(model.totalDurationSeconds) })}
              </span>
            ) : null}
            {failed && failed.length > 0 ? (
              <span className="ds-aa-rbadge ds-aa-tone-err" data-report-badge="checks-failed">
                {t("провалено: {count}", { count: failed.length })}
              </span>
            ) : null}
            {model.dod ? (
              <span className="ds-aa-rbadge" data-report-badge="dod">
                DoD: {model.dod.done}/{model.dod.total}
              </span>
            ) : null}
          </>
        }
      >
        {model.checks && model.checks.length > 0 ? <CheckProgressBar checks={model.checks} /> : null}
        {model.qaDiagnosis ? (
          <div className="ds-aa-rcard-sub" data-qa-diagnosis="true">
            <div className="ds-aa-rcard-head">
              <b>{t("Диагностика сбоя")}</b>
              <span className="ds-aa-rbadges">
                {model.qaDiagnosis.category ? <span className="ds-aa-rbadge">{model.qaDiagnosis.category}</span> : null}
                {model.qaDiagnosis.signals.map((signal) => (
                  <span className="ds-aa-rbadge" key={signal}>
                    {signal}
                  </span>
                ))}
              </span>
            </div>
            {model.qaDiagnosis.basis ? <p className="ds-aa-rcard-text">{model.qaDiagnosis.basis}</p> : null}
          </div>
        ) : null}
      </SummaryCard>
      {failed && failed.length > 0 ? (
        <Fold summary={t("Провалено")} meta={failedMeta} className="ds-aa-fold-err" data-report-section="failed-checks">
          <div className="ds-aa-rlns">
            {failed.map((check, idx) => (
              <CheckLine key={`${check.command}-${idx}`} check={check} worktree={worktree} />
            ))}
          </div>
        </Fold>
      ) : null}
      <Fold
        summary={t("Пройдено")}
        meta={passedMeta}
        data-report-section="checks"
      >
        {passed === null ? (
          <span className="ds-aa-meta" data-empty-kind="no-data">
            {t("нет данных")}
          </span>
        ) : passed.length === 0 ? (
          <span className="ds-aa-meta" data-empty-kind="empty">
            {t("0 проверок")}
          </span>
        ) : (
          <div className="ds-aa-rlns">
            {passed.map((check, idx) => (
              <CheckLine key={`${check.command}-${idx}`} check={check} worktree={worktree} />
            ))}
          </div>
        )}
      </Fold>
      {notRun && notRun.length > 0 ? (
        <Fold summary={t("Не запускалось")} meta={String(notRun.length)} data-report-section="not-run-checks">
          <div className="ds-aa-rlns">
            {notRun.map((check, idx) => (
              <CheckLine key={`${check.command}-${idx}`} check={check} worktree={worktree} />
            ))}
          </div>
        </Fold>
      ) : null}
      <CheckedItemsFold items={model.checkedItems} title={t("Критерии готовности (DoD)")} />
      <FindingsFold findings={model.findings} worktree={worktree} />
    </>
  );
}

function ReviewOrGenericView({ model, worktree }: { model: UnifiedReportModel; worktree: string }) {
  const { t } = useI18n();
  const isReview = model.role === "code-review" || model.standardsSeverity !== null || model.specSeverity !== null;
  return (
    <>
      <SummaryCard
        model={model}
        badges={
          <>
            <span className={verdictBadgeClass(model.verdict)} data-report-verdict={model.verdict || "missing"}>
              {model.verdict ? `${verdictSymbol(model.verdict)}${model.verdict}` : t("нет данных")}
            </span>
            {isReview ? (
              <>
                <span className="ds-aa-rbadge" data-report-badge="standards">
                  standards: {model.standardsSeverity ?? t("нет данных")}
                </span>
                <span className="ds-aa-rbadge" data-report-badge="spec">
                  spec: {model.specSeverity ?? t("нет данных")}
                </span>
              </>
            ) : null}
            {model.dod ? (
              <span className="ds-aa-rbadge" data-report-badge="dod">
                DoD: {model.dod.done}/{model.dod.total}
              </span>
            ) : isReview ? (
              <span className="ds-aa-rbadge" data-report-badge="dod">
                DoD: {t("нет данных")}
              </span>
            ) : null}
            {model.scope ? (
              <span className="ds-aa-rbadge" data-report-badge="scope">
                {model.scope.commits !== null
                  ? t("{commits} коммитов · {files} файлов", { commits: model.scope.commits, files: model.scope.files })
                  : t("{files} файлов", { files: model.scope.files })}
              </span>
            ) : null}
            {model.commitSha && !isReview ? (
              <span className="ds-aa-rbadge ds-aa-mono" title={model.commitSha}>
                {model.commitSha.slice(0, 7)}
              </span>
            ) : null}
          </>
        }
      >
        {model.rootCause ? (
          <div className="ds-aa-rcard-sub" data-diag-root-cause="true">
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
          <div className="ds-aa-rcard-sub" data-diag-red-test="true">
            <div className="ds-aa-rcard-head">
              <b>{t("Красный тест")}</b>
            </div>
            <div className="ds-aa-rcard-text ds-aa-mono">
              {model.redTest.path ? <div title={model.redTest.path}>{relativeToWorktree(model.redTest.path, worktree)}</div> : null}
              {model.redTest.testId ? <div>{model.redTest.testId}</div> : null}
            </div>
          </div>
        ) : null}
      </SummaryCard>
      {model.role === "diagnostician" ? <CommitPlanFold entries={model.commitPlan} worktree={worktree} /> : null}
      {(model.role === "publish" || model.role === "verification") && model.developerCommits !== null ? (
        <DeveloperCommitsFold commits={model.developerCommits} worktree={worktree} defaultOpen={false} />
      ) : null}
      <ChecksFold checks={model.checks} worktree={worktree} />
      <CheckedItemsFold items={model.checkedItems} />
      <FindingsFold findings={model.findings} worktree={worktree} />
    </>
  );
}

export function ReportBlock({
  role,
  purpose,
  report,
  commits = null,
  session = null,
  prState = null,
  prUrl = "",
  worktree = "",
}: {
  role: string;
  purpose?: string | null;
  report: ReportBody | null;
  commits?: BatchCommits | null;
  session?: (Pick<RosterDispatch, "dispatch_id" | "branch"> & Partial<Pick<RosterDispatch, "started_at" | "last_event_at">>) | null;
  prState?: string | null;
  prUrl?: string;
  worktree?: string;
}) {
  const model = parseUnifiedReport(role, purpose, report, { commits, session, prState, prUrl });
  return (
    <div className="ds-aa-report" data-report-role={model.role ?? role} data-report-loaded={report ? "true" : "false"}>
      {model.role === "architect" ? (
        <ArchitectView model={model} worktree={worktree} />
      ) : model.role === "developer" ? (
        <DeveloperView model={model} worktree={worktree} />
      ) : model.role === "qa" ? (
        <QaView model={model} worktree={worktree} />
      ) : (
        <ReviewOrGenericView model={model} worktree={worktree} />
      )}
    </div>
  );
}
