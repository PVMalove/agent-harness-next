/* Home R1 (docs/rfc/web-console-v4.md §3): the KPI strip, «Требует внимания» and the tabbed
   «Последние задачи / События» card. Every value is a fact of the snapshot, of the counted activity
   or of the events the console saw; one without a source reads "нет данных". */
import { useState } from "react";
import { groupLabel, useI18n } from "../i18n";
import { href } from "../navigation";
import { TabList, tabId } from "../views/Tabs";
import { areaRoute } from "../home/HomeAside";
import type { HomeActivity, HomeEvent, HomeSnapshot, Problem, RecentSession } from "../ws/types";
import { healthTotal } from "../ws/types";
import { LIVE_AGE_SECONDS, ageText, eventLine } from "./homeActivity";

interface Kpi {
  label: string;
  value: string | null;
  note: string | null;
  dot: string;
  /** A tile that opens a page. */
  route?: string;
  title?: string;
}

/** Five tiles; the first is the Harness version, the installed one → the one this console ships. */
export function KpiStrip({ snapshot, activity, online }: { snapshot: HomeSnapshot | null; activity: HomeActivity | null; online: boolean }) {
  const { t, language } = useI18n();
  const health = snapshot?.health ?? null;
  const install = snapshot?.harness ?? null;
  const batches = snapshot?.active_batches ?? null;
  const sessions = snapshot?.recent_sessions ?? [];
  const problems = snapshot?.problems ?? [];

  const available = snapshot?.harness_version ?? null;
  const installed = install?.installed ? install.installed_version : null;
  const behind = !!available && !!installed && installed !== available;
  const version: Kpi = {
    label: t("Версия Harness"),
    value: available === null ? null : behind ? `${installed} → ${available}` : (installed ?? available),
    note: !snapshot
      ? null
      : !install?.installed
        ? t("не установлен · доступна {version}", { version: available ?? "—" })
        : behind
          ? t("текущая → доступная")
          : t("текущая версия актуальна"),
    dot: !snapshot ? "" : behind || !install?.installed ? "ds-dot-warn" : "ds-dot-ok",
    route: "update-harness",
    title: t("Открыть обновление Harness"),
  };

  const groups = [...new Set(problems.map((problem) => problem.group).filter(Boolean))].map((group) => groupLabel(language, group));
  const running = sessions.filter((session) => sessionTone(session.state) === "ok").length;
  const blocked = sessions.filter((session) => sessionTone(session.state) === "err").length;
  const live = !!activity && activity.last_event_age_seconds !== null && activity.last_event_age_seconds <= LIVE_AGE_SECONDS;

  const tiles: Kpi[] = [
    version,
    {
      label: t("Проверки пройдено"),
      value: health ? `${health.ok} / ${healthTotal(health)}` : null,
      note: health ? (online ? t("{count} пропущено", { count: health.skipped }) : t("{count} пропущено в офлайне", { count: health.skipped })) : null,
      dot: health ? "ds-dot-ok" : "",
    },
    {
      label: t("Ошибки · внимание"),
      value: health ? `${health.fail} · ${health.warn}` : null,
      note: health ? (groups.length ? groups.join(", ") : t("нет проблем в списке")) : null,
      dot: !health ? "" : health.fail ? "ds-dot-err" : health.warn ? "ds-dot-warn" : "ds-dot-ok",
    },
    {
      label: t("Активные batch"),
      value: batches === null ? null : String(batches),
      note: snapshot ? t("{running} идёт · {blocked} блокер", { running, blocked }) : null,
      dot: batches === null ? "" : blocked ? "ds-dot-warn" : batches ? "ds-dot-ok" : "",
    },
    {
      label: t("Поток событий/мин"),
      value: activity ? String(activity.events_per_minute) : null,
      note: activity
        ? activity.last_event_age_seconds === null
          ? t("нет событий в окне")
          : t("событие {age}", { age: ageText(activity.last_event_age_seconds, t) })
        : null,
      dot: live ? "ds-dot-ok ds-dot-live-pulse" : "",
    },
  ];
  return (
    <div className="ds-home-kpis" role="group" aria-label={t("Показатели Главной")}>
      {tiles.map((tile) => {
        const body = (
          <>
            <span className="ds-home-kpi-top">
              <span className="ds-home-kpi-label">{tile.label}</span>
              <i className={`ds-dot ${tile.dot}`} />
            </span>
            {tile.value === null ? (
              <b className="ds-home-kpi-value ds-home-no-data" title={t("Недоступно в текущем снимке")}>
                {t("нет данных")}
              </b>
            ) : (
              <b className="ds-home-kpi-value">{tile.value}</b>
            )}
            <span className="ds-home-kpi-note" title={tile.note ?? undefined}>
              {tile.note ?? " "}
            </span>
          </>
        );
        return tile.route ? (
          <a className="ds-home-kpi ds-home-kpi-link" key={tile.label} href={href(tile.route)} title={tile.title} id="home-version">
            {body}
          </a>
        ) : (
          <div className="ds-home-kpi" key={tile.label}>
            {body}
          </div>
        );
      })}
    </div>
  );
}

function useStatusLabel() {
  const { t } = useI18n();
  return (status: string): string =>
    ({ ok: t("пройдено"), warn: t("внимание"), fail: t("ошибки"), skipped: t("пропущено") })[status] ?? status;
}

/** The problems of the snapshot: the server's first page, and how many there are in all. */
export function Attention({ snapshot }: { snapshot: HomeSnapshot | null }) {
  const { t, language, check, plural } = useI18n();
  const statusLabel = useStatusLabel();
  const shown = snapshot?.problems ?? [];
  const fails = shown.filter((problem) => problem.status === "fail").length;
  const warns = shown.length - fails;
  const summary = snapshot
    ? `${plural(fails, ["ошибка", "ошибки", "ошибок"], ["error", "errors"])} · ${plural(warns, ["предупреждение", "предупреждения", "предупреждений"], ["warning", "warnings"])} · ${shown.length} / ${snapshot.problems_total}`
    : "—";
  const row = (problem: Problem, index: number) => (
    <div className="ds-home-row" key={`${problem.id}-${index}`}>
      <i
        className={`ds-dot ${problem.status === "fail" ? "ds-dot-err" : problem.status === "warn" ? "ds-dot-warn" : ""}`}
        role="img"
        aria-label={statusLabel(problem.status)}
      />
      <div className="ds-home-row-body">
        <b title={problem.id}>{check(problem.id)}</b>
        <small title={problem.message}>
          {problem.message}
          {problem.group ? ` · ${groupLabel(language, problem.group)}` : ""}
        </small>
      </div>
      <a className={`ds-btn ds-btn-sm${index === 0 ? " ds-btn-primary" : ""}`} href={href(areaRoute(problem.group))}>
        {t("Открыть")}
      </a>
    </div>
  );
  return (
    <section id="home-attention" className="ds-panel ds-home-card" aria-labelledby="home-attention-title">
      <div className="ds-home-head">
        <span className="ds-home-title">
          <h2 id="home-attention-title" className="ds-home-h">{t("Требует внимания")}</h2>
          <span id="problem-count" className="ds-home-pill" title={summary} aria-label={summary}>
            {snapshot ? `${shown.length} / ${snapshot.problems_total}` : "—"}
          </span>
        </span>
        <a className="ds-btn ds-btn-sm ds-btn-ghost" href={href("diagnostics")}>
          {t("Все проверки")} →
        </a>
      </div>
      <div id="attention-list" className="ds-home-list" tabIndex={0} role="region" aria-label={t("Требует внимания")}>
        {!snapshot ? (
          <p className="ds-home-empty">{t("Недоступно в текущем снимке")}</p>
        ) : shown.length ? (
          shown.map(row)
        ) : (
          <p className="ds-home-empty">{t("В списке нет проблем; это не подтверждает полноту проверок")}</p>
        )}
      </div>
    </section>
  );
}

const ROLE_NAMES: Record<string, string> = {
  architect: "Architect",
  developer: "Developer",
  "code-review": "Review",
  review: "Review",
  qa: "QA",
};

export function sessionTone(state: string): "ok" | "err" | "warn" {
  if (["blocked", "failed", "abandoned", "auto_stop"].includes(state)) return "err";
  if (["active", "working", "running"].includes(state)) return "ok";
  return "warn";
}

const RUNNING = ["working", "running", "dispatched"];
/** A finished session reads as a quiet grey dot, not as a warning. */
const FINISHED = ["published", "done", "completed", "closed", "merged", "archived"];
/** The route bar shows at most this many steps, the latest ones; the rest is a "+N" mark. */
const ROUTE_STEPS = 5;

function sessionDot(state: string): string {
  if (FINISHED.includes(state)) return "ds-dot";
  return `ds-dot ds-dot-${sessionTone(state)}`;
}

/** The run time of a session, from its creation to its latest dispatch, in whole units. */
export function sessionDuration(created: string, updated: string, language: string): string {
  const start = Date.parse(created);
  const end = Date.parse(updated);
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return "—";
  const minutes = Math.round((end - start) / 60000);
  const ru = language !== "en";
  if (minutes < 60) return ru ? `${minutes} мин` : `${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return ru ? `${hours} ч` : `${hours} h`;
  const days = Math.round(hours / 24);
  return ru ? `${days} дн` : `${days} d`;
}

function Tasks({ sessions }: { sessions: RecentSession[] }) {
  const { t, language, state: stateText } = useI18n();
  if (!sessions.length) return <p className="ds-home-empty">{t("Сессий в ledger нет")}</p>;
  const active = sessions.find((session) => sessionTone(session.state) === "ok") ?? sessions[0]!;
  const currentIndex = active.route.findIndex((step) => RUNNING.includes(step.state));
  const stage = currentIndex >= 0 ? currentIndex + 1 : active.route.length;
  // The window of steps ends at the current one (or the last), so the live step stays in view.
  const first = Math.max(0, Math.min(stage, active.route.length) - ROUTE_STEPS);
  const hidden = first;
  return (
    <>
      <div className="ds-home-list ds-home-tasks">
        {sessions.map((session) => {
          return (
            <a className="ds-home-task" key={session.batch_id} href={href("orchestration")}>
              <span className="ds-home-task-id">{session.ticket || "—"}</span>
              <span
                className="ds-home-task-title"
                title={session.title ? session.branch || session.batch_id : t("Название задачи пока не прочитано из трекера; показана ветка")}
              >
                {session.title || session.branch || session.batch_id}
              </span>
              <span className="ds-home-pill ds-home-task-status">
                <i className={sessionDot(session.state)} />
                {stateText(session.state)}
              </span>
              <span className="ds-home-task-time" title={session.created_at}>
                {sessionDuration(session.created_at, session.updated_at, language)}
              </span>
            </a>
          );
        })}
      </div>
      <div className="ds-home-route" role="group" aria-label={t("Маршрут сессии {id}", { id: active.ticket || active.batch_id })}>
        <div className="ds-home-route-head">
          <span>
            {t("Маршрут")} <b>{active.ticket || active.batch_id}</b>
          </span>
          <span>{active.route.length ? t("этап {stage} из {total}", { stage, total: active.route.length }) : t("нет данных")}</span>
        </div>
        <div className="ds-home-route-steps">
          {hidden ? (
            <span className="ds-home-route-more" title={t("Ещё {count} шагов раньше", { count: hidden })}>
              +{hidden}
            </span>
          ) : null}
          {active.route.slice(first, first + ROUTE_STEPS).map((step, offset) => {
            const index = first + offset;
            const current = RUNNING.includes(step.state);
            return (
              <span className="ds-home-route-part" key={`${step.role}-${index}`}>
                {offset || hidden ? <i className="ds-home-route-line" /> : null}
                <span className={current ? "ds-home-step ds-home-step-current" : "ds-home-step"} title={stateText(step.state)}>
                  <i className={current ? "ds-dot ds-dot-live ds-dot-live-pulse" : index < stage ? "ds-dot ds-dot-ok" : "ds-dot"} />
                  <span className="ds-home-step-name">{ROLE_NAMES[step.role] ?? step.role}</span>
                  <span className="ds-sr"> · {stateText(step.state)}</span>
                </span>
              </span>
            );
          })}
        </div>
      </div>
    </>
  );
}

function Events({ events }: { events: HomeEvent[] }) {
  const { t, language } = useI18n();
  if (!events.length) return <p className="ds-home-empty">{t("Событий с момента открытия консоли не было")}</p>;
  // Local time, like the "checked at" clock of the same page (review of PR #1186).
  const clock = new Intl.DateTimeFormat(language, { timeStyle: "medium" });
  return (
    <ul className="ds-home-list ds-home-events" tabIndex={0} aria-label={t("Последние события")}>
      {events.map((event) => {
        const line = eventLine(event, t);
        const moment = Date.parse(event.observed_at);
        return (
          <li className="ds-home-event" key={event.seq}>
            <time dateTime={event.observed_at}>{Number.isNaN(moment) ? "—" : clock.format(moment)}</time>
            <span className="ds-home-event-text" title={`${line.title} · ${line.detail}`}>
              <b>{line.title}</b> <span className="ds-muted">· {line.detail}</span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** The recent sessions of the snapshot and the events the console saw since it opened, as two tabs. */
export function Activity({ sessions, events }: { sessions: RecentSession[]; events: HomeEvent[] }) {
  const { t, section } = useI18n();
  const [tab, setTab] = useState<"tasks" | "events">("tasks");
  return (
    <section id="home-activity" className="ds-panel ds-home-card">
      <div className="ds-home-head">
        <TabList
          id="home-activity"
          label={t("Последние задачи и события")}
          className="ds-pipe"
          tabClass={(selected) => (selected ? "ds-pipe-tab ds-on" : "ds-pipe-tab")}
          tabs={[
            ["tasks", `${t("Последние задачи")} · ${sessions.length}`],
            ["events", `${t("События")} · ${events.length}`],
          ]}
          value={tab}
          onChange={(next) => setTab(next as "tasks" | "events")}
          sharedPanel="home-activity-panel"
        />
        <a className="ds-btn ds-btn-sm ds-btn-ghost" href={href("agent-activity")}>
          {section("Ход работы")} →
        </a>
      </div>
      <div id="home-activity-panel" className="ds-home-activity" role="tabpanel" aria-labelledby={tabId("home-activity", tab)}>
        {tab === "tasks" ? (
          <div id="home-tasks" className="ds-home-activity-body">
            <Tasks sessions={sessions} />
          </div>
        ) : (
          <div id="home-events" className="ds-home-activity-body">
            <Events events={events} />
          </div>
        )}
      </div>
    </section>
  );
}
