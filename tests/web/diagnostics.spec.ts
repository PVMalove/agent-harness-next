/* Diagnostics in the real build over a mocked socket: the health report arrives in several
   snapshot pages, the list filters and selects, the export downloads under the real CSP, a fix
   job's report replaces the view, and the page fits 1440 and 390 px without horizontal overflow.

   Design v4 R2 conformance (docs/rfc/web-console-v4.md, mockup diagnostics.html, «Проверки»):
   - [x] Title with the subtitle on its baseline, actions «Экспорт JSON» and «Проверить».
   - [x] Unified pill tabs «Функции» / «Проверки» with counts; the CLI line and Офлайн/Онлайн on the right.
   - [x] Summary strip: four counts with dots, «проверено N из M · groups · mode · time», the 5 px bar.
   - [x] List island: a compact search row (34 px, at most 36), the filter pills Все/Проблемы/
         Пропущено/Пройдено with the summary counts, rows sorted fail → warn → skip → ok with a
         status dot, the check title, group · message and the status word; the list scrolls inside.
   - [x] Detail island: dot and title, group · status, «Исправить», «Что проверено» / «Почему
         важно», the block «Как исправить» with the copyable command, the skip callout, the source
         line at the bottom.
   - Deviations: every check of the report; «Почему важно» is the kernel catalog of check
     rationales; «Исправить» runs the section's server fix command (all internal fixers, as
     `harness health --fix`), not a per-check plan. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const REPORT = read("diagnostics-report.json");
const FEATURES = read("features-snapshot.json");

const FIX_COMMAND = {
  command_id: "diagnostics-fix",
  title: "Применить локальные фиксы Диагностики",
  section: "diagnostics",
  reversibility: "reversible",
  reversibility_label: "✔ обратимо",
  needs_confirmation: false,
  confirmation_reason: null,
  typed_confirmation: null,
  read_only: false,
  inputs: [],
  plan_required: false,
  available: true,
};
const ONLINE_FIX = {
  ...FIX_COMMAND,
  command_id: "diagnostics-online-fix",
  title: "Применить фиксы Диагностики с онлайн-проверками",
  reversibility: "external-change",
  reversibility_label: "⚠ внешнее",
  needs_confirmation: true,
  confirmation_reason: "Команда меняет внешнюю систему: это видят другие люди или это расходует токены.",
};
const FIX_CHECK = {
  ...FIX_COMMAND,
  command_id: "diagnostics-fix-check",
  title: "Применить локальный фикс одной проверки Диагностики",
  inputs: ["check_id"],
};
const ONLINE_FIX_CHECK = {
  ...ONLINE_FIX,
  command_id: "diagnostics-online-fix-check",
  title: "Применить онлайн-фикс одной проверки Диагностики",
  inputs: ["check_id"],
};

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

/** Serves `report` as diagnostics.snapshot in three pages; `onStart` answers job.start. */
async function mockSocket(
  page: Page,
  onStart: (ws: WebSocketRoute, request: Body) => void = () => {},
  report: Body = REPORT,
) {
  const requests: Body[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    let text = "";
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      requests.push(request);
      const id = request.id;
      if (request.type === "home.snapshot") {
        send(ws, { id, type: "home.snapshot", cached: true, age_seconds: 3, snapshot: HOME });
      } else if (request.type === "diagnostics.snapshot") {
        text = JSON.stringify({ ...report, online: request.online === true });
        const next = Math.floor(text.length / 3);
        send(ws, { id, type: "diagnostics.snapshot", snapshot_id: 4, text: text.slice(0, next), next, done: false, cached: true, age_seconds: 3 });
      } else if (request.type === "snapshot.page") {
        const offset = Number(request.offset);
        const next = Math.min(text.length, offset + Math.floor(text.length / 3));
        send(ws, { id, type: "snapshot.page", text: text.slice(offset, next), next, done: next >= text.length });
      } else if (request.type === "features.snapshot") {
        send(ws, { id, type: "features.snapshot", ...FEATURES });
      } else if (request.type === "job.catalog") {
        send(ws, { id, type: "job.catalog", commands: [FIX_COMMAND, ONLINE_FIX, FIX_CHECK, ONLINE_FIX_CHECK], cancel_reason: "Отмена останавливает команду; уже внесённые изменения не откатываются." });
      } else if (request.type === "job.list") {
        send(ws, { id, type: "job.list", jobs: [] });
      } else if (request.type === "job.start") {
        onStart(ws, request);
      }
    });
  });
  return requests;
}

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.clock.setFixedTime(new Date("2026-11-05T10:41:00Z"));
  await page.goto(`${base()}/#/diagnostics`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await page.getByRole("tab", { name: /Проверки/ }).click();
  await expect(page.locator("#diag-checked")).toContainText("из 12");
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const rows = (page: Page) => page.locator("#diag-list [data-check]");

test("the paged report is read to its end and filters and selects", async ({ page }) => {
  const requests = await mockSocket(page);
  await open(page, 1440);
  expect(requests.filter((request) => request.type === "snapshot.page").length).toBeGreaterThanOrEqual(2);
  await expect(page.locator("#diag-fail")).toHaveText("2");
  await expect(rows(page).first()).toHaveAttribute("data-check", "files.managed");
  await page.getByRole("button", { name: "Пропущено 2" }).click();
  await expect(rows(page)).toHaveCount(2);
  await rows(page).nth(1).click();
  await expect(page.locator("#diag-detail #diag-skip-note")).toBeVisible();
  await page.getByRole("button", { name: "Все 12" }).click();
  await page.getByRole("searchbox").fill("repo map");
  await expect(rows(page)).toHaveCount(1);
  await expect(page.locator("#diag-detail")).toContainText("harness repo-map build .");
});

test("the export downloads the visible checks as JSON under the real CSP", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  await mockSocket(page);
  await open(page, 1440);
  await page.getByRole("button", { name: "Проблемы 4" }).click();
  const [download] = await Promise.all([page.waitForEvent("download"), page.locator("#diag-export").click()]);
  expect(download.suggestedFilename()).toBe("harness-diagnostics-2026-11-05-10-41-00.json");
  const saved = JSON.parse(readFileSync(await download.path(), "utf-8")) as Body;
  expect(saved).toMatchObject({ schema_version: 1, filter: "problem", summary: REPORT.summary });
  expect((saved.checks as Body[]).map((check) => check.id)).toEqual([
    "files.managed",
    "hooks.policy",
    "hooks.codex",
    "repo_map.cache",
  ]);
  expect(errors.filter((text) => text.includes("Content Security Policy"))).toEqual([]);
});

test("a finished targeted fix job's report replaces the shown one", async ({ page }) => {
  const fixableReport = {
    ...REPORT,
    summary: { ok: 5, warn: 2, fail: 3, skipped: 2 },
    checks: (REPORT.checks as Body[]).map((check) =>
      check.id === "directories.sandboxes" ? { ...check, status: "fail", auto_fixable: true } : check,
    ),
  };
  const fixed = {
    ...REPORT,
    summary: { ok: 6, warn: 2, fail: 2, skipped: 2 },
    fixes_applied: ["Создан каталог .harness/.sandboxes"],
  };
  await mockSocket(
    page,
    (ws, request) => {
      send(ws, {
        id: request.id,
        type: "job.start",
        job: {
          id: "job-1",
          command_id: "diagnostics-fix-check",
          mutating: true,
          phase: "completed",
          cursor: 1,
          done: true,
          truncated: false,
          returncode: 1,
          error: "",
          output: [{ channel: "stdout", text: JSON.stringify(fixed) }],
        },
      });
    },
    fixableReport,
  );
  await open(page, 1440);
  await page.locator('#diag-list [data-check="directories.sandboxes"]').click();
  await page.locator("#diag-detail").getByRole("button", { name: "Исправить" }).click();
  await expect(page.locator("#diag-fail")).toHaveText("2");
  await expect(page.locator("#diag-fixes")).toContainText("Создан каталог .harness/.sandboxes");
});

for (const width of [1440, 390]) {
  test(`diagnostics at ${width} px`, async ({ page }) => {
    await mockSocket(page);
    await open(page, width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    // The search row stays compact (R2: 34 px, at most 36) whatever the list below it holds.
    const search = await page.locator("#diag-checks .ds-diag-search").boundingBox();
    expect(search!.height).toBeLessThanOrEqual(36);
    if (width > 600) {
      // The window never scrolls (ovY = 0); the check list and the detail scroll inside their islands.
      expect(await page.evaluate(() => document.scrollingElement!.scrollHeight - document.scrollingElement!.clientHeight)).toBe(0);
      for (const panel of ["#diag-checks", "#diag-detail-panel"]) {
        const box = await page.locator(`${panel} .ds-panel-body`).evaluate((body) => ({
          ...body.getBoundingClientRect().toJSON(),
          overflow: getComputedStyle(body).overflowY,
        }));
        expect(box.height).toBeGreaterThanOrEqual(240);
        expect(box.bottom).toBeLessThanOrEqual(900);
        expect(box.overflow).toBe("auto");
      }
      const body = page.locator("#diag-detail");
      await expect(body).toHaveAttribute("role", "region");
      await expect(body).toHaveAttribute("tabindex", "0");
    }
  });
}

test("both tabs have no WCAG 2.1 AA violation inside the page content", async ({ page }) => {
  await mockSocket(page);
  await open(page, 1440);
  const violations = async () =>
    (await new AxeBuilder({ page }).include("main#content").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze()).violations.map(
      (violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(" ")).join(", ")}`,
    );
  expect(await violations()).toEqual([]);
  await page.getByRole("tab", { name: /Функции/ }).click();
  await expect(page.locator("#features-list [data-feature]")).toHaveCount(26);
  expect(await violations()).toEqual([]);
  await page.locator('#features-list [data-feature="memory"]').click();
  await expect(page.locator("#feature-plan")).toBeVisible();
  expect(await violations()).toEqual([]);
});
