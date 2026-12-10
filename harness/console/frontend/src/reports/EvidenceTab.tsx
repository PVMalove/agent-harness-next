/* «Evidence и хронология» (v4 R8): the kernel's evidence matrix by batch with the completeness of
   the four base artifacts, the QA attempts and runs of the chosen batch's ticket and the report
   results by role; on the right the chronology of the chosen batch (reports.timeline). The client
   never recomputes a cell: a stale one stays stale. */
import { Panel } from "../ds";
import { useI18n } from "../i18n";
import type { ReportsSnapshot } from "../ws/ledger";
import { dispatchLabel } from "./format";
import { BASE_EVIDENCE, CELL_TONE, CELL_WORD, Dot, EVIDENCE_COLUMNS, Pill, reportCounts } from "./ReportViews";
import { TimelineError, TimelineFlow, TimelineList, useTimeline } from "./Timeline";
import { clockTime, shortBatch } from "./view";

function Matrix({ ledger, batchId }: { ledger: ReportsSnapshot; batchId: string }) {
  const { t, plural } = useI18n();
  const rows = ledger.evidence;
  const stale = rows.reduce((sum, row) => sum + EVIDENCE_COLUMNS.filter(([column]) => row[column] === "stale").length, 0);
  const batch = ledger.batches.find((item) => item.batch_id === batchId);
  const ticket = batch?.ticket ?? "";
  const dispatches = new Set(ledger.stages.filter((stage) => stage.batch_id === batchId).map((stage) => stage.dispatch_id));
  const attempts = ledger.qa_attempts.filter((attempt) => dispatches.has(attempt.dispatch_id));
  const runs = ledger.qa_runs.filter((run) => (run.dispatch_id !== null && dispatches.has(run.dispatch_id)) || (ticket !== "" && run.ticket === ticket));
  const roles = [...new Set(ledger.reports.map((report) => report.role))].sort();
  const failedAttempts = new Map<string, number>();
  for (const attempt of ledger.qa_attempts) failedAttempts.set(attempt.dispatch_id, (failedAttempts.get(attempt.dispatch_id) ?? 0) + 1);
  return (
    <Panel
      title={t("Матрица Evidence по batch")}
      meta={`${t("обязательные артефакты")} · stale: ${stale}`}
      id="reports-evidence-panel"
      className="ds-rp-island"
    >
      <div className="ds-rp-scroll ds-rp-evidence" id="reports-evidence" data-scroll="list" role="region" tabIndex={0} aria-label="Evidence">
        {rows.length === 0 ? (
          <p className="ds-rp-empty">{t("Batch в ledger нет")}</p>
        ) : (
          <table className="ds-rp-table">
            <caption className="ds-sr">{t("Coverage по batch")}</caption>
            <thead>
              <tr>
                <th scope="col">Batch</th>
                {EVIDENCE_COLUMNS.map(([field, column]) => (
                  <th scope="col" key={field}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.batch_id} className="ds-evidence-row" data-batch={row.batch_id}>
                  <th scope="row">
                    {row.ticket || "—"} <span className="ds-rp-faint">{shortBatch(row.batch_id)}</span>
                  </th>
                  {EVIDENCE_COLUMNS.map(([field]) => (
                    <td key={field} className="ds-evidence-cell" data-cell={row[field]}>
                      <span className="ds-rp-cell">
                        <Dot tone={CELL_TONE[row[field]]} />
                        {t(CELL_WORD[row[field]])}
                      </span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <section className="ds-rp-section" aria-labelledby="reports-complete-title">
          <div className="ds-rp-section-head">
            <h3 className="ds-rp-label" id="reports-complete-title">
              {t("Полнота (есть / 4 базовых артефакта)")}
            </h3>
            <span className="ds-rp-faint">{t("stale не считается актуальным")}</span>
          </div>
          {rows.map((row) => {
            const present = BASE_EVIDENCE.filter((field) => row[field] === "present").length;
            return (
              <div className="ds-rp-bar-row" key={row.batch_id} data-batch={row.batch_id}>
                <b className="ds-rp-mono">{row.ticket || shortBatch(row.batch_id)}</b>
                <span className="ds-rp-bar" role="img" aria-label={`${present} / ${BASE_EVIDENCE.length}`}>
                  <span data-full={present === BASE_EVIDENCE.length} style={{ width: `${(present / BASE_EVIDENCE.length) * 100}%` }} />
                </span>
                <span className="ds-rp-mono">
                  {present} / {BASE_EVIDENCE.length}
                </span>
              </div>
            );
          })}
        </section>

        <section className="ds-rp-section" id="reports-qa-runs" aria-labelledby="reports-qa-runs-title">
          <div className="ds-rp-section-head">
            <h3 className="ds-rp-label" id="reports-qa-runs-title">
              {t("Прогоны и попытки QA (qa_attempts · qa_runs)")}
            </h3>
            <span className="ds-rp-mono ds-rp-faint">
              {`${ticket || shortBatch(batchId)} · ${plural(attempts.length + runs.length, ["запись", "записи", "записей"], ["record", "records"])}`}
            </span>
          </div>
          {attempts.length + runs.length === 0 ? (
            <p className="ds-rp-faint">{t("QA-попыток нет")}</p>
          ) : (
            <>
              {attempts.map((attempt) => (
                <div className="ds-rp-run" key={`${attempt.dispatch_id}-${attempt.failed_at}`}>
                  <span>
                    <b title={attempt.dispatch_id}>{dispatchLabel(attempt.dispatch_id)}</b>
                    <span className="ds-rp-muted">{` · ${attempt.stage}: ${attempt.message}`}</span>
                  </span>
                  <Pill tone="err">{`${clockTime(attempt.failed_at)} · ${t("сбой")}`}</Pill>
                </div>
              ))}
              {runs.map((run) => {
                const failed = !(run.outcome === "pass" || run.outcome === "passed");
                return (
                  <div className="ds-rp-run" key={`${run.artifact}-${run.logged_at}`}>
                    <span>
                      <b>{run.artifact}</b>
                      <span className="ds-rp-muted">
                        {` · ${run.commands.map(([command, code]) => `${command.split(" ")[0]} ${code}`).join(" · ")} (${t("{count} стр.", { count: run.total_lines })})`}
                      </span>
                    </span>
                    <Pill tone={failed ? "err" : "ok"}>{`${clockTime(run.logged_at)} · ${run.outcome}`}</Pill>
                  </div>
                );
              })}
            </>
          )}
        </section>

        <section className="ds-rp-section ds-rp-bottom" id="reports-results-by-role" aria-labelledby="reports-roles-title">
          <div className="ds-rp-section-head">
            <h3 className="ds-rp-label" id="reports-roles-title">
              {t("Итоги отчётов по ролям ({count})", { count: plural(ledger.reports.length, ["отчёт", "отчёта", "отчётов"], ["report", "reports"]) })}
            </h3>
            <span className="ds-rp-mono ds-rp-faint">
              {`QA attempts: ${[...failedAttempts.entries()].map(([dispatch, count]) => `${dispatchLabel(dispatch)} · ${t("{count} сбой", { count })}`).join(", ") || "0"}`}
            </span>
          </div>
          {roles.length === 0 ? (
            <p className="ds-rp-faint">{t("Отчётов нет")}</p>
          ) : (
            roles.map((role) => {
              const counts = reportCounts(ledger.reports.filter((report) => report.role === role));
              return (
                <div className="ds-rp-role-row" key={role} data-role={role}>
                  <b className="ds-rp-mono">{role}</b>
                  <span className="ds-rp-role-counts">
                    <span>
                      <Dot tone="ok" />
                      {t("Пройдено")} <b>{counts.passed}</b>
                    </span>
                    <span>
                      <Dot tone="warn" />
                      {t("Внимание")} <b>{counts.attention}</b>
                    </span>
                    <span>
                      <Dot tone="err" />
                      {t("Блок")} <b>{counts.blocked}</b>
                    </span>
                  </span>
                  <b className="ds-rp-mono">{counts.all}</b>
                </div>
              );
            })
          )}
        </section>
      </div>
    </Panel>
  );
}

function Chronology({ ledger, batchId, onBatch }: { ledger: ReportsSnapshot; batchId: string; onBatch: (batchId: string) => void }) {
  const { t } = useI18n();
  const screen = useTimeline(batchId);
  const timeline = screen.data;
  return (
    <Panel
      title={t("Хронология batch")}
      id="reports-timeline-panel"
      className="ds-rp-island"
      actions={
        <select id="timeline-batch" className="ds-rp-select" aria-label={t("Batch хронологии")} value={batchId} onChange={(event) => onBatch(event.target.value)}>
          {ledger.batches.map((batch) => (
            <option key={batch.batch_id} value={batch.batch_id}>
              {`${batch.ticket || "—"} · ${shortBatch(batch.batch_id)}`}
            </option>
          ))}
        </select>
      }
    >
      {screen.error && <TimelineError code={screen.error.code} message={screen.error.message} />}
      {timeline ? (
        <>
          <TimelineFlow timeline={timeline} />
          <div className="ds-rp-scroll" data-scroll="list" role="region" tabIndex={0} aria-label={t("Хронология batch")}>
            <TimelineList timeline={timeline} ledger={ledger} id="report-timeline" />
          </div>
        </>
      ) : (
        !screen.error && <p className="ds-rp-empty">{t("Загрузка…")}</p>
      )}
    </Panel>
  );
}

export function EvidenceTab({ ledger, batchId, onBatch }: { ledger: ReportsSnapshot; batchId: string | null; onBatch: (batchId: string) => void }) {
  const { t } = useI18n();
  return (
    <div className="ds-rp-split ds-rp-split-evidence">
      <Matrix ledger={ledger} batchId={batchId ?? ""} />
      {batchId ? (
        <Chronology ledger={ledger} batchId={batchId} onBatch={onBatch} />
      ) : (
        <Panel title={t("Хронология batch")} id="reports-timeline-panel" className="ds-rp-island">
          <p className="ds-rp-empty">{t("Batch в ledger нет")}</p>
        </Panel>
      )}
    </div>
  );
}
