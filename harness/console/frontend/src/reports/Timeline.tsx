/* A batch chronology from reports.timeline as the mockup's vertical timeline: the role route as
   steps, the branch, then every event with its actor, time and the server's own text, in order.
   An event's dot takes the state of its report or dispatch from reports.snapshot. */
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { parseTimeline } from "../ws/ledger";
import type { BatchTimeline, ReportsSnapshot } from "../ws/ledger";
import { shortDispatch } from "../dispatchId";
import { clockTime, dayTime, eventActor, eventTone, oneDay } from "./view";

export function useTimeline(batchId: string) {
  return useScreen({ type: "reports.timeline", params: { batch_id: batchId } }, parseTimeline);
}

/** The route of the batch as steps, and its branch. */
export function TimelineFlow({ timeline }: { timeline: BatchTimeline }) {
  const { t } = useI18n();
  return (
    <div className="ds-rp-flow">
      <span className="ds-rp-flow-steps">
        {timeline.role_flow.length === 0 ? (
          <span className="ds-rp-faint">{t("dispatch ещё не было")}</span>
        ) : (
          timeline.role_flow.map((role, index) => (
            <span key={index} className="ds-rp-flow-step-wrap">
              {index > 0 && (
                <span className="ds-rp-faint" aria-hidden="true">
                  {" → "}
                </span>
              )}
              <span className="ds-rp-flow-step">{role}</span>
            </span>
          ))
        )}
      </span>
      <span className="ds-rp-mono ds-rp-faint">{timeline.batch.branch || "—"}</span>
    </div>
  );
}

/** Every event of the chronology; `id` keeps the list unique where two are mounted at once (the
    Evidence tab and the candidate drawer). */
export function TimelineList({ timeline, ledger, id }: { timeline: BatchTimeline; ledger: ReportsSnapshot; id: string }) {
  const same = oneDay(timeline.events);
  return (
    <ol className="ds-rp-vtl" id={id}>
      {timeline.events.map((event, index) => (
        <li key={index} className="ds-rp-vtl-item" data-kind={event.kind}>
          <span className="ds-rp-vtl-dot" data-tone={eventTone(event, ledger, timeline.batch.batch_id)} aria-hidden="true" />
          <span className="ds-rp-vtl-head">
            <b>{eventActor(event)}</b>
            <span>{event.at ? (same ? clockTime(event.at) : dayTime(event.at)) : "?"}</span>
          </span>
          <span className="ds-rp-vtl-text">{shortDispatch(event.text)}</span>
        </li>
      ))}
    </ol>
  );
}

/** A failed chronology read, in words with its code. */
export function TimelineError({ code, message }: { code: string; message: string }) {
  return (
    <p className="ds-alert ds-alert-err" role="alert" data-code={code}>
      {message || code}
    </p>
  );
}
