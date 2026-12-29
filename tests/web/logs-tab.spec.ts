/* «Логи» of Orchestration in a real browser (#1714): with 64-digit Saga ids the rows, the unfolded
   JSON and both lists keep their own space at every window size, every row button takes a click, and
   the list follows new events until the reader scrolls up. DOM geometry only; no screenshots
   (ADR 0029). */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const ORCHESTRATION = JSON.stringify(read("orch-snapshot.json"));
const STEPS = ["build_bundle", "prepare_env", "run_stages", "collect_evidence", "cleanup"];
const saga = (n: number) => n.toString(16).padStart(4, "0").repeat(16);

function sagaEvent(seq: number, sagaId: string, step: string, event: string): Body {
  const stamp = new Date(Date.UTC(2026, 11, 29, 9, 0, seq)).toISOString();
  return {
    seq, timestamp: stamp, level: "Debug", source_context: "harness.runtime.saga.step", message: `saga step ${event}`, source: "runtime",
    correlation_id: sagaId, saga_id: sagaId, step_id: `${sagaId}:qa:${step}`, epic_id: null, batch_id: null, dispatch_id: null, ticket: null,
    properties: { event: `saga.step_${event}`, step_name: step, contour: "qa_run", attempt: 1, operation: "qa.run" },
  };
}

/** Eight Sagas of five steps, a warning and an error after each Saga. */
function backlog(): Body[] {
  const entries: Body[] = [];
  for (let n = 1; n <= 8; n += 1) {
    for (const step of STEPS) {
      for (const event of ["started", "completed"]) entries.push(sagaEvent(entries.length + 1, saga(n), step, event));
    }
    for (const level of ["Warning", "Error"]) {
      entries.push({ ...sagaEvent(entries.length + 1, saga(n), "cleanup", "completed"), level, saga_id: null, step_id: null, message: `${level} of the runtime`, properties: { exception: "RuntimeError: exploded" } });
    }
  }
  return entries;
}

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

/** Opens the tab with the backlog; the result sends further entries to the open stream. */
async function open(page: Page, width: number, height: number) {
  const entries = backlog();
  let push: (extra: Body[]) => void = () => undefined;
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const { id, type } = JSON.parse(String(message)) as Body;
      if (type === "home.snapshot") send(ws, { id, type, cached: true, age_seconds: 3, snapshot: HOME });
      else if (type === "orchestration.snapshot") {
        send(ws, { id, type, snapshot_id: 1, text: ORCHESTRATION, next: ORCHESTRATION.length, done: true, cached: false, age_seconds: 0 });
      } else if (type === "decisions.snapshot") send(ws, { id, type, snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      else if (type === "job.catalog") send(ws, { id, type, commands: [], cancel_reason: "" });
      else if (type === "job.list") send(ws, { id, type, jobs: [] });
      else if (type === "logs.subscribe") {
        push = (extra) => send(ws, { id, type, kind: "entries", cursor: entries.length + extra.length, dropped: 0, entries: extra });
        send(ws, { id, type, kind: "state", cursor: entries.length, paused: false, runtime_source: "available", runtime_reason: null });
        send(ws, { id, type, kind: "entries", cursor: entries.length, dropped: 0, entries });
      }
    });
  });
  await page.setViewportSize({ width, height });
  await page.goto(`${base()}/#/orchestration?tab=logs&batch=`);
  await expect(page.locator("#orch-logs-list .ds-orch-log-row")).toHaveCount(entries.length);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  return (extra: Body[]) => push(extra);
}

/** Rows whose content reaches into the next row, and boxes wider than the panel that holds them. */
const collisions = (page: Page) =>
  page.evaluate(() => {
    const rows = [...document.querySelectorAll<HTMLElement>("#orch-logs-list .ds-orch-log-row")];
    const overlapping = rows.filter((row, index) => {
      const next = rows[index + 1];
      const bottom = row.querySelector(".ds-orch-log-content")!.getBoundingClientRect().bottom;
      return next !== undefined && bottom > next.getBoundingClientRect().top + 0.5;
    });
    const stream = document.querySelector<HTMLElement>("#orch-logs-stream")!;
    const edge = stream.getBoundingClientRect().right;
    const wide = [...stream.querySelectorAll<HTMLElement>("h2, .ds-orch-filter-chip, .ds-orch-rnode, .ds-orch-log-main > *")].filter(
      (element) => element.getBoundingClientRect().right > edge + 0.5,
    );
    return { overlapping: overlapping.map((row) => row.dataset.seq), wide: wide.map((element) => element.className) };
  });

const height = (page: Page, selector: string) => page.locator(selector).evaluate((element) => element.clientHeight);
const fromEnd = (page: Page) =>
  page.locator("#orch-logs-list").evaluate((list) => Math.round(list.scrollHeight - list.scrollTop - list.clientHeight));

for (const [width, windowHeight] of [[1654, 899], [1440, 900], [1024, 768], [390, 844]] as const) {
  test(`rows, JSON and both lists keep their space at ${width}x${windowHeight}`, async ({ page }) => {
    await open(page, width, windowHeight);
    expect(await collisions(page)).toEqual({ overlapping: [], wide: [] });
    expect(await height(page, "#orch-logs-list")).toBeGreaterThan(120);
    expect(await height(page, "#orch-logs-saga-list")).toBeGreaterThan(90);

    // A plain click: Playwright refuses it when another element covers the button.
    await page.locator(`[data-saga="${saga(3)}"]`).click();
    await expect(page.locator("#orch-logs-list .ds-orch-log-row")).toHaveCount(10);
    await expect(page.locator('#orch-logs-stage-strip [data-status="ok"]')).toHaveCount(STEPS.length);
    const row = page.locator("#orch-logs-list .ds-orch-log-row").nth(3);
    await row.getByRole("button", { name: "JSON" }).click();
    await expect(row.locator(".ds-orch-log-pre")).toContainText('"step_name": "prepare_env"');
    expect(await collisions(page)).toEqual({ overlapping: [], wide: [] });
    expect(await height(page, "#orch-logs-list")).toBeGreaterThan(120);
    await page.locator("#orch-logs-list .ds-orch-log-row").nth(4).getByRole("button", { name: "JSON" }).click();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}

test("the list follows new events until the reader scrolls up", async ({ page }) => {
  const push = await open(page, 1440, 900);
  const rows = page.locator("#orch-logs-list .ds-orch-log-row");
  const count = await rows.count();
  const follow = page.locator("#orch-logs-follow");
  expect(await fromEnd(page)).toBeLessThanOrEqual(1);
  await expect(follow).toHaveCount(0);

  push([sagaEvent(count + 1, saga(9), "build_bundle", "started")]);
  await expect(rows).toHaveCount(count + 1);
  expect(await fromEnd(page)).toBeLessThanOrEqual(1);

  await page.locator("#orch-logs-list").evaluate((list) => list.scrollTo({ top: 0 }));
  await expect(follow).toBeVisible();
  push([sagaEvent(count + 2, saga(9), "build_bundle", "completed")]);
  await expect(rows).toHaveCount(count + 2);
  expect(await page.locator("#orch-logs-list").evaluate((list) => list.scrollTop)).toBe(0);

  await follow.click();
  await expect(follow).toHaveCount(0);
  expect(await fromEnd(page)).toBeLessThanOrEqual(1);
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`the filled tab has no WCAG 2.1 AA violation in the ${colorScheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await open(page, 1440, 900);
    await page.locator("#orch-logs-list .ds-orch-log-row").last().getByRole("button", { name: "JSON" }).click();
    const result = await new AxeBuilder({ page }).include("#orch-logs-panel").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((node) => node.target.join(" ")).slice(0, 5).join(", ")}`)).toEqual([]);
  });
}
