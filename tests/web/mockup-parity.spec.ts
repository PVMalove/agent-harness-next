/* Mockup parity of the shell and the implemented pages: the DOM structure of each page (the
   mockup's blocks, tabs, filters and tiles in its order) at 1440 and 390 px without horizontal
   overflow, and the connection states on every page. DOM assertions only; no screenshot
   comparison (ADR 0029). The owner accepts the look by hand against the mockup. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const FEED = read("live-steps.json") as { roster: Body; steps: Body };
const PAGED: Readonly<Record<string, Body>> = {
  "reports.snapshot": read("reports.json"),
  "reports.report": read("reports-report.json"),
  "reports.timeline": read("reports-timeline.json"),
  "orchestration.snapshot": read("orch-snapshot.json"),
  "recovery.view": read("recovery.json"),
  "container_route.view": read("container-route.json"),
  "diagnostics.snapshot": read("diagnostics-report.json"),
  "harness.maintenance": read("harness-maintenance.json"),
  "repo_map.snapshot": read("repo-map.json"),
  "configuration.snapshot": read("configuration.json"),
  "skill_profiles.snapshot": read("skill-profiles.json"),
  "update_harness.snapshot": read("update-harness.json"),
  "update_harness.diff": read("update-harness-diff.json"),
  "open_project.snapshot": read("open-project.json"),
  "task_board.specs": read("task-board-specs.json"),
  "task_board.snapshot": read("task-board.json"),
  "fmea.snapshot": read("fmea-snapshot.json"),
  "batch.commits": read("batch-commits.json"),
  "context_package.map": read("context-map.json"),
  "review_benchmark.snapshot": read("review-benchmark-runs.json"),
  "review_benchmark.compare": read("review-benchmark-compare.json"),
  "review_benchmark.findings": read("review-benchmark-findings.json"),
};
const HELP = read("help-ru.json");
const OVERVIEW = read("harness-overview.json");

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

/** Answers every page's reads from the fixtures; `home` replaces the Home snapshot reply. */
async function mockSocket(page: Page, home: (ws: WebSocketRoute, id: unknown) => void = (ws, id) =>
  send(ws, { id, type: "home.snapshot", cached: true, age_seconds: 3, snapshot: HOME })) {
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const id = request.id;
      const type = String(request.type);
      if (type === "home.snapshot") home(ws, id);
      else if (type === "help.snapshot") {
        const text = JSON.stringify(HELP);
        send(ws, { id, type, snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      } else if (type in PAGED) {
        const text = JSON.stringify(PAGED[type]);
        send(ws, { id, type, snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
      } else if (type === "harness.overview") send(ws, { id, type, cached: false, age_seconds: 0, ...OVERVIEW });
      else if (type === "steps.subscribe") {
        send(ws, { id, type, ...FEED.roster });
        send(ws, { id, type, ...FEED.steps });
      } else if (type === "logs.subscribe") {
        send(ws, { id, type, kind: "state", cursor: 0, paused: false, runtime_source: "available", runtime_reason: null });
        send(ws, { id, type, kind: "entries", cursor: 0, dropped: 0, entries: [] });
      } else if (type === "logs.pause" || type === "logs.resume") {
        send(ws, { id, type, paused: type === "logs.pause" });
      } else if (type === "decisions.snapshot") {
        send(ws, { id, type, snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      } else if (type === "job.catalog") send(ws, { id, type, commands: [], cancel_reason: "" });
      else if (type === "job.list") send(ws, { id, type, jobs: [] });
    });
  });
}

async function open(page: Page, route: string, width: number) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.goto(`${base()}/#/${route}`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
const tabs = (page: Page) => page.locator("main [role=tablist]").first().getByRole("tab");

interface PageSpec {
  route: string;
  title: string | RegExp;
  /** Selectors of the mockup blocks in the mockup's order. */
  blocks: string[];
  tabs?: string[];
}

const PAGES: PageSpec[] = [
  {
    route: "",
    title: "Главная",
    blocks: [".ds-home-kpis", "#home-contour", "#home-attention", "#home-tasks", "#home-health", "#home-context"],
  },
  { route: "diagnostics", title: "Диагностика", blocks: [".ds-page-head", ".ds-pipe"] },
  {
    route: "board",
    title: "Доска задач",
    blocks: [".ds-page-head", "#board-kpis", "#board-view-board", "#board-refresh", "#board-bar", "#board-spec", "#board-spec-number", "#board-search", "#board-priority", "#board-free", "#board-count", "#board-columns"],
  },
  {
    route: "update-harness",
    title: "Обновление",
    blocks: [".ds-page-head", "#update-modes-card", "#update-versions", "#update-plan-command", "#update-run", ".ds-upd-modes", "#update-diff", ".ds-upd-filters", "#update-diff-view", "#update-diff-view .ds-pipe", ".ds-upd-diff"],
    tabs: ["1Изменения", "2Seed0/2", "3Миграция store"],
  },
  {
    route: "harness",
    title: "Harness",
    blocks: ["#harness-kpis", "#harness-tabs", "#harness-install", "#harness-attention", "#harness-usage", "#harness-loop"],
    tabs: ["1Обзор и контур3 сигнала", "2ИнфраструктураRuntime · docker", "3Обслуживание и команды23.1 MiB"],
  },
  {
    route: "repo-map",
    title: "Repo Map",
    blocks: ["#repo-tabs-bar", "#repo-banner", "#repo-files", "#repo-file"],
    tabs: ["1Файлы и символыхабы", "2RAG-память4 adr", "3Граф связей и хабы4"],
  },
  {
    route: "configuration",
    title: "Настройки",
    blocks: [".ds-pipe", "#configuration-file-state", "#configuration-files", "#configuration-policy", "#configuration-commands"],
    tabs: ["1Обзор", "2Адаптеры1/3", "3Параметры194", "4Профили скиллов2", "5Стандарты", "6Diff и версии0"],
  },
  {
    route: "help",
    title: "Справка",
    blocks: [".ds-help-search", ".ds-tabs-bar", "#help-tabs", "#help-intro", "#help-next"],
    tabs: ["1Начало", "2Разделы14", "3Клавиши4", "4Статусы7", "5Безопасность12", "6Вопросы4", "7Документация3"],
  },
  {
    route: "agent-activity",
    title: "Ход работы",
    blocks: [".ds-page-head", "#work-tabs", "#work-refresh", "#work-sessions", "#work-status-chips", "#work-list", "#work-session", "#work-route", "#work-session-tabs"],
    tabs: ["1Обзор", "2Таймлайн", "3Статистика"],
  },
  {
    route: "orchestration",
    title: "Оркестрация",
    // «Все тикеты» is a tab of the Dispatch panel since #1388: the tabs stand for it.
    blocks: ["#orch-summary", "#orch-tabs", "#orch-stage-strip", "#orch-dispatch", "#orch-queue-tabs", "#orch-batch-cards"],
    tabs: ["1Конвейер", "2Поток и качество", "3Runtime", "4Контейнеры и маршрут2", "5Решения и recovery0", "6Логи"],
  },
  {
    route: "reports",
    title: "Отчёты и публикация",
    blocks: ["#reports-kpi", "#reports-tabs", "#report-types", "#report-list", "#report-batches", "#report-detail", "#report-meta", "#report-checks", "#qa-lane"],
    tabs: ["1Отчёты ролей6", "2Публикация и Release Gate1 блок", "3Evidence и хронология4/4"],
  },
  {
    // `#/publish` is the publication tab of the same screen (v4 R8).
    route: "publish",
    title: "Отчёты и публикация",
    blocks: ["#reports-kpi", "#reports-tabs", "#publish-candidates", "#publish-evidence", "#publish-pr", "#publish-candidate", "#publish-gate", "#publish-preflight", "#publish-reasons", "#publish-decision"],
    tabs: ["1Отчёты ролей6", "2Публикация и Release Gate1 блок", "3Evidence и хронология4/4"],
  },
  {
    route: "fmea",
    title: "FMEA",
    blocks: [".ds-page-head", "#fmea-kpis", "#fmea-tabs", "#fmea-catalog", "#fmea-domains", "#fmea-search", "#fmea-list", "#fmea-detail", "#fmea-recovery", "#fmea-test"],
    tabs: ["1Каталог отказов6", "2Контур срабатываний и RCAADR 0046", "3Целостность и команды3/4"],
  },
  {
    route: "review-benchmark",
    title: "Review benchmark",
    blocks: [".ds-page-head", "#benchmark-tabs", "#benchmark-runs", "#benchmark-report", "#benchmark-manifest", "#benchmark-metrics", "#benchmark-categories", "#benchmark-facts"],
    tabs: ["1Прогоны и метрики5", "2Сравнение", "3Адъюдикация0"],
  },
  { route: "recovery?batch=b-887", title: "Восстановление", blocks: ["#recovery-note", "#recovery-summary", "#recovery-history"] },
  { route: "container-route?batch=b-887", title: "Контейнерный запуск", blocks: ["#route-context", "#route-env", "#route-select", "#route-tabs", "#route-tab-state", "#view-actions"] },
];

/** True when every selector follows the previous one in document order. */
const inOrder = (page: Page, selectors: string[]) =>
  page.evaluate((list) => {
    const nodes = list.map((selector) => document.querySelector(selector));
    if (nodes.some((node) => node === null)) return list.filter((_, index) => nodes[index] === null);
    return nodes.every(
      (node, index) => index === 0 || Boolean(nodes[index - 1]!.compareDocumentPosition(node!) & Node.DOCUMENT_POSITION_FOLLOWING),
    );
  }, selectors);

for (const width of [1440, 390]) {
  test(`shell at ${width} px: title, version, repository, branch, menu captions and counters`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "", width);
    await expect(page.locator(".ds-brand b")).toHaveText("Harness next");
    await expect(page.locator("#harness-version")).toHaveText("1.5.1");
    await expect(page.locator(".ds-channel")).toHaveCount(0);
    await expect(page.locator(".ds-ws-meta span")).toHaveText("claude-agent-harness");
    if (width < 600) await page.locator("#menu-toggle").click();
    const nav = page.getByRole("navigation", { name: "Разделы консоли" });
    await expect(nav.locator(".ds-nav-text")).toContainText(["Главная", "Диагностика", "Обновление", "Проект"]);
    await expect(nav.locator('[data-route="diagnostics"]')).toHaveText("2");
    await expect(nav.locator('[data-route="update-harness"]')).toHaveText("3");
    await expect(nav.locator('[data-route="repo-map"]')).toHaveText("full");
    expect(await noOverflow(page)).toBe(true);
  });

  for (const spec of PAGES) {
    test(`${spec.route.split("?")[0] || "home"} at ${width} px: mockup blocks in order, no overflow`, async ({ page }) => {
      await mockSocket(page);
      await open(page, spec.route, width);
      await expect(page.locator("main h1").first()).toHaveText(spec.title);
      await expect(page.locator(spec.blocks.at(-1)!).first()).toBeAttached();
      expect(await inOrder(page, spec.blocks)).toBe(true);
      if (spec.tabs) await expect(tabs(page)).toHaveText(spec.tabs);
      await expect(page.locator("main")).not.toContainText("данные симулируются");
      expect(await noOverflow(page)).toBe(true);
    });
  }
}

test("a mockup tab without a source shows an explicit no-data state", async ({ page }) => {
  await mockSocket(page);
  await open(page, "harness", 1440);
  await page.getByRole("tab", { name: /Инфраструктура/ }).click();
  // The fixture's volume probe failed with its reason; the snapshot carries no runtime probe.
  await expect(page.locator("[data-fact='images-volumes'] > span").nth(1)).toHaveAttribute("title", /docker volume ls/);
  await expect(page.locator("#harness-engine-note")).toContainText("docker volume ls");
  await expect(page.locator("#harness-runtime")).toContainText("не сообщается");
});

for (const width of [1440, 390]) {
  test(`kernel sources at ${width} px fill the former no-data places`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "diagnostics", width);
    await page.getByRole("tab", { name: /Проверки/ }).click();
    await page.locator('#diag-list [data-check="hooks.policy"]').click();
    await expect(page.locator('#diag-detail [data-rationale="catalog"]')).toHaveText(/^Без записанной политики хуков/);
    // An id the kernel catalog does not describe keeps the no-data state.
    await page.locator('#diag-list [data-check="files.managed"]').click();
    await expect(page.locator('#diag-detail [data-rationale="none"]')).toHaveText("нет данных · обоснование для проверки не записано");
    expect(await noOverflow(page)).toBe(true);

    await open(page, "harness", width);
    await page.getByRole("tab", { name: /Инфраструктура/ }).click();
    await expect(page.locator("#harness-engine-line")).toHaveText("docker · 27.4.1 · rootless · cgroup v2 · systemd");
    await expect(page.locator("#harness-engine")).toContainText("SELinux выкл.");
    expect(await noOverflow(page)).toBe(true);

    await open(page, "repo-map", width);
    await page.locator("#repo-files").getByRole("button", { name: "Символы", exact: true }).click();
    await expect(page.locator("#repo-list .ds-rm-st")).toHaveText(["function · core.py", "class · core.py", "function · cli.py"]);
    await expect(page.locator("#repo-file .ds-rm-ce-kind").first()).toHaveText("function");
    expect(await noOverflow(page)).toBe(true);

    await open(page, "orchestration", width);
    await page.locator("#orch-tabs").getByRole("tab", { name: /Решения/ }).click();
    await expect(page.locator("#orch-gates")).toContainText("10 мин / 10 мин");
    expect(await noOverflow(page)).toBe(true);

    await open(page, "reports", width);
    await page.getByRole("tab", { name: /Evidence и хронология/ }).click();
    await expect(page.locator("#reports-evidence .ds-evidence-row")).toHaveCount(3);
    await expect(page.locator("#report-timeline .ds-rp-vtl-item").first()).toBeVisible();
    await page.getByRole("tab", { name: /Публикация и Release Gate/ }).click();
    await expect(page.locator("#publish-verdict")).toHaveAttribute("data-verdict", "blocked");
    expect(await noOverflow(page)).toBe(true);

    await open(page, "publish", width);
    await expect(page.locator("#publish-verdict")).toHaveText("Заблокировано");
    expect(await noOverflow(page)).toBe(true);
  });
}

for (const spec of PAGES) {
  const name = spec.route.split("?")[0] || "home";
  test(`${name}: no server and error states`, async ({ page }) => {
    await page.route("**/health/live", (route) => route.abort("connectionrefused"));
    await page.goto(`${base()}/#/${spec.route}`);
    await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "no_server");
    await expect(page.locator(".connection-page")).toContainText("Нет связи с сервером консоли");
    await expect(page.locator(".connection-page")).toContainText("endpoint");

    await page.unroute("**/health/live");
    await mockSocket(page, (ws, id) =>
      ws.send(JSON.stringify({ v: 1, id, type: "home.snapshot", ok: false, error: { code: "busy", message: "later" } })),
    );
    await page.goto(`${base()}/#/${spec.route}`);
    await page.reload();
    await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "error");
    await expect(page.locator(".connection-page")).toContainText("busy");
  });

  test(`${name}: an empty Home snapshot empties only the pages of that data`, async ({ page }) => {
    await mockSocket(page, (ws, id) =>
      send(ws, {
        id,
        type: "home.snapshot",
        cached: false,
        age_seconds: 0,
        snapshot: { ...HOME, health: { ok: 0, warn: 0, fail: 0, skipped: 0 }, problems: [], problems_total: 0 },
      }),
    );
    await page.goto(`${base()}/#/${spec.route}`);
    await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "empty");
    if (name === "home" || name === "diagnostics") {
      await expect(page.locator(".connection-page")).toContainText("Данных пока нет");
    } else {
      await expect(page.locator(".connection-page")).toHaveCount(0);
      await expect(page.locator("main h1").first()).toHaveText(spec.title);
    }
  });
}
