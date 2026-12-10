/* «Отчёты и публикация», design v4 R8 (docs/rfc/web-console-v4.md §3): one screen over
   reports.snapshot that joins the former Reports and Publication pages. The page header (the
   snapshot time, refresh and the JSON export), the strip of four KPI cards and three pill tabs:
   «Отчёты ролей» (the stage list and the selected report with its QA lane), «Публикация и Release
   Gate» (the candidates, preflight and the human decision) and «Evidence и хронология» (the
   evidence matrix and a batch chronology). A report, its candidate and its chronology link to one
   another; the candidate drawer opens over the screen. `#/publish` opens the publication tab. The
   figures are the server's; report text is untrusted and stays text. */
import { useMemo, useState } from "react";
import { downloadJson } from "../diagnostics/exportReport";
import { LedgerAbsent, PageHeader, PipeTabs, ScreenState } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { CandidateDrawer } from "../reports/CandidateDrawer";
import { EvidenceTab } from "../reports/EvidenceTab";
import { reportsById } from "../reports/format";
import { defaultBatch } from "../reports/preflight";
import { PublishTab } from "../reports/PublishTab";
import { ReportDetail } from "../reports/ReportDetail";
import { Dot } from "../reports/ReportViews";
import { NO_ROLE_FILTERS, StageList, filterStages } from "../reports/StageList";
import type { RoleFilters } from "../reports/StageList";
import { kpiCards } from "../reports/view";
import { useScreen } from "../screens/useScreen";
import { snapshotClock } from "../update/format";
import { TabPanel } from "../views/Tabs";
import type { ReportHead, ReportsSnapshot } from "../ws/ledger";
import { parseReports } from "../ws/ledger";

export type ReportsTab = "roles" | "publish" | "evidence";

function KpiStrip({ ledger }: { ledger: ReportsSnapshot }) {
  const { t, language } = useI18n();
  return (
    <section className="ds-rp-kpis" id="reports-kpi" aria-label={t("Сводка отчётов")}>
      {kpiCards(ledger, t, language).map((card) => (
        <div className="ds-rp-kpi" key={card.id} id={card.id}>
          <div className="ds-rp-kpi-top">
            <span>{card.label}</span>
            {card.tone ? <Dot tone={card.tone} /> : <span className="ds-rp-mono ds-rp-faint">{card.corner}</span>}
          </div>
          <div className="ds-rp-kpi-row">
            <b className="ds-rp-kpi-value">
              {card.value}
              {card.extra && <span className="ds-rp-kpi-extra">{card.extra}</span>}
            </b>
            <span className="ds-rp-kpi-sub" title={card.sub}>
              {card.sub}
            </span>
          </div>
        </div>
      ))}
    </section>
  );
}

export function Reports({ initialTab = "roles" }: { initialTab?: ReportsTab }) {
  const { t, language, section } = useI18n();
  const screen = useScreen({ type: "reports.snapshot" }, parseReports);
  const ledger = screen.data;
  const [tab, setTab] = useState<ReportsTab>(initialTab);
  const [filters, setFilters] = useState<RoleFilters>(NO_ROLE_FILTERS);
  const [more, setMore] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [candidate, setCandidate] = useState<string | null>(null);
  const [timelineBatch, setTimelineBatch] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);

  const reports = useMemo(() => (ledger ? reportsById(ledger) : new Map<string, ReportHead>()), [ledger]);
  const shown = useMemo(() => (ledger ? filterStages(ledger.stages, reports, filters) : []), [ledger, reports, filters]);
  const current = shown.find((stage) => stage.dispatch_id === selected) ?? shown[0] ?? null;
  const chosen = ledger ? (candidate ?? defaultBatch(ledger.publish) ?? ledger.batches[0]?.batch_id ?? null) : null;
  const entry = ledger && chosen ? (ledger.publish.find((item) => item.batch_id === chosen) ?? null) : null;
  const chronology = ledger ? (timelineBatch ?? current?.batch_id ?? ledger.batches[0]?.batch_id ?? null) : null;

  const toPublish = (batchId: string) => {
    setCandidate(batchId);
    setTab("publish");
  };
  const toReports = (batchId: string) => {
    setFilters({ ...NO_ROLE_FILTERS, batch: batchId });
    setMore(true);
    setTab("roles");
  };
  const toTimeline = (batchId: string) => {
    setTimelineBatch(batchId);
    setTab("evidence");
  };

  const blocked = ledger ? ledger.publish.filter((item) => item.verdict === "blocked").length : 0;
  const ready = ledger ? ledger.publish.filter((item) => item.verdict === "ready").length : 0;
  const complete = ledger?.reports_kpi.evidence_complete ?? 0;
  const total = ledger?.reports_kpi.reports ?? 0;
  const tabs = [
    { id: "roles", label: t("Отчёты ролей"), count: ledger ? ledger.stages.length : "—" },
    {
      id: "publish",
      label: t("Публикация и Release Gate"),
      badge: ledger ? (
        <>
          <Dot tone={blocked ? "err" : ready ? "ok" : "idle"} />
          {blocked ? t("{count} блок", { count: blocked }) : t("{count} готово", { count: ready })}
        </>
      ) : (
        "—"
      ),
    },
    {
      id: "evidence",
      label: t("Evidence и хронология"),
      badge: ledger ? (
        <>
          <Dot tone={total && complete === total ? "ok" : total ? "warn" : "idle"} />
          {`${complete}/${total}`}
        </>
      ) : (
        "—"
      ),
    },
  ];

  return (
    <div className="ds-page ds-fit ds-rp-page" data-section="Reports">
      <PageHeader
        title={t("Отчёты и публикация")}
        subtitle={t("Результаты ролей, QA evidence, Release Gate и передача PR человеку — единый срез reports.snapshot.")}
        actions={
          <>
            {ledger && (
              <span className="ds-head-note ds-rp-mono" title={`${screen.cached ? t("Кэш") : t("Новый снимок")} · ${screen.ageSeconds ?? 0} s`}>
                {t("Снимок")} <span id="reports-updated">{snapshotClock(screen.ageSeconds, language)}</span>
              </span>
            )}
            <button id="reports-refresh" className="ds-btn" type="button" onClick={() => screen.refresh(true)}>
              <Icon name="refresh" className="ds-ic-sm" /> {t("Обновить")}
            </button>
            <button id="reports-export" className="ds-btn" type="button" disabled={!ledger} onClick={() => downloadJson("reports.json", { stages: shown, reports: ledger ? ledger.reports : [] })}>
              <Icon name="download" className="ds-ic-sm" /> {t("Экспорт JSON")}
            </button>
          </>
        }
      />

      <ScreenState screen={screen} noun="Снимок отчётов не получен" />
      <LedgerAbsent reason={ledger?.unavailable} />

      {ledger && <KpiStrip ledger={ledger} />}

      <div className="ds-tabs-bar">
        <PipeTabs id="reports" label={section("Reports")} tabs={tabs} value={tab} onChange={(id) => setTab(id as ReportsTab)} />
      </div>

      <TabPanel id="reports" tab="roles" value={tab} className="ds-tabpanel">
        {ledger && (
          <div className="ds-rp-split ds-rp-split-roles">
            <StageList
              ledger={ledger}
              reports={reports}
              shown={shown}
              filters={filters}
              onFilters={setFilters}
              more={more}
              onMore={setMore}
              selected={current?.dispatch_id ?? null}
              onSelect={setSelected}
            />
            <ReportDetail
              key={current?.dispatch_id ?? ""}
              ledger={ledger}
              stage={current}
              report={current && current.report !== null ? reports.get(current.report) : undefined}
              onPublish={toPublish}
              onTimeline={toTimeline}
            />
          </div>
        )}
      </TabPanel>
      <TabPanel id="reports" tab="publish" value={tab} className="ds-tabpanel">
        {ledger && (
          <PublishTab ledger={ledger} selected={chosen} onSelect={setCandidate} onOpenDrawer={() => setDrawer(true)} onReports={toReports} onTimeline={toTimeline} />
        )}
      </TabPanel>
      <TabPanel id="reports" tab="evidence" value={tab} className="ds-tabpanel">
        {ledger && <EvidenceTab ledger={ledger} batchId={chronology} onBatch={setTimelineBatch} />}
      </TabPanel>
      {ledger && entry && drawer && <CandidateDrawer entry={entry} ledger={ledger} onClose={() => setDrawer(false)} />}
    </div>
  );
}
