/* Reports, Orchestration, Recovery and Container route in the real build over a mocked socket that
   serves the committed fixtures: the content of each route at 1440 and 390 px without horizontal
   overflow, the hidden routes absent from the menu with «Оркестрация» highlighted, and a Recovery
   confirmation that, cancelled, starts nothing. No screenshot baselines (ADR 0029).

   Manual mockup-conformance checklist (docs/design/web-console-mockups):
   #reports and #publish (v4 design, .harness mockup reports.html; docs/rfc/web-console-v4.md §3 R8)
   - [ ] Page header: h1 «Отчёты и публикация», subtitle, the snapshot time, «Обновить» and
         «Экспорт JSON» on the right; four KPI cards (role reports, first-pass QA, Evidence
         completeness, Release Gate).
   - [ ] Three pill tabs: Отчёты ролей / Публикация и Release Gate / Evidence и хронология, data
         from reports.* only; `#/publish` opens the publication tab.
   - [ ] «Отчёты ролей»: role chips, the status select, search and «Ещё» (batch, order); compact
         rows (icon, role · ticket, status pill, HH:MM); batch chips that filter the list; the
         report with its meta, folding cards, checks, conclusion and the QA lane with its log tail.
   - [ ] «Публикация»: candidates (publish[]) and the other ledger batches, the candidate's
         evidence and PR receipt; the Release candidate with gate facts, preflight, reasons and the
         human decision; «Карточка кандидата» opens the drawer with Evidence, Качество, Готовность.
   - [ ] «Evidence и хронология»: the matrix, completeness bars, QA runs, results by role and the
         batch chronology.
   - Deviations: «Стартовый промпт» shows the allowlisted dispatch brief (reports.brief, read when
     the card is first opened), not the full worker prompt; a batch without a review report shows
     no candidate instead of preflight rows.
   #orchestration (v4 design, .harness mockup orchestration.html; docs/rfc/web-console-v4.md §3)
   - [ ] Page header: the snapshot age and «Обновить» on the right; the KPI strip (batches,
         dispatch, active, decisions and recovery).
   - [ ] Five pill tabs: Конвейер (role strip, the Все тикеты / Batch / Dispatch queue with the
         scope and role filters, batch cards), Поток и качество (the 1280×278 live scheme with the
         node inspector, cycle, aging and quality islands), Runtime (figures, stage states, «Lock
         ledger», «История batch»), Контейнеры и маршрут (dispatch containers by ledger state, the
         six-stage container route of the batch), Решения и recovery (the pending human decisions,
         the coordinator commands and the recovery of a batch).
   - [ ] A batch chosen on one tab is the batch the containers and recovery tabs open.
   - Deviations: the container state is the ledger's, not runtime liveness; the decisions keep the
     shared DecisionPanel; the advisory «skip» stays on the hidden #/recovery route.
   #recovery (hidden)
   - [ ] No menu item; «Оркестрация» highlighted; reached from Orchestration with the batch.
   - [ ] History, the recovery gate (mark and reason) and «Открыть recovery».
   - [ ] Blockers first, facts by group, unavailable actions with their reasons, notes.
   - [ ] Every action that changes something opens the confirmation; Cancel starts nothing.
   - Deviations: Fix offers the core's normalization only (no «edit at pointer» wizard).
   #container-route (hidden)
   - [ ] No menu item; «Оркестрация» highlighted; batch, role and runtime selection.
   - [ ] Executor context strip; six stage tabs with state marks that only switch the pane.
   - [ ] Per stage: blockers, facts by group, unavailable actions with reasons, notes.
   - [ ] Only the re-check is interactive; propose, approve, send, QA and cleanup are disabled with
         «Действие доступно только в TUI: команда не входит в каталог job сервера».
   - Deviations: the Harness «Контейнеры» tab (engine inventory) stays unshown: no TUI facts. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const PAGED: Readonly<Record<string, Body>> = {
  "reports.snapshot": read("reports.json"),
  "reports.report": read("reports-report.json"),
  "reports.brief": read("reports-brief.json"),
  "reports.timeline": read("reports-timeline.json"),
  "orchestration.snapshot": read("orch-snapshot.json"),
  "recovery.view": read("recovery.json"),
  "container_route.view": read("container-route.json"),
};
const UNCACHED = new Set(["reports.report", "reports.brief", "reports.timeline"]);
const RECOVERY_CATALOG = read("recovery-catalog.json");

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

async function mockSocket(page: Page) {
  const starts: Body[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const id = request.id;
      const type = String(request.type);
      if (type === "home.snapshot") {
        send(ws, { id, type, cached: true, age_seconds: 3, snapshot: HOME });
      } else if (type in PAGED) {
        const text = JSON.stringify(PAGED[type]);
        const cache = UNCACHED.has(type) ? {} : { cached: false, age_seconds: 0 };
        send(ws, { id, type, snapshot_id: 1, text, next: text.length, done: true, ...cache });
      } else if (type === "decisions.snapshot") {
        send(ws, { id, type, snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      } else if (type === "logs.subscribe") {
        send(ws, { id, type, kind: "state", cursor: 0, paused: false, runtime_source: "available", runtime_reason: null });
        send(ws, { id, type, kind: "entries", cursor: 0, dropped: 0, entries: [] });
      } else if (type === "logs.pause" || type === "logs.resume") {
        send(ws, { id, type, paused: type === "logs.pause" });
      } else if (type === "job.catalog") {
        send(ws, { id, type, ...(request.section === "recovery" ? RECOVERY_CATALOG : { commands: [], cancel_reason: "" }) });
      } else if (type === "job.list") {
        send(ws, { id, type, jobs: [] });
      } else if (type === "job.start") {
        starts.push(request);
      }
    });
  });
  return starts;
}

async function open(page: Page, route: string, width: number, ready: string) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.goto(`${base()}/#/${route}`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator(ready).first()).toBeVisible();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);

async function menuKeepsOrchestration(page: Page, width: number) {
  if (width < 600) await page.locator("#menu-toggle").click();
  const nav = page.getByRole("navigation", { name: "Разделы консоли" });
  await expect(nav.getByRole("link")).toHaveCount(13);
  await expect(nav.locator('a[href*="recovery"], a[href*="container-route"]')).toHaveCount(0);
  await expect(nav.locator('a[aria-current="page"]')).toHaveAttribute("href", "#/orchestration");
}

for (const width of [1440, 390]) {
  test(`reports at ${width} px`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "reports", width, "#reports-kpi");
    await expect(page.locator("#report-list [data-stage]")).toHaveCount(6);
    await expect(page.locator("#report-detail #report-checks .ds-rp-check")).toHaveCount(3);
    await expect(page.locator("#qa-lane #qa-log-tail")).toContainText("FAILED tests/console/test_reports.py::test_kpi");
    await expect(page.locator("#batch-list")).toHaveCount(0);
    // The launch card reads the dispatch brief when opened.
    await page.locator("#report-prompt .ds-rp-card-toggle").click();
    await expect(page.locator("#report-prompt-body")).toContainText("Не коммитить в master и integration/*.");
    await expect(page.locator("#report-prompt-body")).toContainText("Гейты: review, qa");
    // Every block of the page stays inside its frame.
    const wide = await page.evaluate(() =>
      [...document.querySelectorAll(".ds-rp-page .ds-panel, .ds-rp-page .ds-rp-kpi, .ds-rp-stage")]
        .filter((box) => box.scrollWidth > box.clientWidth + 1)
        .map((box) => box.className),
    );
    expect(wide).toEqual([]);
    // A report row is one line on a desktop.
    const rowHeight = await page.locator("#report-list .ds-rp-stage").first().evaluate((row) => row.getBoundingClientRect().height);
    expect(rowHeight).toBeLessThanOrEqual(width > 600 ? 64 : 96);
    await page.getByRole("tab", { name: /Публикация и Release Gate/ }).click();
    await page.locator("#publish-open-candidate").click();
    const drawer = page.getByRole("dialog", { name: /Кандидат · #887/ });
    await expect(drawer.getByRole("tab")).toHaveText(["Evidence", "Качество", "Готовность"]);
    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    expect(await noOverflow(page)).toBe(true);
  });

  test(`publication at ${width} px: five preflight rows whose status never covers the title`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "publish", width, "#publish-candidates .ds-rp-cand");
    await expect(page.getByRole("tab", { selected: true })).toContainText("Публикация и Release Gate");
    await expect(page.locator("#publish-preflight [data-check]")).toHaveCount(5);
    const overlaps = await page.evaluate(() =>
      [...document.querySelectorAll("#publish-preflight [data-check]")].filter((row) => {
        const status = row.querySelector(".ds-rp-pill")!.getBoundingClientRect();
        const title = row.querySelector("b")!.getBoundingClientRect();
        return status.left < title.right && status.right > title.left;
      }).length,
    );
    expect(overlaps).toBe(0);
    await expect(page.locator('#publish-candidates [data-batch="b-887"]')).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#publish-why li")).toHaveCount(3);
    await page.getByRole("button", { name: "Карточка кандидата" }).click();
    await expect(page.getByRole("dialog", { name: /Кандидат · #887/ })).toBeVisible();
    await page.keyboard.press("Escape");
    const wide = await page.evaluate(() =>
      [...document.querySelectorAll(".ds-rp-page .ds-panel, .ds-rp-cand, .ds-rp-pf")].filter((box) => box.scrollWidth > box.clientWidth + 1).map((box) => box.className),
    );
    expect(wide).toEqual([]);
    expect(await noOverflow(page)).toBe(true);
  });

  test(`orchestration at ${width} px`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "orchestration", width, "#orch-tickets tr[data-batch]");
    // The pill tabs, and «Все тикеты» / Batch / Dispatch of the queue (#1388).
    await expect(page.locator("main [role=tablist]")).toHaveCount(2);
    // The Pipeline tab: a card per batch of the history (five), every ticket first, then the dispatches.
    await expect(page.locator("#orch-batch-cards article.ds-orch-card")).toHaveCount(5);
    await expect(page.locator("#orch-tickets tr[data-batch]")).toHaveCount(3);
    await page.locator("#orch-queue-tabs").getByRole("tab", { name: "Dispatch" }).click();
    await expect(page.locator("#orch-dispatch-list tr[data-dispatch]")).toHaveCount(6);
    await page.locator("#orch-tabs").getByRole("tab", { name: /Решения/ }).click();
    await expect(page.getByRole("heading", { name: "Ожидающие решения" })).toBeVisible();
    await expect(page.locator('#recovery-actions [data-action="resume"]')).toBeVisible();
    await page.locator("#orch-tabs").getByRole("tab", { name: /Контейнеры/ }).click();
    await expect(page.locator("#orch-containers [data-container]")).toHaveCount(2);
    await expect(page.locator("#orch-route-tabs [role=tab]")).toHaveCount(6);
    await page.locator("#orch-tabs").getByRole("tab", { name: "Runtime" }).click();
    await expect(page.locator("#ledger-lock")).toContainText("Lock ledger занят: report submit");
    await page.locator("#open-recovery").click();
    await expect(page.locator("#recovery-view")).toBeVisible();
    expect(await noOverflow(page)).toBe(true);
  });

  test(`orchestration at ${width} px: a cancelled recovery confirmation starts nothing`, async ({ page }) => {
    const starts = await mockSocket(page);
    await open(page, "orchestration", width, "#orch-tickets tr[data-batch]");
    await page.locator("#orch-tabs").getByRole("tab", { name: /Решения/ }).click();
    await page.locator('#recovery-actions [data-action="reload"] button').click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("recovery-reload");
    await dialog.getByRole("button", { name: "Отмена", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(starts).toEqual([]);
  });

  test(`orchestration at ${width} px: only the live step moves, and never under reduced motion`, async ({ page }) => {
    await mockSocket(page);
    await open(page, "orchestration", width, "#orch-tickets tr[data-batch]");
    await page.locator("#orch-tabs").getByRole("tab", { name: /Поток/ }).click();
    const animations = () =>
      page.locator("main").evaluate((main) => ({
        edges: [...main.querySelectorAll("#orch-scheme .ds-orch-flow-live, #orch-scheme .ds-orch-flow-ret")].map((edge) => [edge.getAttribute("class"), getComputedStyle(edge).animationName]),
        pulses: [...main.querySelectorAll(".ds-orch-pulse-live path")].map((path) => getComputedStyle(path).animationName),
      }));
    const moving = await animations();
    // #888's architect works and #887 waits on the QA gate: their incoming edges move; the
    // Developer is not at work, so no return route moves.
    const live = moving.edges.filter(([name]) => name === "ds-orch-flow-live");
    expect(live.length).toBeGreaterThan(0);
    expect(live.every(([, animation]) => animation === "ds-orch-flow")).toBe(true);
    expect(moving.edges.filter(([name]) => name !== "ds-orch-flow-live").every(([name, animation]) => name === "ds-orch-flow-ret" && animation === "none")).toBe(true);
    expect(moving.pulses.length).toBeGreaterThan(0);
    expect(moving.pulses.every((name) => name === "ds-orch-trace")).toBe(true);
    await page.emulateMedia({ reducedMotion: "reduce" });
    const still = await animations();
    expect([...still.edges.map(([, animation]) => animation), ...still.pulses].every((name) => name === "none")).toBe(true);
  });

  test(`recovery at ${width} px: hidden route, a cancelled confirmation starts nothing`, async ({ page }) => {
    const starts = await mockSocket(page);
    await open(page, "recovery?batch=b-887", width, "#recovery-view");
    await expect(page.locator("#recovery-view")).toContainText("✖ недоступно: Resume — ядро: проверка не пройдена");
    expect(await noOverflow(page)).toBe(true);
    await page.locator('#view-actions [data-action="reload"] button').click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("recovery-reload");
    await dialog.getByRole("button", { name: "Отмена", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(starts).toEqual([]);
    await page.locator('#view-actions [data-action="abort"] button').click();
    await expect(page.getByRole("dialog")).toContainText("recovery-abort");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(starts).toEqual([]);
    await menuKeepsOrchestration(page, width);
  });

  test(`container route at ${width} px: hidden route, tabs only switch the pane`, async ({ page }) => {
    const starts = await mockSocket(page);
    await open(page, "container-route?batch=b-887&role=developer", width, "#route-view");
    await expect(page.locator("#route-context")).toContainText("Worker: не создан");
    await page.getByRole("tab", { name: "Plan / approval: заблокировано" }).click();
    await expect(page.locator('#view-actions [data-action="propose"] button')).toBeDisabled();
    expect(await noOverflow(page)).toBe(true);
    expect(starts).toEqual([]);
    await menuKeepsOrchestration(page, width);
  });
}
