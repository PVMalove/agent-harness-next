/* Harness (v4 R10) in the real build over a mocked socket: the summary cards, the three pill
   tabs, the attention signals, the soft cleanup bound to the shown plan's digest, the command
   catalog, and the page at 1440 and 390 px without horizontal overflow. Mockup:
   docs/rfc/web-console-v4.html, screen «Harness». DOM assertions only (ADR 0029). */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const CATALOG = read("job-catalog.json");
const OVERVIEW = read("harness-overview.json");
const MAINTENANCE = read("harness-maintenance.json");

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

async function mockSocket(page: Page) {
  const starts: Body[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const id = request.id;
      if (request.type === "home.snapshot") {
        send(ws, { id, type: "home.snapshot", cached: true, age_seconds: 3, snapshot: HOME });
      } else if (request.type === "harness.overview") {
        send(ws, { id, type: "harness.overview", cached: true, age_seconds: 3, ...OVERVIEW });
      } else if (request.type === "harness.maintenance") {
        const text = JSON.stringify(MAINTENANCE);
        send(ws, { id, type: "harness.maintenance", snapshot_id: 2, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      } else if (request.type === "job.catalog") {
        send(ws, { id, type: "job.catalog", ...CATALOG });
      } else if (request.type === "job.list") {
        send(ws, { id, type: "job.list", jobs: [] });
      } else if (request.type === "job.start") {
        starts.push(request);
      }
    });
  });
  return starts;
}

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.clock.setFixedTime(new Date("2026-11-05T10:41:00Z"));
  await page.goto(`${base()}/#/harness`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator("#harness-installed")).toHaveText("2.0.0");
  await expect(page.locator("#harness-install .ds-hx-item")).toHaveCount(5);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

test("the overview shows the server's facts and the cleanup is bound to the shown plan", async ({ page }) => {
  const starts = await mockSocket(page);
  await open(page, 1440);
  await expect(page.locator("main [role=tablist]").first().getByRole("tab")).toHaveText([/^1Обзор и контур/, /^2Инфраструктура/, /^3Обслуживание и команды/]);
  await expect(page.locator("#harness-attention [data-signal]")).toHaveCount(3);
  await expect(page.locator("#harness-loop .ds-hx-node")).toHaveCount(6);
  await page.getByRole("tab", { name: /Инфраструктура/ }).click();
  await expect(page.locator("#harness-adapters [data-adapter]")).toHaveCount(3);
  await expect(page.locator("#harness-engine-line")).toHaveText("docker · 27.4.1 · rootless · cgroup v2 · systemd");
  await page.getByRole("tab", { name: /Обслуживание/ }).click();
  await expect(page.locator("#harness-kpi-cleanup")).toContainText("hard +40.0 MiB");
  await expect(page.locator("#harness-commands [data-command]")).toHaveCount(20);
  await page.getByRole("button", { name: "Очистить (soft)…" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("cleanup-apply");
  await dialog.getByRole("button", { name: "Запустить" }).click();
  await expect.poll(() => starts.length).toBe(1);
  const soft = (MAINTENANCE.maintenance as Record<string, Body>).soft!;
  expect(starts[0]).toMatchObject({ command_id: "cleanup-apply", confirmed: true, plan_digest: soft.digest });
});

for (const width of [1440, 390]) {
  test(`harness at ${width} px`, async ({ page }) => {
    await mockSocket(page);
    await open(page, width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    // The installation rows stay one line each, and no overview island overflows its frame sideways.
    const rows = await page.locator("#harness-install .ds-hx-item").evaluateAll((items) =>
      items.map((item) => Math.round(item.getBoundingClientRect().height)),
    );
    expect(Math.max(...rows)).toBeLessThanOrEqual(width > 600 ? 48 : 112);
    const wide = await page.evaluate(() =>
      [...document.querySelectorAll("#harness-tab-overview .ds-panel, #harness-kpis")]
        .filter((box) => box.scrollWidth > box.clientWidth + 1)
        .map((box) => box.className),
    );
    expect(wide).toEqual([]);
  });
}
