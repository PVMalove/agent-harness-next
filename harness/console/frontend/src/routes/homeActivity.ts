/* The contour of Home from the activity the console counted: pure helpers with no state. */
import type { HomeActivity, HomeEvent } from "../ws/types";

/** A link moves only while its last event is at most this old (and it saw events in the window). */
export const LIVE_AGE_SECONDS = 60;
/** The links of the contour, in the order the console counts them (kernel/home_activity.py). */
export const LINKS = ["decision", "typed", "write", "launch", "audit", "receipts"] as const;
export type Link = (typeof LINKS)[number];

type Translate = (text: string, values?: Readonly<Record<string, string | number>>) => string;

export interface LinkState {
  animated: boolean;
  label: string;
}

type LinkEntry = HomeActivity["links"][number];

/** A link fails when its last failure in the window is newer than its last success there. */
export function failing(found: LinkEntry | undefined): boolean {
  if (!found || found.last_failure_age_seconds === null) return false;
  return found.last_success_age_seconds === null || found.last_failure_age_seconds < found.last_success_age_seconds;
}

/** Whether `link` of `activity` is failing now (see `failing`). */
export function linkFailing(activity: HomeActivity | null, link: string): boolean {
  return failing(activity?.links.find((item) => item.link === link));
}

/** How long ago something happened: seconds under two minutes, minutes after. */
export function ageText(seconds: number, t: Translate): string {
  return seconds < 120
    ? t("{count} с назад", { count: Math.round(seconds) })
    : t("{count} мин назад", { count: Math.round(seconds / 60) });
}

/** The movement and the caption of one link. No activity (the console could not count it)
    is "нет данных", never zero; an idle link is "нет событий в окне". */
export function linkState(activity: HomeActivity | null, link: string, t: Translate): LinkState {
  const found = activity?.links.find((item) => item.link === link);
  if (!found) return { animated: false, label: t("нет данных") };
  if (failing(found)) {
    return {
      animated: false,
      label: t("сбой · {count} в окне · {age}", {
        count: found.failures_in_window,
        age: ageText(found.last_failure_age_seconds ?? 0, t),
      }),
    };
  }
  const age = found.last_event_age_seconds;
  if (found.events_per_minute <= 0 || age === null) {
    return { animated: false, label: t("нет событий в окне") };
  }
  return {
    animated: age <= LIVE_AGE_SECONDS,
    label: t("{rate}/мин · {age}", { rate: String(found.events_per_minute), age: ageText(age, t) }),
  };
}

/** The short caption of a link for a narrow counter: the rate and the age of its last event. */
export function linkShort(activity: HomeActivity | null, link: string, t: Translate): string {
  const found = activity?.links.find((item) => item.link === link);
  if (!found) return t("нет данных");
  if (failing(found)) {
    const ago = found.last_failure_age_seconds ?? 0;
    return t("сбой · {age}", { age: ago < 120 ? t("{count} с", { count: Math.round(ago) }) : t("{count} мин", { count: Math.round(ago / 60) }) });
  }
  const age = found.last_event_age_seconds;
  if (found.events_per_minute <= 0 || age === null) return t("нет событий");
  const when = age < 120 ? t("{count} с", { count: Math.round(age) }) : t("{count} мин", { count: Math.round(age / 60) });
  return t("{rate}/м · {age}", { rate: String(found.events_per_minute), age: when });
}

/** The activity as it is `elapsedSeconds` after it was counted: the ages grow, so a link whose
    events stopped goes still without a new reply. The rates describe the window of the reply. */
export function ageActivity(activity: HomeActivity, elapsedSeconds: number): HomeActivity {
  if (elapsedSeconds <= 0) return activity;
  const later = (age: number | null) => (age === null ? null : age + elapsedSeconds);
  return {
    ...activity,
    last_event_age_seconds: later(activity.last_event_age_seconds),
    links: activity.links.map((item) => ({
      ...item,
      last_event_age_seconds: later(item.last_event_age_seconds),
      last_failure_age_seconds: later(item.last_failure_age_seconds),
      last_success_age_seconds: later(item.last_success_age_seconds),
    })),
  };
}

/** The two lines of an event: its kind and what it says. */
export function eventLine(event: HomeEvent, t: Translate): { title: string; detail: string } {
  const change = event.to ? `${event.from ?? "—"} → ${event.to}` : "";
  const parts = [event.role, change, event.decision, event.outcome].filter((part): part is string => !!part);
  const detail = parts.length ? parts.join(" · ") : (event.ticket ?? event.batch_id ?? t("нет данных"));
  return { title: event.event, detail };
}

/** How long the runtime has run at `now`: "3ч 12м", "12м", "2д 4ч"; null without a start. */
export function uptimeText(startedAt: string | null | undefined, now: number, t: Translate): string | null {
  const started = startedAt ? Date.parse(startedAt) : Number.NaN;
  if (!Number.isFinite(started)) return null;
  const minutes = Math.max(0, Math.floor((now - started) / 60_000));
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  if (days) return t("{days}д {hours}ч", { days, hours });
  if (hours) return t("{hours}ч {minutes}м", { hours, minutes: minutes % 60 });
  return t("{minutes}м", { minutes });
}
