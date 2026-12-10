/* The «Хронология batch» tab of a session (#1388): the audit chronology of its batch
   (reports.timeline), newest first, on the vertical rail of «События». Only recorded facts; the
   agents' reasoning is never shown. */
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import type { Screen } from "../screens/useScreen";
import type { BatchTimeline } from "../ws/ledger";
import { EVENT_LIMIT, roleName } from "./ActivityViews";

const KINDS: Record<string, [label: string, icon: string, tone: string]> = {
  state: ["состояние", "activity", ""],
  dispatch: ["запуск роли", "play", "ok"],
  report: ["отчёт", "check", "ok"],
  decision: ["решение", "awaiting", "warn"],
  risk: ["риск", "warning", "err"],
};

export function BatchEvents({ screen }: { screen: Screen<BatchTimeline> }) {
  const { t } = useI18n();
  if (screen.error && !screen.data) {
    return (
      <p className="ds-alert ds-alert-err" role="alert" data-code={screen.error.code}>
        {screen.error.message || screen.error.code}
      </p>
    );
  }
  if (!screen.data) return <div className="ds-aa-empty">{t("Загрузка…")}</div>;
  const events = [...screen.data.events].reverse().slice(0, EVENT_LIMIT);
  if (!events.length) return <div className="ds-aa-empty">{t("Событий нет.")}</div>;
  return (
    <div className="ds-aa-events" id="work-events" tabIndex={0} role="region" aria-label={t("Хронология batch")} data-scroll="list">
      <ol className="ds-aa-vtl">
        {events.map((event, index) => {
          const [label, icon, tone] = KINDS[event.kind] ?? [event.kind, "info", ""];
          return (
            <li className="ds-aa-vtl-item" key={index} data-kind={event.kind}>
              <span className={`ds-aa-vtl-node${tone ? ` ds-aa-vtl-${tone}` : ""}`} aria-hidden="true">
                <Icon name={icon} />
              </span>
              <div className="ds-aa-vtl-content">
                <div className="ds-aa-vtl-head">
                  <span className="ds-aa-vtl-title">
                    {t(label)}
                    {event.role ? <b>{roleName(event.role)}</b> : null}
                  </span>
                  <span title={event.at}>{event.at ? event.at.slice(5, 16).replace("T", " ") : "—"}</span>
                </div>
                <div className="ds-aa-vtl-body">{event.text}</div>
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
