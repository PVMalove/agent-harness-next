/* The candidate drawer of «Отчёты и публикация»: one publish entry of reports.snapshot in the v4
   Drawer with three pill tabs. Evidence: the batch's row of the evidence matrix, its review and QA
   report refs and the batch chronology (reports.timeline). Качество: the report heads of the batch
   with their state and the QA attempts of its dispatches. Готовность: the verdict, candidate →
   target, the preflight rows, the refusals and the PR receipt. Every value comes from reports.*;
   an unknown one stays «нет данных». */
import { useState } from "react";
import { Drawer } from "../ds";
import { useI18n } from "../i18n";
import { TabList, TabPanel } from "../views/Tabs";
import type { PublishEntry, ReportsSnapshot } from "../ws/ledger";
import { shortDispatch } from "../dispatchId";
import { preflightRows, short } from "./preflight";
import { CELL_TONE, CELL_WORD, DOT_OF, Dot, EVIDENCE_COLUMNS, Pill, VERDICT_TONE, reportState } from "./ReportViews";
import { TimelineError, TimelineList, useTimeline } from "./Timeline";
import { ROW_TONE, clockTime, roleLabel } from "./view";

type Tab = "evidence" | "quality" | "readiness";
const STATE_WORD = { passed: "Пройдено", attention: "Внимание", blocked: "Заблокировано" } as const;

function Chronology({ ledger, batchId }: { ledger: ReportsSnapshot; batchId: string }) {
  const { t } = useI18n();
  const screen = useTimeline(batchId);
  return (
    <section className="ds-rp-block" aria-labelledby="candidate-timeline-title">
      <h3 className="ds-rp-label" id="candidate-timeline-title">
        {t("Хронология ({count})", { count: screen.data ? screen.data.events.length : "…" })}
      </h3>
      {screen.error && <TimelineError code={screen.error.code} message={screen.error.message} />}
      {screen.data && <TimelineList timeline={screen.data} ledger={ledger} id="candidate-timeline" />}
    </section>
  );
}

export function CandidateDrawer({ entry, ledger, onClose }: { entry: PublishEntry; ledger: ReportsSnapshot; onClose: () => void }) {
  const { t, state } = useI18n();
  const [tab, setTab] = useState<Tab>("evidence");
  const noData = t("нет данных");
  const evidence = ledger.evidence.find((row) => row.batch_id === entry.batch_id) ?? null;
  const heads = ledger.reports.filter((report) => report.batch_id === entry.batch_id);
  const dispatches = new Set(ledger.stages.filter((stage) => stage.batch_id === entry.batch_id).map((stage) => stage.dispatch_id));
  const attempts = ledger.qa_attempts.filter((attempt) => dispatches.has(attempt.dispatch_id));
  const tabs: [Tab, string][] = [
    ["evidence", "Evidence"],
    ["quality", t("Качество")],
    ["readiness", t("Готовность")],
  ];
  return (
    <Drawer
      id="candidate-drawer"
      title={
        <>
          {`${t("Кандидат")} · ${entry.ticket || entry.batch_id}`} <span className="ds-rp-sha">{short(entry.candidate)}</span>
        </>
      }
      closeLabel={t("Закрыть")}
      onClose={onClose}
    >
      <div className="ds-rp-drawer">
        <TabList
          id="candidate"
          label={t("Кандидат")}
          className="ds-pipe ds-rp-drawer-tabs"
          tabClass={(on) => (on ? "ds-pipe-tab ds-on" : "ds-pipe-tab")}
          tabs={tabs}
          value={tab}
          onChange={(id) => setTab(id as Tab)}
        />
        <TabPanel id="candidate" tab="evidence" value={tab} className="ds-rp-drawer-tab">
          <dl className="ds-rp-kv" id="candidate-evidence">
            {EVIDENCE_COLUMNS.map(([column, label]) => (
              <div key={column}>
                <dt>{label}</dt>
                <dd>
                  {evidence ? (
                    <span className="ds-rp-cell">
                      <Dot tone={CELL_TONE[evidence[column]]} />
                      {t(CELL_WORD[evidence[column]])}
                    </span>
                  ) : (
                    noData
                  )}
                </dd>
              </div>
            ))}
            <div>
              <dt>Review</dt>
              <dd>{entry.review ? `${shortDispatch(entry.review.dispatch_id)} · ${state(entry.review.outcome)}` : noData}</dd>
            </div>
            <div>
              <dt>QA</dt>
              <dd>{entry.qa ? `${shortDispatch(entry.qa.dispatch_id)} · ${state(entry.qa.outcome)}` : noData}</dd>
            </div>
          </dl>
          <Chronology ledger={ledger} batchId={entry.batch_id} />
        </TabPanel>
        <TabPanel id="candidate" tab="quality" value={tab} className="ds-rp-drawer-tab">
          <h3 className="ds-rp-label">{t("Отчёты batch ({count})", { count: heads.length })}</h3>
          {heads.length === 0 ? (
            <p className="ds-rp-faint">{t("Отчётов по этому batch ещё нет.")}</p>
          ) : (
            <div className="ds-rp-checks" id="candidate-reports">
              {heads.map((report) => {
                const status = reportState(report);
                return (
                  <div className="ds-rp-check" key={report.dispatch_id} data-dispatch={report.dispatch_id}>
                    <Dot tone={ROW_TONE[status]} />
                    <span className="ds-rp-check-main">
                      <b>{`${roleLabel(report.role)} · ${shortDispatch(report.dispatch_id)}`}</b>
                      <small>{`${state(report.outcome)} · ${report.reported_at ? clockTime(report.reported_at) : noData}`}</small>
                    </span>
                    <Pill tone={ROW_TONE[status]}>{t(STATE_WORD[status])}</Pill>
                  </div>
                );
              })}
            </div>
          )}
          <h3 className="ds-rp-label">{t("Попытки QA")}</h3>
          {attempts.length === 0 ? (
            <p className="ds-rp-faint">{t("QA-попыток нет")}</p>
          ) : (
            <div className="ds-rp-checks" id="candidate-qa-attempts">
              {attempts.map((attempt) => (
                <div className="ds-rp-check" key={`${attempt.dispatch_id}-${attempt.failed_at}`}>
                  <Dot tone="err" />
                  <span className="ds-rp-check-main">
                    <b title={attempt.dispatch_id}>{`${shortDispatch(attempt.dispatch_id)} · ${attempt.stage}`}</b>
                    <small>{attempt.message || noData}</small>
                  </span>
                  <Pill tone="err">{t("Сбой")}</Pill>
                </div>
              ))}
            </div>
          )}
        </TabPanel>
        <TabPanel id="candidate" tab="readiness" value={tab} className="ds-rp-drawer-tab">
          <dl className="ds-rp-kv" id="candidate-readiness">
            <div>
              <dt>{t("Вердикт")}</dt>
              <dd>
                <Pill tone={DOT_OF[VERDICT_TONE[entry.verdict]]!} verdict={entry.verdict}>
                  {state(entry.verdict)}
                </Pill>
              </dd>
            </div>
            <div>
              <dt>{t("Кандидат → цель")}</dt>
              <dd>{`${entry.candidate ? short(entry.candidate) : noData} → ${entry.integration_ref ?? (entry.target ? short(entry.target) : noData)}`}</dd>
            </div>
            <div>
              <dt>{t("Отказы")}</dt>
              <dd>{entry.refusals.length ? entry.refusals.join(" · ") : t("нет")}</dd>
            </div>
            <div>
              <dt>PR</dt>
              <dd title={entry.pr_url || undefined}>{entry.pr_url ? `${state(entry.pr_state)} · ${entry.pr_url}` : state(entry.pr_state) || noData}</dd>
            </div>
          </dl>
          <div className="ds-rp-checks" id="candidate-preflight">
            {preflightRows(entry, state).map((row) => (
              <div className="ds-rp-pf" key={row.label} data-check={row.label}>
                <b>{row.label}</b>
                <small>{row.detail}</small>
                <Pill tone={DOT_OF[row.tone]!}>{state(row.status)}</Pill>
              </div>
            ))}
          </div>
        </TabPanel>
      </div>
    </Drawer>
  );
}
