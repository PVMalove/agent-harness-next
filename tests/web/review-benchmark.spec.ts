/* The «Review benchmark» section (ADR 0055) in a browser over a mocked socket: the metrics of the
   runs, the comparison with a refusal that shows no number, and both languages. The last test asks
   the real console server. DOM only, no screenshots. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const token = () => process.env.CONSOLE_TOKEN!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const RUNS = read("review-benchmark-runs.json");
const COMPARE = read("review-benchmark-compare.json");
const OLD_CORPUS = "20261226T080000Z-1111aaaa";
const REFUSED = {
  state: "refused",
  reasons: [{ field: "corpus_version", baseline: "0.9.0", variant: "1.0.0" }],
  provisional: false,
  metrics: null,
  categories: null,
  macro_average: null,
  usage: null,
};

async function mockSocket(page: Page) {
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const { id, type } = request;
      const send = (body: Body) => ws.send(JSON.stringify({ v: 1, id, type, ok: true, ...body }));
      const paged = (value: unknown, cache: Body = {}) => {
        const text = JSON.stringify(value);
        send({ snapshot_id: 1, text, next: text.length, done: true, ...cache });
      };
      if (type === "home.snapshot") send({ cached: false, age_seconds: 0, snapshot: HOME });
      else if (type === "review_benchmark.snapshot") paged(RUNS, { cached: false, age_seconds: 0 });
      else if (type === "review_benchmark.compare") {
        const { baseline, variant } = request;
        paged(baseline === OLD_CORPUS ? { baseline, variant, ...REFUSED } : COMPARE);
      } else if (type === "decisions.snapshot") send({ snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      else if (type === "job.catalog") send({ commands: [], cancel_reason: "" });
      else if (type === "job.list") send({ jobs: [] });
    });
  });
}

test("review benchmark: the menu opens the runs with the metrics of the selected one", async ({ page }) => {
  await mockSocket(page);
  await page.goto(`${base()}/#/`);
  await page.getByRole("navigation").getByRole("link", { name: "Review benchmark" }).click();
  await expect(page.locator("#benchmark-runs [data-run]")).toHaveCount(5, { timeout: 20000 });
  await expect(page.locator('#benchmark-metrics [data-metric="recall"] td').first()).toHaveText(/50\s%/);
  await page.locator(`[data-run="${OLD_CORPUS}"]`).first().click();
  await expect(page.locator("#benchmark-incomplete")).toContainText("1 из 12");
  await expect(page.locator("#benchmark-report")).toHaveAttribute("data-run", OLD_CORPUS);
});

test("review benchmark: another corpus version is refused and no metric is shown", async ({ page }) => {
  await mockSocket(page);
  await page.goto(`${base()}/#/review-benchmark`);
  await page.getByRole("tab", { name: /Сравнение/ }).click();
  await expect(page.locator("#benchmark-comparison")).toBeVisible({ timeout: 20000 });
  await page.locator("#benchmark-baseline").selectOption(OLD_CORPUS);
  await expect(page.locator("#benchmark-refused")).toContainText("нельзя сравнивать");
  await expect(page.locator('[data-reason="corpus_version"]')).toContainText("0.9.0");
  await expect(page.locator("#benchmark-comparison")).toHaveCount(0);
});

test("review benchmark: English has no Russian text on any tab", async ({ page }) => {
  await mockSocket(page);
  await page.goto(`${base()}/#/review-benchmark?lang=en`);
  const tabs = page.locator("#benchmark-tabs [role=tab]");
  await expect(tabs.first()).toBeVisible({ timeout: 20000 });
  for (let index = 0; index < (await tabs.count()); index++) {
    await tabs.nth(index).click();
    await expect(page.locator("#benchmark-metrics, #benchmark-comparison").first()).toBeVisible();
    expect(await page.locator("main#content").innerText()).not.toMatch(/[а-яё]/i);
  }
});

test("review benchmark: the real server serves a project without runs", async ({ page }) => {
  await page.goto(`${base()}/?token=${token()}`);
  await page.goto(`${base()}/#/review-benchmark`);
  await expect(page.locator("#benchmark-empty")).toContainText("review-benchmark", { timeout: 20000 });
});
