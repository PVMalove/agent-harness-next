/* Container route (hidden route #/container-route?batch=&role=&runtime=): the dispatch container
   executor route of harness/console/kernel/container_route/, as the TUI ContainerRouteScreen
   draws it, read from container_route.view. Six stage tabs only switch the pane; every row, tab
   state, blocker and action availability is the kernel's.

   Choice recorded for the spec conflict of #887 (ADR 0029 follow-up): `#container-route` is this
   dispatch route (mockup execution-console.js: «Контейнерный запуск»). The Harness «Контейнеры»
   tab of the mockup is the engine inventory (containers, images, cleanup); the kernel and the TUI
   have no facts for it, so it stays unshown, as Harness.tsx documents. One implementation, no
   duplicate.

   Only «Перепроверить» / «Обновить эффективный план» are interactive here: they read the view
   again (`dispatch preflight` is read-only). Propose, approve, send, QA and cleanup run in the TUI
   through its local coordinator client; they are not server job catalog commands, so the page
   shows them disabled with that reason and starts no command. */
import { TabList, tabId } from "../views/Tabs";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { ScreenState, StatusIcon } from "../ds";
import type { Tone } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { useScreen } from "../screens/useScreen";
import { ActionBar, RowList } from "../views/RowList";
import { parseRouteView } from "../ws/views";
import type { Stage, ViewAction, ViewRow } from "../ws/views";

export const TUI_ONLY = "Действие доступно только в TUI: команда не входит в каталог job сервера";
/** The kernel's stage states as status shapes; colour never carries a state alone. */
const TONE: Record<string, Tone> = { ok: "ok", info: "info", warn: "warn", blocked: "err", failed: "err", pending: "wait" };
/** The actions that only read: they ask for the view again. */
const READS = new Set(["recheck"]);

/** The page's buttons: a read stays as the kernel offers it, every other action is disabled. */
export const pageActions = (actions: readonly ViewAction[]): ViewAction[] =>
  actions.map((action) => (READS.has(action.key) ? action : { ...action, enabled: false, reason: TUI_ONLY }));

/** The environment facts of the mockup: the first row of any stage whose label names the fact. */
function envFact(view: { stages: Record<string, { rows: readonly ViewRow[] }> } | null, pattern: RegExp): ViewRow | null {
  if (!view) return null;
  for (const stage of Object.values(view.stages)) {
    const row = stage.rows.find((item) => pattern.test(item.label));
    if (row) return row;
  }
  return null;
}

export function ContainerRoute() {
  const { t, section } = useI18n();
  const [params, setParams] = useSearchParams();
  const selection = {
    batch: params.get("batch") ?? "",
    role: params.get("role") || "developer",
    runtime: params.get("runtime") ?? "",
  };
  const [draft, setDraft] = useState(selection);
  const [stage, setStage] = useState<Stage>("setup");
  const screen = useScreen({ type: "container_route.view", params: selection }, parseRouteView);
  const view = screen.data;
  const current = view?.stages[stage];
  const tab = view?.tabs.find((item) => item.stage === stage);

  const apply = () => {
    const next: Record<string, string> = { batch: draft.batch.trim(), role: draft.role.trim() || "developer" };
    if (draft.runtime.trim()) next.runtime = draft.runtime.trim();
    setParams(next);
  };

  const word = (mark: string) => t(mark).split(" ").slice(1).join(" ");
  // The pane head repeats the stage state; a reason the blocker box already says is not repeated.
  const reason = tab?.reason && !current?.blockers.includes(tab.reason) ? t(tab.reason) : "";

  return (
    <div className="route-page work-page" data-section="Orchestration">
      <div className="page-title">
        <div>
          <h1>{t("Контейнерный запуск")}</h1>
          <p>{t("Контейнерный запуск worker: среда, этапы и свидетельства.")}</p>
          <div className="route-facts">
            {view && (
              <p id="route-context">
                {view.context.map(([label, value]) => (
                  <span key={label}>
                    {t(label)}: <b>{t(value)}</b>
                  </span>
                ))}
              </p>
            )}
            <dl id="route-env" aria-label={t("Факты среды")}>
              {(
                [
                  ["Podman", envFact(view, /podman/i)],
                  ["SELinux", envFact(view, /selinux/i)],
                ] as const
              ).map(([label, row]) => (
                <div key={label} className="route-env-row">
                  <dt>{label}</dt>
                  <dd className={row ? "" : "no-data"}>{row ? t(row.value) : t("нет данных")}</dd>
                </div>
              ))}
            </dl>
          </div>
        </div>
        <div className="actions">
          <a className="btn" href={href("orchestration")}>
            {section("Orchestration")}
          </a>
        </div>
      </div>

      <form
        className="route-select"
        id="route-select"
        onSubmit={(event) => {
          event.preventDefault();
          apply();
        }}
      >
        {(
          [
            ["batch", "Batch"],
            ["role", "Роль"],
            ["runtime", "Runtime, необязательно"],
          ] as const
        ).map(([name, label]) => (
          <label key={name} className="route-field">
            <span>{t(label)}</span>
            <input
              name={name}
              placeholder={name}
              value={draft[name]}
              onChange={(event) => setDraft({ ...draft, [name]: event.target.value })}
            />
          </label>
        ))}
        <button className="btn" type="submit">
          {t("Применить выбор")}
        </button>
      </form>

      <ScreenState screen={screen} noun="Состояние контейнерного запуска не получено" />

      {view && current && (
        <section className="panel route-view" id="route-view" aria-label={t("Маршрут")}>
          <TabList
            id="route"
            label={t("Контейнерный маршрут")}
            className="cr-steps"
            tabClass={(selected) => (selected ? "cr-step on" : "cr-step")}
            tabs={view.tabs.map(
              (item, index) =>
                [
                  item.stage,
                  <>
                    <span className="cr-step-n" aria-hidden="true">
                      {index + 1}
                    </span>
                    <span className="cr-step-text">
                      <b>{t(item.title)}</b>
                      <small>{word(item.mark) || "\u00a0"}</small>
                    </span>
                    {index < view.tabs.length - 1 && <span className="cr-step-line" aria-hidden="true" />}
                  </>,
                ] as const,
            )}
            value={stage}
            sharedPanel="route-panel"
            attrs={(id) => {
              const item = view.tabs.find((entry) => entry.stage === id);
              const state = item ? word(item.mark) : "";
              return {
                "data-stage": id,
                "data-state": item?.state,
                "aria-label": item ? (state ? `${t(item.title)}: ${state}` : t(item.title)) : undefined,
                title: item?.reason ? t(item.reason) : undefined,
              };
            }}
            onChange={(id) => setStage(id as typeof stage)}
          />
          <div role="tabpanel" id="route-panel" aria-labelledby={tabId("route", stage)} data-stage={stage}>
            {tab && (
              <div className="route-stage-head" id="route-tab-state" data-state={tab.state}>
                {tab.state !== "info" && <StatusIcon tone={TONE[tab.state] ?? "off"} />}
                <div>
                  <h2>
                    {t(tab.title)}
                    {word(tab.mark) && <span>{word(tab.mark)}</span>}
                  </h2>
                  {reason && <p>{reason}</p>}
                </div>
              </div>
            )}
            <RowList rows={current.rows} blockers={current.blockers} notes={current.notes} actions={current.actions} />
            <ActionBar
              actions={pageActions(current.actions)}
              busy={screen.loading}
              onAction={(action) => {
                if (READS.has(action.key)) screen.refresh(true);
              }}
            />
          </div>
        </section>
      )}
    </div>
  );
}
