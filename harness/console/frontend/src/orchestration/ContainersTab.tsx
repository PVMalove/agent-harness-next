/* «Контейнеры и маршрут» of the v4 Orchestration mockup: the container KPI strip, the six stages
   of the container route of the selected batch (container_route.view, the rows, marks, blockers
   and actions the TUI ContainerRouteScreen draws), the dispatch container inventory of the ledger
   with the access_policy profiles of Setup, and the selected stage. The container state is the
   ledger's, never runtime liveness. Only the re-check is interactive: every other action stays
   disabled with the TUI-only reason (routes/ContainerRoute.tsx `pageActions`). */
import { useState } from "react";
import { Loading, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { roleName } from "../steps/ActivityViews";
import { shortDispatch } from "../dispatchId";
import { pageActions } from "../routes/ContainerRoute";
import { useScreen } from "../screens/useScreen";
import { TabList, tabId } from "../views/Tabs";
import type { ContainerSnapshot, ContainerState, DispatchContainer } from "../ws/ledger";
import { parseRouteView } from "../ws/views";
import type { RouteView, Stage, ViewRow } from "../ws/views";
import type { DotTone } from "./model";
import { Dot, Island, KpiStrip, KvGrid, Pill, Pulse, ScrollList } from "./ui";

const CONTAINER_TONE: Readonly<Record<ContainerState, DotTone>> = { running: "ok", "not-created": "warn", stopped: "idle", unknown: "idle" };
const CONTAINER_WORD: Readonly<Record<ContainerState, string>> = { running: "Работает", "not-created": "Не создан", stopped: "Остановлен", unknown: "Нет данных" };
/** The kernel's stage and row states as dots. */
const STATE_TONE: Readonly<Record<string, DotTone>> = { ok: "ok", info: "idle", warn: "warn", blocked: "err", failed: "err", pending: "idle", "not-checked": "idle", "not-reported": "idle" };
const READS = new Set(["recheck"]);

const shortImage = (image: string) => (image.length > 24 ? `${image.slice(0, 16)}…${image.slice(-6)}` : image || "—");
/** The word of a kernel mark (`✖ заблокировано` → `заблокировано`). */
const markWord = (mark: string) => mark.split(" ").slice(1).join(" ");
const rowsOf = (view: RouteView | null, stage: Stage): ViewRow[] => view?.stages[stage].rows ?? [];

interface Profile {
  scope: string;
  engine: string;
  worker: string;
  proxy: string;
}

/** The access_policy profiles of the Setup rows, one per `access_policy.<scope>` group. */
function profiles(view: RouteView | null): Profile[] {
  const found = new Map<string, Profile>();
  for (const row of rowsOf(view, "setup")) {
    if (!row.group.startsWith("access_policy.")) continue;
    const scope = row.group.slice("access_policy.".length);
    const item = found.get(scope) ?? { scope, engine: "—", worker: "—", proxy: "—" };
    if (row.label === "Движок") item.engine = row.value;
    if (row.label === "Образ worker") item.worker = row.value;
    if (row.label === "Образ proxy") item.proxy = row.value;
    found.set(scope, item);
  }
  return [...found.values()];
}

const setupValue = (view: RouteView | null, label: string, group = "") =>
  rowsOf(view, "setup").find((row) => row.label === label && (group === "" || row.group === group))?.value;

export function ContainersTab({ containers, batch, onBatch }: { containers: ContainerSnapshot | null; batch: string; onBatch: (batch: string) => void }) {
  const { t, state: stateText } = useI18n();
  const list = containers?.containers ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>("preflight");
  const current: DispatchContainer | undefined =
    list.find((item) => item.dispatch_id === chosen) ?? list.find((item) => item.batch_id === batch) ?? list[0];
  const role =
    current?.kind === "worker"
      ? current.role
      : current?.kind === "qa" && (current.state === "running" || chosen === current.dispatch_id)
        ? current.role
        : "developer";
  const screen = useScreen({ type: "container_route.view", params: { batch, role, runtime: "" } }, parseRouteView);
  const view = screen.data;
  const tab = view?.tabs.find((item) => item.stage === stage);
  const pane = view?.stages[stage];
  const policy = profiles(view);
  const engines = [...new Set(policy.map((item) => item.engine.replace(/\s*\(.*\)$/, "")).filter((engine) => engine !== "—"))];
  const env = [...new Set(rowsOf(view, "setup").filter((row) => row.label.startsWith("Переменные окружения")).map((row) => row.value))].join(", ");
  const preflightTab = view?.tabs.find((item) => item.stage === "preflight");
  const preflight = rowsOf(view, "preflight")[0]?.value ?? "";
  const [verdict, ...rest] = preflight.split(":");
  const first = (state: ContainerState) => list.find((item) => item.state === state);
  const running = first("running");
  const stopped = first("stopped");
  const kindWord = (item: DispatchContainer) => (item.kind === "qa" ? t("контейнерный QA") : t("worker под runtime"));
  const choose = (item: DispatchContainer) => {
    setChosen(item.dispatch_id);
    if (item.batch_id) onBatch(item.batch_id);
  };
  return (
    <>
      <KpiStrip
        id="orch-container-summary"
        label={t("Сводка контейнеров")}
        cards={[
          { label: t("Работает (ledger)"), mark: running ? <Pulse /> : <Dot tone="idle" />, value: containers?.counts.running ?? 0, sub: running ? `${shortDispatch(running.dispatch_id)} · ${roleName(running.role)}` : "—" },
          { label: t("Остановлен"), mark: <Dot tone="idle" />, value: containers?.counts.stopped ?? 0, sub: stopped ? `${shortDispatch(stopped.dispatch_id)} · ${kindWord(stopped)}` : "—" },
          {
            label: t("Режим / Движки"),
            mark: <Dot tone={view ? "ok" : "idle"} />,
            value: setupValue(view, "Режим", "access_policy.defaults") ?? setupValue(view, "Режим") ?? "—",
            small: true,
            sub: engines.join(" · ") || "—",
          },
          {
            label: t("Preflight / План"),
            mark: <Dot tone={preflightTab ? (STATE_TONE[preflightTab.state] ?? "idle") : "idle"} />,
            value: verdict ? t(verdict.trim()) : "—",
            small: true,
            tone: preflightTab ? STATE_TONE[preflightTab.state] : undefined,
            sub: [rest.join(":").trim(), batch].filter(Boolean).join(" · ") || "—",
          },
        ]}
      />

      {view ? (
        <TabList
          id="orch-route"
          label={t("Контейнерный маршрут")}
          className="ds-orch-steps"
          tabClass={(on) => (on ? "ds-orch-step ds-on" : "ds-orch-step")}
          tabs={view.tabs.map(
            (item, index) =>
              [
                item.stage,
                <>
                  <span className="ds-orch-step-top">
                    <b>{`${index + 1}. ${t(item.title)}`}</b>
                    <Dot tone={STATE_TONE[item.state] ?? "idle"} />
                  </span>
                  <small>{t(markWord(item.mark)) || t(item.reason) || " "}</small>
                </>,
              ] as const,
          )}
          value={stage}
          sharedPanel="orch-route-panel"
          attrs={(id) => {
            const item = view.tabs.find((entry) => entry.stage === id);
            return { "data-stage": id, "data-state": item?.state, title: item?.reason ? t(item.reason) : undefined };
          }}
          onChange={(id) => setStage(id as Stage)}
        />
      ) : (
        <ScreenState screen={screen} noun="Состояние контейнерного запуска не получено" />
      )}

      <div className="ds-orch-even">
        <Island title={t("Инвентарь контейнеров и access_policy")} meta={<span className="ds-orch-mono">{env ? t("по ledger · env: {env}", { env }) : t("состояние по ledger")}</span>} id="orch-containers">
          {list.length === 0 ? (
            <p className="ds-empty" id="orch-containers-empty" data-known={containers !== null}>
              {containers === null
                ? t("Контейнеры неизвестны: этот сервер не сообщает о контейнерах dispatch")
                : t("Контейнеров нет: ни один dispatch не запускался через контейнерный исполнитель")}
            </p>
          ) : (
            <ScrollList label={t("Контейнеры")} className="ds-orch-shrink">
              <table className="ds-orch-table ds-orch-table-compact">
                <thead>
                  <tr>
                    <th scope="col">Dispatch</th>
                    <th scope="col">{t("Роль и тип")}</th>
                    <th scope="col">{t("Движок")}</th>
                    <th scope="col">{t("Статус")}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((item) => (
                    <tr key={item.dispatch_id} data-container={item.dispatch_id} data-state={item.state} className={item === current ? "ds-orch-on" : undefined}>
                      <td className="ds-orch-strong ds-orch-mono">
                        <button type="button" className="ds-orch-pick" aria-pressed={item === current} onClick={() => choose(item)} title={item.dispatch_id}>
                          {`${shortDispatch(item.dispatch_id)} · ${item.ticket || item.batch_id}`}
                        </button>
                      </td>
                      <td>
                        <b>{roleName(item.role)}</b> <span className="ds-muted">· {kindWord(item)}</span>
                      </td>
                      <td className="ds-orch-mono ds-muted">{item.engine || "—"}</td>
                      <td>
                        <Pill tone={CONTAINER_TONE[item.state]} live={item.state === "running"}>
                          {t(CONTAINER_WORD[item.state])}
                        </Pill>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollList>
          )}
          {current && (
            <KvGrid
              items={[
                [t("Выбранный · Этап"), `${shortDispatch(current.dispatch_id)} · ${stateText(current.stage_state)}`],
                [t("Образ worker"), shortImage(current.image), current.image],
              ]}
            />
          )}
          <div className="ds-orch-row-between ds-orch-rule">
            <span className="ds-orch-label">{t("Профили access_policy (из setup)")}</span>
            <span className="ds-orch-faint ds-orch-mono ds-orch-small">runtime_access: {setupValue(view, "extensions.runtime_access") ?? "—"}</span>
          </div>
          {policy.length === 0 ? (
            <p className="ds-orch-note">{view ? t("Профили access_policy не заданы") : t("нет данных")}</p>
          ) : (
            <table className="ds-orch-table ds-orch-table-compact" id="orch-access-policy">
              <thead>
                <tr>
                  <th scope="col">{t("Профиль")}</th>
                  <th scope="col">{t("Движок")}</th>
                  <th scope="col">Worker</th>
                  <th scope="col">Proxy</th>
                </tr>
              </thead>
              <tbody>
                {policy.map((item) => (
                  <tr key={item.scope}>
                    <td className="ds-orch-mono ds-orch-strong">{item.scope}</td>
                    <td className="ds-orch-mono">{t(item.engine)}</td>
                    <td className="ds-orch-mono ds-muted">{item.worker}</td>
                    <td className="ds-orch-mono ds-orch-faint">{t(item.proxy)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Island>

        <section className="ds-panel ds-orch-island" id="orch-route-panel" role="tabpanel" aria-labelledby={tabId("orch-route", stage)} data-stage={stage}>
          <div className="ds-orch-island-head">
            <div className="ds-orch-island-title">
              <h2 className="ds-orch-h">{t("Маршрут: «{stage}»", { stage: tab ? t(tab.title) : stage })}</h2>
              {tab && <Pill tone={STATE_TONE[tab.state] ?? "idle"}>{t(markWord(tab.mark)) || t("нет отметки")}</Pill>}
            </div>
            <span className="ds-orch-island-meta ds-orch-mono">{`${view?.selection.batch || batch || "—"} · ${view?.selection.role || role}`}</span>
          </div>
          {pane ? (
            <>
              {pane.blockers.length > 0 && (
                <ScrollList label={t("Блокеры этапа")} className="ds-orch-blockers">
                  {pane.blockers.map((blocker) => (
                    <div className="ds-orch-blocker" key={blocker}>
                      ✖ {t(blocker)}
                    </div>
                  ))}
                </ScrollList>
              )}
              <ScrollList label={t("Факты этапа")} className="ds-orch-grow">
                <div className="ds-orch-rows" id="orch-route-rows">
                  {pane.rows.map((row, index) => (
                    <div className="ds-orch-rl" key={`${row.group}-${row.label}-${index}`}>
                      <b title={row.group || undefined}>{row.group && row.group !== "access_policy.defaults" ? `${row.group.replace(/^access_policy\./, "")} · ${t(row.label)}` : t(row.label)}</b>
                      <span className="ds-muted">{t(row.value)}</span>
                      {row.state ? <Dot tone={STATE_TONE[row.state] ?? "idle"} label={t(row.mark) || row.state} /> : <span />}
                    </div>
                  ))}
                </div>
              </ScrollList>
              <div className="ds-orch-box ds-muted">
                {pane.notes.map((note) => `${t(note)} `)}
                {t("Изменяющие команды контейнерного запуска (propose, approve, cleanup) выполняются в локальном TUI.")}
              </div>
              <div className="ds-orch-actions" id="view-actions">
                {pageActions(pane.actions).map((action) => (
                  <span key={action.key} data-action={action.key}>
                    <button
                      type="button"
                      className={`ds-btn ds-btn-sm${action.enabled ? " ds-btn-primary" : ""}`}
                      disabled={!action.enabled || screen.loading}
                      title={action.enabled ? undefined : t(action.reason)}
                      onClick={() => {
                        if (READS.has(action.key)) screen.refresh(true);
                      }}
                    >
                      {READS.has(action.key) ? "↻ " : ""}
                      {t(action.label)}
                    </button>
                  </span>
                ))}
              </div>
            </>
          ) : (
            screen.error ? <p className="ds-empty">{t("Состояние контейнерного запуска не получено")}</p> : <Loading label={t("Маршрут загружается…")} />
          )}
        </section>
      </div>
    </>
  );
}
