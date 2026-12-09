/* What the runtime observes of a supervised execution, a worker process or a container (#1296):
   its state, engine and image, the deadline, the exit, the cleanup of its objects and the last
   lines of its stderr. A field the runtime did not report says so; nothing here is a decision. */
import type React from "react";
import { useI18n } from "../i18n";
import { dateTimeText } from "../reports/format";
import type { RosterDispatch } from "../ws/steps";

/** The tone of each execution state of the runtime. */
const STATE_TONE: Readonly<Record<string, string>> = {
  launching: "ds-dot-ok",
  running: "ds-dot-ok",
  stopping: "ds-dot-warn",
  exited: "",
  lost: "ds-dot-err",
  unknown: "ds-dot-warn",
};

const moment = (value: string) => dateTimeText(value) ?? value;

export function ExecutionPanel({ session }: { session: RosterDispatch | null }) {
  const { t, state: stateText } = useI18n();
  const execution = session?.execution;
  if (!execution) return null;
  const none = t("не сообщается");
  const exit =
    execution.exit_code === null && !execution.stopped_by
      ? t("ещё не завершилось")
      : [
          execution.exit_code === null ? null : t("код {code}", { code: execution.exit_code }),
          execution.stopped_by ? t("остановлено: {by}", { by: execution.stopped_by }) : null,
          execution.oom_killed ? t("нехватка памяти (OOM)") : null,
        ]
          .filter(Boolean)
          .join(" · ");
  const teardown =
    execution.teardown === "removed"
      ? t("объекты удалены")
      : execution.teardown
        ? execution.teardown
        : t("ещё не выполнялась");
  const facts: [string, React.ReactNode][] = [
    [t("Движок"), execution.engine || none],
    [t("Образ"), execution.image || none],
    ...(execution.container_id ? [[t("Контейнер"), execution.container_id.slice(0, 12)] as [string, React.ReactNode]] : []),
    [t("Дедлайн"), execution.deadline ? moment(execution.deadline) : none],
    [t("Наблюдалось"), execution.observed_at ? moment(execution.observed_at) : none],
    [t("Завершение"), exit],
    [t("Очистка"), teardown],
  ];
  return (
    <section className="ds-aa-exec" id="work-execution" aria-label={t("Выполнение в runtime")}>
      <div className="ds-aa-exec-head">
        <h3 className="ds-aa-sub">{t(execution.kind === "container" ? "Контейнер" : "Процесс worker")}</h3>
        <span className="ds-aa-pill" data-state={execution.state}>
          <i className={`ds-dot ${STATE_TONE[execution.state] ?? "ds-dot-warn"}`} />
          {execution.state ? stateText(execution.state) : none}
        </span>
      </div>
      <dl className="ds-aa-facts">
        {facts.map(([label, value]) => (
          <div className="ds-aa-fact" key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {execution.stderr_tail.length ? (
        <>
          <h3 className="ds-aa-sub">{t("Последние строки stderr")}</h3>
          <pre className="ds-aa-stderr">{execution.stderr_tail.join("\n")}</pre>
        </>
      ) : null}
    </section>
  );
}
