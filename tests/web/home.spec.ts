/* Home against the real console server: launch URL, cookie, CSP and the live WebSocket. */
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const base = () => process.env.CONSOLE_BASE_URL!;
const token = () => process.env.CONSOLE_TOKEN!;

const RU_BLOCKS = [/^Топология и живые потоки$/, /^Требует внимания$/, /^Здоровье$/, /^Контекст$/];
const EN_BLOCKS = [/^Topology and live flows$/, /^Requires attention$/, /^Health$/, /^Context$/];

async function watch(page: Page) {
  const errors: string[] = [];
  const requests: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => requests.push(request.url()));
  await page.addInitScript(() => {
    const violations: string[] = [];
    (window as unknown as { __csp: string[] }).__csp = violations;
    document.addEventListener("securitypolicyviolation", (event) =>
      violations.push(`${event.violatedDirective} ${event.blockedURI}`),
    );
  });
  return { errors, requests };
}

const blocks = (page: Page) => page.locator("#home h2");

test("the launch URL opens Home over the cookie and switches language in place", async ({ page, context }) => {
  const seen = await watch(page);
  await page.goto(`${base()}/?token=${token()}`);
  await expect(page).toHaveURL(`${base()}/#/?lang=ru`);
  const cookies = await context.cookies(base());
  const port = new URL(base()).port;
  expect(cookies.map(({ name, httpOnly, sameSite, path }) => ({ name, httpOnly, sameSite, path }))).toEqual([
    { name: `console_token_${port}`, httpOnly: true, sameSite: "Strict", path: "/" },
  ]);

  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected", { timeout: 60000 });
  await expect(blocks(page)).toHaveText(RU_BLOCKS);
  await expect(page.locator("#home h1")).toHaveText("Главная");
  await expect(page.locator("#home-context h3")).toHaveText([/Проект/, /Harness/, /Runtime store/, /Repo Map/, /Память/, /Наблюдение/]);
  await expect(page.locator(".ds-home-kpi-label").first()).toHaveText("Версия Harness");
  await expect(page.locator(".ds-home-kpi").first()).toHaveAttribute("href", "#/update-harness");
  await expect(page.locator("#health-ok")).toHaveText(/^\d+$/);
  await expect(page.locator("#problem-count")).toHaveText(/^\d+ \/ \d+$/);
  await expect(page.locator("html")).toHaveAttribute("lang", "ru");

  await page.evaluate(() => {
    (window as unknown as { __marker: number }).__marker = 1;
  });
  await page.locator("#language-toggle").click();
  await expect(blocks(page)).toHaveText(EN_BLOCKS);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("navigation", { name: "Console sections" })).toBeVisible();
  await page.locator("#language-toggle").click();
  await expect(blocks(page)).toHaveText(RU_BLOCKS);
  expect(await page.evaluate(() => (window as unknown as { __marker?: number }).__marker)).toBe(1);

  expect(await page.evaluate(() => (window as unknown as { __csp: string[] }).__csp)).toEqual([]);
  expect(seen.errors).toEqual([]);
  expect(seen.requests.filter((url) => !url.startsWith(`${base()}/`))).toEqual([]);
  expect(page.url()).not.toContain(token());
});

test("a wrong token answers 401 and sets no cookie", async ({ page, context }) => {
  const response = await page.goto(`${base()}/?token=wrong`);
  expect(response?.status()).toBe(401);
  expect(await context.cookies(base())).toEqual([]);
});

test("the Harness version tile opens the update page", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${base()}/?token=${token()}`);
  await page.locator(".ds-home-kpi").first().click();
  await expect(page).toHaveURL(/#\/update-harness/);
});

for (const [width, height] of [[1440, 900], [1920, 1080]] as const) {
  test(`Home fills ${width}x${height} without a page scroll: the topology takes the free height`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`${base()}/?token=${token()}`);
    await expect(blocks(page)).toHaveCount(4);
    const fit = await page.evaluate(() => {
      const root = document.scrollingElement!;
      const main = document.querySelector("main") as HTMLElement;
      const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
      const column = box(".ds-home-main");
      const aside = box(".ds-home-aside");
      return {
        ovY: root.scrollHeight - root.clientHeight,
        ovX: root.scrollWidth - root.clientWidth,
        main: main.scrollHeight - main.clientHeight,
        // The KPI strip, the topology and the cards under it fill the column to its bottom.
        gap: Math.round(column.bottom - box(".ds-home-sub").bottom),
        aside: Math.round(aside.bottom - box("#home-context").bottom),
        bottom: Math.round(main.getBoundingClientRect().bottom - column.bottom),
        topo: Math.round(box(".ds-home-topo").height),
      };
    });
    expect(fit).toMatchObject({ ovY: 0, ovX: 0, main: 0, gap: 0, aside: 0, bottom: 0 });
    expect(fit.topo).toBeGreaterThan(300);
  });
}

for (const width of [1440, 390]) {
  test(`Home and its recent tasks fit ${width} px without horizontal overflow`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${base()}/?token=${token()}`);
    await expect(blocks(page)).toHaveCount(4);
    const overflow = await page.evaluate(() => {
      const main = document.querySelector("main") as HTMLElement;
      const rows = [...document.querySelectorAll<HTMLElement>("#home-tasks .ds-home-task, .ds-home-route")];
      return {
        page: document.documentElement.scrollWidth - window.innerWidth,
        main: main.scrollWidth - main.clientWidth,
        rows: rows.filter((row) => row.scrollWidth > row.clientWidth + 1).length,
      };
    });
    expect(overflow).toEqual({ page: 0, main: 0, rows: 0 });
  });

  test(`Home health areas stay inside their frame at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${base()}/?token=${token()}`);
    await expect(page.locator("#home-areas .ds-home-area").first()).toBeVisible();
    const fit = await page.evaluate(() => {
      const panel = document.getElementById("home-health")!;
      const right = panel.getBoundingClientRect().right;
      const rows = [...document.querySelectorAll<HTMLElement>("#home-areas .ds-home-area")];
      return {
        overflowing: [panel, ...rows].filter((box) => box.scrollWidth > box.clientWidth + 1).length,
        outside: rows.filter((row) => row.getBoundingClientRect().right > right + 0.5).length,
        strip: document.querySelector(".ds-home-strip")!.getBoundingClientRect().height,
      };
    });
    expect(fit).toEqual({ overflowing: 0, outside: 0, strip: 6 });
  });
}
