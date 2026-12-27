/* Orchestration, design v4 R7 (docs/rfc/web-console-v4.md §3): the page head with the snapshot age
   and «Обновить», the compact KPI strip and five pill tabs over orchestration.snapshot.
   «Конвейер»: the role strip, the queue (all tickets, batches, dispatches) and the batch cards;
   «Поток и качество»: the live pipeline scheme that takes the free height and three compact
   telemetry islands; «Runtime»: runtime figures, the ledger lock and the batch history;
   «Контейнеры и маршрут»: the ledger's dispatch containers and the container route of the
   selected batch (container_route.view); «Решения и recovery»: the human decisions and the recovery
   of a batch (recovery.view). The batch chosen on one tab is the batch the others open. Every
   figure is the server's; the TUI's command menu is not reproduced. */
import { useState } from "react";
import { useSearchParams } from "react-router";
import { LedgerAbsent, PageHeader, PipeTabs, RefreshButton, ScreenState } from "../ds";
import { useDecisions } from "../decisions/useDecisions";
import { useI18n } from "../i18n";
import { ContainersTab } from "../orchestration/ContainersTab";
import { FlowTab } from "../orchestration/FlowTab";
import { GatesTab } from "../orchestration/GatesTab";
import { LogsTab } from "../orchestration/LogsTab";
import { firstBatch, numberOf, orchCounts } from "../orchestration/model";
import { BatchIsland, QueueIsland, RoleStrip } from "../orchestration/PipelineTab";
import { RuntimeTab } from "../orchestration/RuntimeTab";
import { Dot, KpiStrip, Pulse } from "../orchestration/ui";
import { useScreen } from "../screens/useScreen";
import { TabPanel } from "../views/Tabs";
import { parseOrchestration } from "../ws/ledger";

type Tab = "map" | "flow" | "runtime" | "containers" | "gates" | "logs";

const VALID_TABS = new Set<Tab>(["map", "flow", "runtime", "containers", "gates", "logs"]);

export function Orchestration() {
  const { t, section, duration } = useI18n();
  const [params] = useSearchParams();
  const paramTab = params.get("tab") as Tab | null;
  const paramBatch = params.get("batch");
  const initialCorrelationId = params.get("correlation_id") ?? undefined;
  const initialDispatchId = params.get("dispatch_id") ?? undefined;
  const initialSagaId = params.get("saga_id") ?? undefined;
  const initialTicket = params.get("ticket") ?? undefined;
  const screen = useScreen({ type: "orchestration.snapshot" }, parseOrchestration);
  const decisions = useDecisions();
  const [tab, setTab] = useState<Tab>(() => (paramTab && VALID_TABS.has(paramTab) ? paramTab : "map"));
  const [chosen, setChosen] = useState<string | null>(() => (paramBatch !== null ? paramBatch : null));
  const data = screen.data;
  const batch = chosen === null ? firstBatch(data) : chosen;
  const counts = data ? orchCounts(data) : null;
  const kpi = data?.kpi;
  const snapshot = decisions.snapshot;
  // The pending human decisions: the decision list the server reads; the snapshot's gate figure
  // stands in until that list arrives or when it could not be read.
  const pending = snapshot && !snapshot.unavailable && !snapshot.error_code ? snapshot.total : data ? (numberOf(data.analytics.gates.awaiting) ?? undefined) : undefined;
  const open = (next: Tab, batchId?: string) => {
    if (batchId !== undefined) setChosen(batchId);
    setTab(next);
  };
  const activeBatches = data ? data.ledger.batches.filter((item) => item.state === "active").length : 0;
  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: "map", label: t("Конвейер") },
    { id: "flow", label: t("Поток и качество") },
    { id: "runtime", label: "Runtime" },
    { id: "containers", label: t("Контейнеры и маршрут"), count: data?.containers ? data.containers.containers.length : undefined },
    { id: "gates", label: t("Решения и recovery"), count: pending },
    { id: "logs", label: t("Логи") },
  ];

  return (
    <div className="ds-page ds-fit ds-orch" data-section="Orchestration">
      <PageHeader
        title={section("Orchestration")}
        subtitle={t("Состояние конвейера, живой поток и качество, runtime, контейнерный маршрут, решения и recovery.")}
        actions={
          <>
            {data && (
              <span className="ds-head-note ds-orch-mono" id="orch-cache" title={screen.cached ? t("Кэш") : t("Новый снимок")}>
                {t("Снимок {age} назад", { age: duration(screen.ageSeconds ?? 0) })}
              </span>
            )}
            <RefreshButton id="orch-refresh" className="ds-btn" loading={screen.loading} onClick={() => screen.refresh(true)}>
              {" "}{t("Обновить")}
            </RefreshButton>
          </>
        }
      />

      <ScreenState screen={screen} noun="Снимок оркестрации не получен" />
      <LedgerAbsent reason={data?.ledger.unavailable} />

      <KpiStrip
        id="orch-summary"
        label={t("Сводка оркестрации")}
        cards={[
          {
            label: t("Batch в конвейере"),
            mark: kpi ? <span className="ds-orch-mono ds-orch-faint">{t("переработки {count}/{total}", { count: kpi.rework_batches ?? "—", total: kpi.batches ?? "—" })}</span> : undefined,
            value: counts?.batches ?? "—",
            sub: data ? t("{active} активн. · {closed} закрыт", { active: activeBatches, closed: data.ledger.batches.length - activeBatches }) : undefined,
          },
          {
            label: t("Dispatch назначено"),
            mark: kpi ? <span className="ds-orch-mono ds-orch-faint">{t("устарело {stale} + {unknown}", { stale: kpi.stale ?? "—", unknown: kpi.unknown ?? "—" })}</span> : undefined,
            value: counts?.dispatches ?? "—",
            sub: kpi ? t("QA 1-й раз {count} / {total}", { count: kpi.qa_first_pass ?? "—", total: kpi.qa_tickets ?? "—" }) : undefined,
          },
          {
            label: t("Активные"),
            mark: counts?.active ? <Pulse /> : <Dot tone="idle" />,
            value: counts?.active ?? "—",
            sub: kpi ? t("старейший {age}", { age: duration(kpi.oldest_wip_seconds ?? null) }) : undefined,
          },
          {
            label: t("Решения и recovery"),
            mark: <Dot tone={pending ? "warn" : "ok"} />,
            value: pending ?? "—",
            sub: counts ? t("{count} dispatch требуют внимания", { count: counts.attention }) : undefined,
          },
        ]}
      />

      <div className="ds-tabs-bar">
        <PipeTabs id="orch" label={section("Orchestration")} tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
      </div>

      <TabPanel id="orch" tab="map" value={tab} className="ds-tabpanel ds-orch-body">
        {data && (
          <>
            <RoleStrip data={data} />
            <div className="ds-orch-main">
              <QueueIsland data={data} selected={batch} onSelect={setChosen} />
              <BatchIsland data={data} selected={batch} onSelect={setChosen} onOpen={open} />
            </div>
          </>
        )}
      </TabPanel>
      <TabPanel id="orch" tab="flow" value={tab} className="ds-tabpanel ds-orch-body">
        {data && <FlowTab data={data} />}
      </TabPanel>
      <TabPanel id="orch" tab="runtime" value={tab} className="ds-tabpanel ds-orch-body">
        {data && <RuntimeTab data={data} onOpen={(next) => open(next)} />}
      </TabPanel>
      <TabPanel id="orch" tab="containers" value={tab} className="ds-tabpanel ds-orch-body">
        {data && <ContainersTab containers={data.containers} batch={batch} onBatch={setChosen} />}
      </TabPanel>
      <TabPanel id="orch" tab="gates" value={tab} className="ds-tabpanel ds-orch-body">
        {data && <GatesTab data={data} batch={batch} onBatch={setChosen} />}
      </TabPanel>
      <TabPanel id="orch" tab="logs" value={tab} className="ds-tabpanel ds-orch-body">
        {data && tab === "logs" && (
          <LogsTab
            data={data}
            batch={batch}
            onBatch={setChosen}
            initialFilter={{
              correlationId: initialCorrelationId,
              dispatchId: initialDispatchId,
              sagaId: initialSagaId,
              ticket: initialTicket,
            }}
          />
        )}
      </TabPanel>
    </div>
  );
}
