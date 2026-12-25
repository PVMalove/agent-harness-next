/* Home, design v4 R1 (docs/rfc/web-console-v4.md §3): five KPI tiles with the Harness version first,
   the «Топология и живые потоки» card taking the free height, «Требует внимания» and «Последние
   задачи / События» under it; on the right the compact «Здоровье» and «Контекст». The blocks are
   filled only with facts of the Home snapshot; a fact the snapshot does not carry is shown as
   unavailable, never invented. */
import { useEffect, useRef, useState } from "react";
import { Loading, PageHeader } from "../ds";
import { useI18n } from "../i18n";
import { useConsole } from "../useConsole";
import { ContextCard, HealthCard } from "../home/HomeAside";
import { Topology } from "../home/Topology";
import { Activity, Attention, KpiStrip } from "./HomeBlocks";
import { useAgedActivity } from "./useAgedActivity";

/** Offline mode asks again this long after each reply. */
export const OFFLINE_REFRESH_MS = 15000;
/** Orchestration events are coalesced into one refresh after this pause. */
export const EVENTS_DEBOUNCE_MS = 1000;

export function Home() {
  const { t } = useI18n();
  const { state, client, replies, events, recentEvents, snapshotAt, repliedAt: checkedAt } = useConsole();
  const [online, setOnline] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const firstEvents = useRef(events);
  const snapshot = state.snapshot;
  const activity = useAgedActivity(state.activity, snapshotAt);

  useEffect(() => {
    setRefreshing(false);
  }, [replies]);

  useEffect(() => {
    if (state.status !== "connected") setRefreshing(false);
  }, [state.status]);

  // Offline mode re-reads Home 15 s after each reply; online refreshes only on request.
  useEffect(() => {
    if (replies === 0) return;
    if (online) return;
    const timer = window.setTimeout(() => client.requestHome(), OFFLINE_REFRESH_MS);
    return () => window.clearTimeout(timer);
  }, [replies, online, client]);

  // New orchestration events: one non-forced refresh after they settle.
  useEffect(() => {
    if (events === firstEvents.current) return;
    const timer = window.setTimeout(() => client.requestHome({ online }), EVENTS_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [events, online, client]);

  const switchMode = (next: boolean) => {
    setOnline(next);
    client.requestHome({ force: true, online: next });
  };

  return (
    <div id="home" className="ds-page ds-home">
      <PageHeader title={t("Главная")} subtitle={t("Состояние проекта, живая топология runtime и контекст")} />
      {/* Before the first snapshot the blocks would read «нет данных»: the page is loading instead. */}
      {snapshot === null ? <Loading label={t("Загрузка снимка «Главной»…")} className="ds-home-loading" /> : (
      <div className="ds-home-grid">
        <div className="ds-home-stack ds-home-main">
          <KpiStrip snapshot={snapshot} activity={activity} online={online} />
          <Topology snapshot={snapshot} activity={activity} />
          <div className="ds-home-sub">
            <Attention snapshot={snapshot} />
            <Activity sessions={snapshot?.recent_sessions ?? []} events={recentEvents} />
          </div>
        </div>
        <aside className="ds-home-stack ds-home-aside" aria-label={t("Здоровье и контекст")}>
          <HealthCard
            health={snapshot?.health ?? null}
            areas={snapshot?.areas ?? []}
            online={online}
            onMode={switchMode}
            onRefresh={() => {
              if (client.requestHome({ force: true, online })) setRefreshing(true);
            }}
            canRefresh={state.status === "connected"}
            refreshing={refreshing}
            checkedAt={checkedAt}
          />
          <ContextCard snapshot={snapshot} activity={activity} />
        </aside>
      </div>
      )}
    </div>
  );
}
