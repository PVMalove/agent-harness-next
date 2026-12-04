/* The «Хронология batch» tab of a session (#1388): the audit chronology of its batch
   (reports.timeline), newest first. Only recorded facts; the agents' reasoning is never shown. */
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { parseTimeline } from "../ws/ledger";
import { EVENT_LIMIT, roleIcon, roleName } from "./ActivityViews";

const KINDS: Record<string, string> = {
  state: "состояние",
  dispatch: "запуск роли",
  report: "отчёт",
  decision: "решение",
  risk: "риск",
};

export function BatchEvents({ batchId }: { batchId: string }) {
  const { t } = useI18n();
  const screen = useScreen({ type: "reports.timeline", params: { batch_id: batchId } }, parseTimeline);
  if (screen.error && !screen.data) {
    return (
      <p className="command-refusal err" role="alert" data-code={screen.error.code}>
        {screen.error.message || screen.error.code}
      </p>
    );
  }
  if (!screen.data) return <div className="work-empty">{screen.loading ? t("Загрузка…") : t("нет данных")}</div>;
  const events = [...screen.data.events].reverse().slice(0, EVENT_LIMIT);
  if (!events.length) return <div className="work-empty">{t("Событий нет.")}</div>;
  return (
    <>
      {events.map((event, index) => (
        <div className="work-event" key={index} data-kind={event.kind}>
          <span className="work-event-time" title={event.at}>
            {event.at ? event.at.slice(11, 16) : "—"}
          </span>
          <span className="work-event-role">
            {event.role ? (
              <>
                <Icon name={roleIcon(event.role)} /> {roleName(event.role)}
              </>
            ) : (
              "—"
            )}
          </span>
          <span className="work-event-main">
            <b>{event.text}</b>
            <small>{t(KINDS[event.kind] ?? event.kind)}</small>
          </span>
        </div>
      ))}
    </>
  );
}
