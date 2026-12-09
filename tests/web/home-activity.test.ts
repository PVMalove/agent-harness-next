import { describe, expect, test } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  LINKS,
  LIVE_AGE_SECONDS,
  ageActivity,
  ageText,
  eventLine,
  linkFailing,
  linkShort,
  linkState,
  uptimeText,
} from "../../harness/console/frontend/src/routes/homeActivity";
import { translate } from "../../harness/console/frontend/src/i18n";
import type { HomeActivity } from "../../harness/console/frontend/src/ws/types";

const ru = (text: string, values?: Readonly<Record<string, string | number>>) => translate("ru", text, values);
const en = (text: string, values?: Readonly<Record<string, string | number>>) => translate("en", text, values);

const activity = (links: HomeActivity["links"]): HomeActivity => ({
  window_seconds: 300,
  events_per_minute: 1.2,
  links,
  last_event_age_seconds: 4,
  events_total_window: 6,
});

describe("the state of a contour link", () => {
  test("no activity at all: static and without numbers", () => {
    expect(linkState(null, "typed", ru)).toEqual({ animated: false, label: "нет данных" });
    expect(linkState(activity([]), "typed", ru)).toEqual({ animated: false, label: "нет данных" });
  });

  test("events flowing: animated, with the counter and the age", () => {
    const flowing = activity([{ link: "typed", events_per_minute: 1.2, last_event_age_seconds: 4.4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    expect(linkState(flowing, "typed", ru)).toEqual({ animated: true, label: "1.2/мин · 4 с назад" });
    expect(linkState(flowing, "typed", en)).toEqual({ animated: true, label: "1.2/min · 4 s ago" });
  });

  test("the age threshold is one constant: at it the link still moves, one second later it does not", () => {
    const at = activity([{ link: "write", events_per_minute: 0.2, last_event_age_seconds: LIVE_AGE_SECONDS, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    const after = activity([{ link: "write", events_per_minute: 0.2, last_event_age_seconds: LIVE_AGE_SECONDS + 1, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    expect(linkState(at, "write", ru).animated).toBe(true);
    expect(linkState(after, "write", ru).animated).toBe(false);
  });

  test("an old last event is shown in minutes and does not animate", () => {
    const old = activity([{ link: "audit", events_per_minute: 0.2, last_event_age_seconds: 150, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    expect(linkState(old, "audit", ru)).toEqual({ animated: false, label: "0.2/мин · 3 мин назад" });
  });

  test("a link without events in the window says so and stays static", () => {
    const idle = activity([{ link: "launch", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    expect(linkState(idle, "launch", ru)).toEqual({ animated: false, label: "нет событий в окне" });
  });

  test("a link counts only its own entry", () => {
    const flowing = activity([
      { link: "typed", events_per_minute: 3, last_event_age_seconds: 1, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
      { link: "launch", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    ]);
    expect(linkState(flowing, "launch", ru).animated).toBe(false);
    expect(linkState(flowing, "typed", ru).animated).toBe(true);
  });
});

describe("the line of a recent event", () => {
  test("names the batch or ticket and the state change", () => {
    expect(
      eventLine({ seq: 3, observed_at: "t", event: "dispatch.transition", batch_id: "b-1", ticket: null, dispatch_id: "d-9", role: "developer", from: "queued", to: "working", decision: null, outcome: null }, ru),
    ).toEqual({ title: "dispatch.transition", detail: "developer · queued → working" });
    expect(
      eventLine({ seq: 4, observed_at: "t", event: "qa.run", batch_id: "b-1", ticket: null, dispatch_id: "d-9", role: null, from: null, to: null, decision: null, outcome: "passed" }, ru),
    ).toEqual({ title: "qa.run", detail: "passed" });
  });
});

describe("the age of an event", () => {
  test("seconds under two minutes, minutes after, in both languages", () => {
    expect(ageText(4.4, ru)).toBe("4 с назад");
    expect(ageText(119, ru)).toBe("119 с назад");
    expect(ageText(150, ru)).toBe("3 мин назад");
    expect(ageText(150, en)).toBe("3 min ago");
  });

  test("the ages grow with the time since the reply; no event stays no event; the rates stay", () => {
    const counted = activity([
      { link: "typed", events_per_minute: 1.2, last_event_age_seconds: 4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
      { link: "launch", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    ]);
    const later = ageActivity(counted, 30);
    expect(later.last_event_age_seconds).toBe(34);
    expect(later.links).toEqual([
      { link: "typed", events_per_minute: 1.2, last_event_age_seconds: 34, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
      { link: "launch", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    ]);
    expect(ageActivity(counted, 0)).toBe(counted);
  });

  test("a link that saw its last event a minute ago stops moving without a new reply", () => {
    const counted = activity([{ link: "typed", events_per_minute: 1.2, last_event_age_seconds: 4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]);
    expect(linkState(ageActivity(counted, LIVE_AGE_SECONDS - 4), "typed", ru).animated).toBe(true);
    expect(linkState(ageActivity(counted, LIVE_AGE_SECONDS - 3), "typed", ru).animated).toBe(false);
  });
});

describe("the links of the contour", () => {
  test("are exactly the links the server schema names", () => {
    const schema = JSON.parse(
      readFileSync(resolve(process.cwd(), "../backend/api/ws-schema.json"), "utf-8"),
    ) as { $defs: { LinkActivityPayload: { properties: { link: { enum: string[] } } } } };
    expect([...LINKS]).toEqual(schema.$defs.LinkActivityPayload.properties.link.enum);
  });
});

describe("the short caption of a link (the topology counters)", () => {
  test("no data, no events, and the rate with the age in both languages", () => {
    expect(linkShort(null, "typed", ru)).toBe("нет данных");
    expect(linkShort(activity([{ link: "typed", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null }]), "typed", ru)).toBe("нет событий");
    const counted = activity([
      { link: "typed", events_per_minute: 1.2, last_event_age_seconds: 4.4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
      { link: "write", events_per_minute: 0.2, last_event_age_seconds: 200, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    ]);
    expect(linkShort(counted, "typed", ru)).toBe("1.2/м · 4 с");
    expect(linkShort(counted, "write", ru)).toBe("0.2/м · 3 мин");
    expect(linkShort(counted, "typed", en)).toBe("1.2/m · 4 s");
  });
});

describe("a failing link", () => {
  const entry = (failure: number | null, success: number | null) =>
    activity([
      {
        link: "launch",
        events_per_minute: 0.4,
        last_event_age_seconds: Math.min(failure ?? 999, success ?? 999),
        failures_in_window: failure === null ? 0 : 2,
        last_failure_age_seconds: failure,
        last_success_age_seconds: success,
      },
    ]);

  test("fails when its last failure is newer than its last success, and then does not move", () => {
    expect(linkFailing(entry(5, 40), "launch")).toBe(true);
    expect(linkFailing(entry(5, null), "launch")).toBe(true);
    expect(linkFailing(entry(40, 5), "launch")).toBe(false);
    expect(linkFailing(entry(null, 5), "launch")).toBe(false);
    expect(linkFailing(null, "launch")).toBe(false);
    expect(linkState(entry(5, 40), "launch", ru)).toEqual({ animated: false, label: "сбой · 2 в окне · 5 с назад" });
    expect(linkState(entry(5, 40), "launch", en)).toEqual({ animated: false, label: "failure · 2 in window · 5 s ago" });
    expect(linkShort(entry(150, null), "launch", ru)).toBe("сбой · 3 мин");
    expect(linkShort(entry(150, null), "launch", en)).toBe("failure · 3 min");
  });

  test("the ages of the failure and the success grow together, so the verdict stays", () => {
    const later = ageActivity(entry(5, 40), 30);
    expect(later.links[0]).toMatchObject({ last_failure_age_seconds: 35, last_success_age_seconds: 70 });
    expect(linkFailing(later, "launch")).toBe(true);
  });
});

describe("the runtime uptime", () => {
  const now = Date.parse("2026-11-25T13:47:30Z");

  test("hours and minutes, minutes alone, days and hours, in both languages", () => {
    expect(uptimeText("2026-11-25T10:35:11+00:00", now, ru)).toBe("3ч 12м");
    expect(uptimeText("2026-11-25T10:35:11+00:00", now, en)).toBe("3h 12m");
    expect(uptimeText("2026-11-25T13:40:00Z", now, ru)).toBe("7м");
    expect(uptimeText("2026-11-23T09:00:00Z", now, ru)).toBe("2д 4ч");
  });

  test("no start, an unreadable one or a clock behind the start never makes a number up", () => {
    expect(uptimeText(null, now, ru)).toBeNull();
    expect(uptimeText("not a time", now, ru)).toBeNull();
    expect(uptimeText("2026-11-25T14:00:00Z", now, ru)).toBe("0м");
  });
});
