/* The «Review benchmark» section (ADR 0055) in a browser over a mocked socket: the metrics of the
   runs, the comparison with a refusal that shows no number, the human decision and both languages. The last test asks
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
const FINDINGS = read("review-benchmark-findings.json") as Body & { findings: Body[] };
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

/** The server of the section; a decision is stored in `findings`, as the command does. */
async function mockSocket(page: Page) {
  const started: Body[] = [];
  let findings = FINDINGS;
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
      } else if (type === "review_benchmark.findings") paged(findings);
      else if (type === "job.start") {
        const values = request.values as Record<string, string>;
        started.push(values);
        const decision = { verdict: values.verdict, adjudicated_by: values.by, adjudicated_at: "2026-12-28", rationale: values.rationale };
        findings = { ...findings, findings: findings.findings.map((item) => (item.finding_id === values.finding ? { ...item, decision } : item)) };
        const text = `${JSON.stringify({ run_id: values.run, finding_id: values.finding, result: "changed", reason: null, message: "", replaced: false, adjudications_sha256: "" })}\n`;
        send({
          job: {
            id: "job-1", command_id: request.command_id, mutating: true, phase: "completed", cursor: 1, done: true, truncated: false,
            returncode: 0, error: "", output: [{ channel: "stdout", text }],
          },
        });
      } else if (type === "decisions.snapshot") send({ snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      else if (type === "job.catalog") send({ commands: [], cancel_reason: "" });
      else if (type === "job.list") send({ jobs: [] });
    });
  });
  return started;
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

test("review benchmark: a human decides a disputed finding with the keyboard", async ({ page }) => {
  const started = await mockSocket(page);
  await page.goto(`${base()}/#/review-benchmark`);
  await page.locator(`[data-run="${String(COMPARE.baseline)}"]`).first().click({ timeout: 20000 });
  await page.getByRole("tab", { name: /Адъюдикация/ }).click();
  await page.locator('#benchmark-findings [data-finding="f-disputed"]').click();
  await expect(page.locator("#benchmark-submit")).toBeDisabled();
  await page.getByRole("radio", { name: /confirmed-FP/ }).focus();
  await page.keyboard.press("Space");
  await page.getByLabel("Кто решает").fill("lotsmanova");
  await page.getByLabel("Обоснование").fill("Repro нет");
  await page.keyboard.press("Tab");
  await expect(page.locator("#benchmark-submit")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#benchmark-notice")).toContainText("решение записано");
  await expect(page.locator("#benchmark-findings [data-finding]")).toHaveCount(1);
  expect(started).toEqual([
    {
      run: COMPARE.baseline,
      finding: "f-disputed",
      verdict: "confirmed-FP",
      by: "lotsmanova",
      rationale: "Repro нет",
      expected: FINDINGS.adjudications_sha256,
    },
  ]);
});

for (const [width, height] of [[1920, 1080], [1440, 900], [390, 844]] as const) {
  test(`review benchmark: the adjudication form is reachable at ${width}x${height} without a sideways scroll`, async ({ page }) => {
    await mockSocket(page);
    await page.setViewportSize({ width, height });
    await page.goto(`${base()}/#/review-benchmark`);
    await page.locator(`[data-run="${String(COMPARE.baseline)}"]`).first().click({ timeout: 20000 });
    await page.getByRole("tab", { name: /Адъюдикация/ }).click();
    await page.locator("#benchmark-submit").scrollIntoViewIfNeeded();
    await expect(page.locator("#benchmark-submit")).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width > 900) expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= innerHeight)).toBe(true);
  });
}

test("review benchmark: English has no Russian text on any tab", async ({ page }) => {
  await mockSocket(page);
  await page.goto(`${base()}/#/review-benchmark?lang=en`);
  const tabs = page.locator("#benchmark-tabs [role=tab]");
  await expect(tabs.first()).toBeVisible({ timeout: 20000 });
  for (let index = 0; index < (await tabs.count()); index++) {
    await tabs.nth(index).click();
    await expect(page.locator("#benchmark-metrics, #benchmark-comparison, #benchmark-finding").first()).toBeVisible();
    // The texts of a finding are data: they stay in the language of the reviewer.
    const text = await page.locator("main#content").evaluate((main) => {
      const copy = main.cloneNode(true) as HTMLElement;
      for (const data of copy.querySelectorAll(".ds-rb-block p, #benchmark-findings .ds-rb-row-title")) data.remove();
      return copy.textContent ?? "";
    });
    expect(text).not.toMatch(/[а-яё]/i);
  }
});

test("review benchmark: the real server serves a project without runs", async ({ page }) => {
  await page.goto(`${base()}/?token=${token()}`);
  await page.goto(`${base()}/#/review-benchmark`);
  await expect(page.locator("#benchmark-empty")).toContainText("review-benchmark", { timeout: 20000 });
});
