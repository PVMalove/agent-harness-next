/* The FMEA screen (v4 R9) in a browser over a mocked socket: every tab fits the window at
   1440x900 and 1920x1080 in both themes, a catalog of 68 failure modes scrolls inside its list,
   a trigger opens its card and a domain bar filters the catalog. DOM only, no screenshots. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

type Body = Record<string, unknown>;
type Entry = Record<string, unknown> & { id: string; title: string; domain: string };

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const FMEA = read("fmea-snapshot.json");

/** The fixture's entries repeated to the 68 of the shipped catalog, each with its own id and slug. */
function fullCatalog(): Body {
  const entries = FMEA.entries as Entry[];
  const many = Array.from({ length: 68 }, (_, index) => {
    const entry = entries[index % entries.length]!;
    if (index < entries.length) return entry;
    const suffix = String(index).padStart(2, "0");
    return { ...entry, id: `${entry.id.slice(0, -2)}${suffix}`, title: `${entry.title}-${suffix}` };
  });
  const domains = (FMEA.domains as { id: string }[]).map((domain) => ({ id: domain.id, count: many.filter((entry) => entry.domain === domain.id).length }));
  return { ...FMEA, entries: many, domains };
}

async function mockSocket(page: Page, snapshot: Body = FMEA) {
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const { id, type } = JSON.parse(String(message)) as { id: unknown; type: string };
      const send = (body: Body) => ws.send(JSON.stringify({ v: 1, id, type, ok: true, ...body }));
      if (type === "home.snapshot") send({ cached: false, age_seconds: 0, snapshot: HOME });
      else if (type === "fmea.snapshot") {
        const text = JSON.stringify(snapshot);
        send({ snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      } else if (type === "decisions.snapshot") send({ snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      else if (type === "job.catalog") send({ commands: [], cancel_reason: "" });
      else if (type === "job.list") send({ jobs: [] });
    });
  });
}

const overflow = (page: Page) =>
  page.evaluate(() => {
    const root = document.scrollingElement!;
    return { ovY: root.scrollHeight - innerHeight, ovX: root.scrollWidth - innerWidth };
  });

for (const scheme of ["light", "dark"] as const) {
  for (const [width, height] of [[1440, 900], [1920, 1080]] as const) {
    test(`fmea at ${width}x${height} (${scheme}): every tab fits the window, the catalog scrolls inside its list`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await mockSocket(page, fullCatalog());
      await page.goto(`${base()}/#/fmea`);
      await expect(page.locator("#fmea-list [data-fmea]")).toHaveCount(68, { timeout: 20000 });
      await page.evaluate(() => document.fonts.ready.then(() => undefined));
      const tabs = page.locator("#fmea-tabs [role=tab]");
      await expect(tabs).toHaveCount(3);
      for (let index = 0; index < 3; index++) {
        await tabs.nth(index).click();
        expect(await overflow(page), `tab ${index + 1}`).toEqual({ ovY: 0, ovX: 0 });
      }
      await tabs.first().click();
      const list = await page.locator("#fmea-list").evaluate((node) => ({
        overflow: getComputedStyle(node).overflowY,
        scrolls: node.scrollHeight > node.clientHeight,
        bottom: node.getBoundingClientRect().bottom,
      }));
      expect(list).toMatchObject({ overflow: "auto", scrolls: true });
      expect(list.bottom).toBeLessThanOrEqual(height);
    });
  }
}

test("fmea: a trigger opens its card and a domain bar filters the catalog", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockSocket(page);
  await page.goto(`${base()}/#/fmea`);
  await expect(page.locator("#fmea-detail")).toHaveAttribute("data-fmea", "git-timeout", { timeout: 20000 });

  await page.getByRole("tab", { name: /Контур срабатываний/ }).click();
  await expect(page.locator("#fmea-trigger-list [data-trigger]")).toHaveCount(5);
  await expect(page.locator('#fmea-trigger-list [data-trigger="no-fmea"]')).toBeDisabled();
  await expect(page.locator("#fmea-trigger-list [data-trigger]").first()).toBeDisabled();
  await page.locator('#fmea-trigger-list [data-trigger="hook-branch-name"]').first().click();
  await expect(page.getByRole("tab", { name: /Каталог отказов/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("#fmea-detail")).toHaveAttribute("data-fmea", "hook-branch-name");

  await page.getByRole("tab", { name: /Целостность/ }).click();
  await expect(page.locator("#fmea-integrity [data-check]")).toHaveCount(4);
  await page.locator('[data-jump-domain="qa"]').click();
  await expect(page.locator('[data-domain="qa"]')).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#fmea-list [data-fmea]")).toHaveCount(1);
  await expect(page.locator("#fmea-list [data-fmea]")).toHaveAttribute("data-fmea", "qa-evidence-missing");
});

test("fmea: the arrow keys walk the catalog and the search narrows it", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockSocket(page);
  await page.goto(`${base()}/#/fmea`);
  const first = page.locator('#fmea-list [data-fmea="git-timeout"]');
  await expect(first).toBeVisible({ timeout: 20000 });
  await first.focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.locator("#fmea-detail")).toHaveAttribute("data-fmea", "hook-branch-name");
  await expect(page.locator('#fmea-list [data-fmea="hook-branch-name"]')).toBeFocused();
  await page.locator("#fmea-search").fill("stats");
  await expect(page.locator("#fmea-list [data-fmea]")).toHaveCount(1);
  await expect(page.locator("#fmea-shown")).toHaveText("1 из 6");
});
