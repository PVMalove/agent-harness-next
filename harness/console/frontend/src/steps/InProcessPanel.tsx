/* An in-process worker runs inside the coordinator session and has no step stream (#1015): the
   panel says so and shows what the ledger records of it instead, its heartbeat, its model
   self-report and its newest checkpoints. */
import { useI18n } from "../i18n";
import { dateTimeText } from "../reports/format";
import type { RosterDispatch } from "../ws/steps";

/** The Russian text of each stream reason code the server sends (catalog.json translates it). */
const REASON_LABELS: Readonly<Record<string, string>> = {
  in_process:
    "In-process воркер работает внутри сессии coordinator и не отдаёт поток событий. Ход работы виден по heartbeat, self-report модели и чекпоинтам.",
};

const moment = (value: string) => dateTimeText(value) ?? "—";

export function InProcessPanel({ session }: { session: RosterDispatch | null }) {
  const { t } = useI18n();
  const observation = session?.observation;
  if (!observation) return null;
  const reason = REASON_LABELS[observation.stream_reason];
  const report = observation.self_report;
  const { checkpoints, checkpoint_count: count } = observation;
  return (
    <section className="ds-aa-exec" id="work-observation">
      <div className="ds-aa-banner">
        <i className="ds-dot" />
        <span>{reason ? t(reason) : observation.stream_reason}</span>
      </div>
      <dl className="ds-aa-facts">
        <div className="ds-aa-fact">
          <dt>{t("Heartbeat")}</dt>
          <dd>{moment(observation.heartbeat_at)}</dd>
        </div>
        <div className="ds-aa-fact">
          <dt>{t("Self-report модели")}</dt>
          <dd>
            {report ? (
              <>
                <b>{report.reported_model}</b> <span>{t(report.match ? "совпадает с назначенной" : "не совпадает с назначенной")}</span>
              </>
            ) : (
              t("ещё не отправлен")
            )}
          </dd>
        </div>
      </dl>
      <h3 className="ds-aa-sub">{t("Чекпоинты")}</h3>
      {checkpoints.length ? (
        <ul className="ds-aa-cps">
          {checkpoints.map((item) => (
            <li key={item.checkpoint_id} data-checkpoint={item.checkpoint_id}>
              <span>
                <b>{item.checkpoint_id}</b> · <code>{item.commit_sha.slice(0, 7)}</code>
              </span>
              <span className="ds-aa-mono">{moment(item.created_at)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="ds-aa-note">{t("Чекпоинтов пока нет.")}</p>
      )}
      {count > checkpoints.length ? (
        <p className="ds-aa-note">{t("Показаны последние {shown} из {count}.", { shown: checkpoints.length, count })}</p>
      ) : null}
    </section>
  );
}
