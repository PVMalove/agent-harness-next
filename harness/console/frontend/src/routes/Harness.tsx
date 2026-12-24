/* Harness, design v4 R10 (docs/rfc/web-console-v4.md §3): four summary cards and three pill tabs.
   «Обзор и контур»: installation, attention signals, ledger usage and the execution loop.
   «Инфраструктура»: the runtime store and audit count, adapters, the container engine.
   «Обслуживание и команды»: the soft/hard cleanup plans, worktrees and the command catalog.
   The facts are those of harness.overview and harness.maintenance; the catalog is the job section
   `harness`. Every run goes through the CommandPanel, whose dialog shows the server's
   confirmation; a cleanup is bound to the digest of the plan the page shows. */
import { useCallback, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { Loading, PageHeader, PipeTabs, RefreshButton } from "../ds";
import { InfraTab } from "../harness/InfraTab";
import { Kpis } from "../harness/Kpis";
import { APPLY, MaintenanceTab } from "../harness/MaintenanceTab";
import type { Mode } from "../harness/MaintenanceTab";
import { OverviewTab } from "../harness/OverviewTab";
import { formatSize } from "../harness/format";
import { signals } from "../harness/model";
import type { Category, Go } from "../harness/model";
import { useCatalog } from "../harness/useCatalog";
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { snapshotClock } from "../update/format";
import { TabPanel } from "../views/Tabs";
import type { CommandDescriptor } from "../ws/jobs";
import { parseHarnessOverview, parseMaintenance } from "../ws/screens";

/** The plan each plan-bound cleanup command deletes: the wire contract of `plan_digest`. */
export const PLAN_OF_COMMAND = { "cleanup-apply": "soft", "cleanup-hard-apply": "hard" } as const;

type Tab = "overview" | "infra" | "maint";

export function Harness() {
  const { t, section, state: word, plural, language } = useI18n();
  const [tab, setTab] = useState<Tab>("overview");
  const [request, setRequest] = useState<RunRequest | null>(null);
  const [mode, setMode] = useState<Mode>("soft");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Category | "all">("all");
  const overview = useScreen({ type: "harness.overview" }, parseHarnessOverview);
  const maintenance = useScreen({ type: "harness.maintenance" }, parseMaintenance);
  const commands = useCatalog("harness");
  const data = overview.data;
  const view = maintenance.data?.maintenance ?? null;

  const digests: Record<string, string> = {};
  if (view) {
    for (const [command, plan] of Object.entries(PLAN_OF_COMMAND)) digests[command] = view[plan].digest;
  }

  const refreshAll = useCallback(() => {
    overview.refresh(true);
    maintenance.refresh(true);
  }, [overview, maintenance]);
  const ask = (command_id: string, values: Record<string, string> = {}) => {
    setTab("maint");
    setRequest({ command_id, values, nonce: Date.now() });
  };
  const go = (target: Go) => {
    if (target.kind === "tab") setTab(target.tab);
    else if (target.kind === "command") {
      setFilter("all");
      setQuery(target.id);
      setTab("maint");
    }
  };
  /** Why a catalog row cannot run: the command is unavailable, its plan is not read yet, or it
      takes an input the page asks elsewhere (a worktree is removed from its own row). */
  const blocked = (command: CommandDescriptor): string | null => {
    if (!command.available) return t("Команда недоступна для выбранного проекта");
    if (command.plan_required && !digests[command.command_id]) return t("План очистки ещё не прочитан");
    if (command.inputs.length > 0) return command.command_id === "worktree-remove" ? t("Удаление запускается из строки worktree") : t("Команда требует ввода: {inputs}", { inputs: command.inputs.join(", ") });
    return null;
  };

  const count = data ? signals(data, t, word).length : null;
  const runtime = data?.runtime ?? null;
  const engine = data?.containers?.engine ?? null;
  const infraTone = runtime ? (runtime.state === "online" ? "ok" : "warn") : "idle";
  const tabs = [
    {
      id: "overview",
      label: t("Обзор и контур"),
      badge: count === null ? undefined : <><i className={`ds-dot ds-dot-${count ? "warn" : "ok"}`} />{plural(count, ["сигнал", "сигнала", "сигналов"], ["signal", "signals"])}</>,
    },
    {
      id: "infra",
      label: t("Инфраструктура"),
      badge: data ? <><i className={`ds-dot ds-dot-${infraTone}`} />{["Runtime", engine].filter(Boolean).join(" · ")}</> : undefined,
    },
    { id: "maint", label: t("Обслуживание и команды"), badge: view ? formatSize(view.soft.total.bytes) : undefined },
  ];
  return (
    <div className="ds-page ds-fit ds-hx-page" data-section="Harness">
      <PageHeader
        title={section("Harness")}
        subtitle={t("Установка, runtime store, адаптеры, контейнеры и обслуживание · команды выполняются как job после подтверждения.")}
        actions={
          <>
            {data && (
              <span className="ds-head-note ds-hx-mono" id="harness-updated" title={`${overview.cached ? t("Кэш") : t("Новый снимок")} · ${overview.ageSeconds ?? 0} s`}>
                {t("Снимок")} {snapshotClock(overview.ageSeconds, language)}
              </span>
            )}
            <RefreshButton id="harness-refresh" className="ds-btn" loading={overview.loading || maintenance.loading} onClick={refreshAll}>
              {" "}{t("Проверить")}
            </RefreshButton>
          </>
        }
      />

      {overview.error && !data && (
        <p className="ds-alert ds-alert-err" role="alert" data-code={overview.error.code}>
          {t("○ Состояние харнесса недоступно: ")}
          {overview.error.message || overview.error.code}
        </p>
      )}

      {!data && !overview.error ? (
        <Loading id="harness-loading" label={t("Состояние харнесса загружается…")} />
      ) : (
        <>
          <Kpis overview={data} maintenance={view} unavailable={!data && overview.loading ? t("Загрузка…") : t("Недоступно в текущем снимке")} />

          <div className="ds-tabs-bar">
            <PipeTabs id="harness" label={section("Harness")} tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
          </div>

          <TabPanel id="harness" tab="overview" value={tab} className="ds-tabpanel ds-hx-tab">
            <OverviewTab overview={data} onGo={go} />
          </TabPanel>
          <TabPanel id="harness" tab="infra" value={tab} className="ds-tabpanel ds-hx-tab">
            <InfraTab overview={data} maintenance={view} onPlan={() => setTab("maint")} />
          </TabPanel>
          <TabPanel id="harness" tab="maint" value={tab} keepMounted className="ds-tabpanel ds-hx-tab">
            <MaintenanceTab
              facts={maintenance.data}
              error={maintenance.error && !maintenance.data ? maintenance.error.message || maintenance.error.code : null}
              mode={mode}
              onMode={setMode}
              onClean={(plan) => ask(APPLY[plan])}
              onRemove={(path) => ask("worktree-remove", { worktree: path })}
              commands={commands}
              query={query}
              filter={filter}
              onQuery={setQuery}
              onFilter={setFilter}
              blocked={blocked}
              onRun={(command) => ask(command.command_id)}
              jobs={null}
            />
          </TabPanel>
        </>
      )}
      <div className="ds-legacy-island ds-hx-jobs">
        <CommandPanel section="harness" listed={false} planDigests={digests} request={request} onJobDone={refreshAll} />
      </div>
    </div>
  );
}
