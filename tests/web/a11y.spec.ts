/* WCAG 2.1 AA in the real build (#1066): axe-core finds no violation on the shell and Home, the
   skip link is the first Tab stop, and a tab list follows the WAI-ARIA Tabs pattern with the
   arrow keys. Orchestration, Reports, Publication, Diagnostics, Update, Project and Settings are
   checked at the five window sizes of console-fit.spec.ts in every tab and every inner tab (the
   feature detail, the JSON file); the candidate drawer of Reports and Publication
   is checked opened, in each of its tabs. The Task Board is checked in its columns, its list and
   its ticket drawer at the same sizes.
   The page sweep over every section lives in pages.spec.ts. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const base = () => process.env.CONSOLE_BASE_URL!;
const HOME = JSON.parse(readFileSync(resolve(__dirname, "fixtures/home-snapshot.json"), "utf-8")) as unknown;

async function mockHome(page: Page) {
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as { id: string; type: string };
      if (request.type === "home.snapshot") {
        ws.send(JSON.stringify({ v: 1, id: request.id, type: "home.snapshot", ok: true, cached: false, age_seconds: 0, snapshot: HOME }));
      }
    });
  });
}

export async function axeViolations(page: Page) {
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return result.violations.map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(" ")).slice(0, 3).join(", ")}`);
}

test("Home and the shell have no WCAG 2.1 AA violation", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockHome(page);
  await page.goto(`${base()}/#/`);
  await expect(page.locator("#health-ok")).toHaveText("42");
  expect(await axeViolations(page)).toEqual([]);
});

test("the skip link is the first Tab stop and focuses the page content", async ({ page }) => {
  await mockHome(page);
  await page.goto(`${base()}/#/diagnostics`);
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Перейти к содержимому" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  await page.keyboard.press("Enter");
  await expect(page.locator("main#content")).toBeFocused();
  expect(page.url()).toContain("#/diagnostics");
});

test("tabs move with the arrow keys and every tab controls an existing panel", async ({ page }) => {
  await mockScreens(page);
  await page.goto(`${base()}/#/harness`);
  const tabs = page.getByRole("tablist").first().getByRole("tab");
  await expect(tabs.first()).toHaveAttribute("aria-selected", "true");
  await tabs.first().focus();
  await page.keyboard.press("ArrowRight");
  await expect(tabs.nth(1)).toBeFocused();
  await expect(tabs.nth(1)).toHaveAttribute("aria-selected", "true");
  for (const id of await tabs.evaluateAll((nodes) => nodes.map((node) => node.getAttribute("aria-controls")))) {
    await expect(page.locator(`[id="${id}"][role="tabpanel"]`)).toHaveCount(1);
  }
});

const fixture = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Record<string, unknown>;
const PAGED: Readonly<Record<string, unknown>> = {
  "diagnostics.snapshot": fixture("diagnostics-report.json"),
  "update_harness.snapshot": fixture("update-harness.json"),
  "open_project.snapshot": fixture("open-project.json"),
  "reports.snapshot": fixture("reports.json"),
  "orchestration.snapshot": fixture("orch-snapshot.json"),
  "harness.maintenance": fixture("harness-maintenance.json"),
  "container_route.view": fixture("container-route.json"),
  "recovery.view": fixture("recovery.json"),
  "task_board.specs": fixture("task-board-specs.json"),
  "task_board.snapshot": fixture("task-board.json"),
  "fmea.snapshot": fixture("fmea-snapshot.json"),
  "skill_profiles.snapshot": fixture("skill-profiles.json"),
  "review_benchmark.snapshot": fixture("review-benchmark-runs.json"),
};
/** Paged replies the server sends without cache facts. */
const UNCACHED: Readonly<Record<string, unknown>> = {
  "update_harness.diff": fixture("update-harness-diff.json"),
  "reports.report": fixture("reports-report.json"),
  "reports.timeline": fixture("reports-timeline.json"),
  "batch.commits": fixture("batch-commits.json"),
  "context_package.map": fixture("context-map.json"),
  "review_benchmark.compare": fixture("review-benchmark-compare.json"),
  "review_benchmark.findings": fixture("review-benchmark-findings.json"),
};
/** «Ход работы»: the step feed, the shown session's steps and its launch facts. */
const FEED = fixture("live-steps.json") as { roster: Record<string, unknown>; steps: Record<string, unknown> };
const WORKER_STEPS = [
  { kind: "output", text: "Смотрю тесты сервера" },
  { kind: "tool", text: "Read" },
  { kind: "tool-result", text: "line 1\nline 2" },
  { kind: "result", text: "Тесты сервера прошли" },
];
const WORKER_CONTEXT = {
  role: "developer", runtime: "claude", model: "claude-opus-5-5", effort: "high", access_mode: "container", runtime_session_id: "sess-1",
  snapshot_commit: "0123456789ab", worktree: "issue-885-x", failure_kind: "", failure_error: "", readiness: [{ name: "Checkout", state: "ok" }],
};

const VERSION_ID = "20261116T101500Z-0123456789ab";
const CONFIGURATION: Record<string, unknown> = {
  ...fixture("configuration.json"),
  versions: [{ id: VERSION_ID, created_at: "2026-11-16T10:15:00+00:00", description: "перед QA", files: ["project.json"], package_version: "2.1.0", problem: "" }],
};
/** The Settings snapshot; a `version` request adds the content of the saved version. */
const configuration = (version: unknown) =>
  version ? { ...CONFIGURATION, version: { id: VERSION_ID, error: "", files: CONFIGURATION.files } } : CONFIGURATION;

/** Home, the feature registry and the paged snapshots of Diagnostics, Update, Project and Settings. */
async function mockScreens(page: Page) {
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const { id, type, version, offset, dispatch_id } = JSON.parse(String(message)) as {
        id: string;
        type: string;
        version?: string;
        offset?: number;
        dispatch_id?: string;
      };
      const send = (body: Record<string, unknown>) => ws.send(JSON.stringify({ v: 1, id, type, ok: true, ...body }));
      if (type === "home.snapshot") send({ cached: false, age_seconds: 0, snapshot: HOME });
      else if (type === "configuration.snapshot") {
        const text = JSON.stringify(configuration(version));
        send({ snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      }
      else if (type === "features.snapshot") send(fixture("features-snapshot.json"));
      else if (type === "harness.overview") send({ cached: false, age_seconds: 0, ...fixture("harness-overview.json") });
      else if (type in PAGED) {
        const text = JSON.stringify(PAGED[type]);
        send({ snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      } else if (type in UNCACHED) {
        const text = JSON.stringify(UNCACHED[type]);
        send({ snapshot_id: 1, text, next: text.length, done: true });
      } else if (type === "steps.subscribe") {
        send(FEED.roster);
        send(FEED.steps);
      } else if (type === "worker.steps") {
        const steps = Number(offset) === 0 ? WORKER_STEPS : [];
        send({ page: { dispatch_id, source: "structured", structure: "available", state: "connected", reason: null, message: "", offset: Number(offset) + 4, reset: false, more: false, last_step_age_seconds: 1, steps } });
      } else if (type === "worker.context") send({ context: { ...WORKER_CONTEXT, dispatch_id } });
      else if (type === "decisions.snapshot") send({ snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      else if (type === "job.catalog") send({ commands: [], cancel_reason: "" });
      else if (type === "job.list") send({ jobs: [] });
    });
  });
}

const SIZES: readonly [number, number][] = [[1920, 1080], [1920, 1010], [1920, 950], [1680, 950], [1440, 900]];
/** Route -> the tab lists inside its tabs (aria-label) the sweep must reach. */
const NESTED: Readonly<Record<string, readonly string[]>> = {
  diagnostics: [],
  "update-harness": [],
  harness: [],
  "open-project": [],
  configuration: [],
  // «Все тикеты», Batch and Dispatch of the pipeline panel (#1388); the container route stages.
  orchestration: ["Dispatch", "Контейнерный маршрут"],
  reports: [],
  publish: [],
  fmea: [],
  "review-benchmark": [],
  "agent-activity": ["Вкладки сессии"],
};

for (const [route, ready] of [
  ["orchestration", "#orch-tickets tr[data-batch]"],
  ["reports", "#report-list [data-stage]"],
  ["publish", "#publish-candidates .ds-rp-cand"],
  ["diagnostics", "#features-list [data-feature]"],
  ["update-harness", "#update-diff .ds-upd-file"],
  ["harness", "#harness-install .ds-hx-item"],
  ["open-project", "#open-project-list [data-path]"],
  ["configuration", "#configuration-files [data-file]"],
  ["fmea", "#fmea-list [data-fmea]"],
  ["review-benchmark", "#benchmark-runs [data-run]"],
  ["agent-activity", '#work-chat .ds-aa-step[data-kind="output"]'],
] as const) {
  for (const [width, height] of SIZES) {
    test(`${route} at ${width}x${height} has no WCAG 2.1 AA violation in any of its tabs and inner tabs`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await mockScreens(page);
      await page.goto(`${base()}/#/${route}`);
      await expect(page.locator(ready).first()).toBeVisible({ timeout: 20000 });
      const tabs = page.locator("main#content [role=tablist]").first().getByRole("tab");
      const topId = await page.locator("main#content [role=tablist]").first().getAttribute("id");
      const reached = new Set<string>();
      for (let index = 0; index < (await tabs.count()); index++) {
        await tabs.nth(index).click();
        expect(await axeViolations(page), `${route} tab ${index + 1}`).toEqual([]);
        const inner = page.locator(`main#content [role=tablist]:visible:not([id="${topId}"])`);
        for (let list = 0; list < (await inner.count()); list++) {
          const label = (await inner.nth(list).getAttribute("aria-label")) ?? "";
          reached.add(label);
          const innerTabs = inner.nth(list).getByRole("tab");
          for (let item = 0; item < (await innerTabs.count()); item++) {
            await innerTabs.nth(item).click();
            expect(await axeViolations(page), `${route} tab ${index + 1} › ${label} ${item + 1}`).toEqual([]);
          }
        }
      }
      expect([...reached].sort()).toEqual([...NESTED[route]].sort());
    });
  }
}

for (const [width, height] of SIZES) {
  test(`board at ${width}x${height} has no WCAG 2.1 AA violation on the columns, the list and the ticket drawer`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockScreens(page);
    await page.goto(`${base()}/#/board`);
    await expect(page.locator("[data-board-ticket]").first()).toBeVisible({ timeout: 20000 });
    expect(await axeViolations(page), "board columns").toEqual([]);
    await page.getByRole("button", { name: "Список" }).click();
    await expect(page.locator("#board-list [data-board-row]").first()).toBeVisible();
    expect(await axeViolations(page), "board list").toEqual([]);
    await page.getByRole("button", { name: "Доска" }).click();
    await page.locator('[data-board-ticket="#511"]').click();
    const drawer = page.locator("#board-ticket");
    await expect(drawer).toBeVisible();
    const tabs = drawer.getByRole("tab");
    await expect(tabs).toHaveCount(2);
    for (let index = 0; index < 2; index++) {
      await tabs.nth(index).click();
      expect(await axeViolations(page), `board drawer tab ${index + 1}`).toEqual([]);
    }
  });
}

for (const [route, opener] of [
  ["reports", "#reports-tabs [role=tab]:has-text('Публикация')"],
  ["publish", "#publish-open-candidate"],
] as const) {
  for (const [width, height] of SIZES) {
    test(`the candidate drawer of ${route} at ${width}x${height} has no WCAG 2.1 AA violation in its tabs`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await mockScreens(page);
      await page.goto(`${base()}/#/${route}`);
      await page.locator(opener).click({ timeout: 20000 });
      if (route === "reports") await page.locator("#publish-open-candidate").click();
      const drawer = page.getByRole("dialog", { name: /Кандидат · #887/ });
      await expect(drawer).toBeVisible();
      const tabs = drawer.getByRole("tab");
      await expect(tabs).toHaveCount(3);
      for (let index = 0; index < 3; index++) {
        await tabs.nth(index).click();
        expect(await axeViolations(page), `${route} drawer tab ${index + 1}`).toEqual([]);
      }
    });
  }
}
